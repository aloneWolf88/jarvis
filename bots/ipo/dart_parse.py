# -*- coding: utf-8 -*-
"""투자설명서·증권발행실적보고서 원문에서 값 읽기. 못 읽으면 추정하지 않고 None 을 돌려준다."""
import re
from collections import Counter
from datetime import date

from bots.ipo.dart import clean, grid, soup


TOTAL = re.compile(r"총?합계|총합|총계|계")


def body(xml: str) -> str:
    """정정 신고 부분(정정 전 숫자가 섞여 있음)을 뺀 본문"""
    return re.sub(r"<CORRECTION\b.*?</CORRECTION>", " ", xml, flags=re.S)


def squeeze(text: str) -> str:
    return re.sub(r"\s+", "", text)


def number(text: str):
    """'1,835.71', '900,000주', '74.28 : 1' → 숫자. '-' 와 빈 값은 0, 숫자가 아니면 None"""
    text = squeeze(text)
    if text in ("", "-", "－", "–"):
        return 0.0
    m = re.fullmatch(r"([\d,]+(?:\.\d+)?)(?:주|%|대1|:1|배)?(?:\(?주\d*\)?)?", text)
    return float(m[1].replace(",", "")) if m and m[1].strip(",") else None


def tables(xml: str) -> list:
    return [g for g in (grid(t) for t in soup(xml).find_all("table")) if g]


def period_of(label: str):
    """확약 기간 이름을 통일. 확약 행이 아니면 None"""
    s = re.sub(r"^\d+\.(?=미확약|\d+(?:일|개월))", "", squeeze(label))  # '1. 미확약'
    if re.search(r"미확약|확약없음|확약안함|미확정", s):
        return "미확약"
    m = re.match(r"(\d+)(일|개월|주)", s)
    if m and len(s) <= 20:
        return m[1] + m[2]
    return None


def _total_columns(rows: list, sub: str) -> tuple:
    """(머리글에 '합계'와 sub(수량 등)가 함께 있는 열, 하위 이름 없이 '합계'뿐인 열)"""
    header = []
    for r in rows:
        if period_of(r[0]) or number(r[-1]) is not None and r[-1].strip():
            break
        header.append(r)
    width = max(map(len, rows))
    found, unnamed = [], []
    for c in range(1, width):
        names = [squeeze(r[c]) for r in header if c < len(r)]
        if any(TOTAL.fullmatch(n) for n in names) and any(n.startswith(sub) for n in names):
            found.append(c)
        elif names and all(TOTAL.fullmatch(n) for n in names):
            unnamed.append(c)
    return found, unnamed


def lockup_table(grids: list, sub: str = "수량", expected: int = None) -> dict:
    """{기간: 수량}. 합계 행이나 expected(경쟁률 표의 신청 수량, 2% 허용)와 맞지 않는 표는 버린다."""
    for rows in grids:
        labels = [period_of(r[0]) for r in rows]
        if "미확약" not in labels or len(set(filter(None, labels))) < 2:
            continue
        named, unnamed = _total_columns(rows, sub)
        # 하위 이름이 없는 열은 신청 수량(expected)과 맞을 때만 인정
        for col in named or (unnamed if expected else []):
            found, total = {}, None
            for r, label in zip(rows, labels):
                if col >= len(r):
                    continue
                value = number(r[col])
                if label and value is not None:
                    found[label] = found.get(label, 0) + int(value)
                elif TOTAL.fullmatch(squeeze(r[0])) and value:
                    total = int(value)
            if not total or abs(sum(found.values()) - total) > total * 0.001 or "미확약" not in found:
                continue
            if expected and abs(total - expected) > expected * 0.02:
                continue
            return found
    return {}


def competition(grids: list):
    """기관 경쟁률(합계 열). 신청 수량도 함께 돌려준다: (경쟁률, 수량)"""
    for rows in grids:
        by_label = {squeeze(r[0]): r for r in rows}
        rate = next((r for k, r in by_label.items() if k.startswith("경쟁률") or k.startswith("단순경쟁률")), None)
        qty = next((r for k, r in by_label.items() if k.startswith("수량") or k.startswith("신청수량")), None)
        if not rate or not qty:
            continue
        for c in range(min(len(rate), len(qty)) - 1, 0, -1):
            names = {squeeze(r[c]) for r in rows[:3] if c < len(r)}
            if any(TOTAL.fullmatch(n) for n in names):
                value, amount = number(rate[c]), number(qty[c])
                if value and amount:
                    return value, int(amount)
    return None, None


