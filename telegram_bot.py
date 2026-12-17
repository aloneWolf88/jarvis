import asyncio
import html as _html  # 추가
import io
import logging
import sys
import os
import yaml
import httpx
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto  # 수정: InputMediaPhoto 추가
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
    MessageHandler,
    filters,
)
# 수정: 음성(av/faster_whisper) 미탑재·정책차단 환경에서도 봇 구동되도록 선택적 import
try:
    from bots.voice import bot as voice_bot
except Exception as _voice_err:  # 추가: import 실패 시 음성 기능만 비활성화
    voice_bot = None  # 추가
    logging.getLogger(__name__).warning("[voice] 비활성화: %s", _voice_err)  # 추가
from program import process  # 추가: process 미import로 인한 NameError 수정
from router import route  # 추가: 일반 메시지 분류용
from bots.research.modules.summarizer import llm_answer
from bots.book import bot as book_bot  # 추가: 책 질문 자동 판단
from bots.vision import chart as chart_vision  # 추가: 차트/이미지 분석  # 추가: 일반 대화 → Qwen4(Magnitude)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

with open(os.path.join(BASE_DIR, "config.yaml"), encoding="utf-8") as f:
    config = yaml.safe_load(f)

TOKEN = config["telegram"]["token"]
ALLOWED = set(str(x) for x in config["telegram"].get("allow_from", []))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)

def load_dotenv(path=os.path.join(BASE_DIR, ".env")):
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))

load_dotenv()

OPENCLAW_TOKEN = os.getenv("OPENCLAW_TOKEN")
OPENCLAW_URL = "http://127.0.0.1:18789/v1/responses"

def is_allowed(update: Update) -> bool:
    if not ALLOWED:
        return True
    return str(update.effective_user.id) in ALLOWED

# 추가: '참고한 절' 줄을 탭하면 복사되는 글자(code)로 표시 (텔레그램은 봇이 입력창에 직접 글자를 넣을 수 없음)
_SRC_MARK = "📖 참고한 절\n"

async def _reply_with_sources(message, text: str):
    if _SRC_MARK not in text:
        for chunk in _split(text):
            await message.reply_text(chunk)
        return
    head, tail = text.split(_SRC_MARK, 1)
    for chunk in _split(head.strip()) if head.strip() else []:
        await message.reply_text(chunk)
    lines = [l.strip().lstrip("•").strip() for l in tail.splitlines() if l.strip()]
    body = "\n".join(f"• <code>{_html.escape(l)}</code>" for l in lines)
    try:
        await message.reply_text("📖 참고한 절 <i>(탭하면 복사)</i>\n" + body, parse_mode="HTML")
    except Exception:
        logger.exception("[book] 출처 HTML 전송 실패, 일반 텍스트로 재전송")
        await message.reply_text(_SRC_MARK + "\n".join("• " + l for l in lines))

def _split(text: str, size: int = 4000):
    if len(text) <= size:
        return [text]
    return [text[i:i + size] for i in range(0, len(text), size)]

# 추가: 책 그림 ◀ ▶ 보기 (그림은 LLM 없이 교체만 하므로 즉시 동작)
_BOOK_IMGS: dict = {}  # 추가: id -> images (봇 재시작 시 소멸)
_BOOK_SEQ = [0]  # 추가

def _book_markup(bid: int, idx: int, n: int):  # 추가
    if n <= 1:
        return None
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("◀", callback_data=f"bk:{bid}:{(idx - 1) % n}"),
        InlineKeyboardButton(f"{idx + 1}/{n}", callback_data="bk:noop"),
        InlineKeyboardButton("▶", callback_data=f"bk:{bid}:{(idx + 1) % n}"),
    ]])

async def _send_book_image(message, images: list):  # 추가
    if not images:
        return
    _BOOK_SEQ[0] += 1
    bid = _BOOK_SEQ[0]
    _BOOK_IMGS[bid] = images
    for old in [k for k in _BOOK_IMGS if k <= bid - 50]:  # 최근 50건만 보관
        _BOOK_IMGS.pop(old, None)
    try:
        with open(images[0]["path"], "rb") as f:
            await message.reply_photo(f, caption=images[0]["caption"][:1000],
                                      reply_markup=_book_markup(bid, 0, len(images)))
    except Exception:
        logger.exception("[book] 그림 전송 실패")

