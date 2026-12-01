
import os
import sqlite3

from pathlib import Path
from contextlib import closing
from datetime import datetime, timezone


# ==========================================
# DATABASE CONFIGURATION
# ==========================================

BASE_DIR = Path(__file__).resolve().parent.parent

DATABASE_DIR = BASE_DIR / "database"

DATABASE_MODE = os.getenv(
    "TRANSLATOR_DB_MODE",
    "production"
).strip().lower()

if DATABASE_MODE not in ("production", "test"):

    raise ValueError("Invalid database mode.")

if DATABASE_MODE == "test":

    DATABASE_PATH = DATABASE_DIR / "translator_test.db"

else:

    DATABASE_PATH = DATABASE_DIR / "translator.db"


# ==========================================
# DATABASE CONNECTION
# ==========================================

def get_connection():

    DATABASE_DIR.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(
        str(DATABASE_PATH),
        timeout=10
    )

    connection.row_factory = sqlite3.Row

    connection.execute("PRAGMA foreign_keys = ON")

    return connection


# ==========================================
# DATABASE INITIALIZATION
# ==========================================

def initialize_database():

    with closing(get_connection()) as connection:

        with connection:

            connection.executescript("""

                CREATE TABLE IF NOT EXISTS anonymous_browser_owners (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    token_hash TEXT NOT NULL UNIQUE
                        CHECK (length(token_hash) = 64),
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    expires_at DATETIME NOT NULL,
                    revoked_at DATETIME,
                    CHECK (expires_at > created_at)
                );

                CREATE TABLE IF NOT EXISTS translation_history (

                    id INTEGER PRIMARY KEY AUTOINCREMENT,

                    source_text TEXT NOT NULL,

                    translated_text TEXT NOT NULL,

                    source_language TEXT NOT NULL
                        DEFAULT 'Southern Virac',

                    target_language TEXT NOT NULL
                        DEFAULT 'English',

                    confidence REAL,

                    latency_ms REAL,

                    model_status TEXT NOT NULL,

                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,

                    owner_id INTEGER
                        REFERENCES anonymous_browser_owners(id)
                        ON DELETE SET NULL,

                    owner_deleted_at TEXT

                );


                CREATE TABLE IF NOT EXISTS translation_feedback (

                    id INTEGER PRIMARY KEY AUTOINCREMENT,

                    translation_id INTEGER NOT NULL,

                    rating TEXT NOT NULL
                        CHECK (
                            rating IN (
                                'helpful',
                                'needs_improvement'
                            )
                        ),

                    corrected_translation TEXT,

                    review_status TEXT NOT NULL
                        DEFAULT 'pending'
                        CHECK (
                            review_status IN (
                                'pending',
                                'approved',
                                'rejected'
                            )
                        ),

                    reviewed_by INTEGER
                        REFERENCES reviewers(id) ON DELETE SET NULL,

                    reviewed_at TEXT,

                    created_at DATETIME NOT NULL
                        DEFAULT CURRENT_TIMESTAMP,

                    FOREIGN KEY (translation_id)
                        REFERENCES translation_history(id)
                        ON DELETE CASCADE

                );


                CREATE TABLE IF NOT EXISTS reviewers (

                    id INTEGER PRIMARY KEY AUTOINCREMENT,

                    username TEXT NOT NULL COLLATE NOCASE UNIQUE,

                    password_hash TEXT NOT NULL,

                    full_name TEXT NOT NULL,

                    is_active INTEGER NOT NULL
                        DEFAULT 1
                        CHECK (is_active IN (0, 1)),

                    created_at DATETIME NOT NULL
                        DEFAULT CURRENT_TIMESTAMP

                );


                CREATE TABLE IF NOT EXISTS reviewer_sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    reviewer_id INTEGER NOT NULL,
                    token_hash TEXT NOT NULL UNIQUE
                        CHECK (length(token_hash) = 64),
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    expires_at DATETIME NOT NULL,
                    revoked_at DATETIME,
                    CHECK (expires_at > created_at),
                    FOREIGN KEY (reviewer_id)
                        REFERENCES reviewers(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_sessions_reviewer
                ON reviewer_sessions(reviewer_id);

                CREATE INDEX IF NOT EXISTS idx_sessions_expiration
                ON reviewer_sessions(expires_at);


                CREATE INDEX IF NOT EXISTS idx_feedback_translation

                ON translation_feedback(translation_id);


                CREATE INDEX IF NOT EXISTS idx_history_created_at

                ON translation_history(created_at);

            """)

            connection.execute("BEGIN IMMEDIATE")
            history_columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(translation_history)"
                ).fetchall()
            }

            if "owner_id" not in history_columns:
                connection.execute("""
                    ALTER TABLE translation_history
                    ADD COLUMN owner_id INTEGER
                    REFERENCES anonymous_browser_owners(id)
                    ON DELETE SET NULL
                """)

            if "owner_deleted_at" not in history_columns:
                connection.execute("""
                    ALTER TABLE translation_history
                    ADD COLUMN owner_deleted_at TEXT
                """)

            connection.execute("""
                CREATE INDEX IF NOT EXISTS idx_history_owner_created
                ON translation_history(owner_id, created_at)
            """)

            feedback_columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(translation_feedback)"
                ).fetchall()
            }

            if "reviewed_by" not in feedback_columns:
                connection.execute("""
                    ALTER TABLE translation_feedback
                    ADD COLUMN reviewed_by INTEGER
                    REFERENCES reviewers(id) ON DELETE SET NULL
                """)

            if "reviewed_at" not in feedback_columns:
                connection.execute("""
                    ALTER TABLE translation_feedback
                    ADD COLUMN reviewed_at TEXT
                """)

    print("Database initialized successfully.")
    print(f"Database location: {DATABASE_PATH}")


