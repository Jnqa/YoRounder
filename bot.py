import asyncio
import logging
import os
import sys
import uuid
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramUnauthorizedError
from aiogram.filters import Command, CommandStart
from aiogram.types import BotCommand, FSInputFile, Message

from common import BASE_DIR, ensure_env, forget
from encoder import (
    MAX_NOTE_BYTES, NoteTooBig, fmt_mb, label, probe, process_video,
)

ensure_env("BOT_TOKEN")
BOT_TOKEN = os.getenv("BOT_TOKEN")

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

TEMP_DIR = BASE_DIR / "temp"
TEMP_DIR.mkdir(exist_ok=True)

# Если накопилась очередь (бот был выключен), одновременно кодируем не больше двух видео
ENCODE_SLOTS = asyncio.Semaphore(2)


@dp.message(CommandStart())
async def cmd_start(message: Message):
    await message.answer(
        "Привет! Пришли мне любое видео (или видеофайлом), и я сделаю из него кружок.\n"
        "Ограничение Telegram: размер исходного файла до 20 МБ. "
        "Видео длиннее минуты разделю на несколько кружков, "
        "а слишком тяжёлое я автоматически сожму (лимит кружка — 12 МБ).\n\n"
        "Команда /id покажет ваш Telegram ID."
    )


@dp.message(Command("id"))
async def cmd_id(message: Message):
    await message.answer(
        f"Ваш ID: <code>{message.chat.id}</code>\n"
        "Нажмите на число, чтобы скопировать.",
        parse_mode="HTML",
    )


async def _edit(msg: Message, text: str) -> None:
    try:
        await msg.edit_text(text)
    except Exception:
        pass  # не критично, если не удалось обновить статус


@dp.message(F.video | F.document)
async def handle_video(message: Message):
    if message.document and (
        not message.document.mime_type
        or not message.document.mime_type.startswith("video/")
    ):
        await message.answer("Пожалуйста, отправьте видеофайл.")
        return

    media = message.video or message.document
    if media is None:
        return

    if media.file_size and media.file_size > 20 * 1024 * 1024:
        await message.answer("Видео слишком большое (максимум 20 МБ).")
        return

    status_msg = await message.answer("⏳ Обрабатываю видео...")

    uid = uuid.uuid4().hex
    input_path = TEMP_DIR / f"in_{uid}.mp4"
    output_path = TEMP_DIR / f"out_{uid}.mp4"

    try:
        file = await bot.get_file(media.file_id)
        await bot.download_file(file.file_path, str(input_path))

        info = await probe(input_path, safe=True)

        async def send(path: Path, side: int) -> None:
            await message.answer_video_note(video_note=FSInputFile(path), length=side)

        async def on_step(step) -> None:
            if step.attempt > 0:
                await _edit(
                    status_msg,
                    f"⏳ Не влезло в лимит Telegram ({step.reason}). "
                    f"Понижаю качество: {label(step.level, step.side)}...",
                )

        async def on_part(number, count):
            if count > 1:
                await _edit(status_msg, f"⏳ Готовлю часть {number} из {count}…")

        async with ENCODE_SLOTS:
            results = await process_video(
                input_path, output_path, info, send, safe=True, on_step=on_step, on_part=on_part
            )

        notes = []
        sent = max(results, key=lambda result: result.level)
        if sent.level > 0:
            notes.append(
                f"⚠️ Видео слишком крупное для кружка (лимит Telegram — {fmt_mb(MAX_NOTE_BYTES)}), "
                f"поэтому качество снижено: {label(sent.level, sent.side)}."
            )
        if notes:
            await message.answer("\n".join(notes))
        await status_msg.delete()

    except NoteTooBig:
        await _edit(status_msg, "❌ Не получилось уложиться в лимит Telegram даже на минимальном качестве. Попробуйте видео покороче.")
    except Exception:
        logging.exception("Ошибка при создании кружка")
        await _edit(status_msg, "❌ Не удалось создать кружок. Попробуйте позже.")

    finally:
        for path in (input_path, output_path):
            if path.exists():
                path.unlink()


async def main():
    try:
        await bot.set_my_commands(
            [
                BotCommand(command="start", description="Как пользоваться"),
                BotCommand(command="id", description="Узнать свой Telegram ID"),
            ]
        )
    except TelegramUnauthorizedError:
        forget("BOT_TOKEN")
        print("\n[ОШИБКА] Telegram не принял токен. Запустите скрипт снова и вставьте токен заново.")
        sys.exit(2)
    print("Бот запущен. Откройте его в Telegram и отправьте видео. Окно не закрывайте.")
    # skip_updates не используется: то, что прислали, пока бот был выключен (до 24 ч), обработается после запуска
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
