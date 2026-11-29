"""Общая логика превращения видео в кружок: проверка размера, лестница качества, прогресс.

Лимиты Telegram для кружка: до 60 секунд и до 12 МБ (12 582 912 байт).
Настройки качества — в списке QUALITIES ниже: можно смело менять числа.
"""
import asyncio
import inspect
import re
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable, Optional

import imageio_ffmpeg
from aiogram.exceptions import TelegramBadRequest

FFMPEG_EXE = imageio_ffmpeg.get_ffmpeg_exe()

MAX_SECONDS = 60
MAX_NOTE_BYTES = 12 * 1024 * 1024   # лимит Telegram на размер кружка
SAFETY = 0.92                        # целимся в 92% от лимита, остальное — запас
SQUEEZE_STEP = 0.85                  # на сколько ужимаем бюджет при каждой повторной попытке

SAFE_FORMATS = "mov,mp4,matroska,webm,avi,gif,mpegts,flv,3gp,ogg"


@dataclass(frozen=True)
class Quality:
    name: str            # как показываем в статусах
    side: int            # сторона квадрата, px
    crf: int             # меньше = лучше качество, но больше файл
    audio_kbps: int
    min_video_kbps: int  # какой видеобитрейт нужен, чтобы выбрать эту ступень (иначе спускаемся ниже)
    preset: str = "fast"


# От лучшего к худшему. Первая ступень — твои настройки: 640, crf 20, аудио 192k.
QUALITIES = [
    Quality("High", 640, 20, 192, 1400),
    Quality("Medium", 480, 24, 128, 700),
    Quality("Low", 360, 28, 96, 0),
]


@dataclass
class MediaInfo:
    duration: Optional[float]   # секунды (None, если не удалось определить)
    side: Optional[int]         # меньшая сторона исходного кадра
    has_audio: bool


@dataclass
class Step:
    level: int
    side: int
    attempt: int                # 0 — первая попытка
    reason: Optional[str]       # почему пришлось понизить качество (для attempt > 0)


@dataclass
class Sent:
    level: int
    side: int
    attempts: int
    size: int


class NoteTooBig(Exception):
    """Не удалось уложиться в лимит Telegram даже на самом низком качестве."""


# ---------- форматирование ----------

def fmt_time(seconds: float) -> str:
    seconds = int(round(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


def fmt_mb(size: int) -> str:
    return f"{size / 1024 / 1024:.1f} МБ"


def label(level: int, side: int) -> str:
    return f"{QUALITIES[level].name} · {side}p"


# ---------- анализ файла ----------

_DUR_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_DIM_RE = re.compile(r",\s*(\d{2,5})x(\d{2,5})")


async def probe(path: Path, safe: bool = False) -> MediaInfo:
    """Читает длительность и размер кадра через ffmpeg (ffprobe в комплекте нет)."""
    cmd = [FFMPEG_EXE, "-hide_banner"]
    if safe:
        cmd += ["-protocol_whitelist", "file", "-format_whitelist", SAFE_FORMATS]
    cmd += ["-i", str(path)]
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
    )
    _, err = await proc.communicate()
    text = err.decode(errors="replace")

    duration = None
    m = _DUR_RE.search(text)
    if m:
        duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))

    side = None
    for line in text.splitlines():
        if "Video:" in line:
            d = _DIM_RE.search(line)
            if d:
                side = min(int(d.group(1)), int(d.group(2)))
            break

    return MediaInfo(duration=duration, side=side, has_audio="Audio:" in text)


def clip_seconds(info: MediaInfo) -> float:
    """Сколько секунд реально попадёт в кружок."""
    if not info.duration or info.duration <= 0:
        return float(MAX_SECONDS)   # неизвестно — считаем по худшему случаю
    return max(1.0, min(info.duration, MAX_SECONDS))


def is_trimmed(info: MediaInfo) -> bool:
    return bool(info.duration and info.duration > MAX_SECONDS + 0.5)


def video_kbps(info: MediaInfo, q: Quality, limit: int = MAX_NOTE_BYTES, squeeze: float = 1.0) -> int:
    """Максимальный видеобитрейт, при котором клип уложится в лимит."""
    total_kbps = limit * SAFETY * squeeze * 8 / clip_seconds(info) / 1000
    audio = q.audio_kbps if info.has_audio else 0
    return max(100, int(total_kbps - audio))


def out_side(info: MediaInfo, q: Quality) -> int:
    """Сторона кружка: не больше ступени и не больше исходника (чтобы не раздувать зря)."""
    side = q.side if not info.side else min(q.side, info.side)
    return max(2, side - side % 2)


