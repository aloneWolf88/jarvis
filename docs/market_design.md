# design.md — market 모듈 설계 명세

> 근거: program_trading_analysis.md (확정 D1~D5 반영)
> 용도: 본 문서 전문을 qwen에 주입하여 코드 생성. 명세 외 임의 확장 금지.

---

## 1. 범위

| 포함 | 제외 (현 단계) |
|---|---|
| 일별 수집(투자자별/프로그램/신용잔고/업종/종목) | 실시간 수집 |
| 규칙 기반 신호 계산 (S1~S6) | LLM 판단, RAG |
| Telegram 브리핑 (규칙 템플릿) | 자동 매매 연동 |
| 2층(업종)·3층(종목) Top-Down 게이트 | 환율 필터(F7, 2차 확장) |

## 2. 디렉토리 구조

```
D:\workspace\jarvis\
└── bots\
    └── market\
        ├── __init__.py
        ├── collector.py      # batch1 역할: pykrx 수집 → status=collected
        ├── signal.py         # batch2 역할: 신호 계산 → status=analyzed
        ├── notifier.py       # batch3 역할: 브리핑 push → status=notified
        ├── db.py             # 스키마 생성/CRUD (research_bot/db.py 패턴 준수)
        ├── rules.py          # S1~S6 규칙 함수 (순수 함수, 테스트 대상)
        ├── templates.py      # 브리핑 텍스트 템플릿 (D4)
        └── config.py         # 파라미터 (N=3, X=5%, 유니버스 등)
```

- router.py에 키워드 등록: `시장`, `수급`, `브리핑`, `/market` → market 디스패치
- `bots\` 하위 배치로 향후 bots/base.py(BaseBot) 리팩토링과 경로 일치 — 이관 시 디렉토리 이동 불필요

## 3. DB 스키마 (SQLite)

### 3.1 market_flow — 1층 시장 (일별 1행)

| 컬럼 | 타입 | 설명 |
|---|---|---|
| trade_date | TEXT PK | YYYY-MM-DD |
| indiv_net | INTEGER | 개인 순매수 (원) |
| foreign_net | INTEGER | 외국인 순매수 |
| inst_net | INTEGER | 기관 순매수 |
| prog_arb_net | INTEGER | 프로그램 차익 순매수 |
| prog_nonarb_net | INTEGER | 프로그램 비차익 순매수 |
| kospi_close | REAL | KOSPI 종가 |
| kospi_volume | INTEGER | KOSPI 거래대금 |
| status | TEXT | collected → analyzed → notified |
| created_at | TEXT | 수집 시각 |

### 3.2 sector_flow — 2층 업종 (일별 × 업종)

| 컬럼 | 타입 |
|---|---|
| trade_date | TEXT |
| sector_code | TEXT |
| sector_name | TEXT |
| foreign_net | INTEGER |
| inst_net | INTEGER |
| PK | (trade_date, sector_code) |

### 3.3 stock_flow — 3층 종목 (일별 × 유니버스 50)

| 컬럼 | 타입 |
|---|---|
| trade_date | TEXT |
| ticker | TEXT |
| name | TEXT |
| foreign_net | INTEGER |
| inst_net | INTEGER |
| volume | INTEGER |
| vol_ma20 | INTEGER | 20일 평균 거래량 (계산 저장) |
| PK | (trade_date, ticker) |

### 3.4 margin_flow — 신용잔고 (별도 테이블, KOFIA T+1~2 지연 공표)

| 컬럼 | 타입 | 설명 |
|---|---|---|
| trade_date | TEXT PK | 공표 기준일 YYYY-MM-DD |
| margin_balance | INTEGER | 신용거래융자 유가증권 (원 단위로 환산 저장: KOFIA 응답 ×1,000,000) |
| created_at | TEXT | 수집 시각 |

- market_flow와 분리한 이유: 공표가 T+1~2 지연되어 당일 배치 시점에 당일 데이터가 없음. 한 행에 묶으면 status 관리가 꼬임
- 수집: 매 배치 시 최근 7일 범위를 조회해 신규 일자만 insert (지연 도착분 자동 보충)

### 3.5 market_signal — 신호 결과 (일별 1행)

| 컬럼 | 타입 | 설명 |
|---|---|---|
| trade_date | TEXT PK | |
| s1_inst | INTEGER | 0/1 |
| s2_foreign_prog | INTEGER | 0/1 |
| s4_margin_alert | INTEGER | 0/1 (과열) |
| s5_event_day | INTEGER | 0/1 (만기일 등) |
| verdict | TEXT | BUY_BIAS / NEUTRAL / CAUTION |
| top_stocks | TEXT | JSON: S3∩S6 통과 종목 리스트 |
| detail | TEXT | JSON: 근거 수치 |

- 날짜는 전부 `YYYY-MM-DD` 정규화 (research_bot `_normalize_date` 교훈 반영 — 저장 시점에 정규화)

## 4. 배치 파이프라인

```
[collector.py]  장마감 후 (평일 18:00 스케줄)
  pykrx 수집 → 3개 테이블 insert → market_flow.status='collected'
  검증: 당일 row 존재, NULL 없음, 유니버스 50종목 전부 존재. 실패 시 중단(fail-close) + 에러 텔레그램

