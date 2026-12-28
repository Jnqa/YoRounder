import asyncio
import datetime
import logging
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Optional

from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import FSInputFile

from common import BASE_DIR, ensure_env, get_valid
from encoder import (
    MAX_NOTE_BYTES,
    NoteTooBig,
    QUALITIES,
    fmt_mb,
    fmt_time,
    parts,
    label,
    out_side,
    plan_level,
    probe,
    process_video,
)

INPUT_DIR = BASE_DIR / "input"
ARCHIVE_DIR = BASE_DIR / "archive"
TEMP_DIR = BASE_DIR / "temp"

VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".flv", ".3gp", ".m4v"}

# True: удалить из archive только исходники, успешно обработанные в этом запуске.
# False: оставить их в archive.
AUTOCLEAN = False

# Максимальное время ожидания ответа Telegram на отправку одного кружка.
# При таймауте файл останется в input: Telegram мог принять видео, но подтверждение не дошло.
SEND_TIMEOUT = 330

# Не редактируем Telegram-сообщение слишком часто.
TELEGRAM_PROGRESS_INTERVAL = 2.0

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

_IS_TTY = sys.stdout.isatty()
_progress_open = False


def say(message: str = "") -> None:
    """Строка статуса с временной меткой."""
    global _progress_open
    if _progress_open:
        sys.stdout.write("\n")
        _progress_open = False
    if message:
        logging.info(message)
    else:
        print()


def show_progress(prefix: str, fraction: float) -> None:
    """Прогресс FFmpeg в одной строке терминала."""
    global _progress_open
    percent = max(0, min(100, int(fraction * 100)))
    if _IS_TTY:
        timestamp = datetime.datetime.now().strftime("%H:%M:%S")
        sys.stdout.write(f"\r{timestamp} [INFO] {prefix} {percent:3d}%")
        sys.stdout.flush()
        _progress_open = True


def notify_mac(title: str, message: str) -> None:
    """Нативное уведомление macOS; на других ОС ничего не делает."""
    if sys.platform != "darwin":
        return
    safe_title = title.replace('"', '\\"')
    safe_msg = message.replace('"', '\\"')
    script = f'display notification "{safe_msg}" with title "{safe_title}"'
    subprocess.run(["osascript", "-e", script], check=False)


def move_to_archive(file_path: Path) -> Path:
    """Перемещает исходник в archive и возвращает фактический путь."""
    dest_path = ARCHIVE_DIR / file_path.name
    if dest_path.exists():
        timestamp = int(time.time())
        dest_path = ARCHIVE_DIR / f"{file_path.stem}_{timestamp}{file_path.suffix}"
    shutil.move(str(file_path), str(dest_path))
    return dest_path


def _describe_update(update) -> Optional[str]:
    msg = update.message
    if not msg:
        return None

    media = msg.video
    if media is None and msg.document and (msg.document.mime_type or "").startswith("video/"):
        media = msg.document
    if media is None:
        return None

    who = "неизвестный"
    if msg.from_user:
        who = msg.from_user.full_name
        if msg.from_user.username:
            who += f" (@{msg.from_user.username}, id {msg.from_user.id})"
        else:
            who += f" (id {msg.from_user.id})"

    parts = [getattr(media, "file_name", None) or "видео"]
    if getattr(media, "duration", None):
        parts.append(fmt_time(media.duration))
    if media.file_size:
        parts.append(fmt_mb(media.file_size))
    when = msg.date.astimezone().strftime("%d.%m %H:%M")
    return f"  • {who} — {', '.join(parts)} — {when}"


async def show_bot_queue(bot: Bot) -> None:
    """Показывает ожидающие updates, не обрабатывая их."""
    try:
        webhook = await bot.get_webhook_info()
        if webhook.url or not webhook.pending_update_count:
            return
        updates = await bot.get_updates(timeout=0, limit=100)
    except Exception as exc:
        logging.debug("Не удалось получить очередь бота: %s", exc)
        return

    lines = [item for item in (_describe_update(update) for update in updates) if item]
    others = max(0, webhook.pending_update_count - len(lines))
    if not lines and not others:
        return

    say(f"В очереди бота ждёт обработки видео: {len(lines)} (бот сейчас не запущен):")
    for line in lines[:15]:
        say(line)
    if len(lines) > 15:
        say(f"  ... и ещё {len(lines) - 15}")
    if others:
        say(f"  (ещё сообщений без видео, например команд: {others})")

    dates = [update.message.date for update in updates if update.message]
    if dates:
        age_h = (
            datetime.datetime.now(datetime.timezone.utc) - min(dates)
        ).total_seconds() / 3600
        if age_h >= 18:
            say(
                f"ВНИМАНИЕ: самому старому сообщению уже {age_h:.0f} ч. "
                "Telegram хранит необработанные updates не дольше 24 ч."
            )
    say("Sender не обрабатывает эту очередь; её должен забрать run_server.")
    say()


