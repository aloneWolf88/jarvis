# -*- coding: utf-8 -*-
"""한국투자(KIS) 종목 마스터·일봉 수집. 키는 환경변수 KOR_APP_KEY / KOR_APP_SECRET."""
import io
import logging
import os
import time
import zipfile
from datetime import date, timedelta

import requests

logger = logging.getLogger(__name__)

BASE_URL = "https://openapi.koreainvestment.com:9443"
MASTER_URL = "https://new.real.download.dws.co.kr/common/master/{}_code.mst.zip"
MASTERS = (("kospi", 228), ("kosdaq", 222))  # 시장, 고정폭 꼬리 길이
TIMEOUT = 15
INTERVAL = 0.4        # 초당 3회 이하
CHUNK_DAYS = 140      # 한 번에 100건까지라 달력 140일씩 나눠 받는다
TOKEN_WAIT = 65       # 토큰 발급은 1분 1회


class KisError(Exception):
    pass


def parse_master(text: str, tail: int) -> dict:
    """{종목코드: 종목명} — 보통주·우선주(ST)만, 스팩 제외"""
    found = {}
    for line in text.split("\n"):
        line = line.rstrip("\r")
        if len(line) < tail + 20:
            continue
        head, rest = line[:-(tail - 1)], line[-(tail - 1):]
        code, name = head[:9].strip(), head[21:].strip()
        if rest[:2] == "ST" and len(code) == 6 and "스팩" not in name:
            found[code] = name
    return found


def pairs(codes: dict) -> list:
    """[(우선주 코드, 보통주 코드, 우선주 이름)] — 앞 5자리가 같고 끝자리가 0인 것이 보통주"""
    return sorted((c, c[:5] + "0", codes[c]) for c in codes if c[5] != "0" and c[:5] + "0" in codes)


def load_pairs() -> list:
    codes = {}
    for market, tail in MASTERS:
        res = requests.get(MASTER_URL.format(market), timeout=30)
        res.raise_for_status()
        with zipfile.ZipFile(io.BytesIO(res.content)) as z:
            part = parse_master(z.read(z.infolist()[0]).decode("cp949"), tail)
        if not part:
            raise KisError(f"{market} 종목 마스터가 비었음")
        codes.update(part)
    return pairs(codes)


def _env(name: str) -> str:
    value = os.environ.get(name)
    if not value and os.name == "nt":  # 환경변수 등록 전에 열린 창에서도 동작하도록
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                value = winreg.QueryValueEx(key, name)[0]
        except OSError:
            value = None
    if not value:
        raise KisError(f"환경변수 {name} 없음")
    return value


class Client:
    def __init__(self):
        self.key, self.secret = _env("KOR_APP_KEY"), _env("KOR_APP_SECRET")
        self.session = requests.Session()
        self._login()

    def _login(self):
        for attempt in range(3):
            try:
                body = requests.post(BASE_URL + "/oauth2/tokenP", timeout=TIMEOUT, json={
                    "grant_type": "client_credentials", "appkey": self.key, "appsecret": self.secret}).json()
            except (requests.RequestException, ValueError) as e:
                body = {"error_code": type(e).__name__}
            if "access_token" in body:
                self.session.headers.update({
                    "authorization": "Bearer " + body["access_token"], "appkey": self.key,
                    "appsecret": self.secret, "custtype": "P", "tr_id": "FHKST03010100"})
                return
            logger.warning("토큰 발급 실패 %s", body.get("error_code"))
            if attempt < 2:
                time.sleep(TOKEN_WAIT)
        raise KisError("토큰 발급 실패")

    def _chunk(self, code: str, begin: date, end: date):
        url = BASE_URL + "/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice"
        params = {"FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": code,
                  "FID_INPUT_DATE_1": begin.strftime("%Y%m%d"), "FID_INPUT_DATE_2": end.strftime("%Y%m%d"),
                  "FID_PERIOD_DIV_CODE": "D", "FID_ORG_ADJ_PRC": "0"}  # 수정주가
        for _ in range(4):
            time.sleep(INTERVAL)
            try:
                body = self.session.get(url, params=params, timeout=TIMEOUT).json()
            except (requests.RequestException, ValueError):
                body = {}
            if body.get("rt_cd") == "0":
                return body.get("output2") or []
            if body.get("msg_cd") == "EGW00123":  # 토큰 만료
                self._login()
            time.sleep(3)
        return None

    def daily(self, code: str, until: date, days: int):
        """{'YYYYMMDD': (시가, 종가, 거래량, 거래대금)}. 실패하면 None"""
        rows, end, first = {}, until, until - timedelta(days)
        while end >= first:
            begin = end - timedelta(CHUNK_DAYS)
            chunk = self._chunk(code, begin, end)
            if chunk is None:
                return None
            for r in chunk:
                if r.get("stck_bsop_date"):
                    rows[r["stck_bsop_date"]] = tuple(float(r.get(k) or 0) for k in (
                        "stck_oprc", "stck_clpr", "acml_vol", "acml_tr_pbmn"))
            if not chunk:
                break
            end = begin - timedelta(1)
        return rows
