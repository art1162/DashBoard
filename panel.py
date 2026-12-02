import json
import logging
from html import escape
from pathlib import Path

from data import CHANNELS, aggregate, display_amount, display_date, select_records
from miniapp import app_button
from workflow import EVENT_NAMES, POSITION_ID, STEPS


HTML = Path(__file__).with_name("widgets") / "panel.html"
COVER = HTML.with_name("cover.png")
PREFIX = "aid1:"
PERIODS = {"all": "all", "30": 30, "90": 90, "365": 365}
METRICS = ("Взносы по СБП", "Закупки фонда", "Выдано вещей", "Отправлено отчётов")
TABS = (("Сводка", "s:all"), ("Позиции", "l:0"), ("Команды", "help"))
FILTERS = (("Всё", "s:all"), ("30 дней", "s:30"), ("90 дней", "s:90"), ("Год", "s:365"))
PAGE_SIZE = 4
NO_SOURCE = "Добавьте операции, загрузите CSV или отправьте /demo."
HELP = ("/need N-01 personal 3 Рюкзаки — создать позицию\n"
        "/position N-01 — посмотреть этапы\n"
        "/event N-01 accepted 3 — отметить приём\n"
        "/publish — обновить сводку из рабочего журнала\n"
        "/demo — загрузить учебный набор")


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def clipped(value, limit):
    return value if len(value) <= limit else value[:limit - 1] + "…"


def keyboard(rows):
    return {"inline_keyboard": [[{"text": label, "callback_data": PREFIX + action} for label, action in row]
                                for row in rows]}


def position_state(length, channel, cancelled):
    if cancelled:
        return "Отменена"
    steps = STEPS[channel]
    return "Завершена" if length == len(steps) else EVENT_NAMES[steps[length]].capitalize()


