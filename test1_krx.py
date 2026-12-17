from pykrx import stock
from pykrx.website.comm import webio

stock.get_market_trading_value_by_date("20260714", "20260714", "KOSPI", detail=True)

session = webio.get_auth_session()  # 결과 보고 get_session()으로 바꿀 수도 있음

url = "https://data.krx.co.kr/comm/bldAttendant/getJsonData.cmd"
headers = {"Referer": "https://data.krx.co.kr/"}
payload = {
    "bld": "dbms/MDC/STAT/standard/MDCSTAT02601",
    "locale": "ko_KR",
    "mktId": "STK",
    "strtDd": "20260714",
    "endDd": "20260714",
    "share": "2",
    "money": "3",
    "csvxls_isNo": "false",
}
resp = session.post(url, data=payload, headers=headers, timeout=10)
print(resp.status_code)
print(resp.text[:500])