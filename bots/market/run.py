# -*- coding: utf-8 -*-
"""시장 수급 브리핑: 수집 → 신호 → 텔레그램. 평일 18:30 tools/market_brief.bat 이 실행한다.

미리보기:  .venv\\Scripts\\python.exe -m bots.market.run
발송:      .venv\\Scripts\\python.exe -m bots.market.run --send [--force] [--date 2026-12-28]
"""
import argparse
import logging
import sys
from datetime import date, datetime, timedelta

from . import collector, config, db, notifier, signal

logger = logging.getLogger(__name__)


def default_date(now: datetime) -> date:
    """자료가 확정된 가장 최근 평일. PC 가 꺼져 다음 날 아침에 실행되면 전날을 처리한다."""
    day = now.date() if now.hour >= config.CONFIRMED_HOUR else now.date() - timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def show(text: str, image: bytes = None) -> bool:  # 수정
    print(text)
    return True


def run(day: date, send_fn=None, force: bool = False) -> int:
    """send_fn 이 없으면 화면에만 출력하고 발송 기록을 남기지 않는다. 반환값은 종료 코드."""
    trade_date = day.isoformat()
    tell = send_fn or show
    db.init_schema()
    if send_fn and not force and db.is_notified(trade_date):
        logger.info("%s 브리핑은 이미 발송함", trade_date)
        return 0
    try:
        collector.run(trade_date)
        signal.process(trade_date)
        if send_fn:
            notifier.run(trade_date, send_fn)
        else:
            show(notifier.build_message(trade_date))
        return 0
    except collector.NoTradingData as e:
        logger.info("%s", e)
        tell(f"📊 시장 브리핑: {e}")
        return 0
    except notifier.NotifyError as e:
        logger.error("%s", e)
        return 1
    except collector.CollectError as e:
        logger.error("수집 실패: %s", e)
        tell(f"⚠️ 시장 브리핑 {trade_date} 수집 실패\n{e}")
        return 1
    except Exception as e:
        logger.exception("시장 브리핑 처리 오류")
        tell(f"⚠️ 시장 브리핑 {trade_date} 처리 오류: {type(e).__name__}")
        return 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--send", action="store_true", help="텔레그램으로 발송")
    parser.add_argument("--force", action="store_true", help="이미 발송한 날짜도 다시 발송")
    parser.add_argument("--date", type=date.fromisoformat)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    now = datetime.now()
    day = args.date or default_date(now)
    if day > now.date() or (day == now.date() and now.hour < config.CONFIRMED_HOUR):
        logger.error("%s 자료는 아직 확정 전입니다 (%d시 이후 실행)", day, config.CONFIRMED_HOUR)
        return 2
    send_fn = None
    if args.send:
        # 삭제: from bots.ipo.notify import send as send_fn  (글자만 보낼 수 있음)
        send_fn = notifier.send_telegram  # 추가: 표 그림 + 해설
    return run(day, send_fn, args.force)


if __name__ == "__main__":
    sys.exit(main())
