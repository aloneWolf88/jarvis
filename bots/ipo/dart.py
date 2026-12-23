# -*- coding: utf-8 -*-
"""OpenDART 접속. 원문은 data/dart/ 에 저장해 다시 받지 않는다.

인증키가 요청 URL에 들어가므로 requests 예외를 그대로 내보내지 않는다 (로그 유출 방지).
"""
import io
import json
import logging
import os
import re
import time
import warnings
import zipfile

import requests
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning

from bots.ipo import config

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)  # lxml 없이 html.parser 로 읽는다
logger = logging.getLogger(__name__)

API = "https://opendart.fss.or.kr/api/"
CACHE = config.ROOT / "data" / "dart"
TIMEOUT = 60
INTERVAL = 0.2   # 요청 간격(초)
RETRIES = 3


class DartError(RuntimeError):
    """메시지에 URL·인증키를 넣지 않는다"""


def _get(path: str, **params) -> bytes:
    key = os.environ.get("DART_API_KEY", "").strip()
    if not key:
        raise DartError("환경변수 DART_API_KEY 없음")
    error = ""
    for attempt in range(RETRIES):
        time.sleep(INTERVAL if not attempt else 3 * attempt)
        try:
            res = requests.get(API + path, params={"crtfc_key": key, **params}, timeout=TIMEOUT)
            if res.status_code == 200:
                return res.content
            error = f"HTTP {res.status_code}"
        except requests.RequestException as e:
            error = type(e).__name__
    raise DartError(f"{path} 요청 실패: {error}")


def _status(content: bytes) -> str:
    m = re.search(rb"<status>(\w+)</status>", content)
    return m[1].decode() if m else "알 수 없는 응답"


def _write(path, content: bytes):
    """중간에 끊겨도 깨진 파일이 남지 않게 임시 파일로 쓴 뒤 바꾼다"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(content)
    os.replace(tmp, path)


def corp_codes(max_age_days: float = 1) -> dict:
    """종목코드 → DART 고유번호"""
    path = CACHE / "corpCode.zip"
    if not path.exists() or time.time() - path.stat().st_mtime > max_age_days * 86400:
        content = _get("corpCode.xml")
        if content[:2] != b"PK":
            raise DartError(f"corpCode.xml 상태 {_status(content)}")
        _write(path, content)
    with zipfile.ZipFile(path) as z:
        xml = z.read(z.namelist()[0]).decode("utf-8")
    found = {}
    for block in re.findall(r"<list>(.*?)</list>", xml, re.S):
        stock = re.search(r"<stock_code>\s*(\w+)\s*</stock_code>", block)
        if stock:
            found[stock[1]] = re.search(r"<corp_code>\s*(\d+)\s*</corp_code>", block)[1]
    return found


def recent_filings(begin: str, end: str) -> list:
    """모든 회사의 발행공시 목록 (기간 3개월 이내)"""
    return _filings(bgn_de=begin, end_de=end)


def filings(corp_code: str, begin: str, end: str) -> list:
    """한 회사의 발행공시 목록. 날짜는 YYYYMMDD. 접수일·접수번호 오름차순"""
    return _filings(corp_code=corp_code, bgn_de=begin, end_de=end)


def _filings(**params) -> list:
    rows, page = [], 1
    while True:
        data = json.loads(_get("list.json", pblntf_ty="C", last_reprt_at="N", page_count=100, page_no=page, **params))
        if data["status"] == "013":  # 조회된 데이터 없음
            break
        if data["status"] != "000":
            raise DartError(f"list.json 상태 {data['status']} {data.get('message', '')}")
        rows += data["list"]
        if page >= data["total_page"]:
            break
        page += 1
    return sorted(rows, key=lambda r: (r["rcept_dt"], r["rcept_no"]))


def document(rcept_no: str) -> str:
    """공시 원문(가장 큰 파일)"""
    path = CACHE / f"{rcept_no}.zip"
    if not path.exists():
        content = _get("document.xml", rcept_no=rcept_no)
        if content[:2] != b"PK":
            raise DartError(f"원문 {rcept_no} 상태 {_status(content)}")
        _write(path, content)
    with zipfile.ZipFile(io.BytesIO(path.read_bytes())) as z:
        raw = max((z.read(n) for n in z.namelist()), key=len)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp949", "replace")


def viewer_url(rcept_no: str) -> str:
    return f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcept_no}"


def clean(text: str) -> str:
    return " ".join(text.split())


def grid(table) -> list:
    """rowspan·colspan 을 펼친 표. 합쳐진 칸은 같은 값을 반복한다."""
    rows, pending = [], {}
    for tr in table.find_all("tr"):
        if tr.find_parent("table") is not table:  # 칸 안에 든 표는 따로 읽는다
            continue
        row, col = [], 0
        cells = tr.find_all(["td", "th", "te", "tu"], recursive=False)
        for cell in cells + [None]:
            while col in pending:
                text, left = pending.pop(col)
                row.append(text)
                if left > 1:
                    pending[col] = (text, left - 1)
                col += 1
            if cell is None:
                break
            text = clean(cell.get_text(" "))
            span = lambda k: int(cell.get(k)) if str(cell.get(k) or "").isdigit() else 1  # noqa: E731
            for _ in range(max(1, span("colspan"))):
                row.append(text)
                if span("rowspan") > 1:
                    pending[col] = (text, span("rowspan") - 1)
                col += 1
        rows.append(row)
    return rows


def soup(xml: str) -> BeautifulSoup:
    return BeautifulSoup(xml, "html.parser")
