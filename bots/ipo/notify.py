# -*- coding: utf-8 -*-
"""T6: 청약 전날·상장 전날 알림과 예측 기록. --send 를 붙이지 않으면 화면에만 출력한다.

실행 (.venv\\Scripts\\python.exe -m bots.ipo.notify ...):
  (인자 없음)                      내일 청약 시작·내일 상장 종목의 알림을 화면에 출력
  --send                           텔레그램으로 발송 (같은 알림은 한 번만)
  --listing 다비오 2026-12-18      상장 예정일 직접 등록 (평소에는 KIND에서 자동으로 가져옴)
  --report                         알림을 보낸 종목의 예측 성적표
  --date 2026-12-08                그날 저녁이라고 가정하고 출력 (발송 불가)
"""
import argparse
import html
import json
import logging
import sys
import unicodedata
from datetime import date, datetime, timedelta

import requests
import yaml

from bots.ipo import card  # 추가(2026-12-25): 청약 알림 그림
from bots.ipo import collect_schedule  # 추가(2026-12-25): KIND 상장 예정일
from bots.ipo import page  # 추가(2026-12-28): 화면의 공모주 탭
from bots.ipo import collect_daily, collect_dart, collect_master, config, dart, dart_parse, db, score

logger = logging.getLogger(__name__)

DEPOSITS = (("1천만", 10_000_000), ("5천만", 50_000_000), ("1억", 100_000_000))
RIVALS = (500, 1000, 2000)      # 비례 경쟁률
FEE = 2000                      # 온라인 청약 수수료(원). 증권사·등급마다 다르다
TRIAL = 20                      # 처음 20종목은 "시험 중"
SEARCH_DAYS = 12                # 확정 공시는 보통 청약 1~5일 전에 나온다
CAPTION_LIMIT = 1024            # 추가(2026-12-25): 텔레그램 사진 설명 길이 제한
EXCLUDE_NAMES = ("스팩", "기업인수목적", "리츠", "부동산투자회사")


# ---------- 자료 갱신 ----------
def refresh() -> list:
    """실패한 단계 이름. 실패해도 저장된 자료로 계속한다"""
    failed = []
    for name, job in (("KIND 목록", collect_master.run), ("DART", collect_dart.run), ("일봉", collect_daily.run),
                      ("상장 예정일", collect_schedule.run)):  # 추가(2026-12-25)
        try:
            job()  # 반환값(검증 수치 불일치)은 각 단계가 로그로 남긴다
        except Exception as e:
            logger.error("%s 갱신 실패: %s %s", name, type(e).__name__, e)
            failed.append(name)
    return failed


# ---------- 청약 예정 종목 ----------
def find_upcoming(conn, today: date) -> list:
    """내일 청약을 시작하는 신규상장 종목. 확정 공시(발행조건확정)를 낸 회사에서 찾는다"""
    tomorrow = (today + timedelta(1)).isoformat()
    listed = {r["corp_code"]: r["listing_date"] for r in conn.execute(
        "SELECT corp_code, listing_date FROM ipo_master WHERE exclude_reason IS NULL AND corp_code IS NOT NULL")}
    corps = {}
    for d in dart.recent_filings((today - timedelta(SEARCH_DAYS)).strftime("%Y%m%d"), today.strftime("%Y%m%d")):
        if "발행조건확정" not in d["report_nm"] or "지분증권" not in d["report_nm"]:
            continue
        # 상장사의 유상증자 제외. 지난 날짜로 시험할 때는 그 뒤에 상장한 종목을 인정한다
        if d["corp_cls"] != "E" and listed.get(d["corp_code"], "") <= today.isoformat():
            continue
        if not any(word in d["corp_name"] for word in EXCLUDE_NAMES):
            corps[d["corp_code"]] = d["corp_name"].strip()
    found = []
    for corp_code, name in corps.items():
        try:
            stock = read_upcoming(corp_code, name, today)
        except dart.DartError as e:
            logger.error("%s 공시 읽기 실패: %s", name, e)
            continue
        if stock and stock["sub_start"] == tomorrow:
            found.append(stock)
    return found