def create_anonymous_owner() -> tuple[int, str]:
    from app.auth import (
        generate_anonymous_owner_token,
        get_anonymous_owner_expiration,
        hash_anonymous_owner_token,
    )

    token = generate_anonymous_owner_token()
    token_hash = hash_anonymous_owner_token(token)

    with closing(get_connection()) as connection:

        with connection:
            cursor = connection.execute("""
                INSERT INTO anonymous_browser_owners (
                    token_hash,
                    expires_at
                )
                VALUES (?, ?)
            """, (token_hash, get_anonymous_owner_expiration()))
            owner_id = cursor.lastrowid
            if owner_id is None:
                raise RuntimeError("Unable to create browser history owner.")
            return owner_id, token


def get_anonymous_owner(token: str | None):
    if token is None:
        return None

    from app.auth import hash_anonymous_owner_token

    try:
        token_hash = hash_anonymous_owner_token(token)
    except ValueError:
        return None

    with closing(get_connection()) as connection:
        owner = connection.execute("""
            SELECT id, expires_at
            FROM anonymous_browser_owners
            WHERE token_hash = ?
                AND revoked_at IS NULL
                AND expires_at > CURRENT_TIMESTAMP
        """, (token_hash,)).fetchone()

    return dict(owner) if owner else None


def _remove_owner_history(
    connection: sqlite3.Connection,
    owner_id: int,
    removed_at: str
) -> None:
    connection.execute("""
        UPDATE translation_history
        SET owner_id = NULL,
            owner_deleted_at = COALESCE(owner_deleted_at, ?)
        WHERE owner_id = ?
            AND EXISTS (
                SELECT 1
                FROM translation_feedback
                WHERE translation_feedback.translation_id =
                    translation_history.id
            )
    """, (removed_at, owner_id))

    connection.execute("""
        DELETE FROM translation_history
        WHERE owner_id = ?
            AND NOT EXISTS (
                SELECT 1
                FROM translation_feedback
                WHERE translation_feedback.translation_id =
                    translation_history.id
            )
    """, (owner_id,))


def clear_anonymous_owner(owner_id: int) -> bool:
    removed_at = datetime.now(timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S"
    )

    with closing(get_connection()) as connection:
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            owner = connection.execute(
                "SELECT id FROM anonymous_browser_owners WHERE id = ?",
                (owner_id,),
            ).fetchone()
            if owner is None:
                return False

            connection.execute("""
                UPDATE anonymous_browser_owners
                SET revoked_at = COALESCE(revoked_at, CURRENT_TIMESTAMP)
                WHERE id = ?
            """, (owner_id,))
            _remove_owner_history(connection, owner_id, removed_at)
            return True


