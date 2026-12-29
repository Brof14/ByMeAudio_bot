"""Minimal Telegram interface for ByMeAudio."""
from __future__ import annotations

import asyncio
import io
import logging
import re
import sys
import threading
from logging.handlers import RotatingFileHandler

from dotenv import load_dotenv
from telegram import BotCommand, BotCommandScopeChat, Update
from telegram.constants import ChatAction, ParseMode
from telegram.error import TelegramError
from telegram.ext import (
    AIORateLimiter,
    ApplicationBuilder,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from app.config import Settings
from app.formatting import split_html_text
from app.queueing import JobGate
from app.storage import StatsRepository
from app.transcription import AudioTooLong, Transcriber

logger = logging.getLogger("bymeaudio")

AUDIO_EXTS = (".mp3", ".ogg", ".wav", ".m4a", ".flac", ".aac", ".oga", ".opus", ".amr", ".wma")
VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".avi", ".webm", ".mpg", ".mpeg", ".3gp")
LONG_TRANSCRIPT_THRESHOLD = 9500


def setup_logging(path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    for name in ("httpx", "httpcore", "telegram", "telegram.ext", "apscheduler"):
        logging.getLogger(name).setLevel(logging.WARNING)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        handlers=[
            RotatingFileHandler(path, maxBytes=1024 * 1024, backupCount=2, encoding="utf-8"),
            logging.StreamHandler(sys.stdout),
        ],
    )


def detect_media(message):
    if message.voice:
        return message.voice, "voice", message.voice.duration or 0
    if message.video_note:
        return message.video_note, "video_note", message.video_note.duration or 0
    if message.audio:
        return message.audio, "audio", message.audio.duration or 0
    if message.video:
        return message.video, "video", message.video.duration or 0

    if message.document:
        document = message.document
        mime = (document.mime_type or "").lower()
        filename = (document.file_name or "").lower()
        if mime.startswith("audio/") or filename.endswith(AUDIO_EXTS):
            return document, "audio", 0
        if mime.startswith("video/") or filename.endswith(VIDEO_EXTS):
            return document, "video", 0

    return None


