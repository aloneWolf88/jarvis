# -*- coding: utf-8 -*-
"""자산배분 화면(alloc.html)의 공모주 탭 자료. 화면이 alloc_ipo.js 를 읽는다.

매일 19:00 notify --send 가 끝난 뒤 갱신한다. 예상 가격은 검증 불합격이라 넣지 않는다.
직접 실행:  .venv\\Scripts\\python.exe -m bots.ipo.page
"""
import json
import logging
import os
import statistics
import sys
from datetime import date, timedelta

from bs4 import BeautifulSoup

from bots.ipo import collect_schedule, config, db, score

logger = logging.getLogger(__name__)

OUTPUT = config.ROOT / "data" / "samples" / "alloc_ipo.js"
EXCLUDE_NAMES = ("스팩", "기업인수목적", "리츠", "부동산투자회사")
COLUMNS = ("시장구분", "회사명", "신고서제출일", "청약일정", "확정공모가", "상장예정일", "상장주선인/ 지정자문인")
RECENT = 40            # 목록에 보여 줄 최근 상장 종목 수
UNDATED_DAYS = 120     # 일정이 없는 회사는 신고서를 낸 지 이 기간 안일 때만


def day_or_none(text: str):
    return None if text in ("", "-") else date.fromisoformat(text).isoformat()


def parse(content: bytes) -> list:
    """KIND 공모기업현황 전체 행. 형식이 다르면 ValueError"""
    trs = BeautifulSoup(content.decode("cp949"), "html.parser").find_all("tr")
    table = [[" ".join(c.get_text(" ").split()) for c in tr.find_all(["th", "td"])] for tr in trs]
    if len(table) < 2 or not set(COLUMNS) <= set(table[0]):
        raise ValueError(f"KIND 공모기업현황 열이 다릅니다: {table[0] if table else '표 없음'}")
    out = []
    for cells in table[1:]:
        r = dict(zip(table[0], cells))
        begin, _, end = r["청약일정"].partition("~")
        price = r["확정공모가"].replace(",", "")
        out.append({"market": r["시장구분"].split()[0], "n": r["회사명"], "filed": day_or_none(r["신고서제출일"]),
                    "s": day_or_none(begin.strip()), "e": day_or_none((end or begin).strip()),
                    "p": int(price) if price.isdigit() else None, "l": day_or_none(r["상장예정일"]),
                    "by": r["상장주선인/ 지정자문인"].replace("(주)", "").replace("주식회사", "").strip()})
    return out


def judge(r: dict, state: str, found, now: str) -> dict:
    """청약 판단. 알림을 만든 종목만 있다. a 판단, w 설명, g 등급, card 알림 내용"""
    if found:
        return {"a": score.advice(found["grade"]), "w": f"등급 {found['grade']}, 시험 중", "g": found["grade"],
                "card": json.loads(found["card_json"]) if found["card_json"] else None}
    if state == "확인 필요":
        return {"a": "보류", "w": "일정 확인 먼저"}
    if r["s"] and now < r["s"]:
        eve = date.fromisoformat(r["s"]) - timedelta(1)
        return {"a": "판정 전", "w": f"{eve.month}/{eve.day} 저녁에 나옴"}
    return {"a": "판정 전" if not r["s"] else "판정 없음", "w": "" if r["s"] else "청약일 미정"}


def upcoming(rows: list, listed: set, predicted: dict, today: date) -> list:
    """아직 상장하지 않은 일반 공모주. 스팩·리츠·코넥스 제외, 청약일 순"""
    now, out, seen = today.isoformat(), [], set()
    for r in sorted(rows, key=lambda r: r["filed"] or "", reverse=True):  # 다시 신고한 회사는 나중 것
        key = collect_schedule.key(r["n"])
        if key in seen or r["market"] == "코넥스" or any(w in r["n"] for w in EXCLUDE_NAMES):
            continue
        seen.add(key)
        if key in listed or (r["l"] and r["l"] < now):
            continue
        if not r["s"]:
            if r["l"] or not r["filed"] or r["filed"] < (today - timedelta(UNDATED_DAYS)).isoformat():
                continue
            state = "일정 미정"
        elif now < r["s"]:
            state = "청약 예정"
        elif now <= r["e"]:
            state = "청약 중"
        elif not r["p"]:
            state = "확인 필요"   # 청약일이 지났는데 공모가가 없으면 미뤄졌을 수 있다
        elif r["l"]:
            state = "상장 대기"
        else:
            state = "상장일 미정"
        out.append({k: r[k] for k in ("n", "s", "e", "p", "l", "by")} | {"st": state} | judge(r, state, predicted.get(key), now))
    return sorted(out, key=lambda r: (r["s"] or "9999", r["n"]))


def results(conn, judged: dict = None) -> list:
    """상장일 성적(오래된 순). 스팩·리츠·이전상장 등은 제외"""
    return [{"d": r["listing_date"], "n": r["name"], "p": r["offer_price"], "o": round(r["open_ret"], 2),
             "c": round(r["close_ret"], 2), "a": (judged or {}).get(r["code"])} for r in conn.execute(
        "SELECT m.code, m.listing_date, m.name, m.offer_price, r.open_ret, r.close_ret FROM ipo_master m "
        "JOIN ipo_result r USING (code) WHERE m.exclude_reason IS NULL AND m.offer_price > 0 "
        "AND r.open_ret IS NOT NULL AND r.close_ret IS NOT NULL ORDER BY m.listing_date, m.code")]


def by_year(rows: list) -> list:
    out = []
    for year in sorted({r["d"][:4] for r in rows}, reverse=True):
        part = [r for r in rows if r["d"][:4] == year]
        item = {"y": year, "n": len(part)}
        for k in ("o", "c"):  # 시초가, 첫날 종가
            item[k] = {"mid": round(statistics.median(r[k] for r in part), 1), "down": sum(r[k] < 0 for r in part),
                       "won": round(statistics.median(r["p"] * r[k] / 100 for r in part))}
        out.append(item)
    return out


def build(conn, content: bytes, today: date) -> dict:
    counts, judged = score.track(score.load_stocks(conn), score.load_rules())
    rows = results(conn, judged)
    if not rows:
        raise ValueError("상장일 성적이 하나도 없음")
    listed = {collect_schedule.key(r["name"]) for r in conn.execute(
        "SELECT name FROM ipo_master WHERE listing_date <= ?", (today.isoformat(),))}
    predicted = {collect_schedule.key(r["name"]): dict(r) for r in conn.execute(
        "SELECT name, grade, card_json FROM ipo_prediction WHERE grade_shown = 1 ORDER BY sub_start")}
    return {"asof": today.isoformat(), "up": upcoming(parse(content), listed, predicted, today),
            "track": counts, "year": by_year(rows), "list": rows[-RECENT:][::-1]}


def write(today: date = None) -> dict:
    today = today or date.today()
    content = collect_schedule.fetch(today)
    with db.get_conn() as conn:
        db.init_schema(conn)
        page = build(conn, content, today)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    temp = OUTPUT.with_suffix(".tmp")
    with open(temp, "w", encoding="utf-8", newline="") as f:
        f.write("var IPO=" + json.dumps(page, ensure_ascii=False).replace("</", "<\\/") + ";\n")
    os.replace(temp, OUTPUT)
    logger.info("공모주 화면 갱신: 예정 %d, 최근 %d종목", len(page["up"]), len(page["list"]))
    return page


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        write()
    except Exception:
        logger.exception("공모주 화면 갱신 실패")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