[signal.py]
  status='collected' 행 대상 → rules.py 호출 → market_signal insert
  → market_flow.status='analyzed'
  검증: verdict가 3값 중 하나, detail JSON 파싱 가능

[notifier.py]
  status='analyzed' 대상 → templates.py 렌더 → Telegram 전송
  → status='notified'
```

## 5. 신호 규칙 명세 (rules.py — 전부 순수 함수)

| ID | 함수 시그니처 | 판정 로직 |
|---|---|---|
| S1 | `s1_inst_streak(rows, n=3) -> bool` | 최근 n일 inst_net > 0 연속 AND inst_net[today] > inst_net[today-1] |
| S2 | `s2_foreign_direction(row) -> bool` | foreign_net > 0 AND prog_nonarb_net > 0 (동시 양) |
| S3 | `s3_dual_buy(stock_rows) -> list` | 종목별 foreign_net > 0 AND inst_net > 0 인 종목 추출 |
| S4 | `s4_margin_surge(margin_rows, x=0.05) -> bool` | margin_flow의 **최신 공표일** 기준: latest / 5거래일 전 - 1 >= x (당일 데이터 없음 정상 — 지연 공표) |
| S5 | `s5_event_day(trade_date) -> bool` | 선물옵션 만기일(매월 두번째 목요일) ±1영업일 OR 분기말 ±1영업일 |
| S6 | `s6_volume_filter(stock_row) -> bool` | volume >= vol_ma20 |

### verdict 판정 (우선순위 순)

| 조건 | verdict |
|---|---|
| S5 == True | NEUTRAL (이벤트일 — 신호 무효화, F6) |
| S4 == True | CAUTION (신용 과열 — 매수신호 감쇠) |
| S1 AND S2 | BUY_BIAS |
| S1 XOR S2 | NEUTRAL |
| 그 외 | NEUTRAL |

### Top-Down 게이트

- verdict == BUY_BIAS 일 때만 3층 실행: `S3 결과 ∩ S6 통과` 종목을 top_stocks에 저장 (최대 10개, foreign_net+inst_net 합산 내림차순)
- NEUTRAL/CAUTION이면 top_stocks = []

## 6. config.py 파라미터 (확정값)

```python
STREAK_N = 3            # S1 연속일수 (D2)
MARGIN_SURGE_X = 0.05   # S4 급증 임계 5% (D2)
UNIVERSE_SIZE = 50      # KOSPI200 시총 상위 50 (D3)
TOP_STOCKS_MAX = 10
SCHEDULE_TIME = "18:00" # 평일
```

- 유니버스 종목 리스트: 월 1회 pykrx 시총 순위로 갱신 (`universe` 테이블 또는 config 캐시)

## 7. 수집원 매핑 (실측 결과 반영 — 2026-07-15 확정)

### 7.1 확정된 수집원

| 데이터 | 수집원 | 상세 | 상태 |
|---|---|---|---|
| 투자자별 순매수 (1층) | pykrx | `get_market_trading_value_by_date(f, t, "KOSPI", detail=True)` — 순매수 기본 반환, 원 단위 | ✅ README 확인 |
| 종목별 투자자 순매수 (3층) | pykrx | `get_market_trading_value_by_date(f, t, ticker)` — 50종목 루프 시 `time.sleep(1)` 필수 | ✅ README 확인 |
| **프로그램 차익/비차익 (1층)** | **KRX JSON API 직접 호출** | 아래 7.2 스펙 | ✅ **F12 실측 확정** |
| 업종별 (2층) | 3층 데이터 재활용 | 직접 API 없음 → 종목별 수집분을 업종 매핑표로 집계 (추가 크롤링 없음) | ✅ 설계 확정 |
| **신용잔고 시장 (1층)** | **KOFIA JSON API 직접 호출** | 아래 7.3 스펙, T+1~2 지연 공표 → margin_flow 별도 테이블 | ✅ **F12 실측 확정** |

### 7.2 프로그램매매 KRX API 스펙 (실측 확정)

```
POST https://data.krx.co.kr/comm/bldAttendant/getJsonData.cmd
Headers: Referer: https://data.krx.co.kr/
         User-Agent: (일반 브라우저 UA 고정)
Form Data:
  bld=dbms/MDC/STAT/standard/MDCSTAT02601
  locale=ko_KR
  mktId=STK          # ⚠️ 실측은 ALL이었음 — KOSPI만 필요하므로 STK로 1회 검증 후 확정
  strtDd=YYYYMMDD
  endDd=YYYYMMDD
  share=2
  money=3
  csvxls_isNo=false
