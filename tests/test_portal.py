import io
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from secrets import token_urlsafe
from uuid import uuid4

from portal_server import ROOT, SESSION_COOKIE, create_portal
from werkzeug.security import check_password_hash


class PortalTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / "portal.sqlite3"
        self.client = create_portal(self.db).test_client()

    def test_demo_contribution_is_persistent_and_counted_only_once(self):
        payload = {"kind": "bank", "case_id": "sasha", "amount": 500, "request_id": str(uuid4())}
        first = self.client.post("/api/contributions", json=payload)
        self.assertEqual(first.status_code, 201)
        receipt = first.get_json()["receipt"]
        replay = self.client.post("/api/contributions", json=payload)
        self.assertEqual(replay.get_json()["receipt"], receipt)

        reopened = create_portal(self.db).test_client()
        case = reopened.get("/api/cases").get_json()[0]
        self.assertEqual(case["raised"], 1500)
        report = reopened.get(f"/api/reports/{receipt}").get_json()
        self.assertEqual((report["amount"], report["stage"]), (500, 0))

    def test_family_publication_and_delivery_report(self):
        application = self.client.post("/api/family", json={
            "name": "Ученик А.", "grade": 3, "city": "Хабаровск", "category": "Рюкзак", "item": "Рюкзак",
        })
        self.assertEqual(application.status_code, 201)
        code = application.get_json()["code"]
        self.assertEqual(self.client.get(f"/api/family/{code}").get_json()["code"], code)
        published = self.client.post(f"/api/staff/publish/{code}", json={"total": 1200})
        self.assertEqual(published.status_code, 201)
        case_id = published.get_json()["case_id"]
        self.assertIn(case_id, [case["id"] for case in self.client.get("/api/cases").get_json()])

        contribution = self.client.post("/api/contributions", json={
            "kind": "drop", "case_id": case_id, "method": "Отправлю посылкой", "request_id": str(uuid4()),
        })
        receipt = contribution.get_json()["receipt"]
        stage_url = f"/api/staff/advance/{receipt}"
        self.assertEqual(self.client.post(stage_url, json={"stage": 2}).status_code, 409)
        for stage in (1, 2):
            self.assertEqual(self.client.post(stage_url, json={"stage": stage}).status_code, 200)

        asset = (ROOT / "portal" / "assets" / "pack.png").read_bytes()
        photo = self.client.post("/api/photo-report", data={"code": receipt, "photo": (io.BytesIO(asset), "bag.png")})
        self.assertEqual(photo.status_code, 200)
        report = self.client.get(f"/api/reports/{receipt}").get_json()
        self.assertEqual((report["stage"], report["has_photo"]), (3, 1))
        self.assertNotIn("photo", report)

    def test_registration_login_and_logout_persist_across_app_instances(self):
        credentials = {"login": "Демо.Ученик", "password": token_urlsafe(16)}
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
        self.assertEqual(reopened.get("/api/account").get_json()["user"], {"login": "демо.ученик"})
        self.assertEqual(reopened.post("/api/auth/logout", json={}).status_code, 200)
        reopened.set_cookie(SESSION_COOKIE, signed_in_cookie)
        self.assertEqual(reopened.get("/api/account").status_code, 401)
        self.assertEqual(reopened.post("/api/auth/login", json=dict(credentials, password="wrong")).status_code, 401)
        self.assertEqual(reopened.post("/api/auth/login", json=credentials).status_code, 200)
        self.assertEqual(reopened.get("/api/account").status_code, 200)

    def test_contributions_appear_only_in_the_authors_account(self):
        credentials = {"login": "student.one", "password": token_urlsafe(16)}
        self.assertEqual(self.client.post("/api/auth/register", json=credentials).status_code, 201)
        data = {"kind": "bank", "case_id": "sasha", "amount": 500, "request_id": str(uuid4())}
        receipt = self.client.post("/api/contributions", json=data).get_json()["receipt"]
        self.assertEqual([item["code"] for item in self.client.get("/api/account").get_json()["history"]], [receipt])
        self.assertEqual(self.client.post("/api/contributions", json=data).get_json()["receipt"], receipt)

        second = create_portal(self.db).test_client()
        self.assertEqual(second.post("/api/auth/register", json=dict(credentials, login="student.two")).status_code, 201)
        self.assertEqual(second.get("/api/account").get_json()["history"], [])
        self.assertEqual(second.post("/api/contributions", json=data).status_code, 409)
