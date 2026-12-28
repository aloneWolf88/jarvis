# -*- coding: utf-8 -*-
"""리포트 요약·키워드에 섞인 중국어 단어만 한국어로 교체.

  미리보기: python tools/fix_summary_chinese.py            (DB 변경 없음, data/summary_fix.json 생성)
  반영    : python tools/fix_summary_chinese.py --apply    (DB 백업 후 반영, 재색인)
"""
import json
import logging
import os
import re
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from bots.research.modules.summarizer import CHINESE_RE, llm_answer  # noqa: E402

DB = os.path.join(ROOT, "bots", "research", "research.db")
PLAN = os.path.join(ROOT, "data", "summary_fix.json")
ASK = """아래 문장에 중국어 단어가 섞여 있다. 각 중국어 단어를 문맥에 맞는 한국어로 바꿔라.
JSON 객체 하나만 출력하라. 키는 중국어 단어, 값은 그 자리에 넣을 한국어. 앞뒤 조사와 자연스럽게 이어져야 한다.

중국어 단어: {words}
문장: {text}"""


def preview():
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    rows = con.execute("SELECT id, summary, keywords FROM research_report").fetchall()
    con.close()
    plan, failed = [], []
    for rid, summary, keywords in rows:
        for col, text in (("summary", summary), ("keywords", keywords)):
            words = sorted(set(CHINESE_RE.findall(text or "")), key=len, reverse=True)
            if not words:
                continue
            try:
                out = llm_answer(ASK.format(words=words, text=text), temperature=0.1)
                mapping = json.loads(re.search(r"\{.*\}", out, re.S).group(0))
                new = text
                for w in words:
                    ko = str(mapping[w]).strip()
                    if not ko or re.search(r"[\u4e00-\u9fff]", ko):
                        raise ValueError(f"바꾼 값에 한자가 남음: {w} -> {ko}")
                    new = new.replace(w, ko)
                plan.append({"id": rid, "col": col, "old": text, "new": new,
                             "words": {w: mapping[w] for w in words}})
            except Exception as e:
                failed.append((rid, col, words, str(e)))
    os.makedirs(os.path.dirname(PLAN), exist_ok=True)
    with open(PLAN, "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False, indent=1)
    for p in plan:
        for w, ko in p["words"].items():
            i = p["old"].find(w)
            print(f"[{p['id']}] {w} -> {ko} | …{p['old'][max(0, i - 18):i + len(w) + 12]}…".replace("\n", " "))
    print(f"교체 예정 {len(plan)}건, 실패 {len(failed)}건")
    for x in failed:
        print("실패:", x)


def apply():
    with open(PLAN, encoding="utf-8") as f:
        plan = json.load(f)
    con = sqlite3.connect(DB, timeout=30)
    bak = DB + ".bak_chinese"
    if os.path.exists(bak):
        raise SystemExit(f"백업이 이미 있습니다: {bak}")
    dst = sqlite3.connect(bak)
    con.backup(dst)
    dst.close()
    done = 0
    with con:
        for p in plan:  # 미리보기 이후 값이 바뀐 행은 건드리지 않는다
            done += con.execute(f"UPDATE research_report SET {p['col']}=? WHERE id=? AND {p['col']}=?",
                                (p["new"], p["id"], p["old"])).rowcount
    con.close()
    print(f"반영 {done}/{len(plan)}건, 백업 {bak}")
    from bots.research.modules import vector
    print("재색인", vector.index(), "건")


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    apply() if "--apply" in sys.argv else preview()
