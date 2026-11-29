"""Общие вещи для bot.py и sender.py: пути и первичная настройка (.env)."""
import os
import re
import sys
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / ".env"

TOKEN_RE = re.compile(r"^\d{6,}:[A-Za-z0-9_-]{30,}$")
CHAT_ID_RE = re.compile(r"^-?\d+$")

FIELDS = {
    "BOT_TOKEN": {
        "regex": TOKEN_RE,
        "prompt": (
            "Вставьте токен бота (его выдаёт @BotFather в Telegram, выглядит как "
            "123456789:AAH...) и нажмите Enter:\n> "
        ),
        "error": "Это не похоже на токен. Он должен быть вида 123456789:AAH... Попробуйте ещё раз.",
    },
    "TARGET_CHAT_ID": {
        "regex": CHAT_ID_RE,
        "prompt": (
            "Вставьте ваш Telegram ID (число; его покажет бот по команде /id) "
            "и нажмите Enter:\n> "
        ),
        "error": "ID — это только цифры (например 123456789). Попробуйте ещё раз.",
    },
}


def _save(name: str, value: str) -> None:
    lines = []
    if ENV_PATH.exists():
        lines = ENV_PATH.read_text(encoding="utf-8-sig").splitlines()
    lines = [ln for ln in lines if not ln.strip().startswith(f"{name}=")]
    lines.append(f"{name}={value}")
    ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def ensure_env(*names: str) -> None:
    """Проверяет, что значения заданы и корректны; если нет — спрашивает в терминале и сохраняет в .env."""
    load_dotenv(ENV_PATH, override=True)
    for name in names:
        field = FIELDS[name]
        value = os.getenv(name, "").strip()
        if value and field["regex"].match(value):
            continue

        if not sys.stdin or not sys.stdin.isatty():
            raise RuntimeError(f"Не заполнено значение {name} в файле {ENV_PATH}")

        print()
        while True:
            value = input(field["prompt"]).strip().strip('"').strip("'")
            if field["regex"].match(value):
                break
            print(field["error"])
        _save(name, value)
        os.environ[name] = value
        print("Сохранено.\n")


def forget(name: str) -> None:
    """Удаляет значение из .env (например, если Telegram не принял токен)."""
    if ENV_PATH.exists():
        lines = ENV_PATH.read_text(encoding="utf-8-sig").splitlines()
        lines = [ln for ln in lines if not ln.strip().startswith(f"{name}=")]
        ENV_PATH.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def get_valid(name: str):
    """Возвращает сохранённое значение, если оно есть и корректно; иначе None (ничего не спрашивает)."""
    load_dotenv(ENV_PATH, override=True)
    value = os.getenv(name, "").strip()
    return value if value and FIELDS[name]["regex"].match(value) else None