def read_upcoming(corp_code: str, name: str, today: date):
    docs = [d for d in dart.filings(corp_code, (today - timedelta(60)).strftime("%Y%m%d"), today.strftime("%Y%m%d"))
            if "투자설명서" in d["report_nm"]]
    if not docs:
        return None
    xml = dart.document(docs[-1]["rcept_no"])
    offer = dart_parse.offering(xml)
    values = dart_parse.prospectus(xml, offer["listed_shares"] or 0)
    if not values["sub_start"] or not offer["offer_price"]:
        logger.warning("%s: 청약일 또는 확정공모가를 읽지 못함", name)
        return None
    demand = values["demand"]
    total = sum(demand.values())
    return {"code": corp_code, "corp_code": corp_code, "name": name, "listing_date": None, **offer,
            "sub_start": values["sub_start"], "sub_end": values["sub_end"], "sub_limit": values["sub_limit"],
            "deposit_rate": values["deposit_rate"], "competition": values["inst_competition"],
            "float": values["float_pct"],
            "lockup": 100 * (total - demand["미확약"]) / total if total else None,
            "open_ret": None, "close_ret": None, "next_open_ret": None, "url": dart.viewer_url(docs[-1]["rcept_no"])}


# ---------- 계산 ----------
def allotment(price: int, deposit: int, rate, limit, rival: int) -> tuple:
    """(비례 배정 주식 수, 실제로 들어가는 증거금, 한도 도달 여부)"""
    rate = rate or 0.5
    shares = int(deposit / (price * rate))
    capped = limit is not None and shares > limit
    shares = limit if capped else shares
    return shares // rival, int(shares * price * rate), capped


# ---------- 화면 ----------
def pad(text, width: int, right=False) -> str:
    text = str(text)
    space = " " * max(0, width - sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text))
    return space + text if right else text + space


def lines(rows: list, widths: tuple) -> str:
    """첫 열은 왼쪽, 나머지는 오른쪽 맞춤 (휴대폰 폭에 맞게 좁게)"""
    return "\n".join(" ".join(pad(c, w, i > 0) for i, (c, w) in enumerate(zip(r, widths))).rstrip() for r in rows)


def won(value) -> str:
    return "?" if value is None else f"{value:,.0f}"


def eok(value) -> str:
    return "?" if value is None else f"{value:,.0f}억"


def pct(value, digits=0, sign=True) -> str:
    return "?" if value is None else f"{value:{'+' if sign else ''},.{digits}f}%"


def level(value, rule: dict) -> str:
    if value is None:
        return "자료 없음"
    return {1: "상", 0.5: "중", 0: "하"}[score.points(value, {**rule, "weight": 1})]


# 추가(2026-12-25): 등급 순서는 통과했지만 예상 범위가 불합격이면 청약 알림에 등급만 "시험 중"으로 보여 준다
def grade_only(rules: dict) -> bool:
    final = rules["final"] or {}
    return bool(final.get("grade_ok") and not final.get("use_grade"))


# 추가(2026-12-28): 청약 판단과 그 판단의 지난 성적
def advice_lines(grade: str, track: dict) -> list:
    name = score.advice(grade)
    out = [f"청약 판단: {name} (시험 중)"]
    if name in (track or {}) and track[name][0]:
        n, down = track[name]
        out.append(f"2026년부터 상장한 '{name}' {n}종목 중 {down}종목이 시초가 손해")
    if name == score.CAREFUL:
        out.append("한다면 최소 수량만")
    return out