async def _book_callback(query, data: str):  # 추가
    if data == "bk:noop":
        return
    try:
        _, bid, idx = data.split(":")
        images = _BOOK_IMGS.get(int(bid))
        if not images:
            await query.message.reply_text("⌛ 만료된 그림입니다. 질문을 다시 보내주세요.")
            return
        idx = int(idx) % len(images)
        with open(images[idx]["path"], "rb") as f:
            await query.message.edit_media(InputMediaPhoto(f, caption=images[idx]["caption"][:1000]),
                                           reply_markup=_book_markup(int(bid), idx, len(images)))
    except Exception:
        logger.exception("[book] 그림 넘기기 실패")

async def _handle(update: Update, text: str, domain: str):
    if not text:
        await update.message.reply_text("질문/인자를 함께 입력하세요.")
        return

    logger.info(f"[{domain}] 입력: {text}")
    await update.message.reply_text("⏳ 처리 중...")

    try:
        result = await asyncio.to_thread(process, text, domain)
    except Exception as e:
        logger.exception(f"[{domain}] 오류")
        await update.message.reply_text(f"❌ 처리 중 오류: {e}")
        return

    if not result:
        result = "처리 결과가 없습니다."

    print(f"[DEBUG] result type: {type(result)}")
    print(f"[DEBUG] result: {result}")

    if isinstance(result, dict) and "images" in result:  # 추가: 책 답변 + 그림 전송
        # 삭제(주석): for chunk in _split(result["text"]): await update.message.reply_text(chunk)
        await _reply_with_sources(update.message, result["text"])  # 추가
        # 삭제(주석): 그림 전부 전송 → ◀ ▶ 버튼으로 한 장씩 보기
        # for im in result["images"]:
        #     try:
        #         with open(im["path"], "rb") as f:
        #             await update.message.reply_photo(f, caption=im["caption"][:1000])
        #     except Exception:
        #         logger.exception("[book] 그림 전송 실패")
        await _send_book_image(update.message, result["images"])  # 추가
        return

    if isinstance(result, dict) and "buttons" in result:
        text_msg = result["text"]
        buttons_data = result["buttons"]

        keyboard_buttons = []
        for btn in buttons_data:
            keyboard_buttons.append(
                InlineKeyboardButton(btn["label"], callback_data=btn["command"])
            )

        button_rows = [
            keyboard_buttons[i:i+2] for i in range(0, len(keyboard_buttons), 2)
        ]
        keyboard = InlineKeyboardMarkup(button_rows)

        for chunk in _split(text_msg):
            await update.message.reply_text(chunk, reply_markup=keyboard)
    else:
        # 삭제(주석): for chunk in _split(result): await update.message.reply_text(chunk)
        await _reply_with_sources(update.message, result)  # 추가

async def cmd_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    data = query.data
    logger.info(f"[callback] {data}")

    if data.startswith("bk:"):  # 추가: 책 그림 ◀ ▶
        await _book_callback(query, data)
        return

    if data.startswith("/research "):
        text = data.replace("/research ", "", 1).strip()
        await query.message.reply_text("⏳ 처리 중...")
        try:
            result = await asyncio.to_thread(process, text, "research")
        except Exception as e:
            logger.exception("[callback] 오류")
            await query.message.reply_text(f"❌ 오류: {e}")
            return

        if not result:
            result = "처리 결과가 없습니다."

        if isinstance(result, dict):
            result = result.get("text", "처리 결과가 없습니다.")

        for chunk in _split(result):
            await query.message.reply_text(chunk)