def cleanup_expired_anonymous_owners() -> int:
    removed_at = datetime.now(timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S"
    )

    with closing(get_connection()) as connection:
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            owner_ids = [
                row["id"]
                for row in connection.execute("""
                    SELECT id
                    FROM anonymous_browser_owners
                    WHERE expires_at <= CURRENT_TIMESTAMP
                        OR revoked_at IS NOT NULL
                """).fetchall()
            ]

            for owner_id in owner_ids:
                _remove_owner_history(connection, owner_id, removed_at)
                connection.execute(
                    "DELETE FROM anonymous_browser_owners WHERE id = ?",
                    (owner_id,),
                )

            return len(owner_ids)


# ==========================================
# SAVE TRANSLATION
# ==========================================

def save_translation(
    data: dict,
    owner_id: int | None = None
) -> int:

    with closing(get_connection()) as connection:

        with connection:
            if owner_id is not None:
                owner = connection.execute("""
                    SELECT id
                    FROM anonymous_browser_owners
                    WHERE id = ?
                        AND revoked_at IS NULL
                        AND expires_at > CURRENT_TIMESTAMP
                """, (owner_id,)).fetchone()
                if owner is None:
                    raise ValueError("Browser history has expired.")

            cursor = connection.execute("""

                INSERT INTO translation_history (

                    source_text,
                    translated_text,
                    source_language,
                    target_language,
                    confidence,
                    latency_ms,
                    model_status,
                    owner_id

                )

                VALUES (?, ?, ?, ?, ?, ?, ?, ?)

            """, (

                data["source_text"],
                data["translated_text"],
                data["source_language"],
                data["target_language"],
                data.get("confidence"),
                data.get("latency_ms"),
                data["model_status"],
                owner_id

            ))

            translation_id = cursor.lastrowid
            if translation_id is None:
                raise RuntimeError("Unable to save translation.")
            return translation_id


# ==========================================
# GET TRANSLATION HISTORY
# ==========================================

def get_translation_history(
    limit: int = 50,
    owner_id: int | None = None
):

    limit = max(1, min(limit, 100))

    if owner_id is None:
        return []

    with closing(get_connection()) as connection:

        records = connection.execute("""

            SELECT
                id,
                source_text,
                translated_text,
                source_language,
                target_language,
                confidence,
                latency_ms,
                model_status,
                created_at

            FROM translation_history

            WHERE owner_id = ?
                AND model_status != 'mock'
                AND owner_deleted_at IS NULL
                AND EXISTS (
                    SELECT 1
                    FROM anonymous_browser_owners
                    WHERE anonymous_browser_owners.id =
                        translation_history.owner_id
                        AND anonymous_browser_owners.revoked_at IS NULL
                        AND anonymous_browser_owners.expires_at >
                            CURRENT_TIMESTAMP
                )

            ORDER BY id DESC

            LIMIT ?

        """, (owner_id, limit)).fetchall()

        return [dict(record) for record in records]


# ==========================================
# GET SINGLE TRANSLATION
# ==========================================

def get_translation(
    translation_id: int,
    owner_id: int | None = None
):

    if owner_id is None:
        return None

    with closing(get_connection()) as connection:

        record = connection.execute("""

            SELECT
                id,
                source_text,
                translated_text,
                source_language,
                target_language,
                confidence,
                latency_ms,
                model_status,
                created_at

            FROM translation_history

            WHERE id = ?
                AND owner_id = ?
                AND owner_deleted_at IS NULL
                AND EXISTS (
                    SELECT 1
                    FROM anonymous_browser_owners
                    WHERE anonymous_browser_owners.id =
                        translation_history.owner_id
                        AND anonymous_browser_owners.revoked_at IS NULL
                        AND anonymous_browser_owners.expires_at >
                            CURRENT_TIMESTAMP
                )

        """, (translation_id, owner_id)).fetchone()

        return dict(record) if record else None


# ==========================================
# DELETE TRANSLATION
# ==========================================

