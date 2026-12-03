import json
import logging
import os
import re
import sqlite3
import time
from datetime import date
from uuid import uuid4
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from data import CHANNELS, MAX_FILE_BYTES, MONEY_EVENTS, aggregate, display_amount, display_date, parse_csv, select_records
from miniapp import SITE_APP_PATH, app_button, mini_app_url
from panel import PERIODS, PREFIX, BotPanel, keyboard, next_button, private_owner
from snapshots import EXAMPLE_CSV, SnapshotStore
from workflow import EVENT_NAMES, STEPS, AidJournal


HELP = (
    "Вместе в школу\n\n"
    "/panel — панель с кнопками. /widget — HTML-виджет. /menu — текстовое меню.\n\n"
    "/app — открыть дашборд как приложение в Telegram.\n"
    "/site — открыть сайт «Вместе в школу» в Telegram.\n"
    "/need N-01 personal 3 Рюкзаки — зарегистрировать потребность.\n"
    "/position N-01 — проверить статус и формат следующей команды.\n"
    "/event N-01 accepted 3 — отметить выполненный этап.\n"
    "/cancel N-01 — закрыть позицию, по которой ещё нет операций.\n"
    "/positions — последние 10 позиций.\n"
    "/publish — сводка и дашборд рабочего журнала.\n\n"
    "Для анализа другого набора пришлите обезличенный CSV или используйте /demo.\n"
    "/summary — итоги за весь период.\n"
    "/summary 30 — итоги за последние 30 дней в файле. Также доступны 90 и 365.\n"
    "/clear — очистить активный набор. Рабочий журнал сохраняется."
)
NO_SNAPSHOT = "Активного набора нет. Отправьте CSV или выполните /demo."
JOURNAL_COMMANDS = {"/need", "/event", "/position", "/positions", "/cancel", "/publish"}
NEED_PROMPT = "Новая потребность · "
AMOUNT_PROMPTS = {"donation": "Подтверждённый взнос · ", "purchase": "Фактическая закупка · "}


class TelegramError(Exception):
    def __init__(self, code=None, retry_after=0, description=""):
        super().__init__(f"Ошибка Telegram API ({code or 'соединение'}).")
        self.code = code
        self.retry_after = retry_after
        reason = re.search(r"\b(?:INPUT_MEDIA_WIDGET|WIDGET)_[A-Z0-9_]+\b", description or "")
        self.widget_reason = reason.group(0) if reason else None


class Telegram:
    def __init__(self, token):
        self.bot_id = int(token.partition(":")[0])
        self.api_url = f"https://api.telegram.org/bot{token}/"
        self.file_url = f"https://api.telegram.org/file/bot{token}/"

    def call(self, method, *, photo_file=None, **params):
        if photo_file is None:
            data = json.dumps(params).encode("utf-8")
            content_type = "application/json"
        else:
            boundary = uuid4().hex
            data = self.photo_form(boundary, params, photo_file)
            content_type = f"multipart/form-data; boundary={boundary}"
        request = Request(self.api_url + method, data=data, headers={"Content-Type": content_type})
        try:
            with urlopen(request, timeout=40) as response:
                result = json.load(response)
        except HTTPError as error:
            with error:
                try:
                    result = json.load(error)
                except (ValueError, OSError):
                    raise TelegramError(error.code) from None
            raise TelegramError(error.code, result.get("parameters", {}).get("retry_after", 0),
                                result.get("description", "")) from None
        except (URLError, OSError, ValueError):
            raise TelegramError() from None
        if not result.get("ok"):
            raise TelegramError(result.get("error_code"), result.get("parameters", {}).get("retry_after", 0),
                                result.get("description", ""))
        return result["result"]

    @staticmethod
    def photo_form(boundary, params, photo_file):
        parts = []
        for field, value in params.items():
            text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"\r\n\r\n{text}\r\n'.encode())
        parts.extend((f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="panel.png"\r\n'
                      'Content-Type: image/png\r\n\r\n'.encode(), photo_file.read_bytes(),
                      f'\r\n--{boundary}--\r\n'.encode()))
        return b"".join(parts)

    def download(self, file_id):
        file = self.call("getFile", file_id=file_id)
        if (file.get("file_size") or 0) > MAX_FILE_BYTES:
            raise ValueError("CSV должен занимать не больше 2 МБ.")
        path = file.get("file_path")
        if not path:
            raise TelegramError()
        try:
            with urlopen(self.file_url + quote(path, safe="/"), timeout=20) as response:
                return response.read(MAX_FILE_BYTES + 1)
        except (URLError, OSError):
            raise TelegramError() from None


