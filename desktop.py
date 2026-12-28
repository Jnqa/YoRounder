"""Оконный режим. Все операции с Tk выполняются в главном потоке."""
import asyncio
import json
import queue
import secrets
import shutil
import sys
import tempfile
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import ttk, filedialog, messagebox

from tkinterdnd2 import COPY, DND_FILES, REFUSE_DROP, TkinterDnD
from aiogram import Bot
from aiogram.exceptions import TelegramUnauthorizedError, TelegramNetworkError, TelegramBadRequest
from aiogram.types import FSInputFile
import common
from encoder import probe, process_video
from previews import PreviewQueue, RoundPreview, picture
from PIL import ImageTk, Image

if getattr(sys, "frozen", False):
    common.ENV_PATH = Path.home() / ".yorounder" / ".env"


async def find_chat(token, code):
    async with Bot(token).context() as bot:
        for update in await bot.get_updates(timeout=0):
            msg = update.message
            if msg and msg.chat.type == "private" and msg.text == code:
                return str(msg.chat.id)
    raise ValueError("Код не найден. Отправьте код своему боту и повторите поиск. "
                     "Если бот уже запущен, отправьте ему /id и впишите число вручную.")


async def convert(files, folder, token, chat, report, zooms=None, preview=None):
    bot = None if folder else Bot(token)
    completed = 0
    try:
        if bot:
            await bot.get_chat(chat)
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp) / "note.mp4"
            for index, src in enumerate(files, 1):
                report(f"Проверяю видео {index} из {len(files)}…", 0)
                info = await probe(src, safe=True)
                if not info.side:
                    raise ValueError(f"Не удалось прочитать видео «{src.name}». Выберите MP4 или MOV.")

                def part(number, count):
                    nonlocal current
                    current = number
                    report(f"Видео {index}/{len(files)}   ·   Часть {number}/{count}", 0)

                async def on_crop(clip, crop):
                    if preview:
                        preview(index, await picture(src, clip, crop))

                async def deliver(path, side):
                    nonlocal completed
                    if bot:
                        report(f"Отправляю часть {current} в Telegram…", None)
                        await bot.send_video_note(chat_id=chat, video_note=FSInputFile(path),
                                                  length=side, request_timeout=330)
                    else:
                        name = f"{src.stem} — {current:03}"
                        for suffix in range(10000):
                            target = folder / (name + (f" ({suffix})" if suffix else "") + ".mp4")
                            try:
                                with target.open("xb") as output, path.open("rb") as source:
                                    shutil.copyfileobj(source, output)
                                break
                            except FileExistsError:
                                continue
                        else:
                            raise OSError("Слишком много файлов с одинаковым именем")
                    completed += 1
                    report(None, 100, completed)

                current = 1
                await process_video(src, dst, info, deliver, safe=True, on_part=part,
                                    zoom=(zooms or {}).get(src, 100), on_crop=on_crop,
                                    on_progress=lambda f: report(None, int(f * 100)))
        return completed
    finally:
        if bot:
            await bot.session.close()


BG, PANEL, FIELD = "#10131b", "#181e29", "#252e3d"
TEXT, MUTED, BLUE = "#f2f6ff", "#a1aec2", "#62c6ff"
FONT = "Segoe UI" if sys.platform == "win32" else "Helvetica Neue"


