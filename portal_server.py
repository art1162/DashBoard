import os
import re
import sqlite3
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe
from time import time
from uuid import uuid4

from flask import Flask, abort, jsonify, request
from werkzeug.security import check_password_hash, generate_password_hash


ROOT = Path(__file__).resolve().parent
MAX_PHOTO = 4 * 1024 * 1024
SESSION_COOKIE = "school_portal_session"
SESSION_SECONDS = 7 * 24 * 60 * 60
LOGIN_PATTERN = re.compile(r"[a-zа-яё0-9._-]{3,30}")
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
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY, login TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS account_sessions (
    token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS account_contributions (
    user_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    receipt TEXT NOT NULL UNIQUE REFERENCES contributions(code) ON DELETE CASCADE,
    PRIMARY KEY (user_id, receipt)
);
"""


def create_portal(database=None):
    database = Path(database or os.environ.get("SCHOOL_PORTAL_DB") or ROOT / "instance" / "portal.sqlite3")
    database.parent.mkdir(parents=True, exist_ok=True)
    app = Flask(__name__, static_folder=str(ROOT / "portal"), static_url_path="/portal")
    app.config.update(MAX_CONTENT_LENGTH=MAX_PHOTO + 64 * 1024, TRUSTED_HOSTS=["127.0.0.1", "localhost"])
    unused_password_hash = generate_password_hash(token_urlsafe())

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

    def session_hash():
        token = request.cookies.get(SESSION_COOKIE, "")
        if re.fullmatch(r"[a-zA-Z0-9_-]{43}", token):
            return sha256(token.encode("ascii")).hexdigest()

    def current_account(db):
        digest = session_hash()
        if digest is not None:
            return db.execute("""SELECT a.id, a.login FROM account_sessions s
                                 JOIN accounts a ON a.id=s.user_id
                                 WHERE s.token_hash=? AND s.expires>?""", (digest, int(time()))).fetchone()

    def start_session(db, user, status):
        token = token_urlsafe(32)
        now = int(time())
        db.execute("DELETE FROM account_sessions WHERE token_hash=? OR expires<=?", (session_hash(), now))
        db.execute("INSERT INTO account_sessions VALUES (?, ?, ?)",
                   (sha256(token.encode("ascii")).hexdigest(), user["id"], now + SESSION_SECONDS))
        response = jsonify(user={"login": user["login"]})
        response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_SECONDS, httponly=True,
                            samesite="Lax", secure=request.is_secure)
        return response, status

    def credentials():
        data = write_data()
        login = data.get("login")
        password = data.get("password")
        login = login.strip().casefold() if isinstance(login, str) else ""
        if not LOGIN_PATTERN.fullmatch(login) or not isinstance(password, str) or not 1 <= len(password) <= 128:
            abort(400, "Проверьте логин и пароль.")
        return login, password

    @app.before_request
    def local_requests():
        origin = request.headers.get("Origin")
        foreign_origin = origin and origin != request.host_url.rstrip("/")
        cross_site = request.headers.get("Sec-Fetch-Site") == "cross-site"
        if request.method == "POST" and (foreign_origin or cross_site):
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

    @app.get("/api/auth/session")
    def session_status():
        with connect() as db:
            user = current_account(db)
            return jsonify(user={"login": user["login"]} if user else None)

    @app.post("/api/auth/register")
    def register():
        login, password = credentials()
        if len(password) < 10:
            return message("Используйте пароль от 10 символов.", 400)
        password_hash = generate_password_hash(password)
        with connect() as db:
            result = db.execute("INSERT INTO accounts (login, password_hash) VALUES (?, ?) ON CONFLICT(login) DO NOTHING",
                                (login, password_hash))
            if result.rowcount == 0:
                return message("Этот логин уже занят.", 409)
            return start_session(db, {"login": login, "id": result.lastrowid}, 201)

    @app.post("/api/auth/login")
    def login_account():
        login, password = credentials()
        with connect() as db:
            user = db.execute("SELECT id, login, password_hash FROM accounts WHERE login=?", (login,)).fetchone()
            password_hash = user["password_hash"] if user else unused_password_hash
            if not check_password_hash(password_hash, password) or user is None:
                return message("Неверный логин или пароль.", 401)
            return start_session(db, user, 200)

    @app.post("/api/auth/logout")
    def logout():
        write_data()
        with connect() as db:
            db.execute("DELETE FROM account_sessions WHERE token_hash=?", (session_hash(),))
        response = jsonify(user=None)
        response.delete_cookie(SESSION_COOKIE, httponly=True, samesite="Lax", secure=request.is_secure)
        return response

    @app.get("/api/account")
    def account():
        with connect() as db:
            user = current_account(db)
            if user is None:
                return message("Войдите, чтобы открыть личный кабинет.", 401)
            contributions = db.execute("""
                SELECT c.code, c.kind, c.amount, c.stage, p.item FROM account_contributions a
                JOIN contributions c ON c.code=a.receipt JOIN cases p ON p.id=c.case_id
                WHERE a.user_id=? ORDER BY c.rowid DESC LIMIT 20
            """, (user["id"],)).fetchall()
            return jsonify(user={"login": user["login"]}, history=[dict(row) for row in contributions], stages=STAGES)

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
            user = current_account(db)
            user_id = user["id"] if user else None
            duplicate = db.execute("SELECT * FROM contributions WHERE request_id=?", (attempt,)).fetchone()
            if duplicate:
                owner = db.execute("SELECT user_id FROM account_contributions WHERE receipt=?",
                                   (duplicate["code"],)).fetchone()
                if (user_id != (owner["user_id"] if owner else None)
                        or (case_id, kind, amount, method) != tuple(duplicate[key] for key in ("case_id", "kind", "amount", "method"))):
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
            if user_id is not None:
                db.execute("INSERT INTO account_contributions (user_id, receipt) VALUES (?, ?)", (user_id, code))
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