def summary(records, period):
    selected = select_records(records, period, set(), set())
    dates = [record["date"] for record in selected]
    totals, _, _, _ = aggregate(selected)
    return (
        f"Операции с {display_date(min(dates))} по {display_date(max(dates))}\n"
        f"Учтено операций: {len(selected)} из {len(records)}\n\n"
        f"Взносы по СБП: {display_amount(totals['donation'])}\n"
        f"Закупки фонда: {display_amount(totals['purchase'])}\n"
        f"Выдано вещей: {totals['delivered']} шт.\n"
        f"Отправлено отчётов: {totals['reported']}"
    )


class SchoolBot:
    def __init__(self, telegram, store, allowed_chat_ids, mini_url=None, *, site_url=None):
        self.telegram = telegram
        self.store = store
        self.journal = AidJournal(store)
        self.allowed_chat_ids = allowed_chat_ids
        self.mini_url = mini_url
        self.site_url = site_url
        self.panel = BotPanel(telegram, store, self.journal, allowed_chat_ids, self.send_app, mini_url)

    def send(self, chat_id, text, *, markup=None, show_app=False):
        params = {"chat_id": chat_id, "text": text, "link_preview_options": {"is_disabled": True}}
        if show_app and self.mini_url:
            markup = {"inline_keyboard": [[app_button(self.mini_url)]]}
        if markup:
            params["reply_markup"] = markup
        self.telegram.call("sendMessage", **params)

    def send_app(self, chat_id):
        if not self.mini_url:
            self.send(chat_id, "Дашборд в Telegram пока не подключён.")
            return
        self.telegram.call("sendMessage", chat_id=chat_id, text="Вместе в школу\nСводка и графики по вашему журналу.",
                           protect_content=True, reply_markup={"inline_keyboard": [[app_button(self.mini_url)]]})

    def set_app_menu(self, chat_id):
        launch_url = self.site_url or self.mini_url
        if launch_url:
            label = "Сайт" if self.site_url else "Дашборд"
            self.telegram.call("setChatMenuButton", chat_id=chat_id,
                               menu_button={"type": "web_app", "text": label, "web_app": {"url": launch_url}})

    def send_site(self, chat_id, *, start=False):
        if not self.site_url:
            self.send(chat_id, "Сайт в Telegram пока не подключён.")
            return
        keyboard_rows = [[app_button(self.site_url, "Открыть сайт")]]
        if start and self.mini_url:
            keyboard_rows.append([app_button(self.mini_url)])
        self.send(chat_id, "Вместе в школу\nВыберите демо-роль в приложении сайта.",
                  markup={"inline_keyboard": keyboard_rows})

    def import_csv(self, chat_id, raw, label):
        records = parse_csv(raw)
        self.store.save(chat_id, label, records)
        self.send(chat_id, f"Набор загружен.\n\n{summary(records, 'all')}", show_app=True)

    def open_panel(self, chat_id, native):
        if native:
            try:
                self.panel.send_widget(chat_id)
                return
            except TelegramError as error:
                if error.code not in {400, 404, 501}:
                    raise
                logging.warning("Telegram отклонил HTML-виджет (HTTP %s, %s).",
                                error.code, error.widget_reason or "код виджета отсутствует")
        try:
            self.panel.send_card(chat_id)
        except TelegramError as error:
            if error.code not in {400, 404, 413}:
                raise
            logging.warning("Telegram отклонил карточку панели (HTTP %s).", error.code)
            self.panel.send_menu(chat_id)

    def show_position(self, chat_id, position_id):
        code, (category, channel, planned, registered, cancelled), events = self.journal.status(chat_id, position_id)
        lines = [f"{code} — {category}", f"Канал: {CHANNELS[channel]}", f"План: {planned} шт.",
                 f"Дата регистрации: {display_date(registered)}", ""]
        steps = STEPS[channel]
        markup = None
        for event in steps:
            if event in events:
                day, cents, quantity = events[event]
                detail = f" · {display_amount(cents)}" if cents else f" · {quantity} шт." if quantity else ""
                lines.append(f"✓ {EVENT_NAMES[event]} · {display_date(day)}{detail}")
        if cancelled:
            lines.append(f"Закрыта без выполнения {display_date(cancelled)}.")
        elif len(events) == len(steps):
            lines.append("Позиция закрыта. /publish — обновить дашборд.")
        else:
            upcoming = steps[len(events)]
            example = {"donation": " 1500", "purchase": " 1200", "accepted": f" {planned}",
                       "delivered": f" {planned}", "reported": ""}[upcoming]
            lines.extend((f"Следующий шаг — {EVENT_NAMES[upcoming]}.", f"/event {code} {upcoming}{example}"))
            markup = keyboard([[next_button(code, upcoming, planned)]])
        self.send(chat_id, "\n".join(lines), markup=markup)

    def need_prompt(self, chat_id, channel):
        self.send(chat_id, f"{NEED_PROMPT}{CHANNELS[channel]}\n"
                  "Ответьте на это сообщение: код, количество и категория. Пример: N-01 3 Рюкзаки.",
                  markup={"force_reply": True, "input_field_placeholder": "N-01 3 Рюкзаки"})

    def amount_prompt(self, chat_id, code, event):
        self.send(chat_id, f"{AMOUNT_PROMPTS[event]}{code}\nОтветьте суммой в рублях. Пример: 1200,50.",
                  markup={"force_reply": True, "input_field_placeholder": "1200,50"})

    def handle_workflow_reply(self, chat_id, message, text):
        reply = message.get("reply_to_message", {})
        if not text or reply.get("from", {}).get("id") != self.telegram.bot_id:
            return False
        header, _, _ = (reply.get("text") or "").partition("\n")
        for channel, label in CHANNELS.items():
            if header == NEED_PROMPT + label:
                parts = text.split(maxsplit=2)
                if len(parts) != 3:
                    self.need_prompt(chat_id, channel)
                    return True
                code, quantity, category = parts
                self.handle_journal(chat_id, "/need", f"{code} {channel} {quantity} {category}")
                return True
        for event, start in AMOUNT_PROMPTS.items():
            if header.startswith(start):
                if len(text.split()) != 1:
                    self.amount_prompt(chat_id, header.removeprefix(start), event)
                    return True
                self.handle_journal(chat_id, "/event", f"{header.removeprefix(start)} {event} {text}")
                return True
        return False

    def handle_workflow_button(self, query):
        data = query.get("data", "")
        if not isinstance(data, str) or not data.startswith((PREFIX + "need:", PREFIX + "record:")):
            return False
        chat_id = private_owner(query, query.get("message", {}), self.allowed_chat_ids)
        if chat_id is None:
            self.telegram.call("answerCallbackQuery", callback_query_id=query["id"],
                               text="Действие доступно в личном чате координатора.")
            return True
        self.telegram.call("answerCallbackQuery", callback_query_id=query["id"])
        try:
            operation, _, value = data.removeprefix(PREFIX).partition(":")
            if operation == "need" and value in CHANNELS:
                self.need_prompt(chat_id, value)
            elif operation == "record":
                code, _, event = value.partition(":")
                _, (_, channel, planned, _, cancelled), events = self.journal.status(chat_id, code)
                if cancelled or event not in STEPS[channel]:
                    raise ValueError("Откройте актуальную карточку позиции через /position.")
                if event in events:
                    self.show_position(chat_id, code)
                    return True
                if event != STEPS[channel][len(events)]:
                    raise ValueError("Сначала завершите предыдущий этап. Проверьте /position.")
                if event in MONEY_EVENTS:
                    self.amount_prompt(chat_id, code, event)
                else:
                    value = str(planned) if event != "reported" else ""
                    self.handle_journal(chat_id, "/event", f"{code} {event} {value}")
        except ValueError as error:
            self.send(chat_id, str(error))
        return True

    def handle_journal(self, chat_id, command, argument):
        if command == "/need":
            if not argument:
                text, markup = self.panel.plain(self.panel.view(chat_id, "new"))
                self.send(chat_id, text, markup=markup)
                return
            parts = argument.split(maxsplit=3)
            if len(parts) != 4:
                raise ValueError("Формат: /need N-01 personal 3 Рюкзаки")
            self.show_position(chat_id, self.journal.register(chat_id, *parts))
        elif command == "/event":
            parts = argument.split()
            if len(parts) < 2 or parts[1] not in EVENT_NAMES:
                raise ValueError("Формат: /event N-01 accepted 3 [ГГГГ-ММ-ДД]. Этапы смотрите в /position.")
            position, event, *details = parts
            needs_value = event != "reported"
            if not int(needs_value) <= len(details) <= int(needs_value) + 1:
                form = " СУММА_ИЛИ_КОЛИЧЕСТВО" if needs_value else ""
                raise ValueError(f"Формат: /event {position} {event}{form} [ГГГГ-ММ-ДД]")
            value = details[0] if needs_value else "0"
            day = details[int(needs_value)] if len(details) > int(needs_value) else date.today().isoformat()
            try:
                if date.fromisoformat(day).isoformat() != day:
                    raise ValueError
            except ValueError:
                raise ValueError("Введите дату в формате ГГГГ-ММ-ДД.") from None
            self.show_position(chat_id, self.journal.record(chat_id, position, event, value, day))
        elif command in {"/position", "/cancel"}:
            if len(argument.split()) != 1:
                raise ValueError(f"Формат: {command} N-01")
            if command == "/cancel":
                argument = self.journal.cancel(chat_id, argument)
            self.show_position(chat_id, argument)
        elif command == "/positions":
            recent = self.journal.latest(chat_id)
            lines = [f"{code} — {category} · " + ("закрыта без выполнения" if cancelled
                     else f"{completed}/{len(STEPS[channel])} этапов")
                     for code, category, channel, completed, cancelled in recent]
            self.send(chat_id, "Последние позиции\n\n" + "\n".join(lines) if lines
                      else "Журнал пуст. Начните с /need N-01 personal 3 Рюкзаки.")
        else:
            records = self.journal.records(chat_id)
            if not records:
                self.send(chat_id, "В рабочем журнале пока нет выполненных этапов. Используйте /event.")
                return
            self.store.save(chat_id, "Рабочий журнал Telegram", records)
            self.send(chat_id, f"Данные приложения обновлены.\n\n{summary(records, 'all')}", show_app=True)

    def receive_document(self, chat_id, document):
        filename = document.get("file_name") or ""
        if not filename.lower().endswith(".csv"):
            self.send(chat_id, "Пришлите документ с расширением .csv.")
            return
        try:
            if (document.get("file_size") or 0) > MAX_FILE_BYTES:
                raise ValueError("CSV должен занимать не больше 2 МБ.")
            raw = self.telegram.download(document["file_id"])
            self.import_csv(chat_id, raw, "CSV из Telegram")
        except ValueError as error:
            self.send(chat_id, str(error))

    def handle(self, update):
        for field in ("widget_query", "callback_query"):
            if field in update:
                if field == "callback_query" and self.handle_workflow_button(update[field]):
                    return
                self.panel.handle(update[field], native=field == "widget_query")
                return
        message = update.get("message", {})
        chat = message.get("chat", {})
        if chat.get("type") != "private":
            return
        chat_id = chat["id"]
        text = (message.get("text") or "").strip()
        words = text.split()
        command = words[0].split("@", 1)[0].lower() if words else ""
        if chat_id not in self.allowed_chat_ids:
            if command == "/start":
                self.send(chat_id, f"Доступ выдаёт администратор. ID этого чата: {chat_id}.")
            return
        if not command.startswith("/") and "reply_to_message" in message:
            try:
                if self.handle_workflow_reply(chat_id, message, text):
                    return
            except ValueError as error:
                self.send(chat_id, str(error))
                return
        if "document" in message:
            self.receive_document(chat_id, message["document"])
        elif command == "/site" or (command == "/start" and self.site_url):
            self.send_site(chat_id, start=command == "/start")
        elif command in {"/start", "/panel", "/widget"}:
            self.open_panel(chat_id, native=command == "/widget")
        elif command in {"/app", "/dashboard"}:
            self.send_app(chat_id)
        elif command == "/menu":
            self.panel.send_menu(chat_id)
        elif command in JOURNAL_COMMANDS:
            head = text.split(maxsplit=1)
            try:
                self.handle_journal(chat_id, command, head[1] if len(head) > 1 else "")
            except ValueError as error:
                self.send(chat_id, str(error))
        elif command == "/demo":
            self.import_csv(chat_id, EXAMPLE_CSV.read_bytes(), "Учебный пример")
        elif command == "/clear":
            self.store.clear(chat_id)
            self.send(chat_id, "Активный набор очищен. Рабочий журнал сохранён.")
        elif command == "/summary":
            period = PERIODS.get(words[1] if len(words) == 2 else "all")
            if period is None or len(words) > 2:
                self.send(chat_id, "Используйте /summary или /summary 30, 90 либо 365.")
                return
            snapshot = self.store.for_chat(chat_id)
            self.send(chat_id, summary(snapshot.records, period) if snapshot else NO_SNAPSHOT)
        else:
            self.send(chat_id, HELP)

    def poll(self):
        offset = 0
        while True:
            try:
                updates = self.telegram.call("getUpdates", offset=offset, timeout=25,
                                             allowed_updates=["message", "widget_query", "callback_query"])
                for update in updates:
                    try:
                        self.handle(update)
                    except TelegramError as error:
                        if error.code not in {400, 403, 404}:
                            raise
                        logging.warning("Сообщение или документ недоступны (%s).", error.code)
                    except sqlite3.Error:
                        logging.error("Хранилище недоступно. Запрос будет повторён.")
                        time.sleep(5)
                        break
                    offset = update["update_id"] + 1
            except TelegramError as error:
                if error.code in {401, 403, 404, 409}:
                    raise SystemExit(f"{error} Проверьте токен, webhook и другие запуски бота.") from None
                logging.warning("%s Повтор подключения.", error)
                time.sleep(max(5, error.retry_after))


