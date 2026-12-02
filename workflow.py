import re
from datetime import date
from sqlite3 import Row

from data import CHANNELS, ITEM_EVENTS, MAX_ROWS, MONEY_EVENTS, parse_row


EVENT_NAMES = {
    "accepted": "приём вещей",
    "donation": "подтверждение взноса",
    "purchase": "закупка",
    "delivered": "выдача",
    "reported": "отправка отчёта",
}
STEPS = {
    "personal": ("accepted", "delivered", "reported"),
    "marketplace": ("accepted", "delivered", "reported"),
    "sbp": ("donation", "purchase", "delivered", "reported"),
}
POSITION_ID = re.compile(r"[A-Z0-9][A-Z0-9_-]{0,31}")


class AidJournal:
    def __init__(self, store):
        self.store = store

    def register(self, chat_id, position_id, channel, planned, category):
        position_id = position_id.upper()
        if not POSITION_ID.fullmatch(position_id):
            raise ValueError("Код позиции — до 32 латинских букв, цифр, дефисов или подчёркиваний.")
        if channel not in CHANNELS:
            raise ValueError("Выберите канал personal, marketplace или sbp.")
        if not re.fullmatch(r"[0-9]{1,5}", planned) or not 1 <= int(planned) <= 10_000:
            raise ValueError("Плановое количество должно быть от 1 до 10 000.")
        if not 1 <= len(category) <= 80:
            raise ValueError("Укажите название категории длиной до 80 символов.")
        with self.store.connect() as db:
            db.execute("""
                INSERT INTO aid_position (chat_id, position_id, category, channel, planned, registered)
                VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(chat_id, position_id) DO NOTHING
            """, (chat_id, position_id, category, channel, int(planned), date.today().isoformat()))
            existing = self.position(db, chat_id, position_id)
            if existing[:3] != (category, channel, int(planned)):
                raise ValueError("Код уже используется. Введите другой код или проверьте /position.")
        return position_id

    def position(self, db, chat_id, position_id):
        return db.execute("""
            SELECT p.category, p.channel, p.planned, p.registered, c.date
            FROM aid_position AS p LEFT JOIN aid_cancelled AS c USING (chat_id, position_id)
            WHERE p.chat_id = ? AND p.position_id = ?
        """, (chat_id, position_id)).fetchone()

    def events(self, db, chat_id, position_id):
        rows = db.execute("""
            SELECT event, date, cents, quantity FROM aid_event
            WHERE chat_id = ? AND position_id = ?
        """, (chat_id, position_id))
        return {event: (day, cents, quantity) for event, day, cents, quantity in rows}

    def record(self, chat_id, position_id, event, value, day):
        position_id = position_id.upper()
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            position = self.position(db, chat_id, position_id)
            if position is None:
                raise ValueError("Позиция не найдена. Зарегистрируйте её командой /need.")
            category, channel, planned, registered, cancelled = position
            if cancelled:
                raise ValueError("Позиция закрыта без выполнения. Для новой попытки используйте новый код.")
            steps = STEPS[channel]
            if event not in steps:
                raise ValueError(f"Для этой позиции доступны шаги: {', '.join(steps)}.")
            record = parse_row({"date": day, "position_id": position_id, "category": category,
                                "channel": channel, "event": event,
                                "amount": value if event in MONEY_EVENTS else "0",
                                "quantity": value if event in ITEM_EVENTS else "0"})
            events = self.events(db, chat_id, position_id)
            values = (day, record["cents"], record["quantity"])
            if event in events:
                if events[event] == values:
                    return position_id
                raise ValueError("Этот этап уже отмечен. Посмотрите запись командой /position.")
            expected = steps[len(events)]
            if event != expected:
                raise ValueError(f"Сначала отметьте этап «{EVENT_NAMES[expected]}» ({expected}).")
            if day > date.today().isoformat() or day < max((registered, *(item[0] for item in events.values()))):
                raise ValueError("Дата должна быть от даты регистрации или предыдущего этапа до сегодняшнего дня.")
            if event in ITEM_EVENTS and record["quantity"] != planned:
                raise ValueError(f"По этой позиции запланировано {planned} шт. Укажите это количество.")
            count, = db.execute("SELECT COUNT(*) FROM aid_event WHERE chat_id = ?", (chat_id,)).fetchone()
            if count >= MAX_ROWS:
                raise ValueError("Достигнут предел рабочего журнала в 10 000 операций.")
            db.execute("INSERT INTO aid_event VALUES (?, ?, ?, ?, ?, ?)",
                       (chat_id, position_id, event, *values))
        return position_id

    def cancel(self, chat_id, position_id):
        position_id = position_id.upper()
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if self.position(db, chat_id, position_id) is None:
                raise ValueError("Позиция не найдена.")
            if self.events(db, chat_id, position_id):
                raise ValueError("По позиции уже отражены операции. Закрыть её как невыполненную нельзя.")
            db.execute("""
                INSERT INTO aid_cancelled VALUES (?, ?, ?)
                ON CONFLICT(chat_id, position_id) DO NOTHING
            """, (chat_id, position_id, date.today().isoformat()))
        return position_id

    def status(self, chat_id, position_id):
        position_id = position_id.upper()
        with self.store.connect() as db:
            position = self.position(db, chat_id, position_id)
            if position is None:
                raise ValueError("Позиция не найдена.")
            events = self.events(db, chat_id, position_id)
        return position_id, position, events

    def latest(self, chat_id):
        with self.store.connect() as db:
            return db.execute("""
                SELECT p.position_id, p.category, p.channel, COUNT(e.event), c.date
                FROM aid_position AS p LEFT JOIN aid_event AS e USING (chat_id, position_id)
                LEFT JOIN aid_cancelled AS c ON c.chat_id = p.chat_id AND c.position_id = p.position_id
                WHERE p.chat_id = ? GROUP BY p.position_id ORDER BY p.rowid DESC LIMIT 10
            """, (chat_id,)).fetchall()

    def records(self, chat_id):
        with self.store.connect() as db:
            db.row_factory = Row
            rows = db.execute("""
                SELECT e.date, e.position_id, p.category, p.channel, e.event, e.cents, e.quantity
                FROM aid_event AS e JOIN aid_position AS p USING (chat_id, position_id)
                WHERE e.chat_id = ? ORDER BY e.date, e.rowid
            """, (chat_id,))
            return [dict(row) for row in rows]