def delete_translation(
    translation_id: int,
    owner_id: int | None = None
) -> str | None:

    if owner_id is None:
        return None

    removed_at = datetime.now(timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S"
    )

    with closing(get_connection()) as connection:

        with connection:
            connection.execute("BEGIN IMMEDIATE")

            translation = connection.execute("""
                SELECT id
                FROM translation_history
                WHERE id = ?
                    AND owner_id = ?
                    AND owner_deleted_at IS NULL
                    AND EXISTS (
                        SELECT 1
                        FROM anonymous_browser_owners
                        WHERE anonymous_browser_owners.id =
                            translation_history.owner_id
                            AND anonymous_browser_owners.revoked_at IS NULL
                            AND anonymous_browser_owners.expires_at >
                                CURRENT_TIMESTAMP
                    )
            """, (translation_id, owner_id)).fetchone()

            if translation is None:
                return None

            has_feedback = connection.execute("""
                SELECT 1
                FROM translation_feedback
                WHERE translation_id = ?
                LIMIT 1
            """, (translation_id,)).fetchone()

            if has_feedback is not None:
                connection.execute("""
                    UPDATE translation_history
                    SET owner_id = NULL,
                        owner_deleted_at = ?
                    WHERE id = ?
                        AND owner_id = ?
                """, (removed_at, translation_id, owner_id))
                return "retained"

            connection.execute("""
                DELETE FROM translation_history
                WHERE id = ?
                    AND owner_id = ?
            """, (translation_id, owner_id))
            return "deleted"


# ==========================================
# SAVE TRANSLATION FEEDBACK
# ==========================================

def save_feedback(
    translation_id: int,
    rating: str,
    corrected_translation: str | None = None,
    owner_id: int | None = None
) -> int:

    # Validate feedback rating.

    if rating not in ("helpful", "needs_improvement"):

        raise ValueError("Invalid feedback rating.")

    # Normalize corrected translation.

    if corrected_translation is not None:

        corrected_translation = (
            corrected_translation.strip() or None
        )

    # Positive feedback does not require a correction.

    if rating == "helpful":

        corrected_translation = None

    # Negative feedback requires a correction.

    if rating == "needs_improvement":

        if not corrected_translation:

            raise ValueError(
                "Please provide a corrected translation."
            )

    # Validate correction length.

    if corrected_translation and len(corrected_translation) > 2000:

        raise ValueError(
            "Corrected translation exceeds 2000 characters."
        )

    with closing(get_connection()) as connection:

        with connection:

            # Prevent concurrent feedback submissions
            # from bypassing duplicate validation.

            connection.execute("BEGIN IMMEDIATE")

            # Verify that the translation exists.

            translation = connection.execute("""

                SELECT
                    history.model_status,
                    history.owner_id,
                    owner.id AS active_owner_id
                FROM translation_history AS history
                LEFT JOIN anonymous_browser_owners AS owner
                    ON owner.id = history.owner_id
                    AND owner.revoked_at IS NULL
                    AND owner.expires_at > CURRENT_TIMESTAMP

                WHERE history.id = ?

            """, (translation_id,)).fetchone()

            if translation is None:

                raise ValueError("Translation not found.")

            if (
                owner_id is not None
                and (
                    translation["owner_id"] != owner_id
                    or translation["active_owner_id"] != owner_id
                )
            ):
                raise ValueError("Translation not found.")

            # Reject feedback for mock translations.

            if translation["model_status"] == "mock":

                raise ValueError(
                    "Feedback is unavailable for mock translations."
                )

            # Check for existing feedback.

            existing_feedback = connection.execute("""

                SELECT id

                FROM translation_feedback

                WHERE translation_id = ?

            """, (translation_id,)).fetchone()

            if existing_feedback is not None:

                raise ValueError(
                    "Feedback has already been submitted "
                    "for this translation."
                )

            # Save validated feedback.

            cursor = connection.execute("""

                INSERT INTO translation_feedback (

                    translation_id,
                    rating,
                    corrected_translation

                )

                VALUES (?, ?, ?)

            """, (

                translation_id,
                rating,
                corrected_translation

            ))

            feedback_id = cursor.lastrowid
            if feedback_id is None:
                raise RuntimeError("Unable to save feedback.")
            return feedback_id


# ==========================================
# GET APPROVED TRANSLATION MEMORY CANDIDATES
# ==========================================