def theme(root):
    root.configure(bg=BG)
    style = ttk.Style(root)
    style.theme_use("clam")
    root.option_add("*Font", (FONT, 11))
    root.option_add("*TCombobox*Listbox.background", FIELD)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", "#245580")
    style.configure(".", background=BG, foreground=TEXT, font=(FONT, 11),
                    bordercolor=FIELD, focuscolor=BLUE, lightcolor=FIELD, darkcolor=FIELD)
    style.configure("Muted.TLabel", foreground=MUTED)
    style.configure("Title.TLabel", font=(FONT, 17, "bold"))
    style.configure("TButton", background=FIELD, padding=(14, 10), borderwidth=0,
                    font=(FONT, 10, "bold"), anchor="center")
    style.map("TButton", background=[("disabled", PANEL), ("active", "#344359")],
              foreground=[("disabled", "#8591a7")])
    style.configure("Accent.TButton", background=BLUE, foreground="#092035")
    style.map("Accent.TButton", background=[("disabled", "#274561"), ("active", "#90d6ff")],
              foreground=[("disabled", "#a0bed6")])
    for name in ("TEntry", "TCombobox"):
        style.configure(name, fieldbackground=FIELD, padding=8, arrowcolor=BLUE,
                        foreground=TEXT, insertcolor=TEXT, background=FIELD)
        style.map(name, fieldbackground=[("readonly", FIELD)], foreground=[("readonly", TEXT)],
                  bordercolor=[("focus", BLUE)], background=[("active", FIELD)])
    style.configure("Horizontal.TProgressbar", background=BLUE, troughcolor=FIELD,
                    borderwidth=0, thickness=4)
    style.configure("Treeview", background=PANEL, fieldbackground=PANEL, rowheight=38,
                    foreground=TEXT, borderwidth=0, relief="flat")
    style.map("Treeview", background=[("selected", "#254569")], foreground=[("selected", TEXT)])
    style.configure("Vertical.TScrollbar", background=FIELD, troughcolor=PANEL, arrowcolor=MUTED)


def read_book():
    path = common.ENV_PATH.with_name("contacts.json")
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        contacts = data["contacts"]
        if not isinstance(contacts, dict) or not all(
            common.CHAT_ID_RE.fullmatch(key) and isinstance(name, str) and name.strip()
            for key, name in contacts.items()
        ):
            raise ValueError("Некорректные контакты")
        selected = data.get("selected")
        return contacts, selected if selected in contacts else ""
    legacy = common.get_valid("TARGET_CHAT_ID")
    return ({legacy: "Мой чат"}, legacy) if legacy else ({}, "")


def write_book(contacts, selected):
    path = common.ENV_PATH.with_name("contacts.json")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    data = json.dumps(dict(contacts=contacts, selected=selected), ensure_ascii=False, indent=2)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        tmp.write(data)
    Path(tmp.name).replace(path)


def contact_label(book, key):
    return f"{book[key]}  —  {key}"


VIDEO_TYPES = ".mp4 .mov .mkv .avi .webm .flv .3gp .m4v .gif .ts .mts .m2ts .mpg .mpeg .ogv".split()