def subscription_dates(xml: str, grids: list):
    """(시작일, 종료일) ISO. 표지의 '청약기간'을 우선 사용"""
    def dates(text):
        got, year, month = [], None, None
        for y, m, d in re.findall(r"(?:(20\d\d)\s*[년.\-/]\s*)?(?:(\d{1,2})\s*[월.\-/]\s*)?(\d{1,2})\s*(?:일|\(|\.|~|$)", text):
            year, month = y or year, m or month
            if year and month:
                try:
                    got.append(date(int(year), int(month), int(d)).isoformat())
                except ValueError:
                    pass
        return got
    for rows in grids:
        for r in rows:
            if len(r) > 1 and re.fullmatch(r"(\d+\.)?청약기간:?", squeeze(r[0])):
                got = dates(r[-1])
                if got:
                    return got[0], got[-1]
    begin = end = None
    for rows in grids:
        for r in rows:
            joined = squeeze(" ".join(r[:-1]))
            if "일반" in joined and "청약" in joined:
                got = dates(r[-1])
                if len(got) == 1 and "개시" in joined:
                    begin = begin or got[0]
                elif len(got) == 1 and "종료" in joined:
                    end = end or got[0]
    return begin, end


def _consistent(shares, pct, listed) -> bool:
    return bool(shares and pct and listed) and abs(shares / listed * 100 - pct) <= 0.11 and pct < 100


def float_shares(xml: str, grids: list, listed: int):
    """(유통 가능 주식 수, 비율 %, 읽은 방법). 우선주가 있으면 문서의 상장예정주식수가 KIND 와 다르다."""
    shares, how = _float_for(xml, grids, listed)
    if shares:
        return shares, round(shares / listed * 100, 2), how
    text = clean(re.sub(r"<[^>]+>", " ", xml))
    bases = Counter(int(b.replace(",", "")) for b in re.findall(r"상장\s*예정\s*주식\s*수?\s*(?:인|는|은)?\s*([\d,]{7,})\s*주", text))
    for base, _ in bases.most_common(3):
        if base != listed and 0.5 < base / listed < 2:
            found, note = _float_for(xml, grids, base)
            if found:
                return found, round(found / base * 100, 2), f"{note}, 분모 {base:,}주(문서)"
    return None, None, how


def _float_for(xml: str, grids: list, listed: int):
    """상장주식수로 비율을 다시 계산해 맞는 값만 인정"""
    text = clean(re.sub(r"<[^>]+>", " ", xml))
    # 가장 분명한 문장: "P%에 해당하는 N주는 상장 직후 유통가능", "제외한 주식수 N주(P%)는 상장 직후 … 유통가능"
    clear = Counter()
    for pattern in (r"([\d.]+)\s*%[^%]{0,25}?에\s*해당하는\s*([\d,]{5,})\s*주?\s*는\s*상장\s*직후\s*유통\s*가능",
                    r"([\d,]{5,})\s*주\s*\([^)]{0,15}?([\d.]+)\s*%\s*\)\s*는\s*상장\s*직후[^.%]{0,20}유통\s*가능",
                    r"([\d.]+)\s*%\s*에\s*해당하는\s*([\d,]{5,})\s*주가\s*유통\s*가능\s*물량입니다"):
        for m in re.finditer(pattern, text):
            a, b = (float(x.replace(",", "").strip(".") or 0) if x.count(".") <= 1 else 0 for x in m.groups())
            # 우선주 포함 비율을 괄호로 덧붙인 문장이 있어 앞쪽 숫자로도 확인
            ratios = [min(a, b)] + [float(v) for v in re.findall(r"(\d+\.\d+)\s*%", text[max(0, m.start() - 25):m.end()])]
            if any(_consistent(max(a, b), v, listed) for v in ratios):
                clear[int(max(a, b))] += 1
    votes = Counter()
    patterns = (r"([\d.]+)\s*%\s*\)?\s*에\s*해당하는\s*(?:주식\s*)?([\d,]{5,})\s*주[^.%]{0,40}?유통\s*가능",
                r"유통\s*가능[^.%]{0,60}?([\d,]{5,})\s*주[^.%]{0,30}?([\d.]+)\s*%",
                r"유통\s*가능[^%]{0,60}?([\d.]+)\s*%[^.%]{0,20}?([\d,]{5,})\s*주")
    for pattern in patterns:
        for m in re.finditer(pattern, text):
            if re.search(r"제한|불가", m[0]):
                continue
            a, b = (float(x.replace(",", "").strip(".") or 0) if x.count(".") <= 1 else 0 for x in m.groups())
            shares, pct = max(a, b), min(a, b)
            if _consistent(shares, pct, listed):
                votes[int(shares)] += 1
    from_text = set(votes)
    in_table = Counter()
    for rows in grids:
        if not any("유통" in c and "가능" in c for r in rows for c in r):
            continue
        head = rows[:4]
        for r in rows:
            label = squeeze(" ".join(dict.fromkeys(c for c in r[:4] if number(c) is None)))
            is_total = re.search(r"합계|총계|소계|^계$", label)
            by_label = is_total and "유통" in label and "가능" in label and "제한" not in label
            for c in range(len(r) - 1):
                shares, pct = number(r[c]), number(r[c + 1])
                if not _consistent(shares, pct, listed):
                    continue
                names = squeeze(" ".join(h[c] for h in head if c < len(h)))
                by_column = is_total and "유통" in names and "가능" in names and "제한" not in names \
                    and re.search(r"^(합계|총계|계)", label)
                if (by_label and "제한" not in names and "공모전" not in names) or by_column:
                    in_table[int(shares)] += 1
    # 본문 숫자에 오타가 있는 문서가 있어 표에서 확인된 값을 우선한다
    direct = set(clear) & set(in_table)
    if direct:
        return max(direct, key=lambda s: clear[s] + in_table[s]), "본문(직접 문장)+표"
    both = from_text & set(in_table)
    if both:
        return max(both, key=lambda s: votes[s] + in_table[s]), "본문+표"
    if len(in_table) == 1:
        return next(iter(in_table)), "표"
    if len(clear) == 1:
        return next(iter(clear)), "본문(직접 문장)"
    if in_table:
        return None, f"표 값 여러 개 {sorted(in_table)[:4]}"
    if votes:
        return (next(iter(votes)), "본문") if len(votes) == 1 else (None, f"본문 값 여러 개 {sorted(votes)[:4]}")
    return None, "상장주식수와 맞는 값 없음"


