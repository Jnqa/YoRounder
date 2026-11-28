import asyncio
import logging
import os
import sys
import uuid

from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramUnauthorizedError
from aiogram.filters import Command, CommandStart
from aiogram.types import BotCommand, FSInputFile, Message

import imageio_ffmpeg

from common import BASE_DIR, ensure_env, forget

FFMPEG_EXE = imageio_ffmpeg.get_ffmpeg_exe()

ensure_env("BOT_TOKEN")
BOT_TOKEN = os.getenv("BOT_TOKEN")

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

TEMP_DIR = BASE_DIR / "temp"
TEMP_DIR.mkdir(exist_ok=True)


@dp.message(CommandStart())
async def cmd_start(message: Message):
    await message.answer(
        "Привет! Пришли мне любое видео (или видеофайлом), и я сделаю из него кружок.\n"
        "Ограничение Telegram: длительность до 1 минуты, размер файла до 20 МБ.\n\n"
        "Команда /id покажет ваш Telegram ID."
    )


@dp.message(Command("id"))
async def cmd_id(message: Message):
    await message.answer(
        f"Ваш ID: <code>{message.chat.id}</code>\n"
        "Нажмите на число, чтобы скопировать.",
        parse_mode="HTML",
    )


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
    input_path = str(TEMP_DIR / f"in_{uid}.mp4")
    output_path = str(TEMP_DIR / f"out_{uid}.mp4")

    try:
        file = await bot.get_file(media.file_id)
        await bot.download_file(file.file_path, input_path)

        cmd = [
            FFMPEG_EXE,
            "-y",
            "-protocol_whitelist",
            "file",
            "-format_whitelist",
            "mov,mp4,matroska,webm,avi,gif,mpegts,flv,3gp,ogg",
            "-i",
            input_path,
            "-t",
            "60",
            "-vf",
            "crop='min(iw,ih)':'min(iw,ih)',scale=384:384,format=yuv420p",
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "26",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            output_path,
        ]

        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await process.communicate()

        if process.returncode != 0:
            logging.error("FFmpeg error: %s", stderr.decode(errors="replace"))
            await status_msg.edit_text("❌ Не удалось обработать видео.")
            return

        video_note = FSInputFile(output_path)
        await message.answer_video_note(video_note=video_note, length=384)
        await status_msg.delete()

    except Exception:
        logging.exception("Ошибка при создании кружка")
        await status_msg.edit_text("❌ Не удалось создать кружок. Попробуйте позже.")

    finally:
        for path in (input_path, output_path):
            if os.path.exists(path):
                os.remove(path)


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
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
