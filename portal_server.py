import os
import re
import sqlite3
import hmac
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from secrets import compare_digest, token_urlsafe
from time import time
from uuid import uuid4

from flask import Flask, Response, abort, g, jsonify, request
from itsdangerous import BadSignature, URLSafeTimedSerializer
from werkzeug.security import check_password_hash, generate_password_hash

from miniapp import INIT_DATA_TTL, SITE_APP_PATH, authorized_user, signing_key

ROOT = Path(__file__).resolve().parent
MAX_PHOTO = 4 * 1024 * 1024
SESSION_COOKIE = "school_portal_session"
DEMO_COOKIE = "school_portal_demo"
TELEGRAM_COOKIE = "school_portal_telegram"
SESSION_SECONDS = 7 * 24 * 60 * 60
LOGIN_PATTERN = re.compile(r"[a-zа-яё0-9._-]{3,30}")
ROLES = ("donor", "recipient")
SEED = (
    ("sasha", "Саша", 3, "Комсомольск-на-Амуре", "Школа № 1", "pack", "Рюкзак", "Школьный рюкзак", "Для начальной школы", 3490, 1000),
    ("zhenya", "Женя", 5, "Хабаровск", "Школа № 2", "uniform", "Форма", "Школьная форма", "Размер 38, рост 146 см", 4200, 1450),
    ("lesha", "Лёша", 2, "Комсомольск-на-Амуре", "Школа № 3", "stationery", "Канцелярия", "Набор для рисования", "Альбом и цветные карандаши", 1290, 340),
)
DEMO_CASES = {row[0]: row for row in SEED}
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
    id INTEGER PRIMARY KEY, login TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'donor' CHECK(role IN ('donor', 'recipient'))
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
CREATE TABLE IF NOT EXISTS account_applications (
    code TEXT PRIMARY KEY REFERENCES family_requests(code), user_id INTEGER NOT NULL REFERENCES accounts(id)
);
CREATE TABLE IF NOT EXISTS demo_accounts (
    scope_hash TEXT NOT NULL, role TEXT NOT NULL, user_id INTEGER NOT NULL UNIQUE REFERENCES accounts(id),
    PRIMARY KEY (scope_hash, role)
);
"""


def create_portal(database=None, *, telegram_host=None, telegram_key=None, telegram_users=()):
    telegram_mode = telegram_host is not None
    if telegram_mode and (not telegram_key or len(telegram_key) != 32 or not telegram_users):
        raise ValueError("Для сайта в Telegram нужен ключ и список разрешённых чатов.")
    if telegram_mode:
        database = ROOT / "instance" / "telegram-portal-demo.sqlite3" if database is None else Path(database)
        local_database = Path(os.environ.get("SCHOOL_PORTAL_DB") or ROOT / "instance" / "portal.sqlite3")
        if database.resolve() == local_database.resolve():
            raise ValueError("Для сайта в Telegram требуется отдельная учебная база.")
    else:
        database = Path(database or os.environ.get("SCHOOL_PORTAL_DB") or ROOT / "instance" / "portal.sqlite3")
    database.parent.mkdir(parents=True, exist_ok=True)
    app = Flask(__name__, static_folder=str(ROOT / "portal"), static_url_path="/portal")
    hosts = [telegram_host] if telegram_mode else ["127.0.0.1", "localhost"]
    app.config.update(MAX_CONTENT_LENGTH=MAX_PHOTO + 64 * 1024, TRUSTED_HOSTS=hosts)
    telegram_sessions = URLSafeTimedSerializer(telegram_key, salt="school-portal-launch") if telegram_mode else None
    unused_password_hash = generate_password_hash(token_urlsafe())
    operator_token = os.environ.get("SCHOOL_PORTAL_OPERATOR_TOKEN", "")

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
        db.execute("BEGIN IMMEDIATE")
        if "role" not in {row["name"] for row in db.execute("PRAGMA table_info(accounts)")}:
            db.execute("ALTER TABLE accounts ADD COLUMN role TEXT NOT NULL DEFAULT 'donor' CHECK(role IN ('donor', 'recipient'))")
        db.executemany("INSERT OR IGNORE INTO cases VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", SEED)

    def write_data():
        body = request.get_json()
        if not isinstance(body, dict):
            abort(400, "Нужны данные формы.")
        return body

    def message(text, status=200):
        return jsonify(error=text), status

    def cookie_hash(name):
        token = request.cookies.get(name, "")
        if re.fullmatch(r"[a-zA-Z0-9_-]{43}", token):
            return sha256(token.encode("ascii")).hexdigest()

    def cookie_options():
        return {"httponly": True, "samesite": "None" if telegram_mode else "Lax",
                "secure": request.is_secure or telegram_mode, "partitioned": telegram_mode}

    def current_account(db):
        digest = cookie_hash(SESSION_COOKIE)
        if digest is not None:
            return db.execute("""SELECT a.id, a.login, a.role, d.scope_hash FROM account_sessions s
                                 JOIN accounts a ON a.id=s.user_id LEFT JOIN demo_accounts d ON d.user_id=a.id
                                 WHERE s.token_hash=? AND s.expires>? AND (?=0 OR d.scope_hash=?)""",
                              (digest, int(time()), telegram_mode, g.get("telegram_scope"))).fetchone()

    def public_user(user):
        if user is not None:
            demo = user["scope_hash"] is not None
            return {"login": None if demo else user["login"], "role": user["role"], "demo": demo}

    def start_session(db, user, status):
        token = token_urlsafe(32)
        now = int(time())
        db.execute("DELETE FROM account_sessions WHERE token_hash=? OR expires<=?", (cookie_hash(SESSION_COOKIE), now))
        db.execute("INSERT INTO account_sessions VALUES (?, ?, ?)",
                   (sha256(token.encode("ascii")).hexdigest(), user["id"], now + SESSION_SECONDS))
        response = jsonify(user=public_user(user))
        response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_SECONDS, **cookie_options())
        return response, status

    def credentials(data):
        login = data.get("login")
        password = data.get("password")
        login = login.strip().casefold() if isinstance(login, str) else ""
        if not LOGIN_PATTERN.fullmatch(login) or not isinstance(password, str) or not 1 <= len(password) <= 128:
            abort(400, "Проверьте логин и пароль.")
        return login, password

    def require_role(db, role=None):
        user = current_account(db)
        if user is None:
            abort(401, "Войдите в аккаунт, чтобы продолжить.")
        if role and user["role"] != role:
            abort(403, "Этот раздел доступен для другой роли.")
        return user

    def photo_type(payload):
        if payload.startswith(b"\xff\xd8\xff"):
            return "image/jpeg"
        if payload.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        if payload.startswith(b"RIFF") and payload[8:12] == b"WEBP":
            return "image/webp"

    def recipient_deliveries(db, user, code=None):
        return db.execute("""
            SELECT c.code, c.stage, p.item,
                   EXISTS(SELECT 1 FROM photo_reports r WHERE r.receipt=c.code) AS has_photo
            FROM contributions c JOIN cases p ON p.id=c.case_id
            WHERE c.stage>=2 AND (? IS NULL OR c.code=?) AND (
                EXISTS(SELECT 1 FROM family_requests f JOIN account_applications a ON a.code=f.code
                       WHERE f.published_id=c.case_id AND a.user_id=?)
                OR EXISTS(SELECT 1 FROM account_contributions a JOIN demo_accounts d ON d.user_id=a.user_id
                          WHERE a.receipt=c.code AND d.scope_hash=?)
            ) ORDER BY c.rowid DESC LIMIT 20
        """, (code, code, user["id"], user["scope_hash"])).fetchall()

    def demo_cases(db, donor_id):
        sample_additions = dict(db.execute("""
            SELECT c.case_id, SUM(c.amount) FROM account_contributions a
            JOIN contributions c ON c.code=a.receipt WHERE a.user_id=? GROUP BY c.case_id
        """, (donor_id,)))
        return {key: (row[-2], row[-1] + sample_additions.get(key, 0)) for key, row in DEMO_CASES.items()}

    @app.before_request
    def local_requests():
        origin = request.headers.get("Origin")
        foreign_origin = origin and origin != request.host_url.rstrip("/")
        cross_site = request.headers.get("Sec-Fetch-Site") == "cross-site"
        if request.method == "POST" and (foreign_origin or cross_site):
            return message("Откройте форму на сайте.", 403)
        if telegram_mode and request.path.startswith("/api/"):
            if request.path.startswith("/api/staff") or request.endpoint in {"login_account", "register"}:
                abort(404, "Раздел недоступен в демоверсии Telegram.")
            if request.endpoint != "telegram_launch":
                try:
                    launch_cookie = request.cookies.get(TELEGRAM_COOKIE, "")
                    g.telegram_scope = telegram_sessions.loads(launch_cookie, max_age=INIT_DATA_TTL)
                except BadSignature:
                    abort(401, "Откройте сайт заново кнопкой в личном чате с ботом.")
        if request.path.startswith("/api/staff"):
            expected = f"Bearer {operator_token}".encode()
            candidate = request.headers.get("Authorization", "").encode()
            if not operator_token or not compare_digest(candidate, expected):
                abort(403, "Доступно оператору сайта.")

    @app.after_request
    def private_data(response):
        if request.path.startswith("/api/"):
            response.cache_control.no_store = True
        return response

    @app.errorhandler(400)
    @app.errorhandler(401)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(413)
    @app.errorhandler(415)
    def bad_request(error):
        return message(error.description, error.code)

    @app.get("/")
    def home():
        if telegram_mode:
            abort(404, "Откройте сайт кнопкой в Telegram.")
        return app.send_static_file("index.html")

    @app.get(SITE_APP_PATH)
    def telegram_home():
        if not telegram_mode:
            abort(404)
        return app.send_static_file("index.html")

    @app.post("/api/telegram/launch")
    def telegram_launch():
        if not telegram_mode:
            abort(404)
        try:
            user = authorized_user(write_data().get("init_data"), telegram_key)
        except ValueError:
            return message("Telegram не подтвердил запуск. Откройте сайт из личного чата с ботом.", 401)
        if user not in telegram_users:
            return message("Этот чат не входит в список доступа к демоверсии сайта.", 403)
        scope = hmac.digest(telegram_key, f"school-portal-demo:{user}".encode(), "sha256").hex()
        response = jsonify(ready=True)
        response.set_cookie(TELEGRAM_COOKIE, telegram_sessions.dumps(scope), max_age=INIT_DATA_TTL, **cookie_options())
        return response

    @app.get("/api/auth/session")
    def session_status():
        with connect() as db:
            return jsonify(user=public_user(current_account(db)))

    @app.post("/api/auth/register")
    def register():
        data = write_data()
        login, password = credentials(data)
        role = data.get("role")
        if role not in ROLES:
            return message("Выберите роль аккаунта.", 400)
        if len(password) < 10:
            return message("Используйте пароль от 10 символов.", 400)
        password_hash = generate_password_hash(password)
        with connect() as db:
            result = db.execute("INSERT INTO accounts (login, password_hash, role) VALUES (?, ?, ?) ON CONFLICT(login) DO NOTHING",
                                (login, password_hash, role))
            if result.rowcount == 0:
                return message("Этот логин уже занят.", 409)
            return start_session(db, {"login": login, "id": result.lastrowid, "role": role, "scope_hash": None}, 201)

    @app.post("/api/auth/login")
    def login_account():
        login, password = credentials(write_data())
        with connect() as db:
            user = db.execute("""SELECT id, login, password_hash, role, NULL AS scope_hash FROM accounts a
                                 WHERE login=? AND NOT EXISTS(SELECT 1 FROM demo_accounts d WHERE d.user_id=a.id)""",
                              (login,)).fetchone()
            password_hash = user["password_hash"] if user else unused_password_hash
            if not check_password_hash(password_hash, password) or user is None:
                return message("Неверный логин или пароль.", 401)
            return start_session(db, user, 200)

    @app.post("/api/auth/demo")
    def demo_login():
        role = write_data().get("role")
        if role not in ROLES:
            return message("Выберите роль демо-аккаунта.", 400)
        scope = g.get("telegram_scope") if telegram_mode else cookie_hash(DEMO_COOKIE)
        new_token = token_urlsafe(32) if scope is None else None
        if new_token:
            scope = sha256(new_token.encode("ascii")).hexdigest()
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            accounts = dict(db.execute("SELECT role, user_id FROM demo_accounts WHERE scope_hash=?", (scope,)))
            if not accounts:
                for demo_role in ROLES:
                    result = db.execute("INSERT INTO accounts (login, password_hash, role) VALUES (?, ?, ?)",
                                        (f"demo-{demo_role}-{uuid4().hex}", unused_password_hash, demo_role))
                    accounts[demo_role] = result.lastrowid
                    db.execute("INSERT INTO demo_accounts VALUES (?, ?, ?)", (scope, demo_role, result.lastrowid))
                receipt = uuid4().hex[:16].upper()
                db.execute("INSERT INTO contributions VALUES (?, ?, 'sasha', 'drop', 0, 'Пункт сбора', 2)",
                           (receipt, str(uuid4())))
                db.execute("INSERT INTO account_contributions VALUES (?, ?)", (accounts["donor"], receipt))
            response, status = start_session(db, {"id": accounts[role], "role": role, "scope_hash": scope}, 200)
            if not telegram_mode:
                response.set_cookie(DEMO_COOKIE, new_token or request.cookies[DEMO_COOKIE], max_age=SESSION_SECONDS,
                                    **cookie_options())
            return response, status

    @app.post("/api/auth/logout")
    def logout():
        write_data()
        with connect() as db:
            db.execute("DELETE FROM account_sessions WHERE token_hash=?", (cookie_hash(SESSION_COOKIE),))
        response = jsonify(user=None)
        response.delete_cookie(SESSION_COOKIE, **cookie_options())
        return response

    @app.get("/api/account")
    def account():
        with connect() as db:
            user = require_role(db)
            data = public_user(user)
            if user["role"] == "recipient":
                applications = db.execute("""
                    SELECT f.code, f.item, f.published_id FROM family_requests f
                    JOIN account_applications a ON a.code=f.code WHERE a.user_id=?
                    ORDER BY f.rowid DESC LIMIT 20
                """, (user["id"],)).fetchall()
                deliveries = recipient_deliveries(db, user)
                return jsonify(user=data, applications=[dict(row) for row in applications],
                               deliveries=[dict(row) for row in deliveries])
            contributions = db.execute("""
                SELECT c.code, c.kind, c.amount, c.stage, p.item FROM account_contributions a
                JOIN contributions c ON c.code=a.receipt JOIN cases p ON p.id=c.case_id
                WHERE a.user_id=? ORDER BY c.rowid DESC LIMIT 20
            """, (user["id"],)).fetchall()
            return jsonify(user=data, history=[dict(row) for row in contributions], stages=STAGES)

    @app.get("/api/cases")
    def cases():
        with connect() as db:
            user = require_role(db, "donor")
            if user["scope_hash"] is not None:
                columns = "id name grade city school art category item need total raised".split()
                totals = demo_cases(db, user["id"])
                return jsonify([dict(zip(columns, (*row[:-2], *totals[key]))) for key, row in DEMO_CASES.items()])
            rows = db.execute("SELECT * FROM cases ORDER BY rowid").fetchall()
            return jsonify([dict(row) for row in rows])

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
            user = require_role(db, "donor")
            user_id = user["id"]
            duplicate = db.execute("SELECT * FROM contributions WHERE request_id=?", (attempt,)).fetchone()
            if duplicate:
                owner = db.execute("SELECT user_id FROM account_contributions WHERE receipt=?",
                                   (duplicate["code"],)).fetchone()
                if (user_id != (owner["user_id"] if owner else None)
                        or (case_id, kind, amount, method) != tuple(duplicate[key] for key in ("case_id", "kind", "amount", "method"))):
                    return message("Эта форма уже сохранена. Откройте новую форму.", 409)
                return jsonify(receipt=duplicate["code"])
            demo = user["scope_hash"] is not None
            case = (demo_cases(db, user_id).get(case_id) if demo else
                    db.execute("SELECT total, raised FROM cases WHERE id=?", (case_id,)).fetchone())
            if case is None:
                abort(404, "Анкета не найдена.")
            total, raised = case
            if amount and amount > total - raised:
                return message("Сбор изменился. Вернитесь к анкете и проверьте остаток.", 409)
            if amount and not demo:
                db.execute("UPDATE cases SET raised=raised+? WHERE id=?", (amount, case_id))
            code = uuid4().hex[:16].upper()
            stage = 2 if kind == "drop" and demo else 0
            db.execute("INSERT INTO contributions VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (code, attempt, case_id, kind, amount, method, stage))
            db.execute("INSERT INTO account_contributions (user_id, receipt) VALUES (?, ?)", (user_id, code))
        return jsonify(receipt=code), 201

    @app.get("/api/reports/<code>")
    def report(code):
        with connect() as db:
            user = require_role(db, "donor")
            row = db.execute("""SELECT c.code, c.kind, c.amount, c.method, c.stage,
                                p.id AS case_id, p.item,
                                EXISTS(SELECT 1 FROM photo_reports r WHERE r.receipt=c.code) AS has_photo
                                FROM contributions c
                                JOIN cases p ON p.id=c.case_id
                                JOIN account_contributions a ON a.receipt=c.code AND a.user_id=?
                                WHERE c.code=?""", (user["id"], code.upper())).fetchone()
        if row is None:
            abort(404, "По этому коду запись не найдена.")
        return jsonify({**dict(row), "stages": STAGES})

    @app.get("/api/reports/<code>/photo")
    def report_photo(code):
        with connect() as db:
            user = require_role(db, "donor")
            row = db.execute("""SELECT r.photo FROM photo_reports r
                                JOIN account_contributions a ON a.receipt=r.receipt AND a.user_id=?
                                WHERE r.receipt=?""", (user["id"], code.upper())).fetchone()
        if row is None:
            abort(404, "Фотоотчёт не найден.")
        return Response(row["photo"], mimetype=photo_type(row["photo"]),
                        headers={"X-Content-Type-Options": "nosniff"})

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
            user = require_role(db, "recipient")
            db.execute("INSERT INTO family_requests VALUES (?, ?, ?, ?, ?, ?, NULL)",
                       (code, name, grade, city, category, item))
            db.execute("INSERT INTO account_applications VALUES (?, ?)", (code, user["id"]))
        return jsonify(code=code), 201

    @app.get("/api/family/<code>")
    def family_status(code):
        with connect() as db:
            user = require_role(db, "recipient")
            row = db.execute("SELECT code FROM account_applications WHERE code=? AND user_id=?",
                             (code.upper(), user["id"])).fetchone()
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
        if photo_type(payload) is None:
            return message("Прикрепите фото в формате JPG, PNG или WebP.", 400)
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            user = require_role(db, "recipient")
            if not recipient_deliveries(db, user, code):
                return message("В вашем кабинете нет готовой к отчёту передачи с этим кодом.", 404)
            db.execute("INSERT INTO photo_reports VALUES (?, ?) ON CONFLICT(receipt) DO NOTHING", (code, payload))
            db.execute("UPDATE contributions SET stage=3 WHERE code=?", (code,))
        return jsonify(receipt=code)

    @app.get("/api/photo-report/<code>")
    def photo_status(code):
        with connect() as db:
            user = require_role(db, "recipient")
            deliveries = recipient_deliveries(db, user, code.upper())
            if not deliveries or not deliveries[0]["has_photo"]:
                abort(404, "Фотоотчёт не найден.")
            return jsonify(receipt=deliveries[0]["code"])

    @app.get("/api/staff")
    def staff():
        with connect() as db:
            applications = db.execute("""SELECT f.* FROM family_requests f
                                        WHERE NOT EXISTS(SELECT 1 FROM account_applications a
                                            JOIN demo_accounts d ON d.user_id=a.user_id WHERE a.code=f.code)
                                        ORDER BY f.rowid DESC""").fetchall()
            deliveries = db.execute("""SELECT c.code, c.stage, p.item,
                                    EXISTS(SELECT 1 FROM photo_reports r WHERE r.receipt=c.code) AS has_photo
                                    FROM contributions c JOIN cases p ON p.id=c.case_id
                                    WHERE NOT EXISTS(SELECT 1 FROM account_contributions a
                                        JOIN demo_accounts d ON d.user_id=a.user_id WHERE a.receipt=c.code)
                                    ORDER BY c.rowid DESC""").fetchall()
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
            row = db.execute("""SELECT * FROM family_requests WHERE code=? AND NOT EXISTS(
                                SELECT 1 FROM account_applications a JOIN demo_accounts d ON d.user_id=a.user_id
                                WHERE a.code=family_requests.code)""", (code,)).fetchone()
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
            result = db.execute("""UPDATE contributions SET stage=? WHERE code=? AND stage=? AND NOT EXISTS(
                                SELECT 1 FROM account_contributions a JOIN demo_accounts d ON d.user_id=a.user_id
                                WHERE a.receipt=contributions.code)""", (stage, code, stage - 1))
            if result.rowcount == 0:
                return message("Статус изменился. Откройте карточку передачи снова.", 409)
        return jsonify(stage=stage)

    return app


def main():
    from waitress import serve

    telegram_host = os.environ.get("SCHOOL_PORTAL_TELEGRAM_HOST", "").strip()
    options = {"host": "127.0.0.1", "port": 8060, "max_request_body_size": MAX_PHOTO + 64 * 1024}
    if telegram_host:
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        key_hex = os.environ.get("TELEGRAM_WEBAPP_HMAC_KEY", "").strip()
        try:
            key = bytes.fromhex(key_hex) if key_hex else signing_key(token) if token else None
            users = {int(value) for value in os.environ.get("BOT_ALLOWED_CHAT_IDS", "").split(",") if value.strip()}
            app = create_portal(telegram_host=telegram_host, telegram_key=key, telegram_users=users)
        except ValueError as error:
            raise SystemExit(str(error)) from None
        options.update(port=8061, trusted_proxy="127.0.0.1", trusted_proxy_headers={"x-forwarded-proto"})
    else:
        app = create_portal()
    serve(app, **options)


if __name__ == "__main__":
    main()