def migrate_translation_memory_imports(
    connection: sqlite3.Connection,
) -> None:
    connection.execute("""
        CREATE TABLE IF NOT EXISTS translation_memory_imports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_text TEXT NOT NULL,
            normalized_source_key TEXT NOT NULL,
            source_language TEXT NOT NULL,
            target_language TEXT NOT NULL,
            corrected_translation TEXT NOT NULL
                CHECK (length(trim(corrected_translation)) > 0),
            source_csv_hash TEXT NOT NULL
                CHECK (length(source_csv_hash) = 64),
            sentence_id TEXT NOT NULL,
            reviewer_id INTEGER NOT NULL
                REFERENCES reviewers(id) ON DELETE RESTRICT,
            authorized_at TEXT NOT NULL,
            correction_note TEXT,
            UNIQUE (source_csv_hash, sentence_id)
        )
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS
            idx_translation_memory_imports_lookup
        ON translation_memory_imports (
            source_language,
            target_language,
            normalized_source_key
        )
    """)


def get_approved_translation_candidates(
    source_language: str,
    target_language: str,
    connection: sqlite3.Connection | None = None,
):
    if connection is None:
        with closing(get_connection()) as active_connection:
            return _read_approved_translation_candidates(
                active_connection,
                source_language,
                target_language,
            )

    return _read_approved_translation_candidates(
        connection,
        source_language,
        target_language,
    )


def _read_approved_translation_candidates(
    connection: sqlite3.Connection,
    source_language: str,
    target_language: str,
):
    records = connection.execute("""
        SELECT
            h.source_text,
            f.corrected_translation,
            NULL AS normalized_source_key
        FROM translation_feedback AS f
        INNER JOIN translation_history AS h
            ON h.id = f.translation_id
        WHERE f.review_status = 'approved'
            AND f.corrected_translation IS NOT NULL
            AND TRIM(f.corrected_translation) != ''
            AND h.model_status != 'mock'
            AND h.source_language = ?
            AND h.target_language = ?
    """, (source_language, target_language)).fetchall()
    candidates = [dict(record) for record in records]

    import_table = connection.execute("""
        SELECT 1
        FROM sqlite_master
        WHERE type = 'table'
            AND name = 'translation_memory_imports'
    """).fetchone()
    if import_table is not None:
        imported = connection.execute("""
            SELECT
                source_text,
                corrected_translation,
                normalized_source_key
            FROM translation_memory_imports
            WHERE source_language = ?
                AND target_language = ?
        """, (source_language, target_language)).fetchall()
        candidates.extend(dict(record) for record in imported)

    return candidates


# ==========================================
# GET TRANSLATION FEEDBACK
# ==========================================

def get_feedback(
    limit: int = 50,
    review_status: str | None = None,
    offset: int = 0
):

    limit = max(1, min(limit, 100))
    offset = max(0, offset)

    if review_status not in (None, "pending", "approved", "rejected"):
        raise ValueError("Invalid review status.")

    with closing(get_connection()) as connection:

        records = connection.execute("""

            SELECT

                f.id,
                f.translation_id,
                h.source_text,
                h.translated_text,
                f.rating,
                f.corrected_translation,
                f.review_status,
                f.created_at,
                f.reviewed_by,
                f.reviewed_at,
                r.full_name AS reviewer_name,
                r.username AS reviewer_username

            FROM translation_feedback AS f

            INNER JOIN translation_history AS h

                ON f.translation_id = h.id
            LEFT JOIN reviewers AS r
                ON f.reviewed_by = r.id

            WHERE h.model_status != 'mock'
                AND (? IS NULL OR f.review_status = ?)

            ORDER BY f.id DESC

            LIMIT ?
            OFFSET ?

        """, (review_status, review_status, limit, offset)).fetchall()

        return [dict(record) for record in records]


def get_feedback_count(review_status: str | None = None) -> int:
    if review_status not in (None, "pending", "approved", "rejected"):
        raise ValueError("Invalid review status.")

    with closing(get_connection()) as connection:
        count = connection.execute("""
            SELECT COUNT(*)
            FROM translation_feedback AS f
            INNER JOIN translation_history AS h
                ON f.translation_id = h.id
            WHERE h.model_status != 'mock'
                AND (? IS NULL OR f.review_status = ?)
        """, (review_status, review_status)).fetchone()[0]

    return count