def subscription_text(s: dict, p: dict, rules: dict, trial: bool, failed: list, track: dict = None) -> str:
    use_grade = rules["final"] and rules["final"]["use_grade"]
    end = f"~{s['sub_end'][5:]}" if s["sub_end"] and s["sub_end"] != s["sub_start"] else ""
    out = [f"📌 내일 청약: {s['name']} ({s['sub_start'][5:]}{end})"]
    if use_grade:
        out.append(f"등급: {p['grade']}{' (시험 중)' if trial else ''}")
        if p["median"] is not None:
            out.append(f"비슷한 점수 {score.NEIGHBORS}종목: 중앙값 {pct(p['median'])}, 하회 {pct(p['below'], sign=False)}, "
                       f"범위 {pct(p['low'])}~{pct(p['high'])}")
    elif grade_only(rules):  # 추가(2026-12-25)
        out += advice_lines(p["grade"], track)  # 추가(2026-12-28)
        out.append(f"등급: {p['grade']} (시험 중)")
        out.append("예상 가격은 검증 불합격이라 표시하지 않음")
    else:
        out.append("등급 없음: 예상 범위가 검증 기준에 못 미쳐 자료만 보냅니다")
    out += ["", lines([("공모가", won(s["offer_price"]) + "원"), ("시가총액", eok(s["cap"])),
                       ("공모금액", eok(s["offer_amount"] / 1e8 if s["offer_amount"] else None))], (10, 14))]

    items = rules["items"]
    values = {"ratio": pct(s["ratio"], 1, False), "lockup": pct(s["lockup"], 1, False), "float": pct(s["float"], 1, False),
              "competition": "?" if s["competition"] is None else f"{s['competition']:,.0f}:1", "mood": pct(s["mood"])}
    if use_grade:
        rows = [("항목", "값", "점수")] + [(score.ITEMS[k], values[k], "?" if p["parts"][k] is None else f"{p['parts'][k]:g}/{r['weight']:g}")
                                      for k, r in items.items()] + [("합계", "", "?" if p["score"] is None else f"{p['score']:g}")]
    else:
        rows = [("항목", "값", "과거 대비")] + [(score.ITEMS[k], values[k], level(s[k], r)) for k, r in items.items()]
    out += ["", lines(rows, (15, 8, 9))]
    if not use_grade:
        out.append("상·중·하: 2025년까지 상장 종목 기준, 상이 유리")

    if p["similar"]:
        out += ["", "닮은 과거 종목 (시총·공모비율, 참고용)",
                lines([("종목", "시총", "시초가", "종가")] + [(x["name"][:7], eok(x["cap"]), pct(x["open_ret"]), pct(x["close_ret"]))
                                                    for x in p["similar"]], (14, 7, 6, 6))]

    rows, capped_at = [("비례 증거금", *(f"{r}:1" for r in RIVALS))], None
    for label, money in DEPOSITS:
        got = [allotment(s["offer_price"], money, s["deposit_rate"], s["sub_limit"], r) for r in RIVALS]
        rows.append((label + ("*" if got[0][2] else ""), *(f"{g[0]}주" for g in got)))
        capped_at = got[0][1] if got[0][2] else capped_at
    out += ["", "비례 배정 (비례 경쟁률별)", lines(rows, (12, 7, 7, 7))]
    if capped_at:
        out.append(f"* 일반 한도 {won(s['sub_limit'])}주 = {capped_at / 1e4:,.0f}만원까지만")
    elif s["sub_limit"] is None:
        out.append("청약한도를 읽지 못해 한도 없이 계산")
    if s["deposit_rate"] is None:
        out.append("증거금률은 50%로 가정")

    if use_grade and p["median"] is not None:
        cases = (p["low"], p["median"], p["high"])
        def profit(n): return [won(n * s["offer_price"] * c / 100 - FEE) if n else "-" for c in cases]
        rows = [("예상 수익", "나쁠 때", "중간", "좋을 때"), ("균등 1주", *profit(1))]
        rows += [(f"비례 {label}", *profit(allotment(s["offer_price"], money, s["deposit_rate"], s["sub_limit"], 1000)[0]))
                 for label, money in DEPOSITS]
        out += ["", lines(rows, (11, 9, 9, 9)), f"비례 1000:1, 균등 1주 가정, 수수료 {won(FEE)}원, 세금 제외"]
    else:
        out += ["", f"1주당 손익: 시초가 10%마다 {won(s['offer_price'] / 10)}원 (수수료 약 {won(FEE)}원 별도)"]
    if failed:
        out += ["", f"⚠️ 갱신 실패: {', '.join(failed)}. 최근 자료가 빠졌을 수 있음"]
    return "\n".join(out + ["", s["url"]])


