import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from tkinter import Toplevel, ttk
from types import SimpleNamespace

import desktop


def widgets(parent, kind):
    for widget in parent.winfo_children():
        if isinstance(widget, kind):
            yield widget
        if not isinstance(widget, Toplevel):
            yield from widgets(widget, kind)


def press(parent, label):
    next(b for b in widgets(parent, ttk.Button) if label in b["text"]).invoke()


class DesktopTest(unittest.TestCase):
    def assert_centered(self, window):
        window.update()
        self.assertAlmostEqual(window.winfo_x() + window.winfo_width()/2, window.winfo_screenwidth()/2, delta=20)
        self.assertAlmostEqual(window.winfo_y() + window.winfo_height()/2, window.winfo_screenheight()/2, delta=40)

    def test_contacts(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {}, clear=False), \
                patch.object(desktop.common, "ENV_PATH", Path(tmp) / ".env"):
            os.environ.pop("BOT_TOKEN", None)
            desktop.common._save("TARGET_CHAT_ID", "12345")
            root = desktop.TkinterDnD.Tk()
            root.attributes("-alpha", 0)
            self.addCleanup(root.destroy)
            app = desktop.App(root)
            root.update()
            self.assertTrue(app.send.winfo_ismapped())
            self.assertGreater(app.recipient.winfo_width(), 160)
            self.assertEqual(app.chat, "12345")
            videos = [Path(tmp) / name for name in ("Тест 1.mp4", "Клип {2}.MOV")]
            for path in videos:
                path.touch()
            paths = [p.as_posix() for p in [*videos, videos[0], Path(__file__)]]
            payload = root.tk.call("format", "%s", root.tk.call("list", *paths))
            event = SimpleNamespace(data=payload)
            if os.name == "nt":
                # Feed the Windows file-list format through tkdnd and the actual bindings.
                target = str(app.empty)
                action = root.tk.call("::tkdnd::olednd::HandleDragEnter", target, "CF_HDROP",
                                      "copy", "", 1, 1, "15", payload)
                self.assertEqual(action, "copy")
                action = root.tk.call("::tkdnd::olednd::HandleDrop", target, "", 1, 1, "CF_HDROP", payload)
                self.assertEqual(action, "copy")
            else:
                self.assertEqual(app.drop(event), desktop.COPY)
            self.assertEqual(app.files, videos)
            app.busy = True
            self.assertEqual(app.drop(event), desktop.REFUSE_DROP)
            app.busy = False
            app.files = [Path(__file__)]
            app.draw_files()
            self.assertEqual(app.listing.get_children(), ("1",))
            app.reset()
            app.setup()
            dialog = root.grab_current()
            dialog.attributes("-alpha", 0)
            root.update()
            self.assertLess(dialog.winfo_reqheight(), root.winfo_screenheight())
            token = "123456:" + "x" * 35
            self.assert_centered(dialog)
            entry = next(widgets(dialog, ttk.Entry))
            entry.insert(0, "old")
            with patch.object(entry, "clipboard_get", return_value="  " + token + "\n"):
                press(dialog, "Вставить")
                self.assertEqual(entry.get(), token)
                entry.delete(0, "end")
                entry.event_generate("<<Paste>>")
                self.assertEqual(entry.get(), token)
            self.assertTrue(entry.cget("show"))
            press(dialog, "Показать")
            self.assertFalse(entry.cget("show"))
            press(dialog, "Скрыть")
            self.assertTrue(entry.cget("show"))
            for name, key in [("Контакт А", "101"), ("Контакт Б", "102")]:
                press(dialog, "Добавить")
                editor = root.grab_current()
                self.assert_centered(editor)
                fields = list(widgets(editor, ttk.Entry))
                fields[0].insert(0, name)
                fields[1].insert(0, key)
                press(editor, "Готово")
            press(dialog, "Сохранить")
            self.assertEqual(app.chat, "102")
            app.recipient.current(1)
            app.select_chat(None)
            self.assertEqual(desktop.read_book(), ({"12345": "Мой чат", "101": "Контакт А",
                                                   "102": "Контакт Б"}, "101"))
            os.environ.pop("BOT_TOKEN", None)
            self.assertEqual(desktop.common.get_valid("BOT_TOKEN"), token)
            with patch.object(app, "start") as start, \
                    patch.object(desktop.messagebox, "askyesno", return_value=True) as confirm:
                app.telegram()
                self.assertIn("Контакт А  —  101", confirm.call_args.args[1])
                start.assert_called_once_with(None)
            app.setup()
            dialog = root.grab_current()
            press(dialog, "Изменить")
            editor = root.grab_current()
            next(widgets(editor, ttk.Entry)).insert("end", " 2")
            press(editor, "Готово")
            press(dialog, "Сохранить")
            self.assertEqual(app.contacts[app.chat], "Контакт А 2")
            app.setup()
            dialog = root.grab_current()
            with patch.object(desktop.messagebox, "askyesno", return_value=True):
                press(dialog, "Удалить")
            press(dialog, "Сохранить")
            self.assertNotIn("101", desktop.read_book()[0])
            self.assertFalse(app.chat)
