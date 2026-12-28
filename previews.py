"""Кадры для списка и круглое превью. FFmpeg работает вне потока Tk."""
import asyncio
import queue
import threading
import tkinter as tk
from tkinter import ttk
from PIL import Image, ImageDraw, ImageTk, ImageOps
from encoder import frame_bytes, probe, detect_crop, parts


async def picture(src, clip, crop, size=384):
    offset = clip.offset + min(1.5, (clip.duration or 1) * 0.35)
    raw = await frame_bytes(src, offset, f"{crop},scale={size}:{size}", "rgb24")
    if len(raw) == size * size * 3:
        return Image.frombytes("RGB", (size, size), raw)


class PreviewQueue:
    def __init__(self, events):
        self.events = events
        self.jobs = queue.Queue()
        self.pending = set()
        threading.Thread(target=self.worker, daemon=True).start()

    def worker(self):
        with asyncio.Runner() as runner:
            while True:
                path = self.jobs.get()
                if path not in self.pending:
                    continue
                try:
                    runner.run(self.load(path))
                except Exception:
                    self.events.put(("preview", (path, None)))

    async def load(self, path):
        info = await probe(path, safe=True)
        if not info.side:
            raise ValueError("Нет видеодорожки")
        clip = parts(info)[0]
        thumb = await picture(path, clip, "crop='min(iw,ih)':'min(iw,ih)'", 96)
        self.events.put(("thumb", (path, thumb)))
        crop = await detect_crop(path, clip, True)
        self.events.put(("preview", (path, await picture(path, clip, crop))))


class RoundPreview:
    def __init__(self, parent, change, bg, accent, font):
        self.box = tk.Frame(parent, bg=bg, padx=18)
        self.canvas = tk.Canvas(self.box, width=208, height=208, bg=bg, highlightthickness=0)
        self.canvas.pack(pady=(14, 0))
        self.canvas.create_oval(5, 5, 203, 203, outline="#344258", width=5, fill="#10131b")
        self.arc = self.canvas.create_arc(5, 5, 203, 203, start=90, extent=0, style="arc",
                                          width=5, outline=accent)
        self.image = self.canvas.create_image(104, 104)
        self.label = tk.Label(self.box, text="Превью кружка", font=(font, 11, "bold"), bg=bg, fg="#eef5ff")
        self.label.pack(pady=(6, 8))
        row = tk.Frame(self.box, bg=bg)
        row.pack(fill="x")
        self.zoom = tk.Label(row, text="100%", bg=bg, fg=accent, width=5)
        self.zoom.pack(side="right")
        tk.Label(row, text="Приближение", bg=bg, fg="#a1aec2").pack(side="left")
        self.value = tk.DoubleVar(value=100)
        self.scale = ttk.Scale(self.box, from_=100, to=200, variable=self.value, command=change)
        self.scale.pack(fill="x", pady=(2, 12))
        self.spin = False
        self.angle = 90

    def show(self, frame, zoom=100):
        self.value.set(zoom)
        self.zoom.configure(text=f"{zoom}%")
        if frame is None:
            self.canvas.itemconfigure(self.image, image="")
            return
        photo = ImageOps.fit(frame, (186, 186), method=Image.Resampling.LANCZOS,
                             bleed=(1 - 100 / zoom) / 2)
        mask = Image.new("L", (744, 744))
        ImageDraw.Draw(mask).ellipse((0, 0, 743, 743), fill=255)
        photo.putalpha(mask.resize(photo.size, Image.Resampling.LANCZOS))
        self.photo = ImageTk.PhotoImage(photo, master=self.canvas)
        self.canvas.itemconfigure(self.image, image=self.photo)

    def progress(self, percent, title="Кодирование"):
        self.spin = percent is None
        self.label.configure(text=title if self.spin else f"{title} · {percent}%")
        if self.spin:
            self.animate()
        else:
            self.canvas.itemconfigure(self.arc, start=90, extent=-min(359.99, 3.6 * percent))

    def animate(self):
        if self.spin:
            self.angle = (self.angle - 16) % 360
            self.canvas.itemconfigure(self.arc, start=self.angle, extent=-92)
            self.canvas.after(40, self.animate)