async def _edit_message(bot: Bot, chat_id, message_id: int, text: str) -> None:
    try:
        await bot.edit_message_text(
            chat_id=chat_id,
            message_id=message_id,
            text=text,
        )
    except TelegramBadRequest as exc:
        # Telegram отвечает этой ошибкой, если текст не изменился.
        if "message is not modified" not in str(exc).lower():
            logging.debug("Не удалось обновить Telegram-статус: %s", exc)
    except Exception as exc:
        logging.warning("Не удалось обновить Telegram-статус: %s", exc)


def _build_summary(files, infos) -> str:
    lines = [f"Найдено видео: {len(files)}", "", "План обработки:"]
    for index, file_path in enumerate(files, 1):
        info = infos[file_path]
        duration = "длительность неизвестна"
        if info.duration:
            duration = fmt_time(info.duration)
            if len(parts(info)) > 1:
                duration += f" \n частей: {len(parts(info))}"

        level = plan_level(info)
        side = out_side(info, QUALITIES[level])
        lines.append(f"{index}. {file_path.name} — {duration} ➠ {label(level, side)}")

    lines.extend(["", "Статус: подготовка к отправке."])
    result = "\n".join(lines)
    # Telegram ограничивает текст сообщения 4096 символами.
    if len(result) > 3900:
        result = result[:3850] + "\n… список сокращён."
    return result


async def _run_progress_editor(
    bot: Bot,
    chat_id,
    message_id: int,
    state: dict,
    finished: asyncio.Event,
) -> None:
    last_text = None
    while not finished.is_set():
        fraction = state.get("fraction", 0.0)
        phase = state.get("phase", "Подготовка")
        quality = state.get("quality", "")
        percent = max(0, min(100, int(fraction * 100)))
        text = (
            f"⚪ {state['index']}/{state['total']} — {state['name']}\n"
            f"{phase}\n"
            f"Прогресс: {percent}%"
        )
        if quality:
            text += f"\nКачество: {quality}"
        reason = state.get("reason")
        if reason:
            text += f"\nПовторная попытка: {reason}"

        now = time.monotonic()
        if text != last_text and now - state.get("last_edit", 0) >= TELEGRAM_PROGRESS_INTERVAL:
            await _edit_message(bot, chat_id, message_id, text)
            state["last_edit"] = time.monotonic()
            last_text = text

        try:
            await asyncio.wait_for(finished.wait(), timeout=0.5)
        except asyncio.TimeoutError:
            pass