# 추가: /help 도움말 (기능별 사용법 + 예시)
HELP_TEXT = (
    "🤖 Jarvis 사용법\n"
    "\n"
    "💬 일반 대화\n"
    "  그냥 메시지를 보내면 Qwen4가 답합니다.\n"
    "  예) 안녕 / 파이썬 리스트 정렬 방법\n"
    "\n"
    "📚 책 질문 (투자 서적 6권)\n"
    "  투자 개념을 물으면 자동으로 책에서 찾아 답합니다.\n"
    "  예) 안전마진이 뭐야? / N형 패턴이 뭐야\n"
    "  /book 질문  또는  책 질문  → 항상 책에서 검색\n"
    "  책 목록  → 등록된 책 보기\n"
    "  · 답변 아래 그림이 있으면 ◀ ▶ 로 넘겨 봅니다.\n"
    "  · '참고한 절' 줄을 탭하면 복사됩니다.\n"
    "\n"
    "📈 증권사 리포트\n"
    # 삭제: "  /research 요약  또는  요약 → 최근 리포트 요약\n"
    # 삭제: "  /research 원전 요약  → 키워드로 필터\n"
    "  리포트 요약  → 최근 리포트 요약\n"
    "  원전 리포트 요약  → 키워드로 필터\n"
    "  삼성전자 리포트  → 종목 리포트 조회\n"
    "  통계 / 오늘 리포트 / 어제 리포트 / 종목 목록\n"
    "  수집  → 지금 크롤링+요약 실행\n"
    "\n"
    "🖼 차트 분석\n"
    "  차트 사진을 보내면 분석합니다. 사진 설명(캡션)에 질문을 적으면 그 질문에 맞춰 답합니다.\n"
    "  예) 사진 + \"지지선과 저항선 알려줘\"\n"
    "\n"
    "🎙 음성/파일\n"
    "  m4a·txt 파일을 보내면 변환/처리합니다.\n"
    "  /voice <파일 전체경로>  → PC에 있는 파일 처리\n"
    "\n"
    "▶ 유튜브 링크는 아직 지원하지 않습니다.\n"
    "⏱ 책·차트는 20~40초 걸릴 수 있습니다. 숫자·날짜는 원문으로 확인하세요."
)

async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE):  # 추가
    if not is_allowed(update):
        return
    await update.message.reply_text(HELP_TEXT)

# 삭제(주석): 기존 /start 의 간략 안내 → /help 와 동일 내용으로 교체
# async def cmd_start(update, context):
#     await update.message.reply_text("🤖 Jarvis Bot\n\n[Research]\n/research 요약 — 리포트 요약\n...")
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
        return
    await update.message.reply_text(HELP_TEXT)