# ==========================================
# DATABASE STATISTICS
# ==========================================

def get_database_statistics():

    with closing(get_connection()) as connection:

        translations = connection.execute("""

            SELECT COUNT(*)

            FROM translation_history

            WHERE model_status != 'mock'

        """).fetchone()[0]

        feedback = connection.execute("""

            SELECT COUNT(*)

            FROM translation_feedback AS f

            INNER JOIN translation_history AS h

                ON f.translation_id = h.id

            WHERE h.model_status != 'mock'

        """).fetchone()[0]

        return {

            "total_translations": translations,
            "total_feedback": feedback

        }


# ==========================================
# GET SINGLE FEEDBACK
# ==========================================

def get_feedback_by_id(feedback_id: int):
    with closing(get_connection()) as connection:
        record = connection.execute("""
            SELECT
                f.*,
                h.source_text,
                h.translated_text,
                r.full_name AS reviewer_name,
                r.username AS reviewer_username
            FROM translation_feedback AS f
            INNER JOIN translation_history AS h
                ON f.translation_id = h.id
            LEFT JOIN reviewers AS r
                ON f.reviewed_by = r.id
            WHERE f.id = ? AND h.model_status != 'mock'
        """, (feedback_id,)).fetchone()
        return dict(record) if record else None


# ==========================================
# UPDATE FEEDBACK REVIEW STATUS
# ==========================================

def update_feedback_status(
    feedback_id: int,
    review_status: str,
    reviewer_id: int
):
    if review_status not in ("approved", "rejected"):
        raise ValueError("Review status must be approved or rejected.")

    with closing(get_connection()) as connection:
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            reviewer = connection.execute("""
                SELECT id
                FROM reviewers
                WHERE id = ? AND is_active = 1
            """, (reviewer_id,)).fetchone()

            if reviewer is None:
                raise ValueError("Reviewer is unavailable.")

            record = connection.execute("""
                SELECT f.review_status
                FROM translation_feedback AS f
                INNER JOIN translation_history AS h
                    ON f.translation_id = h.id
                WHERE f.id = ? AND h.model_status != 'mock'
            """, (feedback_id,)).fetchone()

            if record is None:
                raise ValueError("Feedback not found.")
            if record["review_status"] != "pending":
                raise ValueError("Feedback has already been reviewed.")

            connection.execute("""
                UPDATE translation_feedback
                SET review_status = ?,
                    reviewed_by = ?,
                    reviewed_at = strftime(
                        '%Y-%m-%dT%H:%M:%fZ',
                        'now'
                    )
                WHERE id = ? AND review_status = 'pending'
            """, (review_status, reviewer_id, feedback_id))

    return True


# ==========================================
# FEEDBACK REVIEW STATISTICS
# ==========================================

def get_review_statistics():
    with closing(get_connection()) as connection:
        records = connection.execute("""
            SELECT f.review_status, COUNT(*) AS total
            FROM translation_feedback AS f
            INNER JOIN translation_history AS h
                ON f.translation_id = h.id
            WHERE h.model_status != 'mock'
            GROUP BY f.review_status
        """).fetchall()

    statistics = {"pending": 0, "approved": 0, "rejected": 0}
    for record in records:
        statistics[record["review_status"]] = record["total"]
    return statistics


# ==========================================
# REVIEWER ACCOUNT OPERATIONS
# ==========================================

def create_reviewer(username: str, password: str, full_name: str):
    from app.auth import hash_password

    username = username.strip().lower()
    full_name = full_name.strip()
    if not 3 <= len(username) <= 64 or not all(
        c.isascii() and (c.isalnum() or c in "_.-") for c in username
    ):
        raise ValueError("Invalid username: use 3-64 ASCII letters, digits, dots, underscores or hyphens.")
    if not 1 <= len(full_name) <= 150:
        raise ValueError("Full name must contain 1-150 characters.")
    password_hash = hash_password(password)
    with closing(get_connection()) as connection:
        with connection:
            try:
                cursor = connection.execute("""
                    INSERT INTO reviewers (username, password_hash, full_name)
                    VALUES (?, ?, ?)
                """, (username, password_hash, full_name))
            except sqlite3.IntegrityError as exc:
                if exc.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_UNIQUE:
                    raise ValueError("Username already exists.") from exc
                raise
            return cursor.lastrowid


