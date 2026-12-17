import asyncio
import io
import logging
import sys
import os
import yaml
import httpx
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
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
from bots.research.modules.summarizer import llm_answer  # 추가: 일반 대화 → Qwen4(Magnitude)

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

def _split(text: str, size: int = 4000):
    if len(text) <= size:
        return [text]
    return [text[i:i + size] for i in range(0, len(text), size)]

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
        for chunk in _split(result):
            await update.message.reply_text(chunk)

async def cmd_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    data = query.data
    logger.info(f"[callback] {data}")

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

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
        return
    await update.message.reply_text(
        "🤖 Jarvis Bot\n\n"
        "[Research]\n"
        "/research 요약 — 리포트 요약\n"
        "/research 원전 요약 — 키워드 필터 요약\n"
        # ... (나머지 메시지 생략)
    )

async def cmd_research(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
        return
    text = " ".join(context.args).strip()
    await _handle(update, text, domain="research")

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
    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("research", cmd_research))
    app.add_handler(CommandHandler("voice", cmd_voice_local))
    app.add_handler(CommandHandler("book", cmd_book))  # 추가
    app.add_handler(CallbackQueryHandler(cmd_callback))

    app.add_handler(MessageHandler(filters.Document.ALL | filters.AUDIO, handle_file))

    # 삭제: if OPENCLAW_TOKEN:
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))  # 수정: 항상 등록

    logger.info("✅ Jarvis Bot 시작 (폴링)")
    app.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()