class BotPanel:
    def __init__(self, telegram, store, journal, allowed, send_link, mini_url=None):
        self.telegram = telegram
        self.store = store
        self.journal = journal
        self.allowed = allowed
        self.send_link = send_link
        self.mini_url = mini_url

    def source(self, chat_id):
        snapshot = self.store.for_chat(chat_id)
        if snapshot:
            return snapshot.label, snapshot.records
        records = self.journal.records(chat_id)
        return ("Рабочий журнал", records) if records else ("", [])

    def summary(self, chat_id, period):
        source, records = self.source(chat_id)
        selected = select_records(records, PERIODS[period], set(), set())
        totals, _, _, _ = aggregate(selected)
        return {"view": "summary", "period": period, "source": source, "count": len(selected),
                "values": [display_amount(totals["donation"]), display_amount(totals["purchase"]),
                           str(totals["delivered"]), str(totals["reported"])]}

    def positions(self, chat_id, page):
        latest = self.journal.latest(chat_id)
        last_page = max(0, (len(latest) - 1) // PAGE_SIZE)
        page = min(page, last_page)
        start = page * PAGE_SIZE
        rows = [[code, clipped(category, 24), position_state(count, channel, cancelled), count, len(STEPS[channel])]
                for code, category, channel, count, cancelled in latest[start:start + PAGE_SIZE]]
        return {"view": "positions", "rows": rows, "page": page, "last": last_page}

    def position(self, chat_id, code):
        code, (category, channel, planned, _, cancelled), events = self.journal.status(chat_id, code)
        rows = [[EVENT_NAMES[step].capitalize(), display_date(events[step][0]) if step in events else ""]
                for step in STEPS[channel]]
        return {"view": "position", "code": code, "category": clipped(category, 40), "channel": CHANNELS[channel],
                "plan": planned, "progress": position_state(len(events), channel, cancelled), "rows": rows}

    def view(self, chat_id, action):
        operation, _, value = action.partition(":")
        if operation == "s" and value in PERIODS:
            return self.summary(chat_id, value)
        if operation == "l" and value in {"0", "1", "2"}:
            return self.positions(chat_id, int(value))
        if operation == "p" and POSITION_ID.fullmatch(value):
            return self.position(chat_id, value)
        if action == "help":
            return {"view": "help", "text": HELP}
        raise ValueError("Обновите панель командой /panel.")

    def dashboard(self, chat_id):
        snapshot = self.store.for_chat(chat_id)
        if snapshot:
            return snapshot
        records = self.journal.records(chat_id)
        if records:
            return self.store.save(chat_id, "Рабочий журнал Telegram", records)
        raise ValueError(NO_SOURCE)

    def plain(self, state):
        view = state["view"]
        rows = [TABS]
        if view == "summary":
            if state["source"]:
                label = "Весь период" if state["period"] == "all" else f"Последние {state['period']} дней"
                text = f"Сводка · {label}\n{state['source']} · операций: {state['count']}\n\n" + "\n".join(
                    f"{label}: {value}" for label, value in zip(METRICS, state["values"]))
                rows.extend((FILTERS, [("Ссылка на дашборд", "dash")]))
            else:
                text = NO_SOURCE
        elif view == "positions":
            text = "Последние позиции\n\n" + ("\n".join(
                f"{code} · {category} · {progress}" for code, category, progress, _, _ in state["rows"])
                or "Пока нет позиций. Начните с /need.")
            rows.extend([[(f"Открыть {code}", f"p:{code}")] for code, *_ in state["rows"]])
            page = state["page"]
            pages = [("‹ Назад", f"l:{page - 1}")] if page else []
            if page < state["last"]:
                pages.append(("Дальше ›", f"l:{page + 1}"))
            if pages:
                rows.append(pages)
        elif view == "position":
            text = f"{state['code']} · {state['category']}\n{state['channel']} · {state['plan']} шт.\n\n"
            text += "\n".join(f"{'✓' if day else '○'} {label} {day}" for label, day in state["rows"])
            text += f"\n\n{state['progress']}"
        else:
            text = state["text"]
        markup = keyboard(rows)
        if self.mini_url:
            markup["inline_keyboard"].append([app_button(self.mini_url)])
        return text, markup

    @staticmethod
    def formatted(text):
        title, _, body = text.partition("\n")
        return f"<b>{escape(title)}</b>\n{escape(body)}" if body else escape(title)

    def send_widget(self, chat_id):
        state = self.summary(chat_id, "all")
        text, _ = self.plain(state)
        self.telegram.call("sendWidget", chat_id=chat_id, html=HTML.read_text(encoding="utf-8"), width=360,
                           chat_data=encode(state), allow_queries=True, protect_content=True,
                           caption=text + "\n\nПанель с кнопками — /panel")
        logging.info("Telegram принял HTML-виджет.")

    def send_card(self, chat_id):
        text, markup = self.plain(self.summary(chat_id, "all"))
        if not COVER.is_file():
            self.send_menu(chat_id)
            return
        self.telegram.call("sendPhoto", chat_id=chat_id, photo_file=COVER, caption=self.formatted(text),
                           parse_mode="HTML", reply_markup=markup, protect_content=True)
        logging.info("Telegram принял карточку панели с кнопками.")

    def send_menu(self, chat_id):
        text, markup = self.plain(self.summary(chat_id, "all"))
        self.telegram.call("sendMessage", chat_id=chat_id, text=text, reply_markup=markup, protect_content=True)

    def handle(self, query, native):
        message = query if native else query.get("message", {})
        chat = message.get("chat", {})
        chat_id = chat.get("id")
        data = query.get("data", "")
        permitted = (chat.get("type") == "private" and chat_id in self.allowed
                     and query.get("from", {}).get("id") == chat_id and message.get("message_id"))
        error = None
        snapshot = None
        state = None
        if not permitted:
            error = "Панель доступна в личном чате координатора."
        elif not isinstance(data, str) or not data.startswith(PREFIX):
            error = "Обновите панель командой /panel."
        else:
            try:
                action = data[len(PREFIX):]
                if action == "dash":
                    snapshot = self.dashboard(chat_id)
                else:
                    state = self.view(chat_id, action)
            except ValueError as exc:
                error = str(exc)
        notice = error or ("Ссылка отправлена в этот чат." if snapshot else None)
        if native:
            payload = {"notice": notice} if notice else state
            self.telegram.call("answerWidgetQuery", widget_query_id=query["id"], data=encode(payload))
        else:
            params = {"text": notice} if notice else {}
            self.telegram.call("answerCallbackQuery", callback_query_id=query["id"], **params)
            if state:
                text, markup = self.plain(state)
                if message.get("photo"):
                    if (text, markup) != (message.get("caption"), message.get("reply_markup")):
                        self.telegram.call("editMessageCaption", chat_id=chat_id, message_id=message["message_id"],
                                           caption=self.formatted(text), parse_mode="HTML", reply_markup=markup)
                elif (text, markup) != (message.get("text"), message.get("reply_markup")):
                    self.telegram.call("editMessageText", chat_id=chat_id, message_id=message["message_id"],
                                       text=text, reply_markup=markup)
        if snapshot:
            self.send_link(chat_id, "Дашборд текущего набора.", snapshot.key)
