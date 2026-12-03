import hmac
import json
import os
import re
import time
from urllib.parse import parse_qsl, urlsplit

from workflow import AidJournal


MINI_APP_PATH = "/telegram"
SITE_APP_PATH = "/telegram-site"
INIT_DATA_TTL = 60 * 60
WEBAPP_SCRIPT = "https://telegram.org/js/telegram-web-app.js?65"


def mini_app_url(value, *, path=MINI_APP_PATH, variable="TELEGRAM_MINI_APP_URL"):
    value = value.strip()
    if not value:
        return None
    try:
        url = urlsplit(value)
        valid = (url.scheme == "https" and url.hostname and url.port != 0 and not url.username
                 and not url.password and not url.query and not url.fragment
                 and url.path.rstrip("/") == path)
    except ValueError:
        valid = False
    if not valid:
        raise ValueError(f"{variable} должен быть HTTPS-адресом со страницей {path}.")
    return value.rstrip("/")


def app_button(url, text="Открыть дашборд в Telegram"):
    return {"text": text, "web_app": {"url": url}}


def signing_key(bot_token):
    return hmac.digest(b"WebAppData", bot_token.encode(), "sha256")


def authorized_user(raw, key, *, now=None):
    if not isinstance(raw, str) or not 1 <= len(raw) <= 8192:
        raise ValueError("Откройте дашборд кнопкой в личном чате с ботом.")
    try:
        pairs = parse_qsl(raw, strict_parsing=True, errors="strict", max_num_fields=32, keep_blank_values=True)
        fields = dict(pairs)
        expected = fields.pop("hash")
        if (len(pairs) != len(fields) + 1 or not re.fullmatch(r"[0-9a-f]{64}", expected)
                or any(not re.fullmatch(r"[a-z][a-z0-9_]*", name) or re.search(r"[\r\n]", value)
                       for name, value in fields.items())):
            raise ValueError
    except (ValueError, KeyError) as error:
        raise ValueError("Telegram не подтвердил запуск. Откройте приложение из бота ещё раз.") from error
    canonical = "\n".join(f"{name}={value}" for name, value in sorted(fields.items()))
    actual = hmac.digest(key, canonical.encode(), "sha256").hex()
    if not hmac.compare_digest(actual, expected):
        raise ValueError("Telegram не подтвердил запуск. Откройте приложение из бота ещё раз.")
    try:
        user = json.loads(fields["user"])["id"]
        issued = int(fields["auth_date"])
        if type(user) is not int or not 0 < user < 2 ** 52:
            raise ValueError
    except (ValueError, KeyError, TypeError) as error:
        raise ValueError("Telegram не передал данные пользователя.") from error
    age = (time.time() if now is None else now) - issued
    if not -30 <= age <= INIT_DATA_TTL:
        raise ValueError("Сеанс Telegram истёк. Закройте приложение и откройте его снова из бота.")
    return user


def load_mini_dashboard(raw, store):
    derived = os.environ.get("TELEGRAM_WEBAPP_HMAC_KEY", "")
    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not derived and not bot_token:
        raise ValueError("Вход через Telegram пока не настроен.")
    try:
        key = bytes.fromhex(derived) if derived else signing_key(bot_token)
        ids = {int(value) for value in os.environ.get("BOT_ALLOWED_CHAT_IDS", "").split(",") if value.strip()}
        if len(key) != 32:
            raise ValueError
    except ValueError as error:
        raise ValueError("Вход через Telegram настроен неверно.") from error
    user = authorized_user(raw, key)
    if user not in ids:
        raise ValueError("Дашборд доступен координаторам, которым выдан доступ в боте.")
    if not store.path.is_file():
        return [], ""
    snapshot = store.for_chat(user)
    if snapshot:
        return snapshot.records, snapshot.label
    return AidJournal(store).records(user), "Рабочий журнал Telegram"
