import base64
import hmac
import json
import tempfile
import unittest
import time
import zlib
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

from app import app, update_dashboard
from bot import SchoolBot, Telegram, TelegramError, summary
from data import MAX_FILE_BYTES, parse_csv
from miniapp import mini_app_url, signing_key
from snapshots import EXAMPLE_CSV, SNAPSHOT_TTL, SnapshotStore


CSV = (
    b"date;position_id;category;channel;event;amount;quantity\n"
    b"2026-09-01;A1;Bags;sbp;donation;1200;0\n"
    b"2026-11-02;A1;Bags;sbp;purchase;900.25;0\n"
    b"2026-11-04;A1;Bags;sbp;delivered;0;2\n"
    b"2026-11-04;A1;Bags;sbp;reported;0;0\n"
)


class TelegramStub:
    def __init__(self):
        self.bot_id = 909
        self.messages = []
        self.downloads = []
        self.content = CSV

    def call(self, method, **params):
        if method == "answerCallbackQuery":
            return True
        if method != "sendMessage":
            raise AssertionError(method)
        self.messages.append(params)

    def download(self, file_id):
        self.downloads.append(file_id)
        return self.content


class ProjectTest(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        database = Path(temp) / "snapshots.sqlite3"
        self.enterContext(patch.dict("os.environ", {"SNAPSHOT_DB": str(database)}))
        self.store = SnapshotStore(database)
        self.store.initialize()
        self.telegram = TelegramStub()
        self.app_url = "https://school.example/telegram"
        self.bot = SchoolBot(self.telegram, self.store, {101, 202}, self.app_url)
        self.client = app.server.test_client()

    def send(self, text=None, *, document=None, chat_id=101, chat_type="private", reply=None):
        message = {"chat": {"id": chat_id, "type": chat_type}}
        if document is not None:
            message["document"] = document
        if text is not None:
            message["text"] = text
        if reply is not None:
            message["reply_to_message"] = reply
        self.bot.handle({"message": message})

    def tap(self, data, chat_id=101, actor=101):
        self.bot.handle({"callback_query": {"id": "tap", "from": {"id": actor}, "data": data,
                         "message": {"message_id": 9, "chat": {"id": chat_id, "type": "private"}}}})

    def dashboard_load(self, *, contents=None, filename=None, telegram=None, changed="telegram-context.data"):
        callback_id = next(key for key in app.callback_map if key.startswith("..dataset.data"))
        return self.client.post("/_dash-update-component", json={
            "output": callback_id,
            "outputs": [
                {"id": "dataset", "property": "data"},
                {"id": "upload-status", "property": "children"},
                {"id": "upload-status", "property": "className"},
                {"id": "categories", "property": "options"},
                {"id": "categories", "property": "value"},
                {"id": "channels", "property": "options"},
                {"id": "channels", "property": "value"},
                {"id": "period", "property": "value"},
            ],
            "inputs": [{"id": "csv-upload", "property": "contents", "value": contents},
                       {"id": "telegram-context", "property": "data", "value": telegram}],
            "state": [{"id": "csv-upload", "property": "filename", "value": filename}],
            "changedPropIds": [changed],
        })

    def open_dashboard(self, chat_id=101):
        with patch.dict("os.environ", {"TELEGRAM_WEBAPP_HMAC_KEY": signing_key("123:TEST").hex(),
                                      "BOT_ALLOWED_CHAT_IDS": "101,202"}):
            return self.dashboard_load(telegram={"init": self.mini_launch_data(chat_id)})

    def test_demo_matches_existing_dashboard_metrics(self):
        self.send("/demo")
        snapshot = self.store.for_chat(101)
        self.assertEqual(len(snapshot.records), 537)
        self.assertEqual(len({record["position_id"] for record in snapshot.records}), 165)
        dashboard = update_dashboard(snapshot.records, "all", [], [])
        for value in dashboard[:4]:
            self.assertIn(value, self.telegram.messages[-1]["text"])

    def test_csv_to_telegram_to_dash_callback(self):
        self.send(document={"file_name": "journal.CSV", "file_id": "file", "file_size": len(CSV)})
        self.assertEqual(self.telegram.downloads, ["file"])
        self.assertIn("900,25 ₽", self.telegram.messages[-1]["text"])
        self.send("/dashboard")
        button = self.telegram.messages[-1]["reply_markup"]["inline_keyboard"][0][0]
        self.assertEqual(button["web_app"]["url"], self.app_url)
        response = self.open_dashboard()
        self.assertEqual(response.status_code, 200)
        result = response.get_json()["response"]
        self.assertEqual(result["dataset"]["data"], parse_csv(CSV))
        self.assertEqual(result["upload-status"]["className"], "upload-success")

    def test_filters_use_last_date_in_file(self):
        self.store.save(101, "Тест", parse_csv(CSV))
        self.send("/summary 30")
        text = self.telegram.messages[-1]["text"]
        self.assertIn("3 из 4", text)
        self.assertIn("Взносы по СБП: 0 ₽", text)
        self.assertIn("Выдано вещей: 2 шт.", text)
        self.send("/summary 7")
        self.assertIn("365", self.telegram.messages[-1]["text"])

    def test_bad_csv_keeps_previous_snapshot(self):
        old = self.store.save(101, "Тест", parse_csv(CSV))
        self.telegram.content = CSV.replace(b"purchase;900.25", b"purchase;-900.25")
        self.send(document={"file_name": "bad.csv", "file_id": "file"})
        self.assertIn("Строка 3", self.telegram.messages[-1]["text"])
        self.assertEqual(self.store.for_chat(101), old)

    def test_invalid_type_and_oversize_are_not_downloaded(self):
        for filename, size in [("report.xlsx", 40), ("large.csv", MAX_FILE_BYTES + 1)]:
            self.send(document={"file_name": filename, "file_id": "file", "file_size": size})
        self.assertEqual(self.telegram.downloads, [])
        self.assertIn(".csv", self.telegram.messages[-2]["text"])
        self.assertIn("2 МБ", self.telegram.messages[-1]["text"])
        with self.assertRaisesRegex(ValueError, "2 МБ"):
            parse_csv(b" " * (MAX_FILE_BYTES + 1))

    def test_access_control_and_chat_isolation(self):
        self.send("/start", chat_id=303)
        self.assertIn("303", self.telegram.messages[-1]["text"])
        self.send("/demo", chat_id=303)
        self.send("/demo", chat_type="group")
        self.assertEqual(len(self.telegram.messages), 1)
        self.store.save(101, "Тест", parse_csv(CSV))
        self.send("/summary", chat_id=202)
        self.assertIn("Активного набора нет", self.telegram.messages[-1]["text"])

    def test_replacement_expiry_and_clear_invalidate_snapshots(self):
        with patch("snapshots.time.time", return_value=100):
            self.store.save(101, "Старый", parse_csv(CSV))
            new = self.store.save(101, "Новый", parse_csv(CSV))
            self.assertEqual(self.store.for_chat(101), new)
        with patch("snapshots.time.time", return_value=100 + SNAPSHOT_TTL):
            self.assertIsNone(self.store.for_chat(101))
            stale = self.open_dashboard().get_json()["response"]
            self.assertIsNone(stale["dataset"]["data"])
            self.assertIn("нет операций", stale["upload-status"]["children"])
        self.store.save(101, "Тест", parse_csv(CSV))
        self.send("/clear")
        self.assertIsNone(self.store.for_chat(101))

    def test_bot_never_offers_a_browser_dashboard(self):
        for enabled in (True, False):
            self.bot = SchoolBot(self.telegram, self.store, {101}, self.app_url if enabled else None)
            for command in ("/demo", "/app", "/dashboard"):
                self.send(command)
                message = self.telegram.messages[-1]
                self.assertNotIn("http", message["text"])
                if enabled:
                    button, = message["reply_markup"]["inline_keyboard"][0]
                    self.assertEqual(button["web_app"], {"url": self.app_url})
                    self.assertNotIn("url", button)
                else:
                    self.assertNotIn("reply_markup", message)

    def test_manual_dash_upload_and_example_download(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        with self.client.get("/example.csv") as example:
            self.assertEqual(example.data, EXAMPLE_CSV.read_bytes())
        encoded = base64.b64encode(CSV).decode("ascii")
        response = self.dashboard_load(contents=f"data:text/csv;base64,{encoded}", filename="journal.csv",
                                       changed="csv-upload.contents")
        self.assertEqual(response.get_json()["response"]["dataset"]["data"], parse_csv(CSV))
        bad = self.dashboard_load(contents="data:text/csv;base64,???", filename="bad.csv",
                                  changed="csv-upload.contents")
        self.assertNotIn("dataset", bad.get_json()["response"])

    def test_telegram_api_posts_json_and_bounds_file_reads(self):
        client = Telegram("123:TEST")
        with patch("bot.urlopen") as open_url:
            connection = open_url.return_value.__enter__.return_value
            connection.read.side_effect = [json.dumps({"ok": True, "result": {"file_path": "docs/file.csv"}}), CSV]
            self.assertEqual(client.download("remote"), CSV)
            call, download = open_url.call_args_list
            self.assertTrue(call.args[0].full_url.endswith("/getFile"))
            self.assertEqual(json.loads(call.args[0].data), {"file_id": "remote"})
            self.assertTrue(download.args[0].endswith("/docs/file.csv"))
            self.assertEqual(connection.read.call_args.args, (MAX_FILE_BYTES + 1,))

    def test_working_journal_publishes_to_dash_without_csv_upload(self):
        self.send("/need n-01 personal 3 Школьные рюкзаки")
        self.assertIn("/event N-01 accepted 3", self.telegram.messages[-1]["text"])
        for command in ("/event N-01 accepted 3", "/event N-01 delivered 3", "/event N-01 reported"):
            self.send(command)
        self.assertIn("Позиция закрыта", self.telegram.messages[-1]["text"])
        self.send("/publish")
        self.assertIn("Выдано вещей: 3 шт.", self.telegram.messages[-1]["text"])
        button = self.telegram.messages[-1]["reply_markup"]["inline_keyboard"][0][0]
        self.assertEqual(button["web_app"]["url"], self.app_url)
        response = self.open_dashboard()
        self.assertEqual(response.get_json()["response"]["dataset"]["data"], self.bot.journal.records(101))
        self.send("/demo")
        self.send("/clear")
        self.send("/publish")
        self.assertEqual(len(self.store.for_chat(101).records), 3)

    def test_sbp_workflow_checks_order_values_and_repeated_events(self):
        self.send("/need N-02 sbp 2 Одежда")
        self.send("/event N-02 purchase 800")
        self.assertIn("Сначала отметьте", self.telegram.messages[-1]["text"])
        self.send("/event N-02 accepted 2")
        self.assertIn("доступны шаги", self.telegram.messages[-1]["text"])
        self.send("/event N-02 donation 1000,25 2099-01-01")
        self.assertIn("сегодняшнего дня", self.telegram.messages[-1]["text"])
        self.send("/event N-02 donation 1000,25")
        self.send("/event N-02 donation 1000,25")
        self.send("/event N-02 donation 1500")
        self.assertIn("уже отмечен", self.telegram.messages[-1]["text"])
        self.send("/event N-02 purchase 800")
        self.send("/event N-02 delivered 1")
        self.assertIn("запланировано 2", self.telegram.messages[-1]["text"])
        self.send("/event N-02 delivered 2")
        self.send("/event N-02 reported")
        self.send("/publish")
        self.assertIn("Взносы по СБП: 1 000,25 ₽", self.telegram.messages[-1]["text"])
        self.assertEqual(len(self.store.for_chat(101).records), 4)

    def test_position_cancellation_and_chat_isolation(self):
        self.send("/need N-03 marketplace 4 Пеналы")
        self.send("/need N-03 personal 1 Книги")
        self.assertIn("Код уже используется", self.telegram.messages[-1]["text"])
        self.send("/position N-03", chat_id=202)
        self.assertIn("Позиция не найдена", self.telegram.messages[-1]["text"])
        self.send("/cancel N-03")
        self.assertIn("Закрыта без выполнения", self.telegram.messages[-1]["text"])
        self.send("/event N-03 accepted 4")
        self.assertIn("закрыта без выполнения", self.telegram.messages[-1]["text"])
        self.send("/positions")
        self.assertIn("N-03 — Пеналы · закрыта без выполнения", self.telegram.messages[-1]["text"])
        self.send("/need N-04 marketplace 4 Пеналы")
        self.send("/event N-04 accepted 4")
        self.send("/cancel N-04")
        self.assertIn("уже отражены операции", self.telegram.messages[-1]["text"])
        self.assertEqual(len(self.bot.journal.records(101)), 1)

    def test_native_panel_sends_protected_widget_within_size_limits(self):
        self.store.save(101, "Тест", parse_csv(CSV))
        with patch.object(self.telegram, "call") as call:
            self.send("/widget")
        self.assertEqual(call.call_args.args, ("sendWidget",))
        payload = call.call_args.kwargs
        self.assertTrue(payload["allow_queries"])
        self.assertTrue(payload["protect_content"])
        self.assertEqual(json.loads(payload["chat_data"])["count"], 4)
        self.assertLessEqual(len(payload["chat_data"].encode()), 1024)
        html = payload["html"].encode()
        self.assertLessEqual(len(html), 32768)
        self.assertLessEqual(len(zlib.compress(html, 9)), 4096)

    def test_widget_taps_filter_records_and_open_position(self):
        self.store.save(101, "Тест", parse_csv(CSV))
        self.send("/need N-01 sbp 2 Одежда")
        self.send("/event N-01 donation 1500")
        query = {"id": "q1", "message_id": 55, "from": {"id": 101},
                 "chat": {"id": 101, "type": "private"}}
        with patch.object(self.telegram, "call") as call:
            for action, view in [("s:30", "summary"), ("l:0", "positions"), ("p:N-01", "position")]:
                self.bot.handle({"widget_query": {**query, "data": f"aid1:{action}"}})
                self.assertEqual(call.call_args.args, ("answerWidgetQuery",))
                result = json.loads(call.call_args.kwargs["data"])
                self.assertEqual(result["view"], view)
                if view == "summary":
                    self.assertEqual(result["count"], 3)
                elif view == "position":
                    self.assertEqual(result["progress"], "Закупка")
            self.bot.handle({"widget_query": {**query, "data": "aid1:p:N-01", "from": {"id": 202}}})
        self.assertIn("личном чате", json.loads(call.call_args.kwargs["data"])["notice"])

    def test_panel_fallback_has_working_inline_buttons(self):
        self.store.save(101, "Тест", parse_csv(CSV))
        with patch.object(self.telegram, "call", side_effect=[TelegramError(404), TelegramError(400), None]) as call:
            self.send("/widget")
        self.assertEqual([entry.args[0] for entry in call.call_args_list], ["sendWidget", "sendPhoto", "sendMessage"])
        message = call.call_args.kwargs
        action = message["reply_markup"]["inline_keyboard"][1][1]["callback_data"]
        query = {"id": "q2", "from": {"id": 101}, "data": action,
                 "message": {"message_id": 9, "chat": {"id": 101, "type": "private"},
                             "text": message["text"], "reply_markup": message["reply_markup"]}}
        with patch.object(self.telegram, "call") as call:
            self.bot.handle({"callback_query": query})
        self.assertEqual([entry.args[0] for entry in call.call_args_list], ["answerCallbackQuery", "editMessageText"])
        self.assertIn("операций: 3", call.call_args.kwargs["text"])

    def test_panel_uses_ordinary_photo_and_changes_caption_in_place(self):
        self.store.save(101, "Тест <данные>", parse_csv(CSV))
        with patch.object(self.telegram, "call") as call:
            self.send("/panel")
        self.assertEqual(call.call_args.args[0], "sendPhoto")
        message = call.call_args.kwargs
        self.assertTrue(message["photo_file"].read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertIn("&lt;данные&gt;", message["caption"])
        action = message["reply_markup"]["inline_keyboard"][1][1]["callback_data"]
        query = {"id": "q4", "from": {"id": 101}, "data": action,
                 "message": {"message_id": 9, "chat": {"id": 101, "type": "private"},
                             "photo": [{"file_id": "cover"}], "caption": "Весь период",
                             "reply_markup": message["reply_markup"]}}
        with patch.object(self.telegram, "call") as call:
            self.bot.handle({"callback_query": query})
        self.assertEqual([entry.args[0] for entry in call.call_args_list],
                         ["answerCallbackQuery", "editMessageCaption"])
        self.assertIn("операций: 3", call.call_args.kwargs["caption"])
        self.assertEqual(call.call_args.kwargs["message_id"], 9)

    def test_photo_upload_uses_multipart_with_telegram_keyboard(self):
        client = Telegram("123:TEST")
        photo = Path(__file__).resolve().parents[1] / "widgets" / "cover.png"
        with patch("bot.urlopen") as open_url:
            response = open_url.return_value.__enter__.return_value
            response.read.return_value = b'{"ok":true,"result":{"message_id":9}}'
            client.call("sendPhoto", photo_file=photo, chat_id=101, protect_content=True,
                        reply_markup={"inline_keyboard": [[{"text": "Сводка", "callback_data": "aid1:s:all"}]]})
        request = open_url.call_args.args[0]
        content_type = request.get_header("Content-type")
        self.assertIn("multipart/form-data; boundary=", content_type)
        self.assertIn(b'name="photo"; filename="panel.png"', request.data)
        self.assertIn(photo.read_bytes(), request.data)
        self.assertIn(b'"callback_data": "aid1:s:all"', request.data)

    def mini_launch_data(self, user_id, issued=None):
        fields = {"auth_date": str(issued if issued is not None else int(time.time())),
                  "query_id": "mini-test", "signature": "test-signature", "user": json.dumps({"id": user_id})}
        payload = "\n".join(f"{name}={value}" for name, value in sorted(fields.items()))
        fields["hash"] = hmac.new(signing_key("123:TEST"), payload.encode(), "sha256").hexdigest()
        return urlencode(fields)

    def test_mini_app_requires_signed_authorized_chat_and_rejects_direct_upload(self):
        snapshot = self.store.save(101, "Тест Mini App", parse_csv(CSV))
        self.store.save(202, "Другой журнал", parse_csv(CSV))
        environment = {"TELEGRAM_WEBAPP_HMAC_KEY": signing_key("123:TEST").hex(),
                       "BOT_ALLOWED_CHAT_IDS": "101", "TELEGRAM_MINI_APP_ONLY": "1"}
        with patch.dict("os.environ", environment):
            valid = self.mini_launch_data(101)
            for attempt, reason in [("", "кнопкой"), (valid.replace("mini-test", "changed"), "не подтвердил"),
                                    (self.mini_launch_data(202), "координаторам"),
                                    (self.mini_launch_data(101, 1000), "истёк")]:
                result = self.dashboard_load(telegram={"init": attempt}, changed="telegram-context.data")
                payload = result.get_json()["response"]
                self.assertIsNone(payload["dataset"]["data"])
                self.assertIn(reason, payload["upload-status"]["children"])
            result = self.dashboard_load(telegram={"init": valid}, changed="telegram-context.data")
            self.assertEqual(result.get_json()["response"]["dataset"]["data"], snapshot.records)
            self.assertEqual(self.dashboard_load(contents="data:text/csv;base64,abc", filename="other.csv",
                                                 changed="csv-upload.contents").status_code, 204)
            self.assertEqual(self.client.get("/example.csv").status_code, 404)

    def test_mini_app_loads_working_journal_if_no_snapshot(self):
        self.send("/need N-01 personal 2 Рюкзаки")
        self.send("/event N-01 accepted 2")
        with patch.dict("os.environ", {"TELEGRAM_WEBAPP_HMAC_KEY": signing_key("123:TEST").hex(),
                                      "BOT_ALLOWED_CHAT_IDS": "101"}):
            response = self.dashboard_load(telegram={"init": self.mini_launch_data(101)},
                                           changed="telegram-context.data")
        self.assertEqual(response.get_json()["response"]["dataset"]["data"], self.bot.journal.records(101))

    def test_mini_app_uses_telegram_button_and_serves_sdk_only_on_its_page(self):
        url = mini_app_url("https://school.example/telegram/")
        self.bot = SchoolBot(self.telegram, self.store, {101}, url)
        self.send("/app")
        button = self.telegram.messages[-1]["reply_markup"]["inline_keyboard"][0][0]
        self.assertEqual(button["web_app"]["url"], url)
        self.assertNotIn("#view=", str(button))
        self.send("/demo")
        self.assertEqual(self.telegram.messages[-1]["reply_markup"]["inline_keyboard"][0][0], button)
        self.assertIn(b"telegram-web-app.js", self.client.get("/telegram").data)
        self.assertNotIn(b"telegram-web-app.js", self.client.get("/").data)
        with self.assertRaises(ValueError):
            mini_app_url("http://127.0.0.1:8050/telegram")

    def test_start_restores_panel_with_website_configured(self):
        site_url = "https://school.example/telegram-site"
        self.bot = SchoolBot(self.telegram, self.store, {101}, self.app_url, site_url=site_url)
        self.send("/site", chat_id=999)
        self.assertEqual(self.telegram.messages, [])
        self.store.save(101, "Тест", parse_csv(CSV))
        with patch.object(self.telegram, "call") as call:
            self.send("/start")
            panel = call.call_args
            call.reset_mock()
            self.send("/panel")
            self.assertEqual(call.call_args, panel)
        self.assertEqual(panel.args, ("sendPhoto",))
        self.assertIn("Новая потребность", str(panel.kwargs["reply_markup"]))
        self.assertIn(self.app_url, str(panel.kwargs["reply_markup"]))
        self.assertNotIn(site_url, str(panel.kwargs["reply_markup"]))
        self.send("/site")
        self.assertEqual(self.telegram.messages[-1]["reply_markup"]["inline_keyboard"][0][0]["web_app"]["url"], site_url)

    def test_chat_menu_prefers_dashboard_and_resets_the_old_site_button(self):
        site_url = "https://school.example/telegram-site"
        with patch.object(self.telegram, "call") as call:
            bot = SchoolBot(self.telegram, self.store, {101}, self.app_url, site_url=site_url)
            bot.set_app_menu(101)
        call.assert_called_once_with("setChatMenuButton", chat_id=101,
                                    menu_button={"type": "web_app", "text": "Дашборд",
                                                 "web_app": {"url": self.app_url}})
        with patch.object(self.telegram, "call") as call:
            bot = SchoolBot(self.telegram, self.store, {101}, site_url=site_url)
            bot.set_app_menu(101)
        call.assert_called_once_with("setChatMenuButton", chat_id=101, menu_button={"type": "commands"})

    def test_old_widget_dashboard_action_sends_only_the_app_button(self):
        self.send("/need N-01 marketplace 2 Пеналы")
        self.send("/event N-01 accepted 2")
        query = {"id": "q3", "message_id": 56, "from": {"id": 101},
                 "chat": {"id": 101, "type": "private"}, "data": "aid1:dash"}
        with patch.object(self.telegram, "call") as call:
            self.bot.handle({"widget_query": query})
        self.assertEqual([entry.args[0] for entry in call.call_args_list], ["answerWidgetQuery", "sendMessage"])
        self.assertEqual(call.call_args.kwargs["chat_id"], 101)
        button, = call.call_args.kwargs["reply_markup"]["inline_keyboard"][0]
        self.assertEqual(button["web_app"]["url"], self.app_url)
        self.assertNotIn("url", button)

    def test_buttons_register_and_complete_a_personal_position(self):
        self.send("/need")
        self.assertIn("aid1:need:personal", str(self.telegram.messages[-1]["reply_markup"]))
        self.tap("aid1:need:personal")
        prompt = self.telegram.messages[-1]
        self.assertTrue(prompt["reply_markup"]["force_reply"])
        self.send("N-10 3 Рюкзаки", reply={"text": prompt["text"], "from": {"id": self.telegram.bot_id}})
        blocked = "aid1:record:N-10:delivered"
        self.tap(blocked)
        self.assertIn("предыдущий этап", self.telegram.messages[-1]["text"])
        self.send("/position N-10")
        for event in ("accepted", "delivered", "reported"):
            button = self.telegram.messages[-1]["reply_markup"]
            data = f"aid1:record:N-10:{event}"
            self.assertIn(data, str(button))
            self.tap(data)
        self.tap("aid1:record:N-10:reported")
        self.assertIn("Позиция закрыта", self.telegram.messages[-1]["text"])
        self.assertEqual([row["event"] for row in self.bot.journal.records(101)], ["accepted", "delivered", "reported"])

    def test_sbp_button_records_a_confirmed_amount_only_from_a_bot_prompt(self):
        self.send("/need N-20 sbp 2 Пеналы")
        self.tap("aid1:record:N-20:donation", actor=202)
        self.assertEqual(self.bot.journal.records(101), [])
        self.tap("aid1:record:N-20:donation")
        prompt = self.telegram.messages[-1]
        self.assertTrue(prompt["reply_markup"]["force_reply"])
        self.send("1500,50", reply={"text": prompt["text"], "from": {"id": 990}})
        self.assertEqual(self.bot.journal.records(101), [])
        self.send("1500,50", reply={"text": prompt["text"], "from": {"id": self.telegram.bot_id}})
        row, = self.bot.journal.records(101)
        self.assertEqual(row["cents"], 150050)
        self.assertIn("aid1:record:N-20:purchase", str(self.telegram.messages[-1]["reply_markup"]))


if __name__ == "__main__":
    unittest.main()
