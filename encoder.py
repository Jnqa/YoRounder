"""Общая логика превращения видео в кружок: проверка размера, лестница качества, прогресс.

Лимиты Telegram для кружка: до 60 секунд и до 12 МБ (12 582 912 байт).
Настройки качества — в списке QUALITIES ниже: можно смело менять числа.
"""
import asyncio
import inspect
import math
import sys
import subprocess
import logging
import re
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable, Optional

import imageio_ffmpeg
from PIL import Image
from aiogram.exceptions import TelegramBadRequest

FFMPEG_EXE = imageio_ffmpeg.get_ffmpeg_exe()

MAX_SECONDS = 60
_PROCESS = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
_HARDWARE = (["h264_videotoolbox"] if sys.platform == "darwin"
             else ["h264_nvenc", "h264_qsv", "h264_amf"])
_unavailable = set()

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
    offset: float = 0.0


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
        *cmd, **_PROCESS, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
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


def parts(info: MediaInfo):
    """Делим поровну, чтобы из 61 секунды не получился хвост в одну секунду."""
    if not info.duration:
        return [info]
    count = max(1, math.ceil(info.duration / MAX_SECONDS))
    length = info.duration / count
    return [MediaInfo(length, info.side, info.has_audio, i * length) for i in range(count)]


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

_CENTER = "crop='min(iw,ih)':'min(iw,ih)'"
_GRID = 240


async def frame_bytes(src, offset, filters, fmt, safe=True):
    cmd = [FFMPEG_EXE, "-v", "error", "-ss", f"{offset:.4f}"]
    if safe:
        cmd += ["-protocol_whitelist", "file", "-format_whitelist", SAFE_FORMATS]
    cmd += ["-i", str(src), "-an", "-sn", "-frames:v", "1", "-vf", filters,
            "-pix_fmt", fmt, "-f", "rawvideo", "-"]
    proc = await asyncio.create_subprocess_exec(
        *cmd, **_PROCESS, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
    )
    try:
        data, _ = await asyncio.wait_for(proc.communicate(), timeout=8)
    except (asyncio.TimeoutError, asyncio.CancelledError) as exc:
        if proc.returncode is None:
            proc.kill()
        await proc.wait()
        if isinstance(exc, asyncio.CancelledError):
            raise
        return b""
    return data if not proc.returncode else b""


def _margins(frame):
    # Ignore isolated bright pixels, including compression noise in a black bar.
    mask = frame.point(lambda value: 255 if value > 18 else 0)
    rows = mask.resize((1, _GRID), Image.Resampling.BOX)
    cols = mask.resize((_GRID, 1), Image.Resampling.BOX)

    def border(values):
        for i in range(_GRID - 2):
            if min(values[i:i+3]) >= 14:
                return i
        return _GRID

    x, y = cols.tobytes(), rows.tobytes()
    return border(x), border(x[::-1]), border(y), border(y[::-1])


async def detect_crop(src: Path, info: MediaInfo, safe: bool) -> str:
    """Оцениваем каждую границу независимо в долях кадра после автоповорота."""
    if not info.side or not info.duration or info.duration <= 0:
        return _CENTER
    samples = []
    for fraction in (0.15, 0.50, 0.85):
        offset = info.offset + min(info.duration, MAX_SECONDS) * fraction
        data = await frame_bytes(src, offset, f"scale={_GRID}:{_GRID}:flags=area", "gray", safe)
        if len(data) != _GRID ** 2:
            continue
        edges = _margins(Image.frombytes("L", (_GRID, _GRID), data))
        if _GRID not in edges:
            samples.append(edges)
    if len(samples) < 2:
        return _CENTER

    def stable(values):
        # If a scene opens up, keep the extra content. Ignore a single dark outlier.
        first, second = sorted(values)[:2]
        return second + 1 if first >= 2 and second - first <= 5 else 0

    left, right, top, bottom = map(stable, zip(*samples))
    w, h = _GRID - left - right, _GRID - top - bottom
    if (w == h == _GRID) or min(w, h) < _GRID / 4:
        return _CENTER
    return (f"crop=iw*{w}/{_GRID}:ih*{h}/{_GRID}:iw*{left}/{_GRID}:ih*{top}/{_GRID},"
            f"{_CENTER}")


def zoom_filter(crop, zoom):
    if zoom <= 100:
        return crop
    return f"{crop},crop=iw*100/{zoom}:ih*100/{zoom}"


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
    crop: str = _CENTER,
    codec: str = "libx264",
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
    options = ["-preset", q.preset, "-crf", str(q.crf)] if codec == "libx264" else ["-b:v", f"{vk}k"]
    if codec == "h264_videotoolbox":
        options += ["-allow_sw", "0"]
    cmd += [
        "-ss", str(info.offset), "-i", str(src),
        "-t", str(min(info.duration or MAX_SECONDS, MAX_SECONDS)),
        "-vf", f"{crop},scale={side}:{side},setsar=1,format=yuv420p",
        "-c:v", codec, *options,
        "-maxrate", f"{vk}k", "-bufsize", f"{vk * 2}k",   # потолок битрейта = гарантия по размеру
        "-c:a", "aac", "-b:a", f"{q.audio_kbps}k",
        "-movflags", "+faststart",
        str(dst),
    ]

    proc = await asyncio.create_subprocess_exec(
        *cmd, **_PROCESS, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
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
    zoom: int = 100,
    on_crop=None,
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

    crop = zoom_filter(await detect_crop(src, info, safe), zoom)
    if on_crop:
        await _maybe_await(on_crop(info, crop))
    for k in range(max_attempts):
        level = min(start + k, last)
        squeeze = SQUEEZE_STEP ** k
        side = out_side(info, QUALITIES[level])
        if on_step:
            await _maybe_await(on_step(Step(level, side, k, reason)))

        for codec in [*_HARDWARE, "libx264"]:
            if codec in _unavailable:
                continue
            try:
                size = await encode(
                    src, dst, info, level, limit=limit, squeeze=squeeze, safe=safe,
                    crop=crop, codec=codec, on_progress=on_progress
                )
            except RuntimeError as exc:
                if codec == "libx264":
                    raise
                logging.debug("%s: %s", codec, exc)
                _unavailable.add(codec)
                continue
            if size <= limit or codec == "libx264":
                break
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


async def process_video(src, dst, info, send, *, on_part=None, **kwargs):
    """Отправляем строго последовательно. При ошибке останавливаемся на текущей части."""
    if not info.duration:
        # Потоковые контейнеры иногда не содержат длительности в заголовке.
        cmd = [FFMPEG_EXE, "-v", "error", "-progress", "pipe:1"]
        if kwargs.get("safe"):
            cmd += ["-protocol_whitelist", "file", "-format_whitelist", SAFE_FORMATS]
        cmd += ["-i", str(src), "-map", "0:V:0", "-c", "copy", "-f", "null", "-"]
        proc = await asyncio.create_subprocess_exec(
            *cmd, **_PROCESS, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
        )
        data, _ = await proc.communicate()
        times = re.findall(rb"out_time_us=(\d+)", data)
        if proc.returncode or not times or not int(times[-1]):
            raise RuntimeError("Не удалось определить длину видео. Сохраните его в MP4.")
        info.duration = int(times[-1]) / 1_000_000
    clips = parts(info)
    results = []
    for index, clip in enumerate(clips, 1):
        if on_part:
            await _maybe_await(on_part(index, len(clips)))
        results.append(await render_and_send(src, dst, clip, send, **kwargs))
    return results