def plan_level(info: MediaInfo, limit: int = MAX_NOTE_BYTES) -> int:
    """Самая высокая ступень качества, которая по расчёту влезает в лимит."""
    for i, q in enumerate(QUALITIES):
        if video_kbps(info, q, limit) >= q.min_video_kbps:
            return i
    return len(QUALITIES) - 1


# ---------- кодирование ----------

_PROGRESS_KEYS = (
    "frame", "fps", "stream_", "bitrate", "total_size", "out_time", "dup_frames",
    "drop_frames", "speed", "progress",
)


async def encode(
    src: Path,
    dst: Path,
    info: MediaInfo,
    level: int,
    *,
    limit: int = MAX_NOTE_BYTES,
    squeeze: float = 1.0,
    safe: bool = False,
    on_progress: Optional[Callable[[float], None]] = None,
) -> int:
    """Кодирует в кружок на выбранной ступени. Возвращает размер файла в байтах."""
    q = QUALITIES[level]
    side = out_side(info, q)
    vk = video_kbps(info, q, limit, squeeze)

    cmd = [FFMPEG_EXE, "-y", "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1"]
    if safe:
        cmd += ["-protocol_whitelist", "file", "-format_whitelist", SAFE_FORMATS]
    cmd += [
        "-i", str(src),
        "-t", str(MAX_SECONDS),
        "-vf", f"crop='min(iw,ih)':'min(iw,ih)',scale={side}:{side},format=yuv420p",
        "-c:v", "libx264", "-preset", q.preset, "-crf", str(q.crf),
        "-maxrate", f"{vk}k", "-bufsize", f"{vk * 2}k",   # потолок битрейта = гарантия по размеру
        "-c:a", "aac", "-b:a", f"{q.audio_kbps}k",
        "-movflags", "+faststart",
        str(dst),
    ]

    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
    )
    total = clip_seconds(info)
    tail = deque(maxlen=8)
    assert proc.stdout is not None
    async for raw in proc.stdout:
        line = raw.decode(errors="replace").strip()
        if line.startswith("out_time_us="):
            try:
                done = int(line.split("=", 1)[1]) / 1_000_000
            except ValueError:
                continue
            if on_progress:
                on_progress(max(0.0, min(done / total, 1.0)))
        elif line and not line.startswith(_PROGRESS_KEYS):
            tail.append(line)
    await proc.wait()

    if proc.returncode != 0 or not dst.exists():
        raise RuntimeError("ffmpeg: " + " | ".join(tail))
    return dst.stat().st_size


_LIMIT_RE = re.compile(r"maximum size is (\d+)")


def _too_big(exc: Exception) -> bool:
    text = str(exc).lower()
    return "too big" in text or "too large" in text


async def _maybe_await(value):
    if inspect.isawaitable(value):
        await value


async def render_and_send(
    src: Path,
    dst: Path,
    info: MediaInfo,
    send: Callable[[Path, int], Awaitable[None]],
    *,
    safe: bool = False,
    on_step: Optional[Callable[[Step], object]] = None,
    on_progress: Optional[Callable[[float], None]] = None,
) -> Sent:
    """Кодирует и отправляет кружок. Если файл не влез в лимит (по нашей проверке или по ответу
    Telegram) — понижает качество и пробует снова. Если и так не вышло — NoteTooBig."""
    limit = MAX_NOTE_BYTES
    start = plan_level(info, limit)
    last = len(QUALITIES) - 1
    max_attempts = (last - start) + 3     # спуск по ступеням + 2 доп. попытки на самой низкой
    reason = None

    for k in range(max_attempts):
        level = min(start + k, last)
        squeeze = SQUEEZE_STEP ** k
        side = out_side(info, QUALITIES[level])
        if on_step:
            await _maybe_await(on_step(Step(level, side, k, reason)))

        size = await encode(
            src, dst, info, level, limit=limit, squeeze=squeeze, safe=safe, on_progress=on_progress
        )
        if size > limit:
            reason = f"файл {fmt_mb(size)} больше лимита {fmt_mb(limit)}"
            continue

        try:
            await send(dst, side)
        except TelegramBadRequest as e:
            if not _too_big(e):
                raise
            m = _LIMIT_RE.search(str(e))
            if m:
                limit = min(limit, int(m.group(1)))   # берём лимит из ответа Telegram, если он другой
            reason = "Telegram отклонил кружок: слишком большой файл"
            continue
        return Sent(level=level, side=side, attempts=k + 1, size=size)

    raise NoteTooBig("не удалось уложиться в лимит Telegram даже на минимальном качестве")