# 추가(2026-12-25): 청약 알림 그림에 넣을 값
def card_data(s: dict, p: dict, rules: dict) -> dict:
    def change(value):
        shown = pct(value)
        return "0%" if shown in ("+0%", "-0%") else shown

    values = {"ratio": pct(s["ratio"], 1, False), "lockup": pct(s["lockup"], 1, False), "float": pct(s["float"], 1, False),
              "competition": "?" if s["competition"] is None else f"{s['competition']:,.0f} : 1", "mood": change(s["mood"])}
    allot, limit_money = [], None
    for label, money in DEPOSITS:
        got = [allotment(s["offer_price"], money, s["deposit_rate"], s["sub_limit"], r) for r in RIVALS]
        shares, capped = [f"{won(g[0])}주" for g in got], got[0][2]
        if capped:
            limit_money = got[0][1]
        if capped and allot and allot[-1][2]:  # 한도에 걸려 값이 같은 줄은 합친다
            allot[-1][0].append(label)
        else:
            allot.append(([label], shares, capped))
    end = s["sub_end"] if s["sub_end"] and s["sub_end"] != s["sub_start"] else None
    notes = [f"시초가 10%마다 1주당 {won(s['offer_price'] / 10)}원"]
    if limit_money is not None:
        notes.insert(0, f"* 한도 {won(s['sub_limit'])}주({limit_money / 1e4:,.0f}만원)까지")
    return {
        "name": s["name"], "dates": s["sub_start"][5:] + (f" ~ {end[5:]}" if end else ""), "grade": p["grade"],
        "stats": [("공모가", won(s["offer_price"]) + "원"), ("시가총액", eok(s["cap"])),
                  ("공모금액", eok(s["offer_amount"] / 1e8 if s["offer_amount"] else None))],
        "items": [(score.ITEMS[k] + (" 시초가" if k == "mood" else ""), values[k], level(s[k], r))
                  for k, r in rules["items"].items()],
        "similar": [(x["name"], eok(x["cap"]), change(x["open_ret"]), change(x["close_ret"])) for x in p["similar"]],
        "rivals": [f"{r}:1" for r in RIVALS],
        "allot": [(" · ".join(labels) + "원" + (" *" if capped else ""), *shares) for labels, shares, capped in allot],
        "notes": notes,
    }


# 추가(2026-12-25): 그림 아래에 붙는 글
def card_caption(s: dict, p: dict, failed: list, track: dict = None) -> str:
    end = f"~{s['sub_end'][5:]}" if s["sub_end"] and s["sub_end"] != s["sub_start"] else ""
    out = [f"📌 내일 청약: {s['name']} ({s['sub_start'][5:]}{end})",
           *advice_lines(p["grade"], track), f"등급: {p['grade']} (시험 중)",  # 수정(2026-12-28)
           "예상 가격은 검증 불합격이라 표시하지 않음", "",
           "상·중·하: 2025년까지 상장 종목과 비교, 상이 유리", "닮은 과거 종목: 시총·공모비율 기준, 공모가 대비",
           f"청약 수수료 약 {won(FEE)}원 별도"]
    if s["sub_limit"] is None:
        out.append("청약한도를 읽지 못해 한도 없이 계산")
    if s["deposit_rate"] is None:
        out.append("증거금률은 50%로 가정")
    if failed:
        out.append(f"⚠️ 갱신 실패: {', '.join(failed)}. 최근 자료가 빠졌을 수 있음")
    return "\n".join(out + ["", f"공시 원문: {s['url']}"])