def show_centered(window, focus):
    window.update_idletasks()
    x = max(0, (window.winfo_screenwidth() - window.winfo_reqwidth()) // 2)
    y = max(0, (window.winfo_screenheight() - window.winfo_reqheight()) // 2)
    window.geometry(f"+{x}+{y}")
    window.deiconify()
    window.grab_set()
    focus.focus_set()


def token_controls(row, token):
    entry = ttk.Entry(row, textvariable=token, show="●", width=32)
    entry.pack(side="left", fill="x", expand=True)

    def paste(event=None):
        try:
            value = entry.clipboard_get().strip()
        except tk.TclError:
            value = ""
        if value:
            token.set(value)
            entry.focus_set()
            entry.icursor("end")
            entry.xview_moveto(1)
        else:
            messagebox.showinfo("Вставить токен", "Скопируйте токен из @BotFather.", parent=row.winfo_toplevel())
        return "break"

    def toggle():
        masked = bool(entry.cget("show"))
        entry.configure(show="" if masked else "●")
        reveal.configure(text="Скрыть" if masked else "Показать")
        entry.focus_set()

    ttk.Button(row, text="Вставить", command=paste).pack(side="left", padx=6)
    reveal = ttk.Button(row, text="Показать", command=toggle)
    reveal.pack(side="left")
    entry.bind("<<Paste>>", paste)
    entry.bind("<Shift-Insert>", paste)
    if sys.platform == "win32":
        # VK_V is independent of the keyboard layout.
        entry.bind("<Control-KeyPress>", lambda e: paste() if e.keycode == 86 else None)
    elif sys.platform == "darwin":
        entry.bind("<Command-v>", paste)
    menu = tk.Menu(entry, tearoff=False)
    menu.add_command(label="Вставить", command=paste)
    popup = lambda event: menu.tk_popup(event.x_root, event.y_root)
    entry.bind("<Button-3>", popup)
    if sys.platform == "darwin":
        entry.bind("<Button-2>", popup)
        entry.bind("<Control-Button-1>", popup)
    return entry


class App:
    def __init__(self, root):
        self.root = root
        theme(root)
        root.title("YoRounder")
        self.icon = tk.PhotoImage(file=str(Path(__file__).with_name("icon.png")))
        root.iconphoto(True, self.icon)
        root.minsize(800, 585)
        root.geometry("980x640")
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.events = queue.Queue()
        self.busy = False
        self.files = []
        self.worker = PreviewQueue(self.events)
        self.thumbs = {}
        self.frames = {}
        self.zooms = {}
        self.active = None
        self.sending = False
        self.done = 0
        self.token = tk.StringVar(value=common.get_valid("BOT_TOKEN") or "")
        try:
            self.contacts, self.chat = read_book()
        except (ValueError, OSError, KeyError, TypeError):
            messagebox.showwarning("Контакты", "Не могу прочитать contacts.json. Проверьте файл перед сохранением.")
            self.contacts, self.chat = {}, ""
        self.status = tk.StringVar(value="Исходники останутся на месте")
        body = ttk.Frame(root, padding=24)
        body.pack(fill="both", expand=True)
        row = ttk.Frame(body)
        row.pack(fill="x")
        self.pick = ttk.Button(row, text="+  Добавить видео", style="Accent.TButton", command=self.choose)
        self.pick.pack(side="left")
        self.clear = ttk.Button(row, text="Очистить список", command=self.reset)
        self.clear.pack(side="left", padx=10)
        self.settings = ttk.Button(row, text="⚙  Настройки", command=self.setup)
        self.settings.pack(side="right")
        head = ttk.Frame(body)
        head.pack(fill="x", pady=(24, 10))
        self.count = ttk.Label(head, text="Видео", font=(FONT, 14, "bold"))
        self.count.pack(side="left")
        ttk.Label(head, text="Автообрезка полей  ·  Части до 60 с", style="Muted.TLabel").pack(side="right")
        panel = tk.Frame(body, bg=PANEL, highlightthickness=1, highlightbackground=FIELD)
        panel.pack(fill="both", expand=True)
        self.round = RoundPreview(panel, self.change_zoom, PANEL, BLUE, FONT)
        ttk.Style().configure("Videos.Treeview", rowheight=68)
        self.listing = ttk.Treeview(panel, columns=("order", "name", "size"), style="Videos.Treeview",
                                    show="tree", height=1, selectmode="extended")
        self.listing.column("#0", width=80, stretch=False, anchor="center")
        self.listing.bind("<<TreeviewSelect>>", self.select_video)
        for key, width, anchor in (("order", 40, "center"), ("name", 230, "w"), ("size", 98, "center")):
            self.listing.column(key, width=width, anchor=anchor, stretch=key == "name")
        self.scroll = ttk.Scrollbar(panel, command=self.listing.yview)
        self.listing.configure(yscrollcommand=self.scroll.set)
        self.listing.bind("<Delete>", self.remove)
        self.listing.bind("<BackSpace>", self.remove)
        self.empty = tk.Frame(panel, bg=PANEL, cursor="hand2")
        icon = tk.Canvas(self.empty, width=66, height=66, bg=PANEL, highlightthickness=0)
        icon.create_oval(3, 3, 63, 63, fill="#203851", outline="")
        icon.create_polygon(27, 21, 27, 45, 46, 33, fill=BLUE)
        icon.pack()
        tk.Label(self.empty, text="Перетащите видео сюда", bg=PANEL, fg=TEXT,
                 font=(FONT, 15, "bold")).pack(pady=(10, 3))
        tk.Label(self.empty, text="Один или несколько файлов · Можно нажать для выбора", bg=PANEL, fg=MUTED).pack()
        for widget in (self.empty, *self.empty.winfo_children()):
            widget.bind("<Button-1>", lambda _: self.pick.invoke())
        ttk.Frame(body, height=12).pack()
        ttk.Label(body, textvariable=self.status, style="Muted.TLabel").pack(anchor="w")
        actions = ttk.Frame(body)
        actions.pack(fill="x", pady=(22, 0))
        self.send = ttk.Button(actions, text="Отправить в Telegram", style="Accent.TButton", command=self.telegram)
        self.send.pack(side="left")
        self.save = ttk.Button(actions, text="Сохранить MP4…", command=self.export)
        self.save.pack(side="right")
        ttk.Label(actions, text="Кому", style="Muted.TLabel").pack(side="left", padx=(16, 8))
        self.recipient = ttk.Combobox(actions, state="readonly", width=24)
        self.recipient.pack(side="left", fill="x", expand=True, padx=(0, 16))
        self.recipient.bind("<<ComboboxSelected>>", self.select_chat)
        # Случайная прокрутка над списком не должна менять адресата.
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.recipient.bind(seq, lambda _: "break")
        root.drop_target_register(DND_FILES)
        root.dnd_bind("<<Drop>>", self.drop)
        root.dnd_bind("<<DropPosition>>", lambda _: REFUSE_DROP if self.busy or root.grab_current() else COPY)
        self.update_choices()
        self.draw_files()
        root.after(80, self.poll)

    def update_choices(self):
        self.recipient["values"] = [contact_label(self.contacts, k) for k in self.contacts] + ["+  Добавить контакт…"]
        self.recipient.set(contact_label(self.contacts, self.chat) if self.chat else "Выберите получателя")

    def select_chat(self, event):
        index = self.recipient.current()
        if index == len(self.contacts):
            self.update_choices()
            return self.setup(add=True)
        if index < 0:
            return
        self.chat = list(self.contacts)[index]
        try:
            write_book(self.contacts, self.chat)
        except OSError:
            messagebox.showwarning("Контакты", "Не удалось запомнить выбор после перезапуска.")

    def select_video(self, event=None):
        selected = self.listing.selection()
        if not selected or self.sending:
            return
        self.active = self.files[int(selected[0]) - 1]
        self.round.show(self.frames.get(self.active), self.zooms.get(self.active, 100))
        self.round.progress(0)
        title = "Готовим превью…"
        if self.active in self.frames:
            title = "Превью кружка" if self.frames[self.active] else "Кадр недоступен"
        self.round.label.configure(text=title)

    def change_zoom(self, value):
        if self.active and not self.busy:
            self.zooms[self.active] = round(float(value))
            self.round.show(self.frames.get(self.active), self.zooms[self.active])

    def draw_files(self):
        self.worker.pending.intersection_update(self.files)
        for cache in (self.frames, self.thumbs, self.zooms):
            for path in set(cache).difference(self.files):
                del cache[path]
        self.listing.delete(*self.listing.get_children())
        self.count.configure(text=f"Видео   ·   {len(self.files)}")
        if self.files:
            self.empty.place_forget()
            self.round.box.pack(side="right", fill="y")
            self.scroll.pack(side="right", fill="y")
            self.listing.pack(fill="both", expand=True)
            for n, path in enumerate(self.files, 1):
                try:
                    size = f"{path.stat().st_size / 1048576:.1f} МБ"
                except OSError:
                    size = "Недоступно"
                self.listing.insert("", "end", iid=str(n), values=(f"{n:02}", path.name, size),
                                    image=self.thumbs.get(path, ""))
                if path not in self.frames and path not in self.worker.pending:
                    self.worker.pending.add(path)
                    self.worker.jobs.put(path)
            self.listing.selection_set(str(self.files.index(self.active)+1) if self.active in self.files else "1")
            self.select_video()
            self.status.set("Чтобы убрать выбранные видео, нажмите Delete или Backspace")
        else:
            self.round.box.pack_forget()
            self.active = None
            self.listing.pack_forget()
            self.scroll.pack_forget()
            self.empty.place(relx=0.5, rely=0.5, anchor="center")
            self.status.set("Исходники останутся на месте")
        self.refresh()

    def remove(self, event):
        if not self.busy:
            selected = set(self.listing.selection())
            self.files = [p for i, p in enumerate(self.files, 1) if str(i) not in selected]
            self.draw_files()

    def reset(self):
        self.files.clear()
        self.draw_files()

    def close(self):
        if self.busy:
            messagebox.showinfo("YoRounder", "Дождитесь окончания текущей операции.")
        else:
            self.root.destroy()

    def refresh(self):
        self.round.scale.configure(state="disabled" if self.busy else "normal")
        self.recipient.configure(state="disabled" if self.busy else "readonly")
        for button in (self.pick, self.settings, self.send, self.save, self.clear):
            enabled = not self.busy and (self.files or button in (self.pick, self.settings))
            button.configure(state="normal" if enabled else "disabled")

    def choose(self):
        paths = filedialog.askopenfilenames(title="Выберите видео", filetypes=[
            ("Видео", " ".join("*" + ext for ext in VIDEO_TYPES)),
            ("Все файлы", "*"),
        ])
        self.add_files(paths)

    def drop(self, event):
        if self.busy or self.root.grab_current():
            return REFUSE_DROP
        paths = self.root.tk.splitlist(event.data)
        return COPY if self.add_files(paths, dropped=True) else REFUSE_DROP

    def add_files(self, paths, dropped=False):
        seen = set(self.files)
        skipped = 0
        added = 0
        for path in map(Path, paths):
            if path in seen:
                continue
            if dropped and (path.suffix.lower() not in VIDEO_TYPES or not path.is_file()):
                skipped += 1
                continue
            self.files.append(path)
            seen.add(path)
            added += 1
        if added:
            self.draw_files()
        if skipped:
            self.status.set(f"Добавлено видео: {added}. Пропущено папок и неподдерживаемых файлов: {skipped}.")
        return added

    def setup(self, add=False):
        dialog = tk.Toplevel(self.root, bg=BG)
        dialog.withdraw()
        dialog.title("Настройки · YoRounder")
        dialog.transient(self.root)
        frame = ttk.Frame(dialog, padding=22)
        frame.pack(fill="both", expand=True)
        token = tk.StringVar(value=self.token.get())
        book = self.contacts.copy()
        selected = self.chat
        ttk.Label(frame, text="Telegram", style="Title.TLabel").pack(anchor="w")
        ttk.Label(frame, text="API-токен бота", style="Muted.TLabel").pack(anchor="w", pady=(14, 4))
        row = ttk.Frame(frame)
        row.pack(fill="x")
        entry = token_controls(row, token)
        ttk.Button(row, text="@BotFather", command=lambda: webbrowser.open("https://t.me/BotFather")).pack(side="right", padx=(8, 0))
        ttk.Label(frame, text="Токен хранится на компьютере в файле .env", style="Muted.TLabel").pack(anchor="w", pady=6)
        ttk.Label(frame, text="Контакты", style="Title.TLabel").pack(anchor="w", pady=(16, 8))
        panel = ttk.Frame(frame)
        panel.pack(fill="both", expand=True)
        listing = ttk.Treeview(panel, columns=("name", "id"), show="", height=5, selectmode="browse")
        listing.column("name", width=270)
        listing.column("id", width=190)
        scroll = ttk.Scrollbar(panel, command=listing.yview)
        listing.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        listing.pack(fill="both", expand=True)

        def redraw(key):
            listing.delete(*listing.get_children())
            for chat_id, name in book.items():
                listing.insert("", "end", iid=chat_id, values=("   " + name, chat_id))
            if key in book:
                listing.selection_set(key)
                listing.see(key)
            for button in (change, delete):
                button.configure(state="normal" if book else "disabled")

        def edit(old=""):
            nonlocal selected
            editor = tk.Toplevel(dialog, bg=BG)
            editor.withdraw()
            editor.title("Изменить контакт" if old else "Новый контакт")
            editor.transient(dialog)
            form = ttk.Frame(editor, padding=20)
            form.pack(fill="both", expand=True)
            name = tk.StringVar(value=book.get(old, ""))
            chat = tk.StringVar(value=old)
            code = "Yo-" + secrets.token_hex(4)
            ttk.Label(form, text="Имя").pack(anchor="w")
            field = ttk.Entry(form, textvariable=name)
            field.pack(fill="x", pady=(4, 12))
            ttk.Label(form, text="Telegram ID").pack(anchor="w")
            ttk.Entry(form, textvariable=chat).pack(fill="x", pady=(4, 10))
            ttk.Label(form, text=f"Не знаете ID? Попросите получателя отправить\nвашему боту код {code}, затем нажмите «Найти чат».",
                      style="Muted.TLabel").pack(anchor="w")
            tools = ttk.Frame(form)
            tools.pack(fill="x", pady=(10, 20))

            def copy():
                editor.clipboard_clear()
                editor.clipboard_append(code)

            def search():
                if not common.TOKEN_RE.fullmatch(token.get().strip()):
                    return messagebox.showerror("Токен", "Сначала вставьте токен бота в настройках.", parent=editor)
                lookup.configure(state="disabled")

                def found(value):
                    if editor.winfo_exists():
                        lookup.configure(state="normal")
                        if value:
                            chat.set(value)
                self.run(find_chat(token.get().strip(), code), found)

            def close():
                if not self.busy:
                    editor.destroy()
                    dialog.grab_set()

            def apply():
                nonlocal selected
                key, label = chat.get().strip(), name.get().strip()
                if self.busy:
                    return
                if not label or len(label) > 60:
                    return messagebox.showerror("Имя", "Введите имя до 60 символов.", parent=editor)
                if not common.CHAT_ID_RE.fullmatch(key) or len(key) > 20 or not int(key):
                    return messagebox.showerror("ID", "Введите числовой ID чата.", parent=editor)
                key = str(int(key))
                if key != old and key in book:
                    return messagebox.showerror("Контакты", f"Этот ID уже записан как «{book[key]}».", parent=editor)
                if old and old != key:
                    del book[old]
                book[key] = label
                if selected == old or not old:
                    selected = key
                redraw(key)
                close()

            editor.protocol("WM_DELETE_WINDOW", close)
            ttk.Button(tools, text="Копировать код", command=copy).pack(side="left")
            lookup = ttk.Button(tools, text="Найти чат", command=search)
            lookup.pack(side="left", padx=8)
            ttk.Button(form, text="Готово", style="Accent.TButton", command=apply).pack(side="right")
            ttk.Button(form, text="Отмена", command=close).pack(side="right", padx=8)
            editor.bind("<Return>", lambda _: apply())
            show_centered(editor, field)

        def modify():
            if listing.selection():
                edit(listing.selection()[0])

        def remove():
            nonlocal selected
            if listing.selection():
                key = listing.selection()[0]
                if messagebox.askyesno("Контакты", f"Удалить «{book[key]}» из списка?", parent=dialog):
                    del book[key]
                    if selected == key:
                        selected = ""
                    redraw(next(iter(book), ""))

        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", pady=10)
        ttk.Button(buttons, text="+  Добавить", command=edit).pack(side="left")
        change = ttk.Button(buttons, text="Изменить", command=modify)
        change.pack(side="left", padx=8)
        delete = ttk.Button(buttons, text="Удалить", command=remove)
        delete.pack(side="right")
        listing.bind("<Double-1>", lambda _: modify())
        redraw(selected or next(iter(book), ""))

        def accept():
            value = token.get().strip()
            if value and not common.TOKEN_RE.fullmatch(value):
                return messagebox.showerror("Токен", "Скопируйте токен целиком из @BotFather.", parent=dialog)
            try:
                write_book(book, selected)
                if value != self.token.get():
                    common._save("BOT_TOKEN", value)
            except OSError:
                return messagebox.showerror("Настройки", "Не удалось записать настройки.", parent=dialog)
            self.token.set(value)
            self.contacts, self.chat = book, selected
            self.update_choices()
            dialog.destroy()
            self.status.set("Настройки сохранены" if value else "Для отправки добавьте API-токен в настройках")

        footer = ttk.Frame(frame)
        footer.pack(fill="x", pady=(14, 0))
        ttk.Button(footer, text="Сохранить", style="Accent.TButton", command=accept).pack(side="right")
        ttk.Button(footer, text="Отмена", command=dialog.destroy).pack(side="right", padx=8)
        show_centered(dialog, entry)
        if add:
            dialog.after_idle(edit)

    def telegram(self):
        if not self.token.get() or not self.contacts:
            return self.setup(add=bool(self.token.get()))
        if not self.chat:
            return messagebox.showinfo("Получатель", "Выберите получателя в поле «Кому».")
        target = contact_label(self.contacts, self.chat)
        if messagebox.askyesno("Отправить видео?", f"Кому: {target}\nВидео: {len(self.files)}. Отправить все части?"):
            self.start(None)

    def export(self):
        folder = filedialog.askdirectory(title="Куда сохранить кружки?")
        if folder:
            self.start(Path(folder))

    def start(self, folder):
        def report(*args):
            self.events.put(("progress", args))

        def finish(count):
            if count:
                action = "Сохранено" if folder else "Отправлено"
                self.status.set(f"Готово! {action} частей: {count}.")
                if folder:
                    webbrowser.open(folder.as_uri())

        def preview(index, frame):
            self.events.put(("current", (index, frame)))

        self.sending = True
        self.round.show(None)
        self.run(convert(self.files.copy(), folder, self.token.get(), self.chat, report,
                         self.zooms.copy(), preview), finish)

    def run(self, coro, callback):
        self.busy = True
        self.done = 0
        self.refresh()
        self.callback = callback

        def work():
            try:
                result = asyncio.run(coro)
            except TelegramUnauthorizedError:
                error = "Проверьте токен из @BotFather."
            except TelegramBadRequest:
                error = "Проверьте ID и нажмите «Старт» в чате с вашим ботом."
            except TelegramNetworkError:
                error = "Проверьте подключение к интернету и последние сообщения в Telegram."
            except ValueError as exc:
                error = str(exc)
            except OSError:
                error = "Проверьте доступ к файлам и свободное место."
            except Exception:
                error = "Проверьте видео и настройки Telegram."
            else:
                self.events.put(("ok", result))
                return
            self.events.put(("error", error))

        threading.Thread(target=work, daemon=True).start()

    def poll(self):
        while not self.events.empty():
            event, data = self.events.get()
            if event in ("thumb", "preview"):
                path, frame = data
                if path not in self.files:
                    continue
                if event == "thumb" and frame:
                    thumb = ImageTk.PhotoImage(frame.resize((52, 52), Image.Resampling.LANCZOS), master=self.root)
                    self.thumbs[path] = thumb
                    self.listing.item(str(self.files.index(path) + 1), image=thumb)
                elif event == "preview":
                    self.worker.pending.discard(path)
                    self.frames[path] = frame
                    if path == self.active and not self.sending:
                        self.select_video()
            elif event == "current":
                index, frame = data
                self.listing.selection_set(str(index))
                self.listing.see(str(index))
                self.active = self.files[index - 1]
                self.round.show(frame)
                self.round.value.set(self.zooms.get(self.active, 100))
                self.round.zoom.configure(text=f"{self.zooms.get(self.active, 100)}%")
            elif event == "progress":
                if data[0]:
                    self.status.set(data[0])
                title = "Отправка…" if data[1] is None else "Готово" if len(data) > 2 else "Кодирование"
                self.round.progress(data[1], title)
                if len(data) > 2:
                    self.done = data[2]
            else:
                self.busy = False
                if self.sending:
                    self.sending = False
                    if event == "error":
                        self.select_video()
                    else:
                        self.round.progress(100, "Готово")
                self.refresh()
                if event == "error":
                    self.status.set(f"Остановлено. Готово частей: {self.done}.")
                    messagebox.showerror("YoRounder", data, parent=self.root.grab_current() or self.root)
                    self.callback(None)
                else:
                    self.callback(data)
        self.root.after(80, self.poll)


if __name__ == "__main__":
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("YoRounder.Desktop")
    root = TkinterDnD.Tk()
    App(root)
    if "--smoke-test" in sys.argv:
        import subprocess
        from encoder import FFMPEG_EXE
        root.withdraw()
        root.update()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            src = folder / "sample.mp4"
            subprocess.run([FFMPEG_EXE, "-v", "error", "-f", "lavfi", "-i",
                            "color=red:s=160x160:r=4:d=62", str(src)], check=True)
            assert asyncio.run(convert([src], folder, "", "", lambda *args: None)) == 2
            for path in folder.glob("sample — *.mp4"):
                assert abs(asyncio.run(probe(path)).duration - 31) < 0.5
        root.destroy()
    else:
        root.mainloop()
