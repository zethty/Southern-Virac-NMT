import os
import re
import hashlib
import unittest
import uuid
import json
import socket
import threading
import time
import subprocess
import sys
import urllib.error
import urllib.request
from contextlib import closing

os.environ["TRANSLATOR_DB_MODE"] = "test"
os.environ["TRANSLATOR_COOKIE_SECURE"] = "false"
os.environ["TRANSLATOR_ENV"] = "test"

import uvicorn

from app.auth import hash_session_token
from app.auth import generate_session_token
from app.database import (
    DATABASE_MODE,
    DATABASE_PATH,
    DATABASE_DIR,
    cleanup_expired_sessions,
    create_reviewer,
    get_connection,
    get_reviewer_session,
    revoke_reviewer_session,
    set_reviewer_active,
)
from app.main import app


class HttpResponse:
    def __init__(self, status, headers, body):
        self.status_code = status
        self.headers = {name.lower(): value for name, value in headers.items()}
        self.text = body.decode("utf-8")

    def json(self):
        return json.loads(self.text)


class HttpClient:
    def __init__(self, base_url):
        self.base_url = base_url

    def post(self, path, payload=None, headers=None):
        data = None
        request_headers = {"Origin": self.base_url}
        request_headers.update(headers or {})
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            request_headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            self.base_url + path,
            data=data,
            headers=request_headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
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

    def get(self, path, headers=None):
        request = urllib.request.Request(
            self.base_url + path,
            headers=headers or {},
            method="GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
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


def table_counts(connection):
    names = (
        "translation_history",
        "translation_feedback",
        "reviewers",
        "reviewer_sessions",
        "anonymous_browser_owners",
    )
    return {
        name: connection.execute(
            f"SELECT COUNT(*) FROM {name}"
        ).fetchone()[0]
        for name in names
    }


def snapshot_tables():
    with closing(get_connection()) as connection:
        snapshots = {}
        for table in (
            "translation_history",
            "translation_feedback",
            "reviewers",
            "reviewer_sessions",
            "anonymous_browser_owners",
        ):
            rows = connection.execute(
                f"SELECT * FROM {table} ORDER BY id"
            ).fetchall()
            snapshots[table] = [tuple(row) for row in rows]
        return snapshots


def file_digest(path):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.digest()


class PhaseALoginIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if DATABASE_MODE != "test":
            raise AssertionError("Tests must run in test database mode.")
        if DATABASE_PATH.name != "translator_test.db":
            raise AssertionError("Tests must use translator_test.db.")
        if DATABASE_PATH.resolve() != (
            DATABASE_DIR / "translator_test.db"
        ).resolve():
            raise AssertionError("HTTP server must use translator_test.db.")

        production_path = DATABASE_DIR / "translator.db"
        cls.production_digest = (
            file_digest(production_path)
            if production_path.exists()
            else None
        )

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()

        config = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
        )
        cls.server = uvicorn.Server(config)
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
            raise AssertionError("Test HTTP server did not start.")

        cls.baseline_snapshot = snapshot_tables()
        with closing(get_connection()) as connection:
            cls.baseline_counts = table_counts(connection)

        cls.created_reviewer_ids = []
        cls.password = "PhaseA-Test-Password-2026"
        cls.usernames = []
        cls.reviewer_ids_by_username = {}

        for label in ("alpha", "beta"):
            username = f"phasea_{label}_{uuid.uuid4().hex[:10]}"
            reviewer_id = create_reviewer(
                username=username,
                password=cls.password,
                full_name=f"Phase A {label.title()}",
            )
            cls.created_reviewer_ids.append(reviewer_id)
            cls.usernames.append(username)
            cls.reviewer_ids_by_username[username] = reviewer_id

    @classmethod
    def tearDownClass(cls):
        try:
            with closing(get_connection()) as connection:
                for reviewer_id in cls.created_reviewer_ids:
                    connection.execute(
                        "DELETE FROM reviewers WHERE id = ?",
                        (reviewer_id,),
                    )
                connection.commit()
        finally:
            cls.server.should_exit = True
            cls.server_thread.join(timeout=10)

        if snapshot_tables() != cls.baseline_snapshot:
            raise AssertionError(
                "Test-created database records were not fully cleaned up."
            )

        production_path = DATABASE_DIR / "translator.db"
        if cls.production_digest is not None and file_digest(
            production_path
        ) != cls.production_digest:
            raise AssertionError(
                "Production database changed during integration tests."
            )

        with closing(get_connection()) as connection:
            if table_counts(connection) != cls.baseline_counts:
                raise AssertionError(
                    "Test database record counts changed after cleanup."
                )

    def assert_safe_auth_failure(self, response, forbidden_values):
        self.assertIn(response.status_code, (401, 422))
        body = response.text
        for value in forbidden_values:
            if value in body:
                self.fail("Authentication error response disclosed sensitive data.")
        for forbidden in (
            "password_hash",
            "token_hash",
            "reviewer_session",
            "traceback",
            "sqlite",
            "SELECT ",
            "translator.db",
            "translator_test.db",
        ):
            self.assertNotIn(forbidden.lower(), body.lower())
        self.assertEqual(
            response.headers.get("cache-control"),
            "no-store",
        )
        self.assertNotIn("set-cookie", {
            name.lower() for name in response.headers
        })

    def login(self, username):
        response = self.client.post(
            "/api/v1/auth/login",
            payload={"username": username, "password": self.password},
        )
        cookie = response.headers.get("set-cookie", "")
        match = re.search(r"reviewer_session=([^;]+)", cookie)
        return response, match.group(1) if match else None

    def test_failed_logins_are_generic_cache_safe_and_preserve_data(self):
        wrong_password = "Wrong-Password-Only-For-Test"
        nonexistent_username = f"missing_{uuid.uuid4().hex}"

        with closing(get_connection()) as connection:
            before_sessions = table_counts(connection)["reviewer_sessions"]
            before = snapshot_tables()

        wrong = self.client.post(
            "/api/v1/auth/login",
            payload={"username": self.usernames[0], "password": wrong_password},
        )
        missing = self.client.post(
            "/api/v1/auth/login",
            payload={"username": nonexistent_username, "password": wrong_password},
        )

        self.assertEqual(wrong.status_code, 401)
        self.assertEqual(missing.status_code, 401)
        self.assertEqual(wrong.json(), missing.json())
        self.assert_safe_auth_failure(
            wrong,
            (wrong_password, self.usernames[0], "Phase A Alpha"),
        )
        self.assert_safe_auth_failure(
            missing,
            (wrong_password, nonexistent_username, "Phase A Alpha"),
        )

        validation = self.client.post(
            "/api/v1/auth/login",
            payload={
                "username": "ab",
                "password": "Short-Secret-Value",
            },
        )
        self.assertEqual(validation.status_code, 422)
        self.assert_safe_auth_failure(
            validation,
            ("Short-Secret-Value", "ab"),
        )

        missing_password = self.client.post(
            "/api/v1/auth/login",
            payload={"username": self.usernames[0]},
        )
        self.assertEqual(missing_password.status_code, 422)
        self.assert_safe_auth_failure(
            missing_password,
            (self.usernames[0],),
        )

        with get_connection() as connection:
            after_sessions = table_counts(connection)["reviewer_sessions"]
            integrity = connection.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0]
            foreign_keys = connection.execute(
                "PRAGMA foreign_key_check"
            ).fetchall()

        self.assertEqual(after_sessions, before_sessions)
        self.assertEqual(snapshot_tables(), before)
        self.assertEqual(integrity, "ok")
        self.assertEqual(foreign_keys, [])

    def test_successful_repeated_and_independent_sessions(self):
        tokens = []
        hashes = []

        for username in (self.usernames[0], self.usernames[0], self.usernames[1]):
            response, token = self.login(username)
            self.assertEqual(response.status_code, 200)
            self.assertIsNotNone(token)
            tokens.append(token)
            hashes.append(hash_session_token(token))
            session = get_reviewer_session(token)
            self.assertIsNotNone(session)
            self.assertEqual(
                session["reviewer_id"],
                self.reviewer_ids_by_username[username],
            )

        first_session = get_reviewer_session(tokens[0])
        first_repeated_session = get_reviewer_session(tokens[1])
        second_account_session = get_reviewer_session(tokens[2])
        self.assertNotEqual(
            first_session["reviewer_id"],
            second_account_session["reviewer_id"],
        )
        self.assertEqual(len(set(tokens)), 3)
        self.assertEqual(len(set(hashes)), 3)
        self.assertEqual(
            first_session["reviewer_id"],
            first_repeated_session["reviewer_id"],
        )

        self.assertTrue(revoke_reviewer_session(tokens[0]))
        self.assertIsNone(get_reviewer_session(tokens[0]))
        self.assertIsNotNone(get_reviewer_session(tokens[1]))
        self.assertIsNotNone(get_reviewer_session(tokens[2]))

    def test_authenticated_reviewer_endpoint_and_invalid_tokens(self):
        response, token = self.login(self.usernames[0])
        self.assertEqual(response.status_code, 200)
        self.assertIsNotNone(token)

        authenticated = self.client.get(
            "/api/v1/auth/me",
            headers={"Cookie": f"reviewer_session={token}"},
        )
        self.assertEqual(authenticated.status_code, 200)
        self.assertEqual(
            authenticated.headers.get("cache-control"),
            "no-store",
        )
        reviewer = authenticated.json()
        self.assertEqual(
            reviewer,
            {
                "id": self.reviewer_ids_by_username[self.usernames[0]],
                "username": self.usernames[0],
                "full_name": "Phase A Alpha",
                "is_active": True,
            },
        )
        for sensitive in (
            self.password,
            token,
            "password_hash",
            "token_hash",
            "reviewer_session",
        ):
            if sensitive in authenticated.text:
                self.fail("Authenticated response disclosed sensitive data.")

        malformed = "malformed"
        modified = ("A" if token[0] != "A" else "B") + token[1:]
        unknown = generate_session_token()
        invalid_headers = (
            {},
            {"Cookie": f"reviewer_session={malformed}"},
            {"Cookie": f"reviewer_session={modified}"},
            {"Cookie": f"reviewer_session={unknown}"},
        )
        for headers in invalid_headers:
            rejected = self.client.get(
                "/api/v1/auth/me",
                headers=headers,
            )
            self.assert_safe_auth_failure(
                rejected,
                (self.password, token, malformed, modified, unknown),
            )

    def test_expired_and_revoked_sessions_are_rejected_and_cleaned(self):
        _, expired_token = self.login(self.usernames[0])
        self.assertIsNotNone(expired_token)

        with closing(get_connection()) as connection:
            connection.execute(
                """
                UPDATE reviewer_sessions
                SET created_at = '2000-01-01 00:00:00',
                    expires_at = '2000-01-01 01:00:00'
                WHERE token_hash = ?
                """,
                (hash_session_token(expired_token),),
            )
            connection.commit()

        expired_response = self.client.get(
            "/api/v1/auth/me",
            headers={"Cookie": f"reviewer_session={expired_token}"},
        )
        self.assert_safe_auth_failure(
            expired_response,
            (self.password, expired_token),
        )
        with closing(get_connection()) as connection:
            self.assertEqual(cleanup_expired_sessions(), 1)
            remaining = connection.execute(
                "SELECT COUNT(*) FROM reviewer_sessions WHERE token_hash = ?",
                (hash_session_token(expired_token),),
            ).fetchone()[0]
        self.assertEqual(remaining, 0)

        _, revoked_token = self.login(self.usernames[0])
        self.assertIsNotNone(revoked_token)
        self.assertTrue(revoke_reviewer_session(revoked_token))
        revoked_response = self.client.get(
            "/api/v1/auth/me",
            headers={"Cookie": f"reviewer_session={revoked_token}"},
        )
        self.assert_safe_auth_failure(
            revoked_response,
            (self.password, revoked_token),
        )

    def test_deactivation_revokes_sessions_permanently(self):
        _, old_token = self.login(self.usernames[0])
        self.assertIsNotNone(old_token)
        reviewer_id = self.reviewer_ids_by_username[self.usernames[0]]

        self.assertTrue(set_reviewer_active(reviewer_id, False))
        rejected = self.client.get(
            "/api/v1/auth/me",
            headers={"Cookie": f"reviewer_session={old_token}"},
        )
        self.assert_safe_auth_failure(
            rejected,
            (self.password, old_token),
        )

        inactive_login = self.client.post(
            "/api/v1/auth/login",
            payload={
                "username": self.usernames[0],
                "password": self.password,
            },
        )
        self.assertEqual(inactive_login.status_code, 401)
        self.assertNotIn("set-cookie", inactive_login.headers)

        self.assertTrue(set_reviewer_active(reviewer_id, True))
        still_rejected = self.client.get(
            "/api/v1/auth/me",
            headers={"Cookie": f"reviewer_session={old_token}"},
        )
        self.assert_safe_auth_failure(
            still_rejected,
            (self.password, old_token),
        )

        _, new_token = self.login(self.usernames[0])
        self.assertIsNotNone(new_token)
        accepted = self.client.get(
            "/api/v1/auth/me",
            headers={"Cookie": f"reviewer_session={new_token}"},
        )
        self.assertEqual(accepted.status_code, 200)
        self.assertFalse(set_reviewer_active(99999999, False))

    def test_logout_is_idempotent_and_does_not_revoke_other_sessions(self):
        _, token = self.login(self.usernames[0])
        _, unrelated_token = self.login(self.usernames[0])
        self.assertIsNotNone(token)
        self.assertIsNotNone(unrelated_token)

        logout = self.client.post(
            "/api/v1/auth/logout",
            headers={"Cookie": f"reviewer_session={token}"},
        )
        self.assertEqual(logout.status_code, 204)
        self.assertEqual(logout.headers.get("cache-control"), "no-store")
        cleared_cookie = logout.headers.get("set-cookie", "").lower()
        self.assertIn("reviewer_session=", cleared_cookie)
        self.assertIn("httponly", cleared_cookie)
        self.assertIn("samesite=strict", cleared_cookie)
        self.assertIn("path=/", cleared_cookie)
        self.assertIn("max-age=0", cleared_cookie)

        reused = self.client.get(
            "/api/v1/auth/me",
            headers={"Cookie": f"reviewer_session={token}"},
        )
        self.assert_safe_auth_failure(reused, (self.password, token))

        repeated_logout = self.client.post(
            "/api/v1/auth/logout",
            headers={"Cookie": f"reviewer_session={token}"},
        )
        self.assertEqual(repeated_logout.status_code, 204)
        self.assertEqual(
            repeated_logout.headers.get("cache-control"),
            "no-store",
        )

        unrelated = self.client.get(
            "/api/v1/auth/me",
            headers={"Cookie": f"reviewer_session={unrelated_token}"},
        )
        self.assertEqual(unrelated.status_code, 200)

    def test_csrf_origin_checks_and_cookie_security_defaults(self):
        cross_origin_login = self.client.post(
            "/api/v1/auth/login",
            payload={
                "username": self.usernames[0],
                "password": self.password,
            },
            headers={"Origin": "https://attacker.example"},
        )
        self.assertEqual(cross_origin_login.status_code, 403)
        self.assertEqual(
            cross_origin_login.headers.get("cache-control"),
            "no-store",
        )
        self.assertNotIn("set-cookie", cross_origin_login.headers)

        cross_origin_logout = self.client.post(
            "/api/v1/auth/logout",
            headers={"Origin": "https://attacker.example"},
        )
        self.assertEqual(cross_origin_logout.status_code, 403)
        self.assertNotIn("set-cookie", cross_origin_logout.headers)

        environment = os.environ.copy()
        for key in (
            "TRANSLATOR_DB_MODE",
            "TRANSLATOR_COOKIE_SECURE",
            "TRANSLATOR_ENV",
        ):
            environment.pop(key, None)

        default_secure = subprocess.run(
            [
                sys.executable,
                "-c",
                "from app.auth import SESSION_COOKIE_SECURE; "
                "print(SESSION_COOKIE_SECURE)",
            ],
            cwd=str(DATABASE_DIR.parent),
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(default_secure.returncode, 0)
        self.assertEqual(default_secure.stdout.strip(), "True")

        insecure_production = environment.copy()
        insecure_production["TRANSLATOR_COOKIE_SECURE"] = "false"
        insecure_production["TRANSLATOR_DB_MODE"] = "production"
        insecure_production["TRANSLATOR_ENV"] = "production"
        rejected_configuration = subprocess.run(
            [
                sys.executable,
                "-c",
                "from app.auth import SESSION_COOKIE_SECURE",
            ],
            cwd=str(DATABASE_DIR.parent),
            env=insecure_production,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(rejected_configuration.returncode, 0)

    def test_database_integrity_and_same_origin_logout(self):
        _, token = self.login(self.usernames[0])
        self.assertIsNotNone(token)
        missing_origin = self.client.post(
            "/api/v1/auth/logout",
            headers={"Origin": ""},
        )
        self.assertEqual(missing_origin.status_code, 403)

        with closing(get_connection()) as connection:
            self.assertEqual(
                connection.execute("PRAGMA integrity_check").fetchone()[0],
                "ok",
            )
            self.assertEqual(
                connection.execute("PRAGMA foreign_key_check").fetchall(),
                [],
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
