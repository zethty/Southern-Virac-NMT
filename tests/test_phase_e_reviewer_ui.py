import json
import os
import re
import socket
import threading
import time
import unittest
import urllib.error
import urllib.request
import uuid
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

os.environ["TRANSLATOR_DB_MODE"] = "test"
os.environ["TRANSLATOR_COOKIE_SECURE"] = "false"
os.environ["TRANSLATOR_ENV"] = "test"

import uvicorn

import app.main as app_main
from app import database
from app.auth import LoginAttemptLimiter
from app.database import (
    cleanup_expired_anonymous_owners,
    cleanup_expired_sessions,
    create_reviewer,
    get_connection,
    initialize_database,
    save_feedback,
    save_translation,
)
from database_test_support import configure_isolated_test_database

from app.main import app


WORKSPACE = Path(__file__).resolve().parents[1]


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, file, code, message, headers, new_url):
        return None


class HttpResponse:
    def __init__(self, status, headers, body):
        self.status_code = status
        self.headers = {
            name.lower(): value for name, value in headers.items()
        }
        self.text = body.decode("utf-8", errors="replace")

    def json(self):
        return json.loads(self.text)


class HttpClient:
    def __init__(self, base_url):
        self.base_url = base_url
        self.no_redirect_opener = urllib.request.build_opener(
            NoRedirectHandler()
        )

    def request(
        self,
        method,
        path,
        payload=None,
        headers=None,
        follow_redirects=True,
    ):
        request_headers = dict(headers or {})
        if method in ("POST", "PATCH"):
            request_headers.setdefault("Origin", self.base_url)

        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            request_headers.setdefault("Content-Type", "application/json")

        request = urllib.request.Request(
            self.base_url + path,
            data=data,
            headers=request_headers,
            method=method,
        )
        open_url = (
            urllib.request.urlopen
            if follow_redirects
            else self.no_redirect_opener.open
        )
        try:
            with open_url(request, timeout=15) as response:
                return HttpResponse(
                    response.status,
                    response.headers,
                    response.read(),
                )
        except urllib.error.HTTPError as error:
            return HttpResponse(
                error.code,
                error.headers,
                error.read(),
            )

    def get(self, path, headers=None, follow_redirects=True):
        return self.request(
            "GET",
            path,
            headers=headers,
            follow_redirects=follow_redirects,
        )

    def post(self, path, payload=None, headers=None):
        return self.request("POST", path, payload, headers)

    def patch(self, path, payload=None, headers=None):
        return self.request("PATCH", path, payload, headers)


def database_snapshot():
    with closing(get_connection()) as connection:
        return {
            table: [
                tuple(row)
                for row in connection.execute(
                    f"SELECT * FROM {table} ORDER BY id"
                ).fetchall()
            ]
            for table in (
                "translation_history",
                "translation_feedback",
                "reviewers",
                "reviewer_sessions",
                "anonymous_browser_owners",
            )
        }


class PhaseEReviewerUiIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        configure_isolated_test_database(cls)
        if database.DATABASE_PATH != (
            database.DATABASE_DIR / "translator_test.db"
        ):
            raise AssertionError("Phase E requires an isolated test database.")

        initialize_database()
        cleanup_expired_sessions()
        cleanup_expired_anonymous_owners()
        cls.baseline_snapshot = database_snapshot()

        cls.reviewer_ids = []
        cls.translation_ids = []
        cls.feedback_ids = {}
        cls.reviewed_feedback_ids = {}
        cls.reviewed_fixture_states = (
            ("approved_seed", "approved", False),
            ("legacy_approved", "approved", True),
            ("rejected_seed", "rejected", False),
            ("legacy_rejected", "rejected", True),
        )
        cls.server = None
        cls.server_thread = None
        cls.client = None
        cls.addClassCleanup(cls._cleanup)

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()

        cls.server = uvicorn.Server(
            uvicorn.Config(
                app,
                host="127.0.0.1",
                port=port,
                log_level="critical",
                proxy_headers=False,
            )
        )
        cls.server_thread = threading.Thread(
            target=cls.server.run,
            daemon=True,
        )
        cls.server_thread.start()
        cls.client = HttpClient(f"http://127.0.0.1:{port}")

        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(
                    cls.client.base_url + "/api/v1/health",
                    timeout=1,
                ):
                    break
            except Exception:
                time.sleep(0.05)
        else:
            raise AssertionError("Phase E test server did not start.")

        cls.username = f"phasee_{uuid.uuid4().hex[:12]}"
        cls.password = "PhaseE-Reviewer-Integration-Password-2026"
        cls.full_name = "Phase E Temporary Reviewer"
        cls.reviewer_id = create_reviewer(
            cls.username,
            cls.password,
            cls.full_name,
        )
        cls.reviewer_ids.append(cls.reviewer_id)

        for label in ("approve", "reject", "conflict"):
            translation_id = save_translation({
                "source_text": f"Phase E original text {label}",
                "translated_text": f"Phase E generated translation {label}",
                "source_language": "Southern Virac",
                "target_language": "English",
                "confidence": None,
                "latency_ms": 0.1,
                "model_status": "test_fixture",
            })
            cls.translation_ids.append(translation_id)
            cls.feedback_ids[label] = save_feedback(
                translation_id=translation_id,
                rating="needs_improvement",
                corrected_translation=f"Phase E suggested correction {label}",
            )

        for label, status, legacy in cls.reviewed_fixture_states:
            translation_id = save_translation({
                "source_text": f"Phase E original text {label}",
                "translated_text": f"Phase E generated translation {label}",
                "source_language": "Southern Virac",
                "target_language": "English",
                "confidence": None,
                "latency_ms": 0.1,
                "model_status": "test_fixture",
            })
            cls.translation_ids.append(translation_id)
            feedback_id = save_feedback(
                translation_id=translation_id,
                rating="needs_improvement",
                corrected_translation=f"Phase E suggested correction {label}",
            )
            cls.reviewed_feedback_ids[label] = feedback_id
            if legacy:
                with closing(database.get_connection()) as connection:
                    with connection:
                        connection.execute(
                            """
                            UPDATE translation_feedback
                            SET review_status = ?, reviewed_by = NULL,
                                reviewed_at = NULL
                            WHERE id = ?
                            """,
                            (status, feedback_id),
                        )
            else:
                database.update_feedback_status(
                    feedback_id,
                    status,
                    cls.reviewer_id,
                )

    def setUp(self):
        app_main.login_attempt_limiter.clear()
        all_feedback_ids = (
            list(self.feedback_ids.values())
            + list(self.reviewed_feedback_ids.values())
        )
        with closing(database.get_connection()) as connection:
            with connection:
                for feedback_id in all_feedback_ids:
                    connection.execute(
                        """
                        UPDATE translation_feedback
                        SET review_status = 'pending', reviewed_by = NULL,
                            reviewed_at = NULL
                        WHERE id = ?
                        """,
                        (feedback_id,),
                    )

        for label, status, legacy in self.reviewed_fixture_states:
            feedback_id = self.reviewed_feedback_ids[label]
            if legacy:
                with closing(database.get_connection()) as connection:
                    with connection:
                        connection.execute(
                            """
                            UPDATE translation_feedback
                            SET review_status = ?, reviewed_by = NULL,
                                reviewed_at = NULL
                            WHERE id = ?
                            """,
                            (status, feedback_id),
                        )
            else:
                database.update_feedback_status(
                    feedback_id,
                    status,
                    self.reviewer_id,
                )

    @classmethod
    def _cleanup(cls):
        try:
            if cls.server is not None:
                cls.server.should_exit = True
            if cls.server_thread is not None:
                cls.server_thread.join(timeout=10)
        finally:
            if cls.translation_ids or cls.reviewer_ids:
                with closing(get_connection()) as connection:
                    with connection:
                        for translation_id in cls.translation_ids:
                            connection.execute(
                                "DELETE FROM translation_feedback "
                                "WHERE translation_id = ?",
                                (translation_id,),
                            )
                            connection.execute(
                                "DELETE FROM translation_history WHERE id = ?",
                                (translation_id,),
                            )
                        for reviewer_id in cls.reviewer_ids:
                            connection.execute(
                                "DELETE FROM reviewer_sessions "
                                "WHERE reviewer_id = ?",
                                (reviewer_id,),
                            )
                            connection.execute(
                                "DELETE FROM reviewers WHERE id = ?",
                                (reviewer_id,),
                            )
            app_main.login_attempt_limiter.clear()

        if hasattr(cls, "baseline_snapshot"):
            if database_snapshot() != cls.baseline_snapshot:
                raise AssertionError(
                    "Phase E tests changed baseline database records."
                )

            with closing(get_connection()) as connection:
                if connection.execute(
                    "PRAGMA integrity_check"
                ).fetchone()[0] != "ok":
                    raise AssertionError(
                        "Phase E test database integrity check failed."
                    )
                if connection.execute(
                    "PRAGMA foreign_key_check"
                ).fetchall():
                    raise AssertionError(
                        "Phase E test database has foreign-key violations."
                    )

    def auth_headers(self, token):
        return {"Cookie": f"reviewer_session={token}"}

    def login(self):
        response = self.client.post(
            "/api/v1/auth/login",
            payload={
                "username": self.username,
                "password": self.password,
            },
        )
        match = re.search(
            r"reviewer_session=([^;]+)",
            response.headers.get("set-cookie", ""),
        )
        return response, match.group(1) if match else None

    def assert_no_store(self, response):
        self.assertEqual(
            response.headers.get("cache-control"),
            "no-store",
        )

    def test_reviewer_pages_are_available_and_dashboard_is_server_gated(self):
        login_page = self.client.get("/reviewer/login")
        self.assertEqual(login_page.status_code, 200)
        self.assert_no_store(login_page)
        self.assertIn("reviewer-login.js", login_page.text)
        self.assertIn('autocomplete="current-password"', login_page.text)
        self.assertIn("Return to the public translation interface", login_page.text)

        unauthorized = self.client.get(
            "/reviewer/dashboard",
            follow_redirects=False,
        )
        self.assertEqual(unauthorized.status_code, 303)
        self.assertEqual(
            unauthorized.headers.get("location"),
            "/reviewer/login",
        )
        self.assert_no_store(unauthorized)
        self.assertNotIn(self.username, unauthorized.text)

        malformed = self.client.get(
            "/reviewer/dashboard",
            headers={"Cookie": "reviewer_session=malformed"},
            follow_redirects=False,
        )
        self.assertEqual(malformed.status_code, 303)
        self.assert_no_store(malformed)

        login, token = self.login()
        self.assertEqual(login.status_code, 200)
        self.assertIsNotNone(token)
        self.assertNotIn(token, login.text)
        self.assert_no_store(login)

        dashboard = self.client.get(
            "/reviewer/dashboard",
            headers=self.auth_headers(token),
            follow_redirects=False,
        )
        self.assertEqual(dashboard.status_code, 200)
        self.assert_no_store(dashboard)
        self.assertIn("reviewer-dashboard.js", dashboard.text)
        self.assertNotIn(self.username, dashboard.text)
        self.assertNotIn(token, dashboard.text)

        me = self.client.get(
            "/api/v1/auth/me",
            headers=self.auth_headers(token),
        )
        self.assertEqual(me.status_code, 200)
        self.assert_no_store(me)
        self.assertEqual(me.json()["username"], self.username)

    def test_login_rate_limit_returns_retry_after_without_disclosure(self):
        limiter = LoginAttemptLimiter(
            username_limit=1,
            ip_limit=30,
            max_buckets=32,
        )
        with patch.object(app_main, "login_attempt_limiter", limiter):
            failed = self.client.post(
                "/api/v1/auth/login",
                payload={
                    "username": self.username,
                    "password": "Wrong-PhaseE-Password",
                },
            )
            limited = self.client.post(
                "/api/v1/auth/login",
                payload={
                    "username": self.username,
                    "password": "Wrong-PhaseE-Password",
                },
            )

        self.assertEqual(failed.status_code, 401)
        self.assertEqual(limited.status_code, 429)
        self.assertTrue(int(limited.headers.get("retry-after", "0")) > 0)
        self.assert_no_store(limited)
        self.assertNotIn(self.username, limited.text)
        self.assertFalse(limited.headers.get("set-cookie"))

    def test_authenticated_listing_paginates_and_exposes_review_accountability(self):
        login, token = self.login()
        self.assertEqual(login.status_code, 200)
        headers = self.auth_headers(token)

        first = self.client.get(
            "/api/v1/feedback?review_status=pending&limit=2&offset=0",
            headers=headers,
        )
        second = self.client.get(
            "/api/v1/feedback?review_status=pending&limit=2&offset=2",
            headers=headers,
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        for response in (first, second):
            self.assert_no_store(response)

        self.assertEqual(first.json()["total_count"], 3)
        self.assertEqual(first.json()["count"], 2)
        self.assertEqual(first.json()["offset"], 0)
        self.assertEqual(second.json()["total_count"], 3)
        self.assertEqual(second.json()["count"], 1)
        found_ids = {
            record["id"]
            for page in (first.json(), second.json())
            for record in page["records"]
        }
        self.assertEqual(found_ids, set(self.feedback_ids.values()))

        all_feedback = self.client.get(
            "/api/v1/feedback?limit=2&offset=2",
            headers=headers,
        )
        self.assertEqual(all_feedback.status_code, 200)
        self.assertGreater(all_feedback.json()["total_count"], 2)

        baseline_reviewed_id = self.reviewed_feedback_ids["legacy_approved"]
        historical = self.client.get(
            f"/api/v1/feedback/{baseline_reviewed_id}",
            headers=headers,
        )
        self.assertEqual(historical.status_code, 200)
        self.assert_no_store(historical)
        self.assertIsNone(historical.json()["reviewer_name"])
        self.assertIsNone(historical.json()["reviewed_at"])

    def test_review_decisions_update_identity_conflicts_and_statistics(self):
        login, token = self.login()
        self.assertEqual(login.status_code, 200)
        headers = self.auth_headers(token)

        for label, decision in (("approve", "approved"), ("reject", "rejected")):
            reviewed = self.client.patch(
                f"/api/v1/feedback/{self.feedback_ids[label]}/review",
                payload={"review_status": decision},
                headers=headers,
            )
            self.assertEqual(reviewed.status_code, 200)
            self.assert_no_store(reviewed)

            details = self.client.get(
                f"/api/v1/feedback/{self.feedback_ids[label]}",
                headers=headers,
            )
            self.assertEqual(details.status_code, 200)
            self.assert_no_store(details)
            self.assertEqual(details.json()["review_status"], decision)
            self.assertEqual(details.json()["reviewer_name"], self.full_name)
            self.assertEqual(details.json()["reviewer_username"], self.username)
            self.assertTrue(details.json()["reviewed_at"])

            conflict = self.client.patch(
                f"/api/v1/feedback/{self.feedback_ids[label]}/review",
                payload={"review_status": decision},
                headers=headers,
            )
            self.assertEqual(conflict.status_code, 409)
            self.assert_no_store(conflict)

        statistics = self.client.get(
            "/api/v1/feedback/review-statistics",
            headers=headers,
        )
        self.assertEqual(statistics.status_code, 200)
        self.assert_no_store(statistics)
        self.assertEqual(statistics.json()["pending"], 1)
        self.assertGreaterEqual(statistics.json()["approved"], 3)
        self.assertGreaterEqual(statistics.json()["rejected"], 3)

    def test_frontend_uses_safe_rendering_and_preserves_public_entry_point(self):
        login_script = (
            WORKSPACE / "static" / "reviewer-login.js"
        ).read_text(encoding="utf-8")
        dashboard_script = (
            WORKSPACE / "static" / "reviewer-dashboard.js"
        ).read_text(encoding="utf-8")
        public_page = (
            WORKSPACE / "templates" / "index.html"
        ).read_text(encoding="utf-8")
        dashboard_page = (
            WORKSPACE / "templates" / "reviewer_dashboard.html"
        ).read_text(encoding="utf-8")

        for script in (login_script, dashboard_script):
            self.assertNotIn("innerHTML", script)
            self.assertNotIn("localStorage", script)
            self.assertNotIn("sessionStorage", script)
        self.assertIn("textContent", dashboard_script)
        self.assertIn('href="/reviewer/login"', public_page)
        self.assertIn("id=\"feedback-filter\"", dashboard_page)
        self.assertIn("id=\"feedback-previous\"", dashboard_page)
        self.assertIn("id=\"feedback-next\"", dashboard_page)
        self.assertIn("reviewed by", dashboard_script.lower())
        self.assertIn("not recorded", dashboard_script.lower())


if __name__ == "__main__":
    unittest.main(verbosity=2)
