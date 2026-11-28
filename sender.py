import asyncio
import logging
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
import imageio_ffmpeg
from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.types import FSInputFile

from common import BASE_DIR, ensure_env

FFMPEG_EXE = imageio_ffmpeg.get_ffmpeg_exe()

INPUT_DIR = BASE_DIR / "input"
ARCHIVE_DIR = BASE_DIR / "archive"
TEMP_DIR = BASE_DIR / "temp"

VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".flv", ".3gp", ".m4v"}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)


def notify_mac(title: str, message: str):
    """Отправляет нативное системное уведомление на macOS (на других ОС игнорируется)."""
    if sys.platform != "darwin":
        return
    # Экранируем кавычки, чтобы AppleScript не сломался
    safe_title = title.replace('"', '\\"')
    safe_msg = message.replace('"', '\\"')
    script = f'display notification "{safe_msg}" with title "{safe_title}"'
    subprocess.run(["osascript", "-e", script], check=False)


async def convert_to_video_note(input_path: Path, output_path: Path) -> bool:
    cmd = [
        FFMPEG_EXE,
        "-y",
        "-i", str(input_path),
        "-t", "60",
        "-vf", "crop='min(iw,ih)':'min(iw,ih)',scale=360:360,format=yuv420p",
        "-c:v", "libx264",
        "-preset", "fast",
        "-crf", "28",
        "-c:a", "aac",
        "-b:a", "128k",
        "-movflags", "+faststart",
        str(output_path)
    ]

    process = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE
    )
    _, stderr = await process.communicate()

    if process.returncode != 0:
        logging.error(f"Ошибка FFmpeg для {input_path.name}: {stderr.decode(errors='ignore')}")
        return False
    return True


def move_to_archive(file_path: Path):
    dest_path = ARCHIVE_DIR / file_path.name
    if dest_path.exists():
        timestamp = int(time.time())
        dest_path = ARCHIVE_DIR / f"{file_path.stem}_{timestamp}{file_path.suffix}"
    shutil.move(str(file_path), str(dest_path))


async def process_folder():
    for folder in (INPUT_DIR, ARCHIVE_DIR, TEMP_DIR):
        folder.mkdir(exist_ok=True)

    files = [
        f for f in INPUT_DIR.iterdir()
        if f.is_file() and f.suffix.lower() in VIDEO_EXTENSIONS
    ]

    if not files:
        logging.info("В папке 'input' нет новых видеофайлов.")
        notify_mac("Telegram Кружки", "В папке input нет новых видео для отправки.")
        return

    # Токен и ID спрашиваем только если видео есть и настройки ещё не заполнены
    ensure_env("BOT_TOKEN", "TARGET_CHAT_ID")
    BOT_TOKEN = os.environ["BOT_TOKEN"]
    TARGET_CHAT_ID = os.environ["TARGET_CHAT_ID"]

    total = len(files)
    sent_count = 0
    notify_mac("Telegram Кружки", f"Начинаю обработку видео ({total} шт.)...")

    # Таймаут 5 минут (300 сек) для стабильной загрузки больших файлов
    session = AiohttpSession(timeout=300)
    bot = Bot(token=BOT_TOKEN, session=session)

    try:
        for video_file in files:
            logging.info(f"Обработка: {video_file.name}")
            temp_output = TEMP_DIR / f"{uuid.uuid4().hex}.mp4"

            try:
                success = await convert_to_video_note(video_file, temp_output)
                if not success:
                    continue

                logging.info(f"Отправка кружка: {video_file.name}")
                video_note = FSInputFile(temp_output)
                await bot.send_video_note(
                    chat_id=TARGET_CHAT_ID,
                    video_note=video_note,
                    length=360
                )

                move_to_archive(video_file)
                sent_count += 1
                logging.info(f"Успешно! Файл {video_file.name} перемещен в 'archive'.")

                await asyncio.sleep(1.5)

            except Exception as e:
                logging.error(f"Не удалось отправить {video_file.name}: {e}")
            finally:
                if temp_output.exists():
                    temp_output.unlink()
    finally:
        await bot.session.close()

    # Итоговое уведомление по завершении работы
    if sent_count == total:
        notify_mac("Готово!", f"Успешно отправлено кружков: {sent_count} из {total}.")
    elif sent_count > 0:
        notify_mac("Завершено с ошибками", f"Отправлено {sent_count} из {total}. Проверьте папку input.")
    else:
        notify_mac("Ошибка отправки", "Не удалось отправить ни одного видео. Проверьте интернет, токен и ID.")
        print(
            "\nНе удалось отправить ни одного видео. Частые причины:\n"
            " - вы ещё не нажали Start у бота в Telegram;\n"
            " - неверный токен или ID (удалите файл .env и запустите скрипт заново);\n"
            " - нет интернета."
        )


if __name__ == "__main__":
    asyncio.run(process_folder())
