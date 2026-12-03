import os
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from flask import Flask, abort, jsonify, request


ROOT = Path(__file__).resolve().parent
MAX_PHOTO = 4 * 1024 * 1024
SEED = (
    ("sasha", "Саша", 3, "Комсомольск-на-Амуре", "Школа № 1", "pack", "Рюкзак", "Школьный рюкзак", "Для начальной школы", 3490, 1000),
    ("zhenya", "Женя", 5, "Хабаровск", "Школа № 2", "uniform", "Форма", "Школьная форма", "Размер 38, рост 146 см", 4200, 1450),
    ("lesha", "Лёша", 2, "Комсомольск-на-Амуре", "Школа № 3", "stationery", "Канцелярия", "Набор для рисования", "Альбом и цветные карандаши", 1290, 340),
)
CATEGORIES = {"Рюкзак": "pack", "Форма": "uniform", "Канцелярия": "stationery"}
CITIES = {"Комсомольск-на-Амуре", "Хабаровск"}
METHODS = {"drop": {"Принесу в пункт сбора", "Отправлю посылкой"}, "market": {"Ozon", "Wildberries"}}
STAGES = ("Заявка на помощь принята", "Вещь принята фондом", "Передано в соцзащиту", "Получено семьёй")
SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, grade INTEGER NOT NULL, city TEXT NOT NULL, school TEXT NOT NULL,
    art TEXT NOT NULL, category TEXT NOT NULL, item TEXT NOT NULL, need TEXT NOT NULL,
    total INTEGER NOT NULL, raised INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS family_requests (
    code TEXT PRIMARY KEY, name TEXT NOT NULL, grade INTEGER NOT NULL, city TEXT NOT NULL, category TEXT NOT NULL,
    item TEXT NOT NULL, published_id TEXT REFERENCES cases(id)
);
CREATE TABLE IF NOT EXISTS contributions (
    code TEXT PRIMARY KEY, request_id TEXT NOT NULL UNIQUE, case_id TEXT NOT NULL REFERENCES cases(id),
    kind TEXT NOT NULL, amount INTEGER NOT NULL, method TEXT NOT NULL, stage INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS photo_reports (
    receipt TEXT PRIMARY KEY REFERENCES contributions(code), photo BLOB NOT NULL
);
"""


def create_portal(database=None):
    database = Path(database or os.environ.get("SCHOOL_PORTAL_DB") or ROOT / "instance" / "portal.sqlite3")
    database.parent.mkdir(parents=True, exist_ok=True)
    app = Flask(__name__, static_folder=str(ROOT / "portal"), static_url_path="/portal")
    app.config.update(MAX_CONTENT_LENGTH=MAX_PHOTO + 64 * 1024, TRUSTED_HOSTS=["127.0.0.1", "localhost"])

    @contextmanager
    def connect():
        connection = sqlite3.connect(database, timeout=5)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            with connection:
                yield connection
        finally:
            connection.close()

    with connect() as db:
        db.executescript(SCHEMA)
        db.executemany("INSERT OR IGNORE INTO cases VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", SEED)
        db.execute("""INSERT OR IGNORE INTO family_requests VALUES
                      ('DEMO-024', 'Ребёнок А.', 4, 'Хабаровск', 'Рюкзак', 'Школьный рюкзак', NULL)""")

    def write_data():
        body = request.get_json()
        if not isinstance(body, dict):
            abort(400, "Нужны данные формы.")
        return body

    def message(text, status=200):
        return jsonify(error=text), status

    @app.before_request
    def local_requests():
        origin = request.headers.get("Origin")
        if request.method == "POST" and origin and origin != request.host_url.rstrip("/"):
            return message("Откройте форму на локальном сайте.", 403)

    @app.after_request
    def private_data(response):
        if request.path.startswith("/api/"):
            response.cache_control.no_store = True
        return response

    @app.errorhandler(400)
    @app.errorhandler(404)
    @app.errorhandler(413)
    @app.errorhandler(415)
    def bad_request(error):
        return message(error.description, error.code)

    @app.get("/")
    def home():
        return app.send_static_file("index.html")

    @app.get("/api/cases")
    def cases():
        with connect() as db:
            return jsonify([dict(row) for row in db.execute("SELECT * FROM cases ORDER BY rowid")])

    @app.post("/api/contributions")
    def contribute():
        data = write_data()
        kind, case_id = data.get("kind"), data.get("case_id")
        attempt = data.get("request_id")
        if not isinstance(attempt, str) or not re.fullmatch(r"[a-f0-9-]{36}", attempt):
            return message("Обновите страницу и повторите отправку.", 400)
        if kind == "bank":
            amount, method = data.get("amount"), "СБП · учебный взнос"
            if type(amount) is not int or amount < 1:
                return message("Укажите целую сумму в рублях.", 400)
        elif isinstance(kind, str) and kind in METHODS and isinstance(data.get("method"), str) and data["method"] in METHODS[kind]:
            amount, method = 0, data["method"]
        else:
            return message("Выберите способ помощи из списка.", 400)
        if not isinstance(case_id, str):
            return message("Выберите анкету.", 400)
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            duplicate = db.execute("SELECT * FROM contributions WHERE request_id=?", (attempt,)).fetchone()
            if duplicate:
                if (case_id, kind, amount, method) != tuple(duplicate[key] for key in ("case_id", "kind", "amount", "method")):
                    return message("Эта форма уже сохранена. Откройте новую форму.", 409)
                return jsonify(receipt=duplicate["code"])
            case = db.execute("SELECT total, raised FROM cases WHERE id=?", (case_id,)).fetchone()
            if case is None:
                abort(404, "Анкета не найдена.")
            if amount and amount > case["total"] - case["raised"]:
                return message("Сбор изменился. Вернитесь к анкете и проверьте остаток.", 409)
            if amount:
                db.execute("UPDATE cases SET raised=raised+? WHERE id=?", (amount, case_id))
            code = uuid4().hex[:16].upper()
            db.execute("INSERT INTO contributions VALUES (?, ?, ?, ?, ?, ?, 0)",
                       (code, attempt, case_id, kind, amount, method))
        return jsonify(receipt=code), 201

    @app.get("/api/reports/<code>")
    def report(code):
        with connect() as db:
            row = db.execute("""SELECT c.code, c.kind, c.amount, c.method, c.stage,
                                p.id AS case_id, p.item,
                                EXISTS(SELECT 1 FROM photo_reports r WHERE r.receipt=c.code) AS has_photo
                                FROM contributions c
                                JOIN cases p ON p.id=c.case_id WHERE c.code=?""", (code.upper(),)).fetchone()
        if row is None:
            abort(404, "По этому коду запись не найдена.")
        return jsonify({**dict(row), "stages": STAGES})

    @app.post("/api/family")
    def family():
        data = write_data()
        fields = [data.get(key) for key in ("name", "city", "category", "item")]
        if any(not isinstance(value, str) for value in fields):
            return message("Заполните все поля заявки.", 400)
        name, city, category, item = (value.strip() for value in fields)
        grade = data.get("grade")
        if (not 1 <= len(name) <= 32 or not 1 <= len(item) <= 80 or city not in CITIES
                or category not in CATEGORIES or type(grade) is not int or not 1 <= grade <= 11):
            return message("Проверьте условное имя, класс, город и категорию.", 400)
        code = "F-" + uuid4().hex[:10].upper()
        with connect() as db:
            db.execute("INSERT INTO family_requests VALUES (?, ?, ?, ?, ?, ?, NULL)",
                       (code, name, grade, city, category, item))
        return jsonify(code=code), 201

    @app.get("/api/family/<code>")
    def family_status(code):
        with connect() as db:
            row = db.execute("SELECT code FROM family_requests WHERE code=?", (code.upper(),)).fetchone()
        if row is None:
            abort(404, "Заявка не найдена.")
        return jsonify(code=row["code"])

    @app.post("/api/photo-report")
    def photo_report():
        code = request.form.get("code", "").strip().upper()
        photo = request.files.get("photo")
        payload = photo.stream.read(MAX_PHOTO + 1) if photo else b""
        if len(payload) > MAX_PHOTO:
            return message("Фото должно занимать до 4 МБ.", 413)
        if not (payload.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")) or
                payload.startswith(b"RIFF") and payload[8:12] == b"WEBP"):
            return message("Прикрепите фото в формате JPG, PNG или WebP.", 400)
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT stage FROM contributions WHERE code=?", (code,)).fetchone()
            if row is None or row["stage"] < 2:
                return message("Проверьте код. Фотоотчёт можно добавить после передачи вещи в соцзащиту.", 400)
            db.execute("INSERT INTO photo_reports VALUES (?, ?) ON CONFLICT(receipt) DO NOTHING", (code, payload))
            db.execute("UPDATE contributions SET stage=3 WHERE code=?", (code,))
        return jsonify(receipt=code)

    @app.get("/api/staff")
    def staff():
        with connect() as db:
            applications = db.execute("SELECT * FROM family_requests ORDER BY rowid DESC").fetchall()
            deliveries = db.execute("""SELECT c.code, c.stage, p.item,
                                    EXISTS(SELECT 1 FROM photo_reports r WHERE r.receipt=c.code) AS has_photo
                                    FROM contributions c JOIN cases p ON p.id=c.case_id ORDER BY c.rowid DESC""").fetchall()
        return jsonify(applications=[dict(row) for row in applications], deliveries=[dict(row) for row in deliveries],
                       stages=STAGES)

    @app.post("/api/staff/publish/<code>")
    def publish_case(code):
        data = write_data()
        total = data.get("total")
        if type(total) is not int or not 1 <= total <= 100_000:
            return message("Укажите стоимость от 1 до 100 000 ₽.", 400)
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM family_requests WHERE code=?", (code,)).fetchone()
            if row is None:
                abort(404, "Заявка не найдена.")
            if row["published_id"]:
                return jsonify(case_id=row["published_id"])
            case_id = uuid4().hex[:12]
            db.execute("INSERT INTO cases VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)",
                       (case_id, row["name"], row["grade"], row["city"], "", CATEGORIES[row["category"]],
                        row["category"], row["item"], row["item"], total))
            db.execute("UPDATE family_requests SET published_id=? WHERE code=?", (case_id, code))
        return jsonify(case_id=case_id), 201

    @app.post("/api/staff/advance/<code>")
    def advance(code):
        stage = write_data().get("stage")
        if type(stage) is not int or not 1 <= stage <= 3:
            return message("Выберите следующий этап.", 400)
        with connect() as db:
            result = db.execute("UPDATE contributions SET stage=? WHERE code=? AND stage=?", (stage, code, stage - 1))
            if result.rowcount == 0:
                return message("Статус изменился. Откройте карточку передачи снова.", 409)
        return jsonify(stage=stage)

    return app


if __name__ == "__main__":
    from waitress import serve

    serve(create_portal(), host="127.0.0.1", port=8060, max_request_body_size=MAX_PHOTO + 64 * 1024)