```

응답 매핑:

| 응답 필드 | 조건 | DB 컬럼 |
|---|---|---|
| `output[].NETBID_TRDVAL` | `ITM_TP_NM == "차익"` | prog_arb_net |
| `output[].NETBID_TRDVAL` | `ITM_TP_NM == "비차익"` | prog_nonarb_net |

파싱 규칙:
- 값은 콤마 포함 문자열 → `int(v.replace(",", ""))`, 음수 포함 (실측 확인)
- 로그인 불요로 보이나 단독 requests 첫 호출 1회 검증
- 비공식 API → 응답 구조 변경 시 즉시 fail-close + 에러 알림 (9장 정책)

### 7.3 신용잔고 KOFIA API 스펙 (실측 확정 — 2026-07-15)

```
POST https://freesis.kofia.or.kr/meta/getMetaDataList.do
Headers: Content-Type: application/json
         Referer: https://freesis.kofia.or.kr/
Body(JSON):
  dmSearch: {
    tmpV40: "1000000",   # 단위: 백만 원
    tmpV41: "1",
    tmpV1:  "D",         # 일별
    tmpV45: "YYYYMMDD",  # 시작일
    tmpV46: "YYYYMMDD"   # 종료일
  }
```

응답 매핑 (`ds1[]` 배열):

| 응답 키 | 의미 | DB |
|---|---|---|
| TMPV1 | 일자 (YYYYMMDD) | margin_flow.trade_date (정규화) |
| TMPV3 | 신용거래융자 **유가증권** (백만 원) | margin_flow.margin_balance (**×1,000,000 원 환산**) |

주의:
- **T+1~2 지연 공표** — 당일 배치에 당일 데이터 없음이 정상. 최근 7일 범위 조회로 지연분 보충
- 응답은 숫자형 (KRX와 달리 콤마 문자열 아님 — 실측 확인)
- 비공식 API → 구조 변경 시 fail-close (9장)

### 7.4 잔여 실측 (구현 순서 1에서 수행)

| 항목 | 내용 |
|---|---|
| mktId=STK 검증 | 7.2 KRX 프로그램매매를 STK로 1회 호출, KOSPI 분리 확인 |
| KOFIA 요청 형식 검증 | dmSearch가 JSON body인지 form-encoded인지 requests로 1회 확인 |
| 종목별 신용잔고 (S7) | 안정적 공개 소스 미확인 → **2차 확장 연기 확정** |

## 8. Telegram 브리핑 템플릿 (templates.py)

```
📊 시장 브리핑 {trade_date}
판정: {verdict_kr}   # 매수우위 / 중립 / 경계

[1층 시장]
외국인 {foreign_net:+,}억 | 기관 {inst_net:+,}억 | 개인 {indiv_net:+,}억
프로그램 비차익 {prog_nonarb_net:+,}억 (차익 {prog_arb_net:+,}억)
신용잔고 {margin_balance:,}억 ({margin_wow:+.1%}) ※{margin_date} 기준

[신호]
기관 연속 순매수: {s1} | 외국인 방향성: {s2}
{alerts}   # S4/S5 발동 시만 표시

[자금 집중 종목]   # BUY_BIAS일 때만
{top_stocks_lines}  # 종목명 | 외인+기관 합산 | 연속일
```

- 금액 표시는 억 원 단위 반올림
- 말미 고정 문구: "참고 지표이며 투자 판단·책임은 사용자에게 있음" (R4)

## 9. 검증 포인트 (단계별)

| 단계 | 검증 | 실패 시 |
|---|---|---|
| 수집 | 당일 row 수, NULL, 유니버스 완전성 | 중단 + 에러 알림 (fail-close) |
| 신호 | verdict 유효값, JSON 파싱 | 중단 + 에러 알림 |
| 브리핑 | 템플릿 렌더 예외 | 원시 수치 fallback 전송 |
| 테스트 | rules.py 순수 함수 단위 테스트 — **본 design.md 기준으로 작성** (코드 기준 금지) | - |

## 10. 구현 순서 (단계별 확인 후 진행)

| 순서 | 작업 | 완료 기준 |
|---|---|---|
| 1 | pykrx API 5종 실측 (7장) | 반환 스키마 확보, 불확실 2건 가용성 판정 |
| 2 | db.py 스키마 생성 | DBeaver로 테이블 확인 |
| 3 | collector.py (1층만) | 5영업일치 수집·검증 통과 |
| 4 | rules.py + 단위 테스트 | S1~S6 테스트 green |
| 5 | signal.py + notifier.py | 수동 실행으로 브리핑 수신 |
| 6 | collector 2·3층 확장 | 유니버스 50 수집 통과 |
| 7 | router.py 연동 + 스케줄러 | `/market` 응답, 18:00 자동 실행 |