def listing_text(r: dict, extra: dict, use_grade: bool, failed: list = ()) -> str:  # 수정(2026-12-25)
    out = [f"📌 내일 상장: {r['name']} ({r['listing_date'][5:]})", "매도 기준: 시초가 전량 매도", "",
           f"공모가 {won(r['offer_price'])}원"]
    if use_grade and r["median"] is not None:
        prices = [r["offer_price"] * (1 + r[k] / 100) for k in ("low", "median", "high")]
        out += [f"청약 전 등급 {r['grade']}", f"예상 시초가 {won(prices[0])}~{won(prices[2])}원 (중간 {won(prices[1])}원)"]
    out.append(f"가능한 가격 {won(r['offer_price'] * .6)}~{won(r['offer_price'] * 4)}원")
    if extra.get("alloc_pct") is not None:
        out.append(f"기관 배정 확약 {pct(extra['alloc_pct'], 1, False)}")
    if extra.get("net_float") is not None:
        out.append(f"확약 뺀 유통비율 {pct(extra['net_float'], 1, False)} (청약 전 {pct(extra['float'], 1, False)})")
    if failed:  # 추가(2026-12-25)
        out.append(f"⚠️ 갱신 실패: {', '.join(failed)}. 상장일이 바뀌었을 수 있음" if "상장 예정일" in failed
                   else f"⚠️ 갱신 실패: {', '.join(failed)}")
    return "\n".join(out)


# ---------- 저장·발송 ----------
def remember(conn, s: dict, p: dict, rules: dict):
    """처음 계산한 값만 저장한다"""
    features = {k: {"value": s[k], "points": p["parts"][k]} for k in rules["items"]}
    conn.execute("INSERT INTO ipo_prediction (corp_code, rule_version, name, sub_start, offer_price, features_json, score, "
                 "grade, low, median, high, grade_shown, created_at, card_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                 "ON CONFLICT(corp_code, rule_version) DO NOTHING",
                 (s["corp_code"], rules["version"], s["name"], s["sub_start"], s["offer_price"],
                  json.dumps(features, ensure_ascii=False), p["score"], p["grade"], p["low"], p["median"], p["high"],
                  # 삭제: int(bool(rules["final"] and rules["final"]["use_grade"])),
                  int(bool(rules["final"] and rules["final"]["use_grade"]) or grade_only(rules)),  # 수정(2026-12-25)
                  datetime.now().isoformat(timespec="seconds"),
                  json.dumps({**card_data(s, p, rules), "url": s["url"]}, ensure_ascii=False)))  # 추가(2026-12-28)


def send(text: str, images: list = None, caption: str = "") -> bool:  # 수정(2026-12-25): 그림 추가
    """그림이 있으면 그림(첫 장에 설명, 다음 장은 소리 없이), 없거나 한 장이라도 실패하면 글자로 보낸다.
    묶음(sendMediaGroup)은 작게 보여서 따로 보낸다.
    기존 봇과 같은 루트 config.yaml 의 telegram 설정 사용. 토큰이 든 URL·예외는 로그에 남기지 않는다"""
    with open(config.ROOT / "config.yaml", encoding="utf-8") as f:
        telegram = (yaml.safe_load(f) or {}).get("telegram") or {}
    chats = telegram.get("allow_from") or []
    if not telegram.get("token") or not chats:
        logger.error("config.yaml 에 telegram token 또는 allow_from 없음")
        return False
    ok = True
    for chat in chats:
        if images and len(caption) <= CAPTION_LIMIT:  # 추가(2026-12-25)
            try:
                for n, image in enumerate(images):
                    res = requests.post(f"https://api.telegram.org/bot{telegram['token']}/sendPhoto", timeout=30,
                                        data={"chat_id": str(chat), "caption": "" if n else caption,
                                              "disable_notification": "true" if n else "false"},
                                        files={"photo": ("ipo.png", image, "image/png")})
                    if res.status_code != 200:
                        break
                else:
                    continue
                logger.error("그림 발송 실패, 글자로 다시 보냄: HTTP %s", res.status_code)
            except requests.RequestException as e:
                logger.error("그림 발송 실패, 글자로 다시 보냄: %s", type(e).__name__)
        try:
            res = requests.post(f"https://api.telegram.org/bot{telegram['token']}/sendMessage", timeout=10,
                                json={"chat_id": str(chat), "text": f"<pre>{html.escape(text)}</pre>", "parse_mode": "HTML"})
            if res.status_code != 200:
                logger.error("텔레그램 발송 실패: HTTP %s", res.status_code)
                ok = False
        except requests.RequestException as e:
            logger.error("텔레그램 발송 실패: %s", type(e).__name__)
            ok = False
    return ok


