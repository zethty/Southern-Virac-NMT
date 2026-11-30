
import os
import secrets
import hashlib
import math
import re
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from threading import Lock

from argon2 import PasswordHasher
from argon2.low_level import Type
from argon2.exceptions import (
    VerifyMismatchError,
    VerificationError,
    InvalidHashError
)

# ==========================================
# PASSWORD HASHING CONFIGURATION
# ==========================================

password_hasher = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=4,
    hash_len=32,
    salt_len=16,
    type=Type.ID
)

DUMMY_LOGIN_PASSWORD_HASH = password_hasher.hash(
    secrets.token_urlsafe(32)
)

# ==========================================
# HASH PASSWORD
# ==========================================

def hash_password(password: str) -> str:
    if not isinstance(password, str):
        raise ValueError("Password must be a string.")
    if len(password) < 12:
        raise ValueError(
            "Password must contain at least 12 characters."
        )
    if len(password) > 128:
        raise ValueError(
            "Password must not exceed 128 characters."
        )
    return password_hasher.hash(password)

# ==========================================
# VERIFY PASSWORD
# ==========================================

def verify_password(password: str, password_hash: str) -> bool:
    if not isinstance(password, str):
        return False
    if not isinstance(password_hash, str):
        return False
    if not password or len(password) > 128:
        return False
    try:
        return password_hasher.verify(password_hash, password)
    except (
        VerifyMismatchError,
        VerificationError,
        InvalidHashError
    ):
        return False

# ==========================================
# SESSION CONFIGURATION
# ==========================================

SESSION_TOKEN_BYTES = 32
SESSION_DURATION_HOURS = 8
SESSION_DURATION_SECONDS = SESSION_DURATION_HOURS * 60 * 60

# ==========================================
# SESSION COOKIE CONFIGURATION
# ==========================================

SESSION_COOKIE_NAME = "reviewer_session"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "strict"
SESSION_COOKIE_PATH = "/"
ANONYMOUS_OWNER_COOKIE_NAME = "translator_owner"
ANONYMOUS_OWNER_COOKIE_HTTPONLY = True
ANONYMOUS_OWNER_COOKIE_SAMESITE = "strict"
ANONYMOUS_OWNER_COOKIE_PATH = "/"
ANONYMOUS_OWNER_DURATION_SECONDS = 30 * 24 * 60 * 60

_cookie_secure_setting = os.getenv(
    "TRANSLATOR_COOKIE_SECURE",
    "true"
).strip().lower()

if _cookie_secure_setting not in ("true", "false"):
    raise ValueError(
        "TRANSLATOR_COOKIE_SECURE must be true or false."
    )

SESSION_COOKIE_SECURE = _cookie_secure_setting == "true"

_database_mode = os.getenv(
    "TRANSLATOR_DB_MODE",
    "production"
).strip().lower()
_application_environment = os.getenv(
    "TRANSLATOR_ENV",
    "production"
).strip().lower()

if not SESSION_COOKIE_SECURE and not (
    _database_mode == "test"
    and _application_environment in ("development", "test")
):
    raise ValueError(
        "Insecure session cookies are allowed only with the test "
        "database in an explicitly configured development or test environment."
    )

# ==========================================
# GENERATE SECURE SESSION TOKEN
# ==========================================

def generate_session_token() -> str:
    return secrets.token_urlsafe(SESSION_TOKEN_BYTES)

# ==========================================
# HASH SESSION TOKEN
# ==========================================

def hash_session_token(token: str) -> str:
    if not isinstance(token, str) or not token:
        raise ValueError("Invalid session token.")
    return hashlib.sha256(token.encode("utf-8")).hexdigest()

# ==========================================
# GET SESSION EXPIRATION
# ==========================================

def get_session_expiration() -> str:
    expires_at = datetime.now(timezone.utc) + timedelta(
        hours=SESSION_DURATION_HOURS
    )
    return expires_at.strftime("%Y-%m-%d %H:%M:%S")


def generate_anonymous_owner_token() -> str:
    return secrets.token_urlsafe(32)


def hash_anonymous_owner_token(token: str) -> str:
    if not isinstance(token, str) or not re.fullmatch(
        r"[A-Za-z0-9_-]{43}",
        token
    ):
        raise ValueError("Invalid browser owner token.")
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def get_anonymous_owner_expiration() -> str:
    expires_at = datetime.now(timezone.utc) + timedelta(days=30)
    return expires_at.strftime("%Y-%m-%d %H:%M:%S")


class LoginAttemptLimiter:
    def __init__(
        self,
        window_seconds: int = 15 * 60,
        username_limit: int = 5,
        ip_limit: int = 30,
        max_buckets: int = 4096,
        clock: Callable[[], float] | None = None,
    ):
        if window_seconds <= 0 or username_limit <= 0 or ip_limit <= 0:
            raise ValueError("Rate-limit window and limits must be positive.")
        if max_buckets < 2:
            raise ValueError("Rate limiter must allow at least two buckets.")

        self.window_seconds = window_seconds
        self.username_limit = username_limit
        self.ip_limit = ip_limit
        self.max_buckets = max_buckets
        self._clock = clock if clock is not None else time.monotonic
        self._buckets: OrderedDict[
            tuple[str, str],
            deque[tuple[float, object]]
        ] = OrderedDict()
        self._lock = Lock()

    def begin_attempt(
        self,
        username: str,
        client_ip: str
    ) -> tuple[bool, int | None, object | None]:
        keys = (
            ("username", username),
            ("ip", client_ip),
        )
        limits = (self.username_limit, self.ip_limit)

        with self._lock:
            now = self._clock()
            retry_after = []

            for key, limit in zip(keys, limits):
                bucket = self._buckets.get(key)
                if bucket is None:
                    continue

                while (
                    bucket
                    and now - bucket[0][0] >= self.window_seconds
                ):
                    bucket.popleft()

                if not bucket:
                    del self._buckets[key]
                    continue

                self._buckets.move_to_end(key)
                if len(bucket) >= limit:
                    retry_after.append(
                        bucket[0][0] + self.window_seconds - now
                    )

            if retry_after:
                seconds = max(
                    1,
                    math.ceil(max(retry_after))
                )
                return False, seconds, None

            missing = sum(key not in self._buckets for key in keys)
            while len(self._buckets) + missing > self.max_buckets:
                oldest_key = next(
                    key for key in self._buckets if key not in keys
                )
                del self._buckets[oldest_key]

            event = object()
            for key in keys:
                bucket = self._buckets.setdefault(key, deque())
                bucket.append((now, event))
                self._buckets.move_to_end(key)

            return True, None, event

    def complete_success(
        self,
        username: str,
        client_ip: str,
        event: object
    ) -> None:
        username_key = ("username", username)
        ip_key = ("ip", client_ip)

        with self._lock:
            self._buckets.pop(username_key, None)

            ip_bucket = self._buckets.get(ip_key)
            if ip_bucket is not None:
                remaining = deque(
                    entry for entry in ip_bucket if entry[1] is not event
                )
                if remaining:
                    self._buckets[ip_key] = remaining
                    self._buckets.move_to_end(ip_key)
                else:
                    del self._buckets[ip_key]

    @property
    def bucket_count(self) -> int:
        with self._lock:
            return len(self._buckets)

    def clear(self) -> None:
        with self._lock:
            self._buckets.clear()