def _first_shares(text: str):
    """'14,000주~16,500주' 는 작은 쪽. '200%' 같은 비율은 한도가 아니다"""
    m = re.match(r"\s*([\d,]+)\s*주(?!\s*\d*\))", text)
    return int(m[1].replace(",", "")) if m and m[1].strip(",") else None


def limits(xml: str, grids: list):
    """(일반 등급 청약한도, 증거금률 0~1). 증권사가 여럿이면 한도가 가장 큰 곳"""
    found, rate = [], None
    for rows in grids:
        head = [squeeze(c) for c in rows[0]]
        cols = [i for i, c in enumerate(head) if re.search("최고청약한도|^청약한도$", c)]
        rates = [i for i, c in enumerate(head) if "증거금" in c]
        if len(rows) > 12 or len(cols) != 1:
            continue
        for r in rows[1:]:
            if len(r) <= cols[0]:
                continue
            if "일반" in r[0] or rates:
                found.append(_first_shares(r[cols[0]]))
            if rates and len(r) > rates[0] and "%" in r[rates[0]]:
                value = number(r[rates[0]])
                rate = value / 100 if value and 0 < value <= 100 else rate
    text = clean(re.sub(r"<[^>]+>", " ", xml))
    general = [_first_shares(m[1]) for p in (
        r"일반\s*(?:그룹|등급|고객|청약자)?\s*의?\s*청약\s*한도\s*:\s*([\d,]{3,}\s*주)[^□%]{0,25}\(\s*100\s*%",
        r"일반\s*청약자\s*최고\s*청약\s*한도는\s*([\d,]{3,}\s*주)") for m in re.finditer(p, text)]
    values = [v for v in general if v] or [v for v in found if v]
    return (max(values) if values else None), rate


def prospectus(xml: str, listed: int) -> dict:
    xml = body(xml)
    grids = tables(xml)
    begin, end = subscription_dates(xml, grids)
    rate, quantity = competition(grids)
    demand = lockup_table(grids, expected=quantity)
    counts = lockup_table(grids, "건수")
    shares, pct, how = float_shares(xml, grids, listed)
    limit, deposit = limits(xml, grids)
    return {"sub_start": begin, "sub_end": end, "inst_competition": rate, "demand": demand, "demand_counts": counts,
            "float_shares": shares, "float_pct": pct, "float_how": how,
            "sub_limit": limit, "deposit_rate": deposit}


def performance(xml: str) -> dict:
    """증권발행실적보고서의 배정 기준 확약 {기간: 수량}"""
    grids = tables(body(xml))
    return lockup_table(grids) or lockup_table(grids, "배정") or lockup_table(grids, "주식수")


def offering(xml: str) -> dict:
    """상장 전 종목의 확정공모가, 공모금액, 상장예정주식수 (KIND 에는 상장일에야 올라온다)"""
    xml = body(xml)
    text = clean(re.sub(r"<[^>]+>", " ", xml))
    prices = Counter(int(p.replace(",", "")) for p in re.findall(
        r"확정\s*공모\s*가(?:액|격)?\s*(?:인|은|을|:)?\s*([\d,]{4,})\s*원", text) if p.strip(","))
    listed = Counter(int(n.replace(",", "")) for n in re.findall(
        r"상장\s*예정\s*주식\s*(?:총)?\s*수?\s*(?:\([^)]{0,40}\))?\s*(?:인|는|은)?\s*([\d,]{7,})\s*주", text))
    price = prices.most_common(1)[0][0] if prices else None
    amount = None
    for rows in tables(xml)[:3]:  # 표지의 모집총액은 희망가 범위로 남은 문서가 있어 주식 수 × 확정공모가로 계산
        for r in rows:
            m = re.search(r"보통주(?:식수?)?([\d,]{5,})주", squeeze(r[-1]))
            if m and price:
                amount = amount or int(m[1].replace(",", "")) * price
    if amount is None and price:  # 주식 수 표기가 특이한 문서: 범위(~)가 아닌 총액만 인정
        m = re.search(r"총액\)([\d,]{9,})원(?!~)", squeeze(text[:3000]))
        value = int(m[1].replace(",", "")) if m else 0
        amount = value if value and value % price == 0 else None
    return {"offer_price": price, "offer_amount": amount,
            "listed_shares": listed.most_common(1)[0][0] if listed else None}