def get_reviewer_by_username(username: str):
    # Internal authentication use only: includes the password hash.
    with closing(get_connection()) as connection:
        record = connection.execute("""
            SELECT id, username, password_hash, full_name, is_active, created_at
            FROM reviewers WHERE username = ?
        """, (username.strip().lower(),)).fetchone()
        return dict(record) if record else None


def get_reviewer_by_id(reviewer_id: int):
    # Account information deliberately excludes the password hash.
    with closing(get_connection()) as connection:
        record = connection.execute("""
            SELECT id, username, full_name, is_active, created_at
            FROM reviewers WHERE id = ?
        """, (reviewer_id,)).fetchone()
        return dict(record) if record else None


# ==========================================
# REVIEWER SESSION OPERATIONS
# ==========================================

def create_reviewer_session(reviewer_id: int) -> str:
    from app.auth import generate_session_token, hash_session_token, get_session_expiration

    token = generate_session_token()
    with closing(get_connection()) as connection:
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            reviewer = connection.execute(
                "SELECT id FROM reviewers WHERE id = ? AND is_active = 1",
                (reviewer_id,)
            ).fetchone()
            if reviewer is None:
                raise ValueError("Reviewer is unavailable.")
            connection.execute("""
                INSERT INTO reviewer_sessions (reviewer_id, token_hash, expires_at)
                VALUES (?, ?, ?)
            """, (reviewer_id, hash_session_token(token), get_session_expiration()))
    return token


def get_reviewer_session(token: str):
    from app.auth import hash_session_token
    import re

    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        return None
    with closing(get_connection()) as connection:
        record = connection.execute("""
            SELECT s.id AS session_id, s.created_at AS session_created_at,
                   s.expires_at, r.id AS reviewer_id, r.username,
                   r.full_name, r.is_active
            FROM reviewer_sessions AS s
            INNER JOIN reviewers AS r ON r.id = s.reviewer_id
            WHERE s.token_hash = ? AND s.revoked_at IS NULL
              AND s.expires_at > CURRENT_TIMESTAMP AND r.is_active = 1
        """, (hash_session_token(token),)).fetchone()
        return dict(record) if record else None


def revoke_reviewer_session(token: str) -> bool:
    from app.auth import hash_session_token
    import re

    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        return False
    with closing(get_connection()) as connection:
        with connection:
            cursor = connection.execute("""
                UPDATE reviewer_sessions SET revoked_at = CURRENT_TIMESTAMP
                WHERE token_hash = ? AND revoked_at IS NULL
            """, (hash_session_token(token),))
            return cursor.rowcount > 0


def revoke_all_reviewer_sessions(reviewer_id: int) -> int:
    with closing(get_connection()) as connection:
        with connection:
            cursor = connection.execute("""
                UPDATE reviewer_sessions SET revoked_at = CURRENT_TIMESTAMP
                WHERE reviewer_id = ? AND revoked_at IS NULL
            """, (reviewer_id,))
            return cursor.rowcount


def set_reviewer_active(reviewer_id: int, is_active: bool) -> bool:
    if not isinstance(is_active, bool):
        raise ValueError("Reviewer active status must be a boolean.")

    with closing(get_connection()) as connection:
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute("""
                UPDATE reviewers
                SET is_active = ?
                WHERE id = ?
            """, (int(is_active), reviewer_id))

            if cursor.rowcount == 0:
                return False

            if not is_active:
                connection.execute("""
                    UPDATE reviewer_sessions
                    SET revoked_at = CURRENT_TIMESTAMP
                    WHERE reviewer_id = ? AND revoked_at IS NULL
                """, (reviewer_id,))

            return True


def cleanup_expired_sessions() -> int:
    with closing(get_connection()) as connection:
        with connection:
            cursor = connection.execute("""
                DELETE FROM reviewer_sessions WHERE expires_at <= CURRENT_TIMESTAMP
            """)
            return cursor.rowcount


# ==========================================
# MANUAL INITIALIZATION
# ==========================================

if __name__ == "__main__":

    initialize_database()
