from __future__ import annotations

import io
import os
import re
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image


class _MockHttpResp:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self.ok = 200 <= status_code < 400
        self._payload = payload

    def json(self) -> dict:
        return self._payload


class MemberAppTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp_dir = tempfile.mkdtemp(prefix="udaan_member_test_")
        cls.hub_db_path = os.path.join(cls.tmp_dir, "hub_source.db")

        # Create a minimal realistic UDAAN HUB SQLite database to test HUB_DB_PATH verification
        hcon = sqlite3.connect(cls.hub_db_path)
        hcon.execute("CREATE TABLE slabs (id INTEGER PRIMARY KEY, name TEXT)")
        hcon.execute("INSERT INTO slabs (id, name) VALUES (1, 'OG Gang'), (2, 'Early Bird')")
        hcon.execute(
            """
            CREATE TABLE registrations (
                id INTEGER PRIMARY KEY,
                slab_id INTEGER,
                name TEXT,
                phone TEXT,
                payment_status TEXT,
                zone TEXT,
                food TEXT,
                home_club TEXT,
                guest_count INTEGER,
                partner_name TEXT,
                partner_food TEXT,
                qr_token TEXT
            )
            """
        )
        hcon.execute(
            """
            INSERT INTO registrations (id, slab_id, name, phone, payment_status, zone, food, home_club, guest_count, partner_name, partner_food, qr_token)
            VALUES
              (12, 1, 'Aarav Shah', '+91 98250 11223', 'Paid', '2', 'Regular', 'Rotaract Baroda', 1, '', '', 'qr-aarav-12'),
              (13, 2, 'Blocked Person', '9825099887', 'Rejected', '1', 'Jain', 'Rotaract Surat', 1, '', '', 'qr-blocked-13')
            """
        )
        hcon.commit()
        hcon.close()

        os.environ["MEMBER_DATA_DIR"] = cls.tmp_dir
        os.environ["HUB_DB_PATH"] = cls.hub_db_path
        os.environ["MEMBER_ADMIN_PASSWORD"] = "StudioPass@123"
        os.environ.pop("DATABASE_URL", None)
        os.environ.pop("MEMBER_DATABASE_URL", None)

        import sys
        app_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        if app_root not in sys.path:
            sys.path.insert(0, app_root)

        import app as member_flask_app
        cls.flask_module = member_flask_app
        cls.app = member_flask_app.app
        cls.app.config["TESTING"] = True

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp_dir, ignore_errors=True)

    def _get_csrf(self, html: str) -> str:
        m = re.search(r'name="_csrf"\s+value="([^"]+)"', html)
        self.assertIsNotNone(m, "Expected hidden CSRF input on page")
        return m.group(1)

    def _make_jpeg_bytes(self, color=(190, 45, 110)) -> io.BytesIO:
        buf = io.BytesIO()
        Image.new("RGB", (180, 120), color=color).save(buf, format="JPEG")
        buf.seek(0)
        return buf

    def test_01_unregistered_and_rejected_phone_blocked(self):
        client = self.app.test_client()
        r = client.get("/login")
        self.assertEqual(r.status_code, 200)
        login_html = r.get_data(as_text=True)
        self.assertIn("+91 91043 14103", login_html)
        csrf = self._get_csrf(login_html)

        # Unknown mobile number
        r_unknown = client.post("/login", data={"_csrf": csrf, "action": "check_phone", "phone": "9111122222"})
        html = r_unknown.get_data(as_text=True)
        self.assertIn("not registered on UDAAN HUB yet", html)

        # Rejected registration on Hub must also be denied
        r_rej = client.post("/login", data={"_csrf": csrf, "action": "check_phone", "phone": "9825099887"})
        html_rej = r_rej.get_data(as_text=True)
        self.assertIn("not registered on UDAAN HUB yet", html_rej)

    def test_02_first_time_create_password_and_all_member_pages(self):
        client = self.app.test_client()
        r = client.get("/login")
        csrf = self._get_csrf(r.get_data(as_text=True))

        # Step 1: Enter registered phone -> verified & shown Create Password screen
        r_check = client.post("/login", data={"_csrf": csrf, "action": "check_phone", "phone": "9825011223"})
        html = r_check.get_data(as_text=True)
        self.assertIn("Create Your Password", html)
        self.assertIn("Aarav Shah", html)
        self.assertIn("UDAAN-0012", html)

        # Mismatched passwords stay on create_password screen
        r_mis = client.post(
            "/login",
            data={
                "_csrf": csrf,
                "action": "create_password",
                "phone": "9825011223",
                "password": "pass1",
                "confirm_password": "pass2",
            },
        )
        self.assertIn("do not match", r_mis.get_data(as_text=True))

        # Step 2: Create password -> lands inside Member App
        r_create = client.post(
            "/login",
            data={
                "_csrf": csrf,
                "action": "create_password",
                "phone": "9825011223",
                "password": "aarav@highfive",
                "confirm_password": "aarav@highfive",
            },
            follow_redirects=True,
        )
        home_html = r_create.get_data(as_text=True)
        self.assertEqual(r_create.status_code, 200)
        self.assertIn("Namaste, Aarav Shah!", home_html)
        self.assertIn("UDAAN-0012", home_html)
        self.assertIn("+91 91043 14103", home_html)

        # Verify Pass, Certificate, Schedule, People, Explore, Sponsors, Health, Manifest & Service Worker
        for path in ("/", "/pass", "/certificate", "/schedule", "/challenge", "/catch", "/stage", "/memories", "/people", "/explore", "/sponsors", "/feedback", "/profile", "/health", "/manifest.webmanifest", "/service-worker.js"):
            resp = client.get(path)
            status = resp.status_code
            resp.close()
            self.assertEqual(status, 200, f"GET {path} returned {status}")

        pass_png = client.get("/pass.png")
        self.assertEqual(pass_png.status_code, 200)
        self.assertEqual(pass_png.mimetype, "image/png")
        self.assertTrue(pass_png.data.startswith(b"\x89PNG"))

        cert_png = client.get("/certificate.png")
        self.assertEqual(cert_png.status_code, 200)
        self.assertEqual(cert_png.mimetype, "image/png")
        self.assertTrue(cert_png.data.startswith(b"\x89PNG"))

        # UDAAN CATCH page renders secret Catch PIN, Zone Battle Podium & Catch Dex
        ch_html = client.get("/challenge").get_data(as_text=True)
        self.assertIn("My Catch PIN", ch_html)
        self.assertIn("Zone Battle Podium", ch_html)
        self.assertIn("Your Catch Dex", ch_html)
        csrf = self._get_csrf(ch_html)

        # People Directory never exposes raw mobile numbers or secret 4-digit PINs
        ppl_html = client.get("/people").get_data(as_text=True)
        self.assertIn("Aarav Shah", ppl_html)
        self.assertNotIn("9825011223", ppl_html)

        # Explore Jaisalmer spots + Sponsors
        exp_html = client.get("/explore").get_data(as_text=True)
        self.assertIn("Sonar Quila", exp_html)
        self.assertIn("Sam Sand Dunes", exp_html)

        # Stage Polls + Q&A (voting also unlocks stage_vote milestone!)
        st_html = client.get("/stage").get_data(as_text=True)
        poll_match = re.search(r'action="/polls/(\d+)/vote"', st_html)
        self.assertIsNotNone(poll_match)
        pid = poll_match.group(1)
        client.post(f"/polls/{pid}/vote", data={"_csrf": csrf, "option_idx": "0"}, follow_redirects=True)
        r_qna = client.post("/qna/ask", data={"_csrf": csrf, "question": "Big shoutout to Zone 2!"}, follow_redirects=True)
        qna_html = r_qna.get_data(as_text=True)
        self.assertIn("Big shoutout to Zone 2!", qna_html)
        q_match = re.search(r'action="/qna/(\d+)/upvote"', qna_html)
        self.assertIsNotNone(q_match)
        client.post(f"/qna/{q_match.group(1)}/upvote", data={"_csrf": csrf}, follow_redirects=True)

        # Memory Wall upload + like
        r_mem = client.post(
            "/memories",
            data={"_csrf": csrf, "caption": "Golden Fort vibes!", "photo": (self._make_jpeg_bytes(), "fort.jpg")},
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        mem_html = r_mem.get_data(as_text=True)
        self.assertIn("Golden Fort vibes!", mem_html)
        m_img = re.search(r'src="(/media/[^"]+)"', mem_html)
        self.assertIsNotNone(m_img)
        media_resp = client.get(m_img.group(1))
        self.assertEqual(media_resp.status_code, 200)
        m_like = re.search(r'action="/memories/(\d+)/like"', mem_html)
        self.assertIsNotNone(m_like)
        client.post(f"/memories/{m_like.group(1)}/like", data={"_csrf": csrf}, follow_redirects=True)

        # Feedback + Profile
        r_fb = client.post(
            "/feedback",
            data={"_csrf": csrf, "rating": "5", "favorite_moment": "Desert Gala", "suggestion": "More photography booths!"},
            follow_redirects=True,
        )
        self.assertIn("Submitted (5/5", r_fb.get_data(as_text=True))

        r_prof = client.post(
            "/profile",
            data={
                "_csrf": csrf,
                "kind": "bio",
                "bio": "Loving Jaisalmer!",
                "instagram_handle": "@aarav_udaan",
                "avatar": (self._make_jpeg_bytes((40, 120, 200)), "avatar.jpg"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertIn("aarav_udaan", r_prof.get_data(as_text=True))

        # Sign out & sign back in with existing password
        client.get("/logout", follow_redirects=True)
        r_login2 = client.get("/login")
        csrf2 = self._get_csrf(r_login2.get_data(as_text=True))
        r_check2 = client.post("/login", data={"_csrf": csrf2, "action": "check_phone", "phone": "9825011223"})
        self.assertIn("Welcome Back", r_check2.get_data(as_text=True))

        r_bad = client.post("/login", data={"_csrf": csrf2, "action": "verify_password", "phone": "9825011223", "password": "wrong"})
        self.assertIn("Incorrect password", r_bad.get_data(as_text=True))

        r_good = client.post(
            "/login",
            data={"_csrf": csrf2, "action": "verify_password", "phone": "9825011223", "password": "aarav@highfive"},
            follow_redirects=True,
        )
        self.assertIn("Namaste, Aarav Shah!", r_good.get_data(as_text=True))

    def test_03_http_bridge_lookup_and_sponsor_sync(self):
        client = self.app.test_client()
        r = client.get("/login")
        csrf = self._get_csrf(r.get_data(as_text=True))

        def fake_get(url, params=None, headers=None, timeout=6):
            if "/api/bridge/member-lookup" in url:
                return _MockHttpResp(
                    200,
                    {
                        "ok": True,
                        "found": True,
                        "member": {
                            "reg_id": 77,
                            "pass_code": "UDAAN-0077",
                            "name": "Meera Joshi",
                            "phone": "9876543210",
                            "slab_name": "VIP Couple",
                            "zone": "Zone 3",
                            "food": "Jain",
                            "home_club": "Rotaract Anand",
                            "payment_status": "Paid",
                            "guest_count": 2,
                            "partner_name": "Dev Joshi",
                            "partner_food": "Regular",
                            "qr_token": "qr-meera-77",
                        },
                    },
                )
            if "/api/bridge/sponsors" in url:
                return _MockHttpResp(
                    200,
                    {
                        "ok": True,
                        "sponsors": [
                            {"name": "Desert Royals Jewels", "tier": "Title Sponsor"}
                        ],
                    },
                )
            return _MockHttpResp(404, {})

        with patch.dict(os.environ, {"HUB_API_URL": "https://hub.example.org", "HUB_BRIDGE_TOKEN": "bridge-secret"}):
            with patch("member_app.services.requests.get", side_effect=fake_get):
                r_chk = client.post("/login", data={"_csrf": csrf, "action": "check_phone", "phone": "9876543210"})
                html = r_chk.get_data(as_text=True)
                self.assertIn("Meera Joshi", html)
                self.assertIn("UDAAN-0077", html)

                from member_app.services import sync_sponsors_from_hub
                hub_sponsors = sync_sponsors_from_hub()
                self.assertEqual(len(hub_sponsors), 1)
                self.assertEqual(hub_sponsors[0]["name"], "Desert Royals Jewels")

    def test_04_organizer_studio_controls_and_password_reset(self):
        client = self.app.test_client()
        r = client.get("/manage/login")
        csrf = self._get_csrf(r.get_data(as_text=True))

        r_ok = client.post("/manage/login", data={"_csrf": csrf, "password": "StudioPass@123"}, follow_redirects=True)
        self.assertEqual(r_ok.status_code, 200)
        self.assertIn("Organizer Event Studio", r_ok.get_data(as_text=True))
        csrf = self._get_csrf(r_ok.get_data(as_text=True))

        # Import fallback CSV roster
        r_csv = client.post(
            "/manage",
            data={
                "_csrf": csrf,
                "kind": "roster_csv",
                "roster_csv": "Phone,Name,Slab,Zone,Food,Home Club,Payment Status,ID\n9000011111,Kabir Rao,Early Bird,1,Jain,Rotaract Surat,Paid,UDAAN-0099\n",
            },
            follow_redirects=True,
        )
        self.assertIn("Loaded 1 verified member phone(s)", r_csv.get_data(as_text=True))

        # Add sponsor + schedule + poll via Studio
        client.post(
            "/manage",
            data={"_csrf": csrf, "kind": "poll_add", "question": "Next meetup city?", "options": "Udaipur\nGoa\nDaman"},
            follow_redirects=True,
        )
        client.post(
            "/manage",
            data={"_csrf": csrf, "kind": "schedule_add", "day_label": "Day 2", "time_range": "08:00 PM", "title": "Afterparty DJ", "venue": "Sand Dunes"},
            follow_redirects=True,
        )
        r_sp = client.post(
            "/manage",
            data={"_csrf": csrf, "kind": "sponsor_add", "name": "Marwar Silks", "tier": "Gold Partner", "offer_text": "Free Stole"},
            follow_redirects=True,
        )
        self.assertIn("Marwar Silks", r_sp.get_data(as_text=True))

        # Reset Aarav's password -> verify Aarav gets Create Password flow again
        r_rst = client.post("/manage", data={"_csrf": csrf, "kind": "member_reset_pw", "phone": "9825011223"}, follow_redirects=True)
        self.assertIn("Reset login for 9825011223", r_rst.get_data(as_text=True))

        # Check fresh login shows Create Password for Aarav again
        r_out = client.get("/manage/logout", follow_redirects=True)
        csrf = self._get_csrf(r_out.get_data(as_text=True))
        r_chk = client.post("/login", data={"_csrf": csrf, "action": "check_phone", "phone": "9825011223"})
        self.assertIn("Create Your Password", r_chk.get_data(as_text=True))

    def test_05_admin_access_without_phone_number(self):
        client = self.app.test_client()
        r = client.get("/login")
        csrf = self._get_csrf(r.get_data(as_text=True))

        # Typing 'admin' directly in /login jumps to Admin Sign In screen
        r_admin_step = client.post("/login", data={"_csrf": csrf, "action": "check_phone", "phone": "admin"})
        self.assertIn("Admin Sign In", r_admin_step.get_data(as_text=True))
        self.assertIn("No phone number required", r_admin_step.get_data(as_text=True))

        # Dedicated ?mode=admin query works too
        r_mode = client.get("/login?mode=admin")
        self.assertEqual(r_mode.status_code, 200)
        self.assertIn("Admin Sign In", r_mode.get_data(as_text=True))

        # Wrong password rejected
        r_bad = client.post(
            "/login",
            data={"_csrf": csrf, "action": "admin_login", "admin_user": "admin", "password": "wrong-password"},
        )
        self.assertEqual(r_bad.status_code, 401)
        self.assertIn("Invalid Admin username or password", r_bad.get_data(as_text=True))

        # Correct Admin password signs into full Member App + Studio without any phone number
        r_ok = client.post(
            "/login",
            data={"_csrf": csrf, "action": "admin_login", "admin_user": "admin", "password": "StudioPass@123"},
            follow_redirects=True,
        )
        home_html = r_ok.get_data(as_text=True)
        self.assertEqual(r_ok.status_code, 200)
        self.assertIn("UDAAN-ADMIN", home_html)
        self.assertIn('href="/manage"', home_html)

        for path in ("/", "/pass", "/schedule", "/challenge", "/stage", "/memories", "/sponsors", "/certificate", "/feedback", "/profile", "/manage"):
            resp = client.get(path)
            self.assertEqual(resp.status_code, 200, f"Admin GET {path} failed with {resp.status_code}")

        self.assertIn("Admin Access (No Phone)", client.get("/pass").get_data(as_text=True))
        self.assertIn("Admin Session (No Phone Required)", client.get("/profile").get_data(as_text=True))

        cert_png = client.get("/certificate.png")
        self.assertEqual(cert_png.status_code, 200)
        self.assertTrue(cert_png.data.startswith(b"\x89PNG"))
        cert_png.close()

        # Signing out clears both member and organizer admin flags
        client.get("/logout", follow_redirects=True)
        self.assertEqual(client.get("/manage").status_code, 302)

        # Signing in via /manage/login also unlocks Member View without a phone number
        r_ml = client.get("/manage/login")
        csrf_ml = self._get_csrf(r_ml.get_data(as_text=True))
        client.post("/manage/login", data={"_csrf": csrf_ml, "password": "StudioPass@123"}, follow_redirects=True)
        self.assertEqual(client.get("/").status_code, 200)
        self.assertIn("UDAAN-ADMIN", client.get("/").get_data(as_text=True))

    def test_06_scheduled_notifications_webpush_and_ics(self):
        from datetime import datetime
        from member_app.notifications import IST_TZ, run_notification_tick

        client = self.app.test_client()
        r_ml = client.get("/manage/login")
        csrf = self._get_csrf(r_ml.get_data(as_text=True))
        r_m = client.post("/manage/login", data={"_csrf": csrf, "password": "StudioPass@123"}, follow_redirects=True)
        csrf = self._get_csrf(r_m.get_data(as_text=True))

        # 1. VAPID Public Key + Phone Web Push Subscription
        vk = client.get("/api/push/vapid-public-key")
        self.assertEqual(vk.status_code, 200)
        vk_json = vk.get_json()
        self.assertTrue(vk_json["ok"])
        self.assertEqual(len(vk_json["publicKey"]), 87)

        sub_resp = client.post(
            "/api/push/subscribe",
            json={
                "_csrf": csrf,
                "device_label": "iPhone PWA",
                "subscription": {
                    "endpoint": "https://web.push.apple.com/QTestEndpoint123",
                    "keys": {"p256dh": "BTestKey123", "auth": "ATestAuth123"},
                },
            },
        )
        self.assertEqual(sub_resp.status_code, 200)
        self.assertTrue(sub_resp.get_json()["ok"])

        # 2. Add Itinerary Meeting with start_at & verify /itinerary + calendar .ics
        client.post(
            "/manage",
            data={
                "_csrf": csrf,
                "kind": "schedule_add",
                "day_label": "Day 2",
                "time_range": "03:00 PM - 04:00 PM",
                "category": "Meeting",
                "start_at": "2026-12-20T15:00",
                "notify_before_min": "15",
                "title": "Presidential Strategy Meet",
                "venue": "Diwan Hall",
                "dress_code": "Club Blazer",
                "description": "Important district planning meeting.",
            },
            follow_redirects=True,
        )
        itin_resp = client.get("/itinerary?cat=Meeting")
        self.assertEqual(itin_resp.status_code, 200)
        itin_html = itin_resp.get_data(as_text=True)
        self.assertIn("Presidential Strategy Meet", itin_html)
        ics_match = re.search(r'href="(/schedule/\d+/calendar\.ics)"', itin_html)
        self.assertIsNotNone(ics_match)
        ics_dl = client.get(ics_match.group(1))
        self.assertEqual(ics_dl.status_code, 200)
        ics_text = ics_dl.get_data(as_text=True)
        self.assertIn("BEGIN:VCALENDAR", ics_text)
        self.assertIn("TRIGGER:-PT15M", ics_text)

        # 3. Schedule a custom notification & dispatch notifications via mocked pywebpush
        client.post(
            "/manage",
            data={
                "_csrf": csrf,
                "kind": "notify_send",
                "when": "schedule",
                "scheduled_for": "2026-12-20T18:30",
                "category": "Gala",
                "link_url": "/schedule",
                "title": "Desert Buses Boarding Soon",
                "body": "Buses depart Courtyard Gate 2 at 6:45 PM sharp.",
            },
            follow_redirects=True,
        )
        alerts_html = client.get("/alerts").get_data(as_text=True)
        self.assertIn("Desert Buses Boarding Soon", alerts_html)
        self.assertIn("Presidential Strategy Meet", alerts_html)

        with patch("pywebpush.webpush") as mock_push:
            # 12 minutes before meeting -> triggers pre-session notification once
            r1 = run_notification_tick(datetime(2026, 12, 20, 14, 48, tzinfo=IST_TZ))
            self.assertEqual(r1["notifications_fired"], 1)
            self.assertEqual(r1["pushes_sent"], 1)
            self.assertEqual(mock_push.call_count, 1)

            # Re-running 1 min later does NOT duplicate
            r_dup = run_notification_tick(datetime(2026, 12, 20, 14, 49, tzinfo=IST_TZ))
            self.assertEqual(r_dup["notifications_fired"], 0)

            # At exact start time -> fires Starting Now
            r2 = run_notification_tick(datetime(2026, 12, 20, 15, 2, tzinfo=IST_TZ))
            self.assertEqual(r2["notifications_fired"], 1)

            # At 18:31 IST -> fires scheduled Gala bus notification
            r3 = run_notification_tick(datetime(2026, 12, 20, 18, 31, tzinfo=IST_TZ))
            self.assertEqual(r3["notifications_fired"], 1)
            self.assertEqual(mock_push.call_count, 3)

        # 4. In-app polling returns newly dispatched alerts cleanly
        poll_resp = client.get("/api/alerts/poll?since_id=0")
        self.assertEqual(poll_resp.status_code, 200)
        poll_json = poll_resp.get_json()
        self.assertGreaterEqual(len(poll_json["new_alerts"]), 3)
        titles = [a["title"] for a in poll_json["new_alerts"]]
        self.assertIn("Desert Buses Boarding Soon", titles)

    def test_07_smooth_ajax_interactions(self):
        client = self.app.test_client()
        r_ml = client.get("/manage/login")
        csrf = self._get_csrf(r_ml.get_data(as_text=True))
        r_ok = client.post("/manage/login", data={"_csrf": csrf, "password": "StudioPass@123"}, follow_redirects=True)
        csrf = self._get_csrf(r_ok.get_data(as_text=True))
        ajax_headers = {"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"}

        # 1. Challenge toggle JSON (backwards-compatible endpoint)
        ch_resp = client.post(
            "/challenge/toggle",
            json={"_csrf": csrf, "task_key": "connect_1", "note": "Met Zone 1!"},
            headers=ajax_headers,
        )
        self.assertEqual(ch_resp.status_code, 200)
        ch_json = ch_resp.get_json()
        self.assertTrue(ch_json["ok"])
        self.assertEqual(ch_json["state"], "done")
        self.assertGreaterEqual(ch_json["done_cnt"], 1)

        # 2. Poll vote JSON
        st_html = client.get("/stage").get_data(as_text=True)
        pid = re.search(r'action="/polls/(\d+)/vote"', st_html).group(1)
        pv = client.post(f"/polls/{pid}/vote", json={"_csrf": csrf, "option_idx": 1}, headers=ajax_headers)
        self.assertEqual(pv.status_code, 200)
        pv_json = pv.get_json()
        self.assertTrue(pv_json["ok"])
        self.assertEqual(pv_json["my_choice"], 1)
        self.assertGreaterEqual(pv_json["total_votes"], 1)

        # 3. Stage Q&A ask + upvote JSON
        qa = client.post("/qna/ask", json={"_csrf": csrf, "question": "Super smooth AJAX Q&A!"}, headers=ajax_headers)
        self.assertEqual(qa.status_code, 200)
        qa_json = qa.get_json()
        self.assertTrue(qa_json["ok"])
        qid = qa_json["item"]["id"]
        qu = client.post(f"/qna/{qid}/upvote", json={"_csrf": csrf}, headers=ajax_headers)
        self.assertEqual(qu.status_code, 200)
        self.assertFalse(qu.get_json()["i_upvoted"])

        # 4. Memory like JSON
        client.post(
            "/memories",
            data={"_csrf": csrf, "caption": "Smooth iOS photo!", "photo": (self._make_jpeg_bytes((180, 60, 120)), "smooth.jpg")},
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        m_html = client.get("/memories").get_data(as_text=True)
        mid = re.search(r'action="/memories/(\d+)/like"', m_html).group(1)
        ml = client.post(f"/memories/{mid}/like", json={"_csrf": csrf}, headers=ajax_headers)
        self.assertEqual(ml.status_code, 200)
        ml_json = ml.get_json()
        self.assertTrue(ml_json["ok"])
        self.assertTrue(ml_json["i_liked"])
        self.assertEqual(ml_json["likes"], 1)

    def test_08_realtime_pin_connect_and_live_trivia(self):
        from member_app.db import db_conn

        # Register 2nd real delegate from Zone 3 via Organizer fallback CSV + phone signup
        client_org = self.app.test_client()
        r_ml = client_org.get("/manage/login")
        csrf_o = self._get_csrf(r_ml.get_data(as_text=True))
        r_m = client_org.post("/manage/login", data={"_csrf": csrf_o, "password": "StudioPass@123"}, follow_redirects=True)
        csrf_o = self._get_csrf(r_m.get_data(as_text=True))
        client_org.post(
            "/manage",
            data={
                "_csrf": csrf_o,
                "kind": "roster_csv",
                "roster_csv": "Phone,Name,Slab,Zone,Food,Home Club,Payment Status,ID\n9811100222,Priya Verma,OG Gang,Zone 3,Jain,Rotaract Rajkot,Paid,UDAAN-0088\n",
            },
            follow_redirects=True,
        )

        # Launch a fresh Live Trivia question with notify_all
        r_triv = client_org.post(
            "/manage",
            data={
                "_csrf": csrf_o,
                "kind": "trivia_add",
                "question": "Which folk dance is famous in Jaisalmer dunes?",
                "options": "Kalbeliya\nKathak\nBhangra\nGarba",
                "correct_idx": "0",
                "points": "150",
                "notify_all": "0",
            },
            follow_redirects=True,
        )
        self.assertIn("Live Trivia question published!", r_triv.get_data(as_text=True))

        # Priya creates account -> gets her unique 4-digit Game PIN
        c_priya = self.app.test_client()
        r_p = c_priya.get("/login")
        csrf_p = self._get_csrf(r_p.get_data(as_text=True))
        c_priya.post("/login", data={"_csrf": csrf_p, "action": "check_phone", "phone": "9811100222"})
        c_priya.post(
            "/login",
            data={"_csrf": csrf_p, "action": "create_password", "phone": "9811100222", "password": "priya@123", "confirm_password": "priya@123"},
            follow_redirects=True,
        )
        c_priya.get("/games")
        with db_conn() as con:
            priya_acc = dict(con.execute("SELECT * FROM mc_accounts WHERE phone_digits = '9811100222'").fetchone())
        priya_pin = priya_acc["game_pin"]
        self.assertEqual(len(priya_pin), 4)

        # Also create 2 more delegates ("Kabir", "Nisha") + Zone 2 delegate ("Rohan Nair") so Rohan catches 3 delegates and unlocks HIGH FIVE FINISHER!
        client_org.post(
            "/manage",
            data={
                "_csrf": csrf_o,
                "kind": "roster_csv",
                "roster_csv": (
                    "Phone,Name,Slab,Zone,Food,Home Club,Payment Status,ID\n"
                    "9822200333,Rohan Nair,Early Bird,Zone 2,Regular,Rotaract Surat,Paid,UDAAN-0091\n"
                    "9833300444,Nisha Patel,VIP Pass,Zone 1,Jain,Rotaract Baroda,Paid,UDAAN-0092\n"
                    "9844400555,Kabir Mehta,Early Bird,Zone 2,Regular,Rotaract Anand,Paid,UDAAN-0093\n"
                ),
            },
            follow_redirects=True,
        )
        for ph_i, nm_i, pw_i in (("9822200333", "Rohan", "rohan@123"), ("9833300444", "Nisha", "nisha@123"), ("9844400555", "Kabir", "kabir@123")):
            ci = self.app.test_client()
            ri = ci.get("/login")
            ci_csrf = self._get_csrf(ri.get_data(as_text=True))
            ci.post("/login", data={"_csrf": ci_csrf, "action": "check_phone", "phone": ph_i})
            ci.post(
                "/login",
                data={"_csrf": ci_csrf, "action": "create_password", "phone": ph_i, "password": pw_i, "confirm_password": pw_i},
                follow_redirects=True,
            )
            if ph_i == "9822200333":
                c_rohan = ci

        r_g = c_rohan.get("/catch")
        csrf_r = self._get_csrf(r_g.get_data(as_text=True))
        ajax_r = {"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"}

        # Wrong PIN rejected
        bad_pin = c_rohan.post(
            "/games/connect",
            json={"_csrf": csrf_r, "partner_code": "UDAAN-0088", "partner_pin": "0000"},
            headers=ajax_r,
        )
        self.assertEqual(bad_pin.status_code, 400)
        self.assertFalse(bad_pin.get_json()["ok"])

        # Catch #1: Rohan (Zone 2) catches Priya (OG Gang, Zone 3) -> Epic +75 XP Cross-Zone!
        ok_conn = c_rohan.post(
            "/games/connect",
            json={"_csrf": csrf_r, "partner_code": "0088", "partner_pin": priya_pin},
            headers=ajax_r,
        )
        self.assertEqual(ok_conn.status_code, 200)
        cjson = ok_conn.get_json()
        self.assertTrue(cjson["ok"])
        self.assertTrue(cjson["is_cross_zone"])
        self.assertEqual(cjson["rarity"], "Epic")
        self.assertEqual(cjson["points_earned"], 75)

        # Duplicate pair rejected (even from Priya's side!)
        g_priya = c_priya.get("/games")
        csrf_p2 = self._get_csrf(g_priya.get_data(as_text=True))
        with db_conn() as con:
            rohan_pin = con.execute("SELECT game_pin FROM mc_accounts WHERE phone_digits='9822200333'").fetchone()["game_pin"]
            nisha_pin = con.execute("SELECT game_pin FROM mc_accounts WHERE phone_digits='9833300444'").fetchone()["game_pin"]
            kabir_pin = con.execute("SELECT game_pin FROM mc_accounts WHERE phone_digits='9844400555'").fetchone()["game_pin"]
        dup_conn = c_priya.post(
            "/games/connect",
            json={"_csrf": csrf_p2, "partner_code": "UDAAN-0091", "partner_pin": rohan_pin},
            headers=ajax_r,
        )
        self.assertEqual(dup_conn.status_code, 400)
        self.assertIn("Already in your Dex!", dup_conn.get_json()["error"])

        # Catch #2: Nisha (VIP Pass, Zone 1) -> Legendary +100 XP!
        nisha_conn = c_rohan.post(
            "/games/connect",
            json={"_csrf": csrf_r, "partner_code": "UDAAN-0092", "partner_pin": nisha_pin},
            headers=ajax_r,
        )
        self.assertEqual(nisha_conn.status_code, 200)
        self.assertEqual(nisha_conn.get_json()["rarity"], "Legendary")
        self.assertEqual(nisha_conn.get_json()["points_earned"], 100)

        # Catch #3: Kabir (Early Bird, Zone 2 same zone) -> Common +25 XP + unlocks catch_3 milestone!
        kabir_conn = c_rohan.post(
            "/games/connect",
            json={"_csrf": csrf_r, "partner_code": "UDAAN-0093", "partner_pin": kabir_pin},
            headers=ajax_r,
        )
        self.assertEqual(kabir_conn.status_code, 200)
        self.assertEqual(kabir_conn.get_json()["rarity"], "Common")
        self.assertEqual(kabir_conn.get_json()["points_earned"], 25)
        self.assertEqual(kabir_conn.get_json()["caught_count"], 3)

        # Verify People Directory search & Caught indicator + Privacy
        rohan_ppl = c_rohan.get("/people?q=Priya").get_data(as_text=True)
        self.assertIn("Priya Verma", rohan_ppl)
        self.assertIn("Caught", rohan_ppl)
        self.assertNotIn("9811100222", rohan_ppl)

        # Selfie Frame base64 image upload on /memories
        import base64
        b64_jpg = "data:image/jpeg;base64," + base64.b64encode(self._make_jpeg_bytes((220, 90, 130)).getvalue()).decode("ascii")
        r_selfie = c_rohan.post(
            "/memories",
            data={"_csrf": csrf_r, "caption": "Selfie Frame at Sam Dunes!", "photo_data": b64_jpg},
            follow_redirects=True,
        )
        self.assertEqual(r_selfie.status_code, 200)
        self.assertIn("Selfie Frame at Sam Dunes!", r_selfie.get_data(as_text=True))

        # Explore Jaisalmer spots marks stage_vote milestone -> all 5 milestones unlocked!
        exp_r = c_rohan.get("/explore")
        self.assertEqual(exp_r.status_code, 200)

        # Rohan plays Live Trivia (correctly picks option 0 -> +150 pts; 2nd attempt rejected 409!)
        g_html = c_rohan.get("/games").get_data(as_text=True)
        qid_m = re.search(r'action="/games/trivia/(\d+)/answer"', g_html)
        self.assertIsNotNone(qid_m)
        qid = qid_m.group(1)
        tr_ok = c_rohan.post(f"/games/trivia/{qid}/answer", json={"_csrf": csrf_r, "option_idx": 0}, headers=ajax_r)
        self.assertEqual(tr_ok.status_code, 200)
        self.assertTrue(tr_ok.get_json()["is_correct"])
        self.assertEqual(tr_ok.get_json()["points_earned"], 150)

        tr_dup = c_rohan.post(f"/games/trivia/{qid}/answer", json={"_csrf": csrf_r, "option_idx": 1}, headers=ajax_r)
        self.assertEqual(tr_dup.status_code, 409)

        cert_html = c_rohan.get("/certificate").get_data(as_text=True)
        self.assertIn("HIGH FIVE FINISHER", cert_html)

        # Live Zone War & Leaderboard JSON reflects real scores
        state_json = c_rohan.get("/api/games/state").get_json()
        self.assertTrue(state_json["ok"])
        self.assertGreaterEqual(state_json["my_points"], 350)
        zones_map = {z["zone"]: z["total_pts"] for z in state_json["zone_wars"]}
        self.assertIn("Zone 2", zones_map)
        self.assertIn("Zone 3", zones_map)


if __name__ == "__main__":
    unittest.main()