def deliver(conn, text: str, column: str, corp_code: str, version: str, really: bool,
            images: list = None, caption: str = ""):  # 수정(2026-12-25)
    print(text + "\n" + "-" * 40)
    if really and send(text, images, caption):
        conn.execute(f"UPDATE ipo_prediction SET {column}=? WHERE corp_code=? AND rule_version=?",
                     (datetime.now().isoformat(timespec="seconds"), corp_code, version))
        conn.commit()  # 뒤에서 실패해도 다시 보내지 않게 바로 저장


def run(today: date, really: bool, update: bool, store: bool = True) -> int:
    failed = refresh() if update else []
    rules = score.load_rules()
    version = rules["version"]
    use_grade = bool(rules["final"] and rules["final"]["use_grade"])
    count = 0
    with db.get_conn() as conn:
        db.init_schema(conn)
        known = score.load_stocks(conn)
        track = score.track(known, rules)[0] if grade_only(rules) else None  # 추가(2026-12-28)
        for s in find_upcoming(conn, today):
            row = conn.execute("SELECT sent_at FROM ipo_prediction WHERE corp_code=? AND rule_version=?",
                               (s["corp_code"], version)).fetchone()
            if row and row["sent_at"] and really:
                continue
            others = [dict(k) for k in known if k["listing_date"] <= today.isoformat()]
            stocks = score.add_features(others + [s])
            p = score.predict(s, stocks, rules)
            sent = conn.execute("SELECT count(*) FROM ipo_prediction WHERE sent_at IS NOT NULL").fetchone()[0]
            if store:
                remember(conn, s, p, rules)
                conn.commit()
            # 추가(2026-12-25): 등급만 보여 주는 동안 그림으로 보낸다. 범위·예상 수익까지 쓰게 되면 글자 알림을 사용
            images = card.render(card_data(s, p, rules)) if really and grade_only(rules) else None
            deliver(conn, subscription_text(s, p, rules, sent < TRIAL, failed, track), "sent_at", s["corp_code"], version, really,
                    images, card_caption(s, p, failed, track))  # 수정(2026-12-25)
            count += 1
        for r in conn.execute("SELECT * FROM ipo_prediction WHERE listing_date=? AND rule_version=? AND "
                              "(listing_sent_at IS NULL OR ?)",
                              ((today + timedelta(1)).isoformat(), version, 0 if really else 1)).fetchall():
            deliver(conn, listing_text(dict(r), allocation(dict(r), today), use_grade, failed), "listing_sent_at",
                    r["corp_code"], version, really)
            count += 1
    logger.info("알림 %d건 (%s)", count, "발송" if really else "화면 출력만")
    return count