def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not re.fullmatch(r"\d+:[A-Za-z0-9_-]+", token):
        raise SystemExit("Укажите токен BotFather в TELEGRAM_BOT_TOKEN.")
    try:
        allowed = {int(value) for value in os.environ.get("BOT_ALLOWED_CHAT_IDS", "").split(",") if value.strip()}
    except ValueError:
        raise SystemExit("BOT_ALLOWED_CHAT_IDS должен содержать числовые ID через запятую.") from None
    try:
        mini_url = mini_app_url(os.environ.get("TELEGRAM_MINI_APP_URL", ""))
        site_url = mini_app_url(os.environ.get("TELEGRAM_SITE_URL", ""), path=SITE_APP_PATH, variable="TELEGRAM_SITE_URL")
    except ValueError as error:
        raise SystemExit(str(error)) from None
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    store = SnapshotStore.from_env()
    store.initialize()
    if not allowed:
        logging.info("Режим настройки. Отправьте /start боту и добавьте ID в BOT_ALLOWED_CHAT_IDS.")
    bot = SchoolBot(Telegram(token), store, allowed, mini_url, site_url=site_url)
    if site_url:
        for chat_id in allowed:
            try:
                bot.set_app_menu(chat_id)
            except TelegramError as error:
                logging.warning("Не удалось обновить меню Telegram (%s). Команда /site доступна.", error.code)
    bot.poll()


if __name__ == "__main__":
    main()