async def process_folder() -> None:
    for folder in (INPUT_DIR, ARCHIVE_DIR, TEMP_DIR):
        folder.mkdir(exist_ok=True)

    files = sorted(
        (
            file_path
            for file_path in INPUT_DIR.iterdir()
            if file_path.is_file() and file_path.suffix.lower() in VIDEO_EXTENSIONS
        ),
        key=lambda file_path: file_path.name.lower(),
    )

    if not files and not get_valid("BOT_TOKEN"):
        say("В папке 'input' нет новых видеофайлов.")
        notify_mac("Telegram Кружки", "В папке input нет новых видео для отправки.")
        return

    if files:
        ensure_env("BOT_TOKEN", "TARGET_CHAT_ID")
    elif not get_valid("BOT_TOKEN"):
        say("Нет корректного BOT_TOKEN. Настройте .env.")
        return

    bot_token = os.environ["BOT_TOKEN"]
    bot = Bot(token=bot_token, session=AiohttpSession(timeout=SEND_TIMEOUT))
    sent_count = 0
    failed = []
    archived_this_run = []
    autoclean_deleted = 0
    summary_message = None

    try:
        await show_bot_queue(bot)

        if not files:
            say("В папке 'input' нет новых видеофайлов.")
            notify_mac("Telegram Кружки", "В папке input нет новых видео для отправки.")
            return

        target_chat_id = os.environ["TARGET_CHAT_ID"]

        say(f"Найдено видео: {len(files)}")
        infos = {}
        for index, file_path in enumerate(files, 1):
            info = await probe(file_path)
            infos[file_path] = info
            level = plan_level(info)
            side = out_side(info, QUALITIES[level])
            duration = "длительность неизвестна"
            if info.duration:
                duration = fmt_time(info.duration)
                if len(parts(info)) > 1:
                    duration += f" → частей: {len(parts(info))}"
            say(f"{index}. {file_path.name} — {duration} — {label(level, side)}")

        summary_text = _build_summary(files, infos)
        summary_message = await bot.send_message(
            chat_id=target_chat_id,
            text=summary_text,
        )
        say("Отправлено в Telegram сообщение со списком видео и планом обработки.")
        notify_mac("Telegram Кружки", f"Начинаю обработку видео ({len(files)} шт.)...")

        for index, video_file in enumerate(files, 1):
            info = infos[video_file]
            temp_output = TEMP_DIR / f"{uuid.uuid4().hex}.mp4"

            state = {
                "index": index,
                "total": len(files),
                "name": video_file.name,
                "phase": "Подготовка к кодированию",
                "fraction": 0.0,
                "quality": "",
                "reason": None,
                "last_edit": 0.0,
            }
            status_message = await bot.send_message(
                chat_id=target_chat_id,
                text=(
                    f"Видео {index}/{len(files)}\n"
                    f"{video_file.name}\n"
                    "Подготовка к кодированию\n"
                    "Прогресс: 0%"
                ),
            )
            finished = asyncio.Event()
            editor_task = asyncio.create_task(
                _run_progress_editor(
                    bot, target_chat_id, status_message.message_id, state, finished
                )
            )

            def on_part(number, count):
                state["name"] = f"{video_file.name} · часть {number}/{count}"
                state["fraction"] = 0.0
                state["phase"] = "Подготовка"
                say(state["name"])

            def on_progress(fraction):
                state["fraction"] = fraction

            async def on_step(step):
                state["phase"] = "Кодирование"
                state["fraction"] = 0.0
                state["quality"] = label(step.level, step.side)
                state["reason"] = step.reason
                if step.attempt > 0:
                    say(f"Повторная попытка для {video_file.name}: {step.reason}.")
                    say(f"Понижаю качество до {state['quality']}.")

            async def send(path: Path, side: int):
                state["phase"] = "Отправка кружка в Telegram"
                state["fraction"] = 1.0
                say(f"Отправка кружка: {video_file.name}")
                await asyncio.wait_for(
                    bot.send_video_note(
                        chat_id=target_chat_id,
                        video_note=FSInputFile(path),
                        length=side,
                    ),
                    timeout=SEND_TIMEOUT,
                )

            try:
                results = await process_video(
                    video_file,
                    temp_output,
                    info,
                    send,
                    on_part=on_part, on_step=on_step,
                    on_progress=on_progress,
                )

                archived_path = move_to_archive(video_file)
                archived_this_run.append(archived_path)
                sent_count += 1

                say(
                    f"Успешно отправлено: {video_file.name} — "
                    f"кружков: {len(results)}, {fmt_mb(sum(r.size for r in results))}. "
                    "Исходник перемещён в archive."
                )

                finished.set()
                await editor_task
                try:
                    await bot.delete_message(
                        chat_id=target_chat_id,
                        message_id=status_message.message_id,
                    )
                except Exception as exc:
                    logging.warning("Не удалось удалить статус видео: %s", exc)

                await asyncio.sleep(1.5)

            except NoteTooBig as exc:
                failed.append(video_file.name)
                finished.set()
                await editor_task
                await _edit_message(
                    bot,
                    target_chat_id,
                    status_message.message_id,
                    f"Не удалось обработать {video_file.name}\n{exc}\n"
                    f"Лимит: {fmt_mb(MAX_NOTE_BYTES)}. Исходник оставлен в input.",
                )
                say(f"Не удалось отправить {video_file.name}: {exc}")

            except Exception as exc:
                failed.append(video_file.name)
                finished.set()
                await editor_task
                await _edit_message(
                    bot,
                    target_chat_id,
                    status_message.message_id,
                    f"Ошибка при обработке {video_file.name}\n{exc}\n"
                    "Исходник оставлен в input. Проверь, не пришёл ли кружок в Telegram: "
                    "при сетевом таймауте отправка могла фактически завершиться.",
                )
                say(f"Не удалось отправить {video_file.name}: {exc}")

            finally:
                finished.set()
                if not editor_task.done():
                    await editor_task
                if temp_output.exists():
                    temp_output.unlink()

        if AUTOCLEAN and archived_this_run:
            for archived_path in archived_this_run:
                try:
                    if archived_path.exists():
                        archived_path.unlink()
                        autoclean_deleted += 1
                except OSError as exc:
                    logging.warning("Не удалось удалить %s: %s", archived_path.name, exc)
            say(
                f"AUTOCLEAN включён: удалено из archive файлов текущего запуска: "
                f"{autoclean_deleted}/{len(archived_this_run)}."
            )
        elif AUTOCLEAN:
            say("AUTOCLEAN включён, но успешно обработанных файлов для очистки нет.")
        else:
            say("AUTOCLEAN выключен: файлы сохранены в папке archive.")

        say()
        say(f"Итого отправлено: {sent_count} из {len(files)}.")
        if failed:
            say("Остались в папке input: " + ", ".join(failed))

        final_lines = [
            "✅ Обработка завершена.",
            f"Успешно отправлено: {sent_count} из {len(files)}.",
            f"Ошибок: {len(failed)}.",
        ]
        if failed:
            final_lines.append("Остались в input: " + ", ".join(failed))
        if AUTOCLEAN:
            final_lines.append(
                f"Автоочистка: удалено {autoclean_deleted} из {len(archived_this_run)} обработанных исходников из archive."
            )
        else:
            final_lines.append("Исходники сохранены в archive.")

        if summary_message:
            await _edit_message(
                bot,
                target_chat_id,
                summary_message.message_id,
                "\n".join(final_lines),
            )

        if sent_count == len(files):
            notify_mac("Готово!", f"Успешно отправлено видео: {sent_count} из {len(files)}.")
        elif sent_count > 0:
            notify_mac(
                "Завершено с ошибками",
                f"Отправлено {sent_count} из {len(files)}. Проверьте папку input.",
            )
        else:
            notify_mac(
                "Ошибка отправки",
                "Не удалось отправить ни одного видео. Проверьте интернет, токен и ID.",
            )

    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(process_folder())
