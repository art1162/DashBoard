import io
import hmac
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from secrets import token_urlsafe
from time import time
from unittest.mock import patch
from urllib.parse import urlencode
from uuid import uuid4

from miniapp import signing_key
from portal_server import ROOT, SESSION_COOKIE, create_portal
from werkzeug.security import check_password_hash, generate_password_hash


class PortalTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / "portal.sqlite3"
        self.operator_token = token_urlsafe(24)
        with patch.dict("os.environ", {"SCHOOL_PORTAL_OPERATOR_TOKEN": self.operator_token}):
            self.client = create_portal(self.db).test_client()
        self.operator = {"Authorization": f"Bearer {self.operator_token}"}

    def register(self, client, login, role="donor"):
        response = client.post("/api/auth/register", json={
            "login": login, "password": token_urlsafe(16), "role": role,
        })
        self.assertEqual(response.status_code, 201)
        return client

    def test_telegram_demo_requires_signed_launch_and_keeps_each_chat_separate(self):
        key = signing_key("123:unit-test")
        host = "school.example"
        demo = create_portal(self.db.with_name("telegram.sqlite3"), telegram_host=host,
                             telegram_key=key, telegram_users={101, 202})
        base = f"https://{host}"
        client = demo.test_client()

        def launch(bot_client, telegram_id, digest_key=key):
            payload = {"auth_date": str(int(time())), "user": json.dumps({"id": telegram_id})}
            signature = hmac.digest(digest_key, "\n".join(f"{k}={v}" for k, v in sorted(payload.items())).encode(), "sha256")
            return bot_client.post("/api/telegram/launch", base_url=base,
                                   json={"init_data": urlencode(dict(payload, hash=signature.hex()))})

        with client.get("/telegram-site", base_url=base) as response:
            self.assertEqual(response.status_code, 200)
        self.assertEqual(client.post("/api/auth/demo", base_url=base, json={"role": "donor"}).status_code, 401)
        self.assertEqual(launch(client, 101, b"wrong key").status_code, 401)
        self.assertEqual(launch(client, 999).status_code, 403)
        signed = launch(client, 101)
        self.assertEqual(signed.status_code, 200)
        self.assertIn("Partitioned", signed.headers["Set-Cookie"])
        self.assertEqual(client.post("/api/auth/register", base_url=base, json={}).status_code, 404)
        self.assertEqual(client.post("/api/auth/demo", base_url=base, json={"role": "donor"}).status_code, 200)
        receipt = client.get("/api/account", base_url=base).get_json()["history"][0]["code"]
        self.assertEqual(launch(client, 202).status_code, 200)
        self.assertEqual(client.get("/api/account", base_url=base).status_code, 401)
        client.post("/api/auth/demo", base_url=base, json={"role": "donor"})
        self.assertEqual(client.get(f"/api/reports/{receipt}", base_url=base).status_code, 404)
        self.assertEqual(self.client.get("/telegram-site").status_code, 404)

    def test_demo_contribution_is_persistent_and_counted_only_once(self):
        self.register(self.client, "test.donor")
        payload = {"kind": "bank", "case_id": "sasha", "amount": 500, "request_id": str(uuid4())}
        first = self.client.post("/api/contributions", json=payload)
        self.assertEqual(first.status_code, 201)
        receipt = first.get_json()["receipt"]
        replay = self.client.post("/api/contributions", json=payload)
        self.assertEqual(replay.get_json()["receipt"], receipt)

        reopened = create_portal(self.db).test_client()
        reopened.set_cookie(SESSION_COOKIE, self.client.get_cookie(SESSION_COOKIE).value)
        case = reopened.get("/api/cases").get_json()[0]
        self.assertEqual(case["raised"], 1500)
        report = reopened.get(f"/api/reports/{receipt}").get_json()
        self.assertEqual((report["amount"], report["stage"]), (500, 0))

    def test_family_publication_and_delivery_report(self):
        self.register(self.client, "test.donor")
        recipient = self.register(create_portal(self.db).test_client(), "test.school", "recipient")
        application = recipient.post("/api/family", json={
            "name": "Ученик А.", "grade": 3, "city": "Хабаровск", "category": "Рюкзак", "item": "Рюкзак",
        })
        self.assertEqual(application.status_code, 201)
        code = application.get_json()["code"]
        self.assertEqual(recipient.get(f"/api/family/{code}").get_json()["code"], code)
        self.assertEqual(self.client.get(f"/api/family/{code}").status_code, 403)
        self.assertEqual(recipient.post(f"/api/staff/publish/{code}", json={"total": 1200}).status_code, 403)
        published = self.client.post(f"/api/staff/publish/{code}", json={"total": 1200}, headers=self.operator)
        self.assertEqual(published.status_code, 201)
        case_id = published.get_json()["case_id"]
        self.assertIn(case_id, [case["id"] for case in self.client.get("/api/cases").get_json()])

        contribution = self.client.post("/api/contributions", json={
            "kind": "drop", "case_id": case_id, "method": "Отправлю посылкой", "request_id": str(uuid4()),
        })
        receipt = contribution.get_json()["receipt"]
        stage_url = f"/api/staff/advance/{receipt}"
        self.assertEqual(self.client.post(stage_url, json={"stage": 2}, headers=self.operator).status_code, 409)
        for stage in (1, 2):
            self.assertEqual(self.client.post(stage_url, json={"stage": stage}, headers=self.operator).status_code, 200)

        asset = (ROOT / "portal" / "assets" / "pack.png").read_bytes()
        photo = recipient.post("/api/photo-report", data={"code": receipt, "photo": (io.BytesIO(asset), "bag.png")})
        self.assertEqual(photo.status_code, 200)
        report = self.client.get(f"/api/reports/{receipt}").get_json()
        self.assertEqual((report["stage"], report["has_photo"]), (3, 1))
        self.assertNotIn("photo", report)
        self.assertEqual(self.client.get(f"/api/reports/{receipt}/photo").data, asset)
        self.assertEqual(recipient.get(f"/api/reports/{receipt}/photo").status_code, 403)

    def test_registration_login_and_logout_persist_across_app_instances(self):
        credentials = {"login": "Демо.Ученик", "password": token_urlsafe(16), "role": "donor"}
        self.assertEqual(self.client.get("/api/account").status_code, 401)
        registered = self.client.post("/api/auth/register", json=credentials)
        self.assertEqual(registered.status_code, 201)
        self.assertIn("HttpOnly", registered.headers["Set-Cookie"])
        self.assertIn("SameSite=Lax", registered.headers["Set-Cookie"])
        self.assertEqual(self.client.post("/api/auth/register", json=credentials).status_code, 409)

        with closing(sqlite3.connect(self.db)) as db:
            stored_hash = db.execute("SELECT password_hash FROM accounts").fetchone()[0]
            self.assertNotEqual(stored_hash, credentials["password"])
            self.assertTrue(check_password_hash(stored_hash, credentials["password"]))

        signed_in_cookie = self.client.get_cookie(SESSION_COOKIE).value
        reopened = create_portal(self.db).test_client()
        reopened.set_cookie(SESSION_COOKIE, signed_in_cookie)
        self.assertEqual(reopened.get("/api/account").get_json()["user"], {
            "login": "демо.ученик", "role": "donor", "demo": False,
        })
        self.assertEqual(reopened.post("/api/auth/logout", json={}).status_code, 200)
        reopened.set_cookie(SESSION_COOKIE, signed_in_cookie)
        self.assertEqual(reopened.get("/api/account").status_code, 401)
        self.assertEqual(reopened.post("/api/auth/login", json=dict(credentials, password="wrong")).status_code, 401)
        self.assertEqual(reopened.post("/api/auth/login", json=credentials).status_code, 200)
        self.assertEqual(reopened.get("/api/account").status_code, 200)

    def test_contributions_appear_only_in_the_authors_account(self):
        credentials = {"login": "student.one", "password": token_urlsafe(16), "role": "donor"}
        self.assertEqual(self.client.post("/api/auth/register", json=credentials).status_code, 201)
        data = {"kind": "bank", "case_id": "sasha", "amount": 500, "request_id": str(uuid4())}
        receipt = self.client.post("/api/contributions", json=data).get_json()["receipt"]
        self.assertEqual([item["code"] for item in self.client.get("/api/account").get_json()["history"]], [receipt])
        self.assertEqual(self.client.post("/api/contributions", json=data).get_json()["receipt"], receipt)

        second = create_portal(self.db).test_client()
        self.assertEqual(second.post("/api/auth/register", json=dict(credentials, login="student.two")).status_code, 201)
        self.assertEqual(second.get("/api/account").get_json()["history"], [])
        self.assertEqual(second.get(f"/api/reports/{receipt}").status_code, 404)
        self.assertEqual(second.post("/api/contributions", json=data).status_code, 409)

    def test_guest_and_wrong_role_cannot_use_protected_workflows(self):
        app_data = {"name": "Ученик А.", "grade": 3, "city": "Хабаровск", "category": "Рюкзак", "item": "Рюкзак"}
        contribution = {"kind": "bank", "case_id": "sasha", "amount": 500, "request_id": str(uuid4())}
        self.assertEqual(self.client.get("/api/cases").status_code, 401)
        self.assertEqual(self.client.post("/api/contributions", json=contribution).status_code, 401)
        self.assertEqual(self.client.post("/api/family", json=app_data).status_code, 401)
        self.register(self.client, "test.school", "recipient")
        self.assertEqual(self.client.get("/api/cases").status_code, 403)
        self.assertEqual(self.client.post("/api/contributions", json=contribution).status_code, 403)
        self.assertEqual(self.client.get("/api/reports/AAAAAAAAAAAAAAAA").status_code, 403)
        donor = self.register(create_portal(self.db).test_client(), "test.donor")
        self.assertEqual(donor.post("/api/family", json=app_data).status_code, 403)

    def test_demo_accounts_share_only_their_own_sample_delivery(self):
        self.assertTrue(self.client.post("/api/auth/demo", json={"role": "donor"}).get_json()["user"]["demo"])
        receipt = self.client.get("/api/account").get_json()["history"][0]["code"]
        second = create_portal(self.db).test_client()
        second.post("/api/auth/demo", json={"role": "recipient"})
        self.assertNotIn(receipt, [item["code"] for item in second.get("/api/account").get_json()["deliveries"]])
        asset = (ROOT / "portal" / "assets" / "pack.png").read_bytes()
        denied = second.post("/api/photo-report", data={"code": receipt, "photo": (io.BytesIO(asset), "bag.png")})
        self.assertEqual(denied.status_code, 404)
        self.assertEqual(self.client.post("/api/auth/demo", json={"role": "recipient"}).status_code, 200)
        self.assertEqual(self.client.get("/api/account").get_json()["deliveries"][0]["code"], receipt)
        data = {"code": receipt, "photo": (io.BytesIO(asset), "bag.png")}
        self.assertEqual(self.client.post("/api/photo-report", data=data).status_code, 200)
        self.assertEqual(self.client.get(f"/api/photo-report/{receipt}").status_code, 200)
        self.client.post("/api/auth/demo", json={"role": "donor"})
        self.assertEqual(self.client.get(f"/api/reports/{receipt}").get_json()["stage"], 3)

    def test_existing_account_keeps_its_login_and_gets_the_donor_role(self):
        legacy = self.db.with_name("legacy.sqlite3")
        password = token_urlsafe(16)
        with closing(sqlite3.connect(legacy)) as db, db:
            db.execute("CREATE TABLE accounts (id INTEGER PRIMARY KEY, login TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL)")
            db.execute("INSERT INTO accounts VALUES (1, ?, ?)", ("old.user", generate_password_hash(password)))
        client = create_portal(legacy).test_client()
        login = client.post("/api/auth/login", json={"login": "old.user", "password": password})
        self.assertEqual(login.get_json()["user"], {"login": "old.user", "role": "donor", "demo": False})