def allocation(r: dict, today: date) -> dict:
    """증권발행실적보고서의 배정 확약. 없으면 빈 값"""
    out = {"alloc_pct": None, "net_float": None, "float": (json.loads(r["features_json"]).get("float") or {}).get("value")}
    try:
        docs = [d for d in dart.filings(r["corp_code"], r["sub_start"].replace("-", ""), today.strftime("%Y%m%d"))
                if "발행실적보고서" in d["report_nm"]]
        found = dart_parse.performance(dart.document(docs[-1]["rcept_no"])) if docs else {}
        if not found:
            return out
        locked, total = sum(v for k, v in found.items() if k != "미확약"), sum(found.values())
        out["alloc_pct"] = 100 * locked / total
        docs = [d for d in dart.filings(r["corp_code"], (date.fromisoformat(r["sub_start"]) - timedelta(60)).strftime("%Y%m%d"),
                                        r["sub_start"].replace("-", "")) if "투자설명서" in d["report_nm"]]
        if docs and out["float"] is not None:
            xml = dart.document(docs[-1]["rcept_no"])
            shares = dart_parse.prospectus(xml, dart_parse.offering(xml)["listed_shares"] or 0)["float_shares"]
            out["net_float"] = out["float"] * (shares - locked) / shares if shares else None
    except dart.DartError as e:
        logger.warning("%s 배정 자료 없음: %s", r["name"], e)
    return out


def set_listing(name: str, day: str):
    day = date.fromisoformat(day).isoformat()
    with db.get_conn() as conn:
        db.init_schema(conn)
        rows = conn.execute("SELECT corp_code, sub_start FROM ipo_prediction WHERE name=?", (name,)).fetchall()
        if len(rows) != 1 or day <= rows[0]["sub_start"]:
            raise ValueError(f"'{name}' 예측 {len(rows)}건. 이름과 날짜(청약일 이후)를 확인하세요")
        conn.execute("UPDATE ipo_prediction SET listing_date=?, listing_manual=1 WHERE corp_code=?", (day, rows[0]["corp_code"]))
    logger.info("%s 상장 예정일 %s 등록", name, day)


def track_record(conn) -> str:
    """알림을 보낸 종목의 예측과 실제"""
    rows = conn.execute("SELECT p.*, r.open_ret, r.close_ret, r.next_open_ret FROM ipo_prediction p "
                        "LEFT JOIN ipo_master m USING (corp_code) LEFT JOIN ipo_result r USING (code) "
                        "WHERE p.sent_at IS NOT NULL ORDER BY p.sub_start").fetchall()
    table, inside, judged = [("종목", "등급", "예상 범위", "시초가", "안", "종가", "다음날")], 0, 0
    for r in rows:
        hit = "-"
        if r["open_ret"] is not None and r["low"] is not None:
            judged += 1
            hit = "○" if r["low"] <= r["open_ret"] <= r["high"] else "×"
            inside += hit == "○"
        table.append((r["name"][:7], r["grade"], f"{pct(r['low'])}~{pct(r['high'])}", pct(r["open_ret"]), hit,
                      pct(r["close_ret"]), pct(r["next_open_ret"])))
    total = f"범위 안 {inside}/{judged} ({100 * inside / judged:.0f}%, 목표 70~90%)" if judged else "결과가 나온 종목 없음"
    return lines(table, (14, 9, 14, 7, 3, 7, 7)) + "\n" + total


# 추가(2026-12-28): 화면 갱신 실패는 알림 결과에 영향을 주지 않는다
def update_page():
    try:
        page.write()
    except Exception as e:
        logger.error("공모주 화면 갱신 실패: %s %s", type(e).__name__, e)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--send", action="store_true")
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--listing", nargs=2, metavar=("종목명", "날짜"))
    parser.add_argument("--date", type=date.fromisoformat)
    parser.add_argument("--no-update", action="store_true", help="자료를 갱신하지 않음")
    args = parser.parse_args()
    if args.send and args.date:
        parser.error("--date 는 시험용이라 --send 와 함께 쓸 수 없습니다")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        if args.listing:
            set_listing(*args.listing)
        elif args.report:
            with db.get_conn() as conn:
                db.init_schema(conn)
                print(track_record(conn))
        else:
            # 지난 날짜 시험은 기록을 남기지 않는다 (나중에 계산한 값이 예측 기록에 섞이지 않게)
            # 수정(2026-12-28): 알림이 실패해도 화면은 갱신
            try:
                run(args.date or date.today(), args.send, not (args.no_update or args.date), store=args.date is None)
            finally:
                if args.send:
                    update_page()
    except Exception:
        logger.exception("알림 실패")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