async def cmd_research(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
        return
    text = " ".join(context.args).strip()
    await _handle(update, text, domain="research")

# 추가: 차트/이미지 분석 — 사진(또는 이미지 파일)을 보내면 Qwen4가 분석, 캡션이 있으면 질문으로 사용
async def handle_image(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
        return
    msg = update.message
    file_obj = msg.photo[-1] if msg.photo else msg.document
    if not file_obj:
        return
    if (file_obj.file_size or 0) > 10 * 1024 * 1024:
        await msg.reply_text("❌ 이미지가 너무 큽니다 (한도 10MB)")
        return
    await msg.reply_text("⏳ 이미지 분석 중... (약 30초)")
    try:
        tg_file = await file_obj.get_file()
        data = bytes(await tg_file.download_as_bytearray())
        result = await asyncio.to_thread(chart_vision.analyze, data, msg.caption or "")
    except Exception as e:
        logger.exception("[image] 처리 오류")
        await msg.reply_text(f"❌ 처리 중 오류: {e}")
        return
    for chunk in _split(result):
        await msg.reply_text(chunk)


# 추가: /book 책 질문
async def cmd_book(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
        return
    text = " ".join(context.args).strip()
    await _handle(update, text or "도움말", domain="book")


async def cmd_voice_local(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
        return
    path = " ".join(context.args).strip().strip('"')
    if not path:
        await update.message.reply_text(
            # 수정 전(D: → E:): "사용법: /voice <파일 전체경로>\n예: /voice D:\\90.temp\\20260703공공데이터 등록.m4a"
            "사용법: /voice <파일 전체경로>\n예: /voice E:\\90.temp\\20260703공공데이터 등록.m4a"
        )
        return
    if not os.path.exists(path):
        await update.message.reply_text(f"❌ 파일을 찾을 수 없습니다:\n{path}")
        return
    ext = os.path.splitext(path)[1].lower()
    if ext not in (".m4a", ".txt"):
        await update.message.reply_text(f"지원하지 않는 형식입니다: {ext}\n(.m4a 또는 .txt만 가능)")
        return

    if ext == ".m4a" and voice_bot is None:  # 추가: 음성 비활성화 환경 가드
        await update.message.reply_text("⚠️ 음성 기능이 현재 비활성화되어 있습니다. (.txt만 가능)")  # 추가
        return  # 추가
    await update.message.reply_text("⏳ 로컬 파일 처리 중... (음성은 수 분 소요될 수 있습니다)")
    try:
        if ext == ".m4a":
            result = await asyncio.to_thread(voice_bot.process_m4a, path)
        else:
            result = await asyncio.to_thread(voice_bot.process_txt, path)
    except Exception as e:
        logger.exception("[voice] 로컬 파일 처리 오류")
        await update.message.reply_text(f"❌ 처리 중 오류: {e}")
        return

    for chunk in _split(result["summary"]):
        await update.message.reply_text(chunk)
    if result.get("saved_path"):
        note = f"💾 저장됨: {result['saved_path']}"
        if result.get("saved_original"):
            note += f"\n📄 원본: {result['saved_original']}"
        await update.message.reply_text(note)
    if result.get("txt_path"):
        with open(result["txt_path"], "rb") as f:
            buf = io.BytesIO(f.read())
        buf.name = os.path.basename(result["txt_path"])
        await update.message.reply_document(buf, filename=buf.name)

# 참고: 일반 메시지를 Qwen4로 변경하면서 현재 미사용
async def ask_openclaw(text: str, session_key: str) -> str:
    if not OPENCLAW_TOKEN:
        raise ValueError("OPENCLAW_TOKEN이 설정되지 않았습니다.")

    headers = {"Authorization": f"Bearer {OPENCLAW_TOKEN}"}
    data = {"text": text, "session_key": session_key}

    async with httpx.AsyncClient(timeout=60.0) as client:
        try:
            response = await client.post(OPENCLAW_URL, headers=headers, json=data)
            response.raise_for_status()
            result = response.json()
            return str(result.get("text", ""))
        except httpx.TimeoutException:
            logger.warning("OpenClaw 응답 시간 초과")
            raise
        except httpx.HTTPStatusError as e:
            logger.error(f"OpenClaw HTTP 오류: {e.response.status_code}")
            raise
        except httpx.ConnectError:
            logger.error("OpenClaw 연결 불가")
            raise
        except Exception:
            logger.exception("OpenClaw 응답 파싱 실패")
            raise

# 추가: 일반 대화용 지시문
CHAT_PROMPT = """너는 텔레그램 비서 Jarvis다. 한국어로 간결하게 답하라. 마크다운 서식은 쓰지 마라.
인터넷 검색은 할 수 없다. 현재 주가·뉴스·날씨 등 실시간 정보나 모르는 내용은 지어내지 말고 모른다고 답하라.

사용자 메시지: {text}"""


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_allowed(update):
        return

    text = update.message.text.strip()
    # 삭제: session_key = str(update.effective_user.id)

    # 삭제: try:
    # 삭제:     response_text = await ask_openclaw(text, session_key)
    # 삭제:     for chunk in _split(response_text):
    # 삭제:         await update.message.reply_text(chunk)
    # 삭제: except Exception as e:
    # 삭제:     logger.exception("OpenClaw 호출 실패")
    # 삭제:     await update.message.reply_text("❌ 처리 실패: OpenClaw 응답 없음")

    # 추가: 리포트 관련이면 /research 와 동일 처리
    routed = route(text)
    if routed["domain"] == "book":  # 추가: "책 ..." 질문
        await _handle(update, text, domain="book")
        return
    # 추가: 접두어 없어도 책 이름이 있거나 책에 나오는 내용이면 책 검색 (리포트 명령어가 아닐 때)
    if routed["domain"] != "research" and routed["domain"] != "youtube":
        if await asyncio.to_thread(book_bot.is_book_question, text):
            await _handle(update, "책 " + text, domain="book")
            return
    if routed["domain"] == "research":
        # 추가: 일반 문장에 "수집"/"크롤링"이 섞여도 배치가 돌지 않도록, 단독 입력일 때만 실행
        if routed["command"] != "batch" or text in ("수집", "크롤링"):
            await _handle(update, text, domain="research")
            return
    elif routed["domain"] == "youtube":
        await update.message.reply_text("유튜브 요약은 아직 지원하지 않습니다.")
        return

    # 추가: 그 외 일반 대화 → Qwen4
    logger.info(f"[chat] 입력: {text}")
    await update.message.reply_text("⏳ 답변 작성 중...")
    answer = await asyncio.to_thread(llm_answer, CHAT_PROMPT.format(text=text))
    if not answer:  # llm_answer는 실패 시 "" 반환
        answer = "❌ Qwen4 응답 없음 (Magnitude 실행 여부를 확인하세요)"
    for chunk in _split(answer):
        await update.message.reply_text(chunk)

VOICE_DATA_DIR = os.path.join(BASE_DIR, config["voice"]["data_dir"])
os.makedirs(VOICE_DATA_DIR, exist_ok=True)
MAX_FILE_MB = config["voice"]["max_file_mb"]

async def handle_file(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
        return

    msg = update.message
    file_obj = msg.document or msg.audio
    if not file_obj:
        return

    file_name = file_obj.file_name or "unknown"
    ext = os.path.splitext(file_name)[1].lower()

    if ext not in (".m4a", ".txt"):
        await msg.reply_text(f"지원하지 않는 형식입니다: {ext}\n(.m4a 또는 .txt만 가능)")
        return

    if file_obj.file_size > MAX_FILE_MB * 1024 * 1024:
        await msg.reply_text(f"❌ 파일이 너무 큽니다 (한도 {MAX_FILE_MB}MB)")
        return

    if ext == ".m4a" and voice_bot is None:  # 추가: 음성 비활성화 환경 가드
        await msg.reply_text("⚠️ 음성 기능이 현재 비활성화되어 있습니다. (.txt만 가능)")  # 추가
        return  # 추가

    await msg.reply_text("⏳ 파일 처리 중... (음성은 수 분 소요될 수 있습니다)")

    try:
        tg_file = await file_obj.get_file()
        save_path = os.path.join(VOICE_DATA_DIR, file_name)
        await tg_file.download_to_drive(save_path)

        if ext == ".m4a":
            result = await asyncio.to_thread(voice_bot.process_m4a, save_path)
        else:
            result = await asyncio.to_thread(voice_bot.process_txt, save_path)
    except Exception as e:
        logger.exception("[voice] 파일 처리 오류")
        await msg.reply_text(f"❌ 처리 중 오류: {e}")
        return

    for chunk in _split(result["summary"]):
        await msg.reply_text(chunk)

    if result.get("saved_path"):
        note = f"💾 저장됨: {result['saved_path']}"
        if result.get("saved_original"):
            note += f"\n📄 원본: {result['saved_original']}"
        await update.message.reply_text(note)

    if result.get("txt_path"):
        with open(result["txt_path"], "rb") as f:
            buf = io.BytesIO(f.read())
        buf.name = os.path.basename(result["txt_path"])
        await msg.reply_document(buf, filename=buf.name)

def main():
    # 삭제: app = Application.builder().token(TOKEN).build()
    # 추가: 기본 타임아웃(5초) 때문에 답변/사진 전송이 TimedOut 나는 문제 완화
    app = (Application.builder().token(TOKEN)
           .connect_timeout(15).read_timeout(60).write_timeout(120).pool_timeout(30)
           .build())

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))  # 추가
    app.add_handler(CommandHandler("research", cmd_research))
    app.add_handler(CommandHandler("voice", cmd_voice_local))
    app.add_handler(CommandHandler("book", cmd_book))  # 추가
    app.add_handler(CallbackQueryHandler(cmd_callback))

    app.add_handler(MessageHandler(filters.PHOTO | filters.Document.IMAGE, handle_image))  # 추가: 이미지는 먼저 처리
    app.add_handler(MessageHandler(filters.Document.ALL | filters.AUDIO, handle_file))

    # 삭제: if OPENCLAW_TOKEN:
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))  # 수정: 항상 등록

    logger.info("✅ Jarvis Bot 시작 (폴링)")
    app.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()