class AudioBot:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.db = StatsRepository(settings.db_path)
        self.db.initialize()
        self.gate = JobGate(settings.max_pending_jobs, settings.user_cooldown_seconds)
        self.transcriber = Transcriber(
            settings.native_binary,
            settings.model_dir,
            settings.transcription_language,
            settings.beam_size,
            settings.max_duration_seconds,
        )

    def remember(self, user) -> None:
        self.db.ensure_user(user.id, user.username, user.first_name)

    def is_admin(self, user) -> bool:
        if not user:
            return False
        if user.id in self.settings.admin_ids:
            return True

        expected = self.settings.admin_username
        actual = (user.username or "").strip().lstrip("@").lower()
        if not expected or actual != expected:
            return False

        owner_id = self.db.owner_admin_id()
        if owner_id is None:
            owner_id = self.db.bind_owner_admin(user.id)
        return user.id == owner_id

    def has_access(self, user) -> bool:
        return self.is_admin(user) or self.db.has_access(user.id)

    async def start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = update.effective_user
        self.remember(user)
        is_admin = self.is_admin(user)

        commands = [BotCommand("start", "Начать")]
        if is_admin:
            commands.extend([
                BotCommand("grant", "Выдать доступ"),
                BotCommand("revoke", "Забрать доступ"),
            ])
        try:
            await context.bot.set_my_commands(
                commands, scope=BotCommandScopeChat(chat_id=user.id)
            )
        except TelegramError:
            logger.warning("Could not update command menu uid=%s", user.id)

        if self.has_access(user):
            await update.effective_message.reply_text("Отправьте аудио или видео.")
        else:
            await update.effective_message.reply_text(
                "Доступ не открыт. Напишите @A7seniy."
            )

    async def grant(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.change_access(update, context, grant=True)

    async def revoke(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.change_access(update, context, grant=False)

    async def change_access(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
        *,
        grant: bool,
    ) -> None:
        admin = update.effective_user
        message = update.effective_message
        if not self.is_admin(admin):
            return

        command = "/grant" if grant else "/revoke"
        if len(context.args) != 1:
            await message.reply_text(f"Использование: {command} @username")
            return

        username = context.args[0].strip().lstrip("@")
        if not re.fullmatch(r"[A-Za-z0-9_]{5,32}", username):
            await message.reply_text("Некорректный username.")
            return

        matches = self.db.users_by_username(username)
        if not matches:
            await message.reply_text(
                f"@{username} не найден. Пользователь должен открыть бота через /start."
            )
            return
        if len(matches) > 1:
            await message.reply_text(f"Для @{username} найдено несколько записей.")
            return

        target_id = matches[0]["user_id"]
        if grant:
            self.db.grant_access(target_id, admin.id)
            result = "Доступ выдан."
            notification = "Доступ открыт. Отправьте аудио или видео."
        else:
            self.db.revoke_access(target_id)
            result = "Доступ закрыт."
            notification = "Доступ к ByMeAudio закрыт."

        try:
            await context.bot.send_message(chat_id=target_id, text=notification)
        except TelegramError:
            logger.info("Could not notify user uid=%s about access change", target_id)
        await message.reply_text(result)

    async def handle_media(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        message = update.effective_message
        user = update.effective_user
        if not message or not user:
            return

        if not self.has_access(user):
            await message.reply_text("Доступ не открыт. Напишите @A7seniy.")
            return

        detected = detect_media(message)
        if not detected:
            if message.document:
                await message.reply_text("Нужен аудио- или видеофайл.")
            return

        file_obj, _kind, reported_duration = detected
        max_bytes = self.settings.max_file_size_mb * 1024 * 1024
        if (file_obj.file_size or 0) > max_bytes:
            await message.reply_text(f"Максимальный размер файла — {self.settings.max_file_size_mb} МБ.")
            return
        if reported_duration > self.settings.max_duration_seconds:
            await message.reply_text("Запись слишком длинная.")
            return

        admission = await self.gate.admit(user.id)
        if not admission.accepted:
            await message.reply_text(admission.message)
            return

        status = None
        try:
            self.remember(user)
            status = await message.reply_text("В очереди…" if admission.position else "…")

            async with self.gate.processing_slot():
                if admission.position:
                    await status.edit_text("…")
                await context.bot.send_chat_action(
                    chat_id=message.chat_id, action=ChatAction.TYPING
                )

                telegram_file = await file_obj.get_file()
                if (telegram_file.file_size or 0) > max_bytes:
                    await status.edit_text("Файл слишком большой.")
                    return

                data = await telegram_file.download_as_bytearray()
                if len(data) > max_bytes:
                    await status.edit_text("Файл слишком большой.")
                    return

                transcript = await asyncio.to_thread(
                    self.transcriber.transcribe_bytes, bytes(data)
                )
                del data

            if not transcript.text:
                await status.edit_text("Речь не найдена.")
                return

            chunks = split_html_text(transcript.text, 3300)
            if len(transcript.text) > LONG_TRANSCRIPT_THRESHOLD:
                await status.edit_text("Готово. Полный текст — в файле.")
                document = io.BytesIO(transcript.text.encode("utf-8"))
                document.name = "transcript.txt"
                await message.reply_document(document)
            else:
                await status.edit_text(chunks[0], parse_mode=ParseMode.HTML)
                for part in chunks[1:]:
                    await message.reply_text(part, parse_mode=ParseMode.HTML)

            logger.info(
                "Transcription delivered uid=%s seconds=%.1f",
                user.id,
                transcript.duration_seconds,
            )
        except AudioTooLong:
            if status:
                await self._safe_status(status, "Запись слишком длинная.")
        except TelegramError:
            logger.exception("Telegram error uid=%s", user.id)
            if status:
                await self._safe_status(status, "Ошибка Telegram. Повторите попытку.")
        except Exception:
            logger.exception("Transcription error uid=%s", user.id)
            if status:
                await self._safe_status(status, "Не удалось обработать файл.")
        finally:
            await self.gate.release(user.id)

    @staticmethod
    async def _safe_status(message, text: str) -> None:
        try:
            await message.edit_text(text)
        except TelegramError:
            logger.warning("Could not update request status")


async def setup_commands(application) -> None:
    try:
        await application.bot.set_my_commands([BotCommand("start", "Начать")])
    except TelegramError:
        logger.warning("Could not update default command menu")


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    error = context.error
    if error:
        logger.error(
            "Uncaught update error: %s",
            error,
            exc_info=(type(error), error, error.__traceback__),
        )


def main() -> None:
    load_dotenv()
    settings = Settings.from_env()
    setup_logging(settings.log_path)
    service = AudioBot(settings)
    threading.Thread(
        target=service.transcriber.warmup, daemon=True, name="tinyasr-warmup"
    ).start()

    app = (
        ApplicationBuilder()
        .token(settings.bot_token)
        .post_init(setup_commands)
        .rate_limiter(AIORateLimiter(overall_max_rate=30, overall_time_period=1, max_retries=3))
        .concurrent_updates(8)
        .read_timeout(60)
        .write_timeout(60)
        .connect_timeout(30)
        .pool_timeout(30)
        .build()
    )
    private = filters.ChatType.PRIVATE
    app.add_handler(CommandHandler("start", service.start, filters=private))
    app.add_handler(CommandHandler("grant", service.grant, filters=private))
    app.add_handler(CommandHandler("revoke", service.revoke, filters=private))

    media = (
        filters.VOICE
        | filters.VIDEO_NOTE
        | filters.AUDIO
        | filters.VIDEO
        | filters.Document.ALL
    )
    app.add_handler(MessageHandler(media & private, service.handle_media))
    app.add_error_handler(on_error)

    logger.info(
        "ByMeAudio ready: engine=tinyasr, language=%s",
        settings.transcription_language,
    )
    try:
        app.run_polling(
            allowed_updates=["message"],
            drop_pending_updates=False,
        )
    except KeyboardInterrupt:
        logger.info("Stopped by user")
    except Exception:
        logger.exception("Fatal bot error")
        raise
    finally:
        service.transcriber.close()
        service.db.close()


if __name__ == "__main__":
    main()
