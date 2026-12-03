import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import ttk
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "instance"
sys.path.insert(0, str(ROOT))

from bot import SchoolBot, Telegram, TelegramError
from miniapp import SITE_APP_PATH, mini_app_url, signing_key
from snapshots import SnapshotStore


class Connector:
    def __init__(self):
        self.window = tk.Tk()
        self.window.title("Вместе в школу — подключение сайта к Telegram")
        self.window.minsize(490, 260)
        self.events = queue.Queue()
        self.children = []
        self.username = None
        self.status = tk.StringVar(value="Введите действующий токен от BotFather и ID своего чата с ботом.")
        frame = ttk.Frame(self.window, padding=18)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Токен BotFather").pack(anchor="w")
        self.token = ttk.Entry(frame, show="•")
        self.token.pack(fill="x", pady=(3, 10))
        ttk.Label(frame, text="ID чата с ботом").pack(anchor="w")
        self.chat = ttk.Entry(frame)
        self.chat.insert(0, os.environ.get("BOT_ALLOWED_CHAT_IDS", ""))
        self.chat.pack(fill="x", pady=(3, 10))
        row = ttk.Frame(frame)
        row.pack(fill="x")
        ttk.Button(row, text="Вставить токен", command=self.paste).pack(side="left")
        self.connect_button = ttk.Button(row, text="Подключить", command=self.start)
        self.connect_button.pack(side="left", padx=8)
        self.open_button = ttk.Button(row, text="Открыть бота", state="disabled", command=self.open_bot)
        self.open_button.pack(side="left")
        ttk.Label(frame, textvariable=self.status, wraplength=450).pack(anchor="w", pady=(12, 0))
        self.window.bind("<Return>", lambda event: self.start())
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.after(120, self.read_events)
        self.token.focus_set()

    def paste(self):
        try:
            value = self.window.clipboard_get()
        except tk.TclError:
            return
        self.token.delete(0, "end")
        self.token.insert(0, value.strip())

    def start(self):
        if self.connect_button.instate(["disabled"]):
            return
        token = self.token.get().strip()
        chat_ids = self.chat.get().strip()
        if not re.fullmatch(r"\d+:[A-Za-z0-9_-]+", token) or not re.fullmatch(r"[1-9]\d*(?:\s*,\s*[1-9]\d*)*", chat_ids):
            self.status.set("Проверьте токен и числовой ID чата.")
            return
        self.token.delete(0, "end")
        self.connect_button.state(["disabled"])
        self.status.set("Проверяю бота и готовлю HTTPS-адрес…")
        threading.Thread(target=self.connect, args=(token, {int(value) for value in chat_ids.split(",")}),
                         daemon=True).start()

    def child(self, command, log_name, environment=None):
        with (RUNTIME / log_name).open("wb") as stream:
            process = subprocess.Popen(command, cwd=ROOT, env=environment, stdin=subprocess.DEVNULL,
                                       stdout=stream, stderr=subprocess.STDOUT,
                                       creationflags=subprocess.CREATE_NO_WINDOW)
        self.children.append(process)
        return process

    def start_tunnel(self):
        binary = shutil.which("cloudflared") or RUNTIME / "cloudflared.exe"
        if not Path(binary).is_file():
            raise RuntimeError("Установите cloudflared для временного HTTPS-адреса.")
        log_name = "telegram-site-tunnel.log"
        process = self.child([str(binary), "tunnel", "--no-autoupdate", "--protocol", "http2",
                              "--url", "http://127.0.0.1:8061"], log_name)
        for _ in range(60):
            log = (RUNTIME / log_name).read_text(encoding="utf-8", errors="replace")
            match = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com\b", log)
            if match:
                return match[0] + SITE_APP_PATH
            if process.poll() is not None:
                break
            time.sleep(.5)
        raise RuntimeError("Не удалось получить временный HTTPS-адрес.")

    def connect(self, token, chat_ids):
        try:
            telegram = Telegram(token)
            username = telegram.call("getMe")["username"]
            if telegram.call("getWebhookInfo").get("url"):
                raise RuntimeError("Для этого бота уже настроен webhook. Запустите подключение с ботом, который использует опрос Telegram.")
            url = self.start_tunnel()
            environment = dict(os.environ, SCHOOL_PORTAL_TELEGRAM_HOST=urlsplit(url).hostname,
                               TELEGRAM_WEBAPP_HMAC_KEY=signing_key(token).hex(),
                               BOT_ALLOWED_CHAT_IDS=",".join(map(str, sorted(chat_ids))))
            environment.pop("TELEGRAM_BOT_TOKEN", None)
            python = ROOT / ".venv" / "Scripts" / "python.exe"
            server = self.child([str(python), "portal_server.py"], "telegram-site-server.log", environment)
            for _ in range(20):
                if server.poll() is not None:
                    raise RuntimeError("Демосервер остановился. Проверьте, свободен ли порт 8061.")
                try:
                    with urlopen(url, timeout=3) as response:
                        if b"/portal/app.js" in response.read(32_768):
                            break
                except (URLError, OSError):
                    time.sleep(.5)
            else:
                raise RuntimeError("Telegram пока не сможет открыть HTTPS-адрес сайта.")
            store = SnapshotStore.from_env()
            store.initialize()
            dashboard = mini_app_url(os.environ.get("TELEGRAM_MINI_APP_URL", ""))
            bot = SchoolBot(telegram, store, chat_ids, dashboard, site_url=url)
            for chat_id in chat_ids:
                bot.set_app_menu(chat_id)
            self.events.put(("connected", f"@{username}: откройте «Сайт» или отправьте /site. Оставьте это окно открытым.", username))
            bot.poll()
        except TelegramError as error:
            self.events.put(("error", f"Telegram отклонил подключение ({error.code or 'сеть'}). Проверьте токен и ID чата.", None))
        except RuntimeError as error:
            self.events.put(("error", str(error), None))
        except (SystemExit, ValueError, OSError):
            self.events.put(("error", "Не удалось подключить сайт. Проверьте настройки и состояние другого экземпляра бота.", None))
        finally:
            self.stop_children()

    def read_events(self):
        while not self.events.empty():
            state, message, username = self.events.get_nowait()
            self.status.set(message)
            (RUNTIME / "telegram-site.status").write_text(
                f"{state}{' @' + username if username else ''}\n", encoding="utf-8")
            self.username = username
            self.open_button.state(["!disabled"] if username else ["disabled"])
            if state == "error":
                self.connect_button.state(["!disabled"])
        self.window.after(120, self.read_events)

    def open_bot(self):
        if self.username:
            webbrowser.open(f"https://t.me/{self.username}")

    def stop_children(self):
        for process in reversed(self.children):
            if process.poll() is None:
                process.terminate()
        self.children.clear()

    def close(self):
        self.stop_children()
        (RUNTIME / "telegram-site.status").write_text("stopped\n", encoding="utf-8")
        self.window.destroy()


if __name__ == "__main__":
    RUNTIME.mkdir(exist_ok=True)
    (RUNTIME / "telegram-site.status").write_text("awaiting-token\n", encoding="utf-8")
    Connector().window.mainloop()
