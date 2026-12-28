"""data/samples 화면을 이 PC에서만 여는 서버. http://127.0.0.1:8777/alloc.html

작업 스케줄러 JarvisPageServer가 로그인할 때 pythonw로 실행한다(창 없음).
기록: logs/page_server.log
"""
import logging
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from logging.handlers import RotatingFileHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGES = ROOT / "data" / "samples"
HOST, PORT = "127.0.0.1", 8777  # 다른 기기에서는 접속할 수 없다

log = logging.getLogger("page_server")


class Handler(SimpleHTTPRequestHandler):
    def end_headers(self):  # 매일 바뀌는 화면이라 브라우저가 늘 새로 확인하게 한다
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    # pythonw에는 stderr가 없어 기본 구현은 오류가 난다
    def log_message(self, format, *args):
        log.debug(format, *args)

    def log_error(self, format, *args):
        log.warning(format, *args)


class Server(ThreadingHTTPServer):
    # Windows에서는 True면 같은 포트에 서버가 겹쳐 뜬다
    allow_reuse_address = False


def main() -> int:
    log_dir = ROOT / "logs"
    log_dir.mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[RotatingFileHandler(log_dir / "page_server.log", maxBytes=500_000,
                                      backupCount=1, encoding="utf-8")],
    )
    try:
        server = Server((HOST, PORT), partial(Handler, directory=str(PAGES)))
    except OSError as e:
        log.error("서버를 열지 못함 (포트 %s 사용 중?): %s", PORT, e)
        return 1
    log.info("서버 시작 http://%s:%s (%s)", HOST, PORT, PAGES)
    try:
        server.serve_forever()
    except Exception:
        log.exception("서버가 멈춤")
        return 1
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
