"""Dry-run or import validated corrections into Translation Memory."""

from __future__ import annotations

import argparse
import csv
import getpass
import hashlib
import io
import os
import sqlite3
import subprocess
import uuid
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


BASE_DIR = Path(__file__).resolve().parent.parent


def resolve_default_csv(application_root: Path) -> Path:
    filename = "linguistic_error_review_validated.csv"
    candidates = (
        application_root / "evaluation" / "phase4" / filename,
        application_root.parent / "04_Evaluation" / "error_analysis" / filename,
    )
    return next(
        (candidate for candidate in candidates if candidate.is_file()),
        candidates[0],
    )


DEFAULT_CSV = resolve_default_csv(BASE_DIR)
APPROVED_CSV_SHA256 = (
    "37d48f705ae0bb64dae80e68c177a2ffeeeaf67e01a8505a1a655ac58703c07a"
)
SOURCE_LANGUAGE = "Southern Virac"
TARGET_LANGUAGE = "English"
PRODUCTION_CONFIRMATION = "IMPORT INTO PRODUCTION DATABASE"

AUTHORIZED_CORRECTIONS = {
    "100": (
        "You're short-tempered.",
        "Import-specific grammar correction authorized by the project reviewer.",
    ),
    "216": (
        "Go ahead and cook the rice.",
        "Import-specific punctuation correction authorized by the project reviewer.",
    ),
}


@dataclass(frozen=True)
class ImportEntry:
    sentence_id: str
    source_text: str
    normalized_source_key: str
    corrected_translation: str
    correction_note: str | None = None


@dataclass
class ImportPlan:
    proposed: list[ImportEntry] = field(default_factory=list)
    duplicates: list[tuple[ImportEntry, tuple[str, ...]]] = field(
        default_factory=list
    )
    conflicts: list[tuple[ImportEntry, tuple[str, ...]]] = field(
        default_factory=list
    )
    skipped: list[tuple[str, str]] = field(default_factory=list)
    imported: list[ImportEntry] = field(default_factory=list)


def read_validated_csv(
    csv_path: Path,
) -> tuple[list[ImportEntry], list[tuple[str, str]], str]:
    from app.translation_memory import normalize_source_text

    raw_bytes = csv_path.read_bytes()
    csv_hash = hashlib.sha256(raw_bytes).hexdigest()
    text = raw_bytes.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    required_columns = {
        "sentence_id",
        "southern_virac_source_sentence",
        "validated_reference_english_translation",
        "linguistic_validation_status",
    }
    if reader.fieldnames is None or not required_columns.issubset(
        reader.fieldnames
    ):
        raise ValueError("The validated CSV is missing required columns.")

    entries: list[ImportEntry] = []
    skipped: list[tuple[str, str]] = []
    for row_number, row in enumerate(reader, start=2):
        sentence_id = (row.get("sentence_id") or "").strip()
        status = (row.get("linguistic_validation_status") or "").strip()
        if not (
            status.casefold().startswith("confirmed ")
            and "project-member review" in status.casefold()
        ):
            skipped.append((sentence_id or str(row_number), "not confirmed"))
            continue

        source_text = (
            row.get("southern_virac_source_sentence") or ""
        ).strip()
        csv_correction = (
            row.get("validated_reference_english_translation") or ""
        ).strip()
        if not sentence_id:
            skipped.append((str(row_number), "missing sentence ID"))
            continue
        if not source_text:
            skipped.append((sentence_id, "empty source text"))
            continue
        if not csv_correction:
            skipped.append((sentence_id, "empty validated correction"))
            continue

        override = AUTHORIZED_CORRECTIONS.get(sentence_id)
        correction, note = (
            override if override is not None else (csv_correction, None)
        )
        normalized_source_key = normalize_source_text(source_text)
        if not normalized_source_key:
            skipped.append((sentence_id, "empty normalized source"))
            continue
        entries.append(ImportEntry(
            sentence_id=sentence_id,
            source_text=source_text,
            normalized_source_key=normalized_source_key,
            corrected_translation=correction.strip(),
            correction_note=note,
        ))

    return entries, skipped, csv_hash


def _candidate_corrections(
    candidates: list[dict[str, Any]],
) -> dict[str, set[str]]:
    from app.translation_memory import normalize_source_text

    corrections: dict[str, set[str]] = {}
    for candidate in candidates:
        key = candidate.get("normalized_source_key")
        if not isinstance(key, str):
            key = normalize_source_text(candidate["source_text"])
        correction = candidate.get("corrected_translation")
        if isinstance(correction, str) and correction.strip():
            corrections.setdefault(key, set()).add(correction.strip())
    return corrections


def build_import_plan(
    entries: list[ImportEntry],
    skipped: list[tuple[str, str]],
    candidates: list[dict[str, Any]],
) -> ImportPlan:
    existing = _candidate_corrections(candidates)
    grouped: dict[str, list[ImportEntry]] = {}
    for entry in entries:
        grouped.setdefault(entry.normalized_source_key, []).append(entry)

    plan = ImportPlan(skipped=list(skipped))
    for key, group in grouped.items():
        existing_corrections = existing.get(key, set())
        batch_corrections = {
            entry.corrected_translation for entry in group
        }

        if existing_corrections:
            for entry in group:
                existing_values = tuple(sorted(existing_corrections))
                if (
                    len(existing_corrections) == 1
                    and entry.corrected_translation in existing_corrections
                ):
                    plan.duplicates.append((entry, existing_values))
                else:
                    plan.conflicts.append((entry, existing_values))
            continue

        if len(batch_corrections) > 1:
            values = tuple(sorted(batch_corrections))
            plan.conflicts.extend((entry, values) for entry in group)
            continue

        plan.proposed.append(group[0])
        plan.duplicates.extend(
            (entry, (group[0].corrected_translation,))
            for entry in group[1:]
        )

    return plan


def print_import_plan(plan: ImportPlan) -> None:
    print(f"Proposed imports ({len(plan.proposed)}):")
    for entry in plan.proposed:
        print(
            f"  ID {entry.sentence_id}: {entry.source_text!r} "
            f"-> {entry.corrected_translation!r}"
        )
        if entry.correction_note:
            print(f"    Note: {entry.correction_note}")

    print(f"Duplicates skipped ({len(plan.duplicates)}):")
    for entry, _ in plan.duplicates:
        print(
            f"  ID {entry.sentence_id}: {entry.corrected_translation!r}"
        )

    print(f"Conflicts skipped ({len(plan.conflicts)}):")
    for entry, existing in plan.conflicts:
        print(
            f"  ID {entry.sentence_id}: proposed "
            f"{entry.corrected_translation!r}; existing {existing!r}"
        )

    print(f"Other entries skipped ({len(plan.skipped)}):")
    for sentence_id, reason in plan.skipped:
        print(f"  ID {sentence_id}: {reason}")


def authenticate_reviewer(
    connection: sqlite3.Connection,
    username: str,
    password: str,
) -> int:
    from app.auth import DUMMY_LOGIN_PASSWORD_HASH, verify_password

    reviewer = connection.execute("""
        SELECT id, password_hash, is_active
        FROM reviewers
        WHERE username = ?
    """, (username.strip().lower(),)).fetchone()
    if reviewer is None or reviewer["is_active"] != 1:
        verify_password(password, DUMMY_LOGIN_PASSWORD_HASH)
        raise PermissionError("Reviewer authentication failed.")
    if not verify_password(password, reviewer["password_hash"]):
        raise PermissionError("Reviewer authentication failed.")
    return int(reviewer["id"])


def import_entries(
    entries: list[ImportEntry],
    skipped: list[tuple[str, str]],
    source_csv_hash: str,
    reviewer_id: int,
    connection: sqlite3.Connection,
) -> ImportPlan:
    from app.database import (
        get_approved_translation_candidates,
        migrate_translation_memory_imports,
    )

    transaction_committed = False
    try:
        connection.execute("BEGIN IMMEDIATE")
        reviewer = connection.execute("""
            SELECT id
            FROM reviewers
            WHERE id = ? AND is_active = 1
        """, (reviewer_id,)).fetchone()
        if reviewer is None:
            raise PermissionError("Reviewer is no longer active.")

        migrate_translation_memory_imports(connection)
        candidates = get_approved_translation_candidates(
            SOURCE_LANGUAGE,
            TARGET_LANGUAGE,
            connection=connection,
        )
        plan = build_import_plan(entries, skipped, candidates)
        authorized_at = datetime.now(timezone.utc).isoformat(
            timespec="seconds"
        ).replace("+00:00", "Z")

        for entry in plan.proposed:
            cursor = connection.execute("""
                INSERT INTO translation_memory_imports (
                    source_text,
                    normalized_source_key,
                    source_language,
                    target_language,
                    corrected_translation,
                    source_csv_hash,
                    sentence_id,
                    reviewer_id,
                    authorized_at,
                    correction_note
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (source_csv_hash, sentence_id) DO NOTHING
            """, (
                entry.source_text,
                entry.normalized_source_key,
                SOURCE_LANGUAGE,
                TARGET_LANGUAGE,
                entry.corrected_translation,
                source_csv_hash,
                entry.sentence_id,
                reviewer_id,
                authorized_at,
                entry.correction_note,
            ))
            if cursor.rowcount == 1:
                plan.imported.append(entry)
            else:
                existing_import = connection.execute("""
                    SELECT
                        normalized_source_key,
                        source_language,
                        target_language,
                        corrected_translation
                    FROM translation_memory_imports
                    WHERE source_csv_hash = ? AND sentence_id = ?
                """, (source_csv_hash, entry.sentence_id)).fetchone()
                if existing_import is None:
                    raise RuntimeError(
                        "A repeat-safe import row disappeared unexpectedly."
                    )
                existing_correction = existing_import[
                    "corrected_translation"
                ].strip()
                if (
                    existing_import["normalized_source_key"]
                    == entry.normalized_source_key
                    and existing_import["source_language"]
                    == SOURCE_LANGUAGE
                    and existing_import["target_language"]
                    == TARGET_LANGUAGE
                    and existing_correction
                    == entry.corrected_translation
                ):
                    plan.duplicates.append((entry, (existing_correction,)))
                else:
                    plan.conflicts.append((
                        entry,
                        (existing_correction,),
                    ))

        connection.commit()
        transaction_committed = True
        return plan
    finally:
        if not transaction_committed:
            connection.rollback()


def _logical_database_digest(connection: sqlite3.Connection) -> str:
    digest = hashlib.sha256()
    for statement in connection.iterdump():
        digest.update(statement.encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()


def _restrict_permissions(path: Path, is_directory: bool) -> None:
    if os.name == "nt":
        identity = subprocess.run(
            ["whoami"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        grant = (
            f"{identity}:(OI)(CI)(F)"
            if is_directory
            else f"{identity}:(F)"
        )
        subprocess.run(
            [
                "icacls",
                str(path),
                "/inheritance:r",
                "/grant:r",
                grant,
            ],
            check=True,
            capture_output=True,
            text=True,
        )
    else:
        os.chmod(path, 0o700 if is_directory else 0o600)


def create_verified_backup(
    source_path: Path,
    backup_root: Path,
) -> Path:
    source_path = source_path.resolve()
    backup_root = backup_root.resolve()
    if not source_path.is_file():
        raise FileNotFoundError("The database to back up does not exist.")
    backup_root.mkdir(parents=True, exist_ok=True)

    backup_directory = backup_root / (
        "translator-pre-tm-import-"
        + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        + "-"
        + uuid.uuid4().hex[:8]
    )
    backup_directory.mkdir(mode=0o700)
    backup_path = backup_directory / source_path.name

    try:
        _restrict_permissions(backup_directory, is_directory=True)
        file_descriptor = os.open(
            backup_path,
            os.O_CREAT | os.O_EXCL | os.O_WRONLY,
            0o600,
        )
        os.close(file_descriptor)
        _restrict_permissions(backup_path, is_directory=False)

        source_connection = sqlite3.connect(
            f"{source_path.as_uri()}?mode=ro",
            uri=True,
        )
        backup_connection = sqlite3.connect(str(backup_path))
        try:
            source_connection.backup(backup_connection)
            backup_connection.commit()
            source_check = source_connection.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0]
            backup_check = backup_connection.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0]
            source_foreign_keys = source_connection.execute(
                "PRAGMA foreign_key_check"
            ).fetchall()
            backup_foreign_keys = backup_connection.execute(
                "PRAGMA foreign_key_check"
            ).fetchall()
            if (
                source_check != "ok"
                or backup_check != "ok"
                or source_foreign_keys
                or backup_foreign_keys
                or _logical_database_digest(source_connection)
                != _logical_database_digest(backup_connection)
            ):
                raise RuntimeError("The SQLite backup did not verify.")
        finally:
            source_connection.close()
            backup_connection.close()

        return backup_path
    except BaseException:
        if backup_path.exists():
            backup_path.unlink()
        if backup_directory.exists():
            backup_directory.rmdir()
        raise


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--database-mode",
        choices=("test", "production"),
        default="test",
        help="Database target; defaults to the isolated test database.",
    )
    parser.add_argument(
        "--csv",
        type=Path,
        default=DEFAULT_CSV,
        help="Validated corrections CSV.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply the import; without this flag the utility is read-only.",
    )
    parser.add_argument(
        "--confirm-production",
        action="store_true",
        help="Enable the additional interactive production confirmation.",
    )
    parser.add_argument(
        "--backup-dir",
        type=Path,
        help="Parent directory for the verified, access-restricted backup.",
    )
    args = parser.parse_args(argv)
    if args.database_mode == "production" and args.apply:
        if not args.confirm_production:
            parser.error(
                "Production apply requires --confirm-production."
            )
        if args.backup_dir is None:
            parser.error(
                "Production apply requires --backup-dir for a verified backup."
            )
    return args


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    os.environ["TRANSLATOR_DB_MODE"] = args.database_mode

    from app import database

    if database.DATABASE_MODE != args.database_mode:
        raise RuntimeError("The requested database mode is not active.")
    if not database.DATABASE_PATH.is_file():
        raise FileNotFoundError("The selected database does not exist.")
    if args.database_mode == "production":
        if args.csv.resolve() != DEFAULT_CSV.resolve():
            raise ValueError(
                "Production imports must use the reviewed project CSV."
            )

    entries, skipped, source_hash = read_validated_csv(args.csv)
    if (
        args.database_mode == "production"
        and source_hash != APPROVED_CSV_SHA256
    ):
        raise ValueError(
            "The reviewed CSV hash changed; production import is blocked."
        )

    if not args.apply:
        with closing(database.get_connection()) as connection:
            candidates = database.get_approved_translation_candidates(
                SOURCE_LANGUAGE,
                TARGET_LANGUAGE,
                connection=connection,
            )
        print_import_plan(build_import_plan(entries, skipped, candidates))
        print("Dry run only; the database was not modified.")
        return 0

    if args.database_mode == "production":
        confirmation = input(
            f"Type {PRODUCTION_CONFIRMATION} to continue: "
        ).strip()
        if confirmation != PRODUCTION_CONFIRMATION:
            raise PermissionError("Production confirmation did not match.")

    username = input("Active reviewer username: ")
    password = getpass.getpass("Reviewer password: ")
    with closing(database.get_connection()) as connection:
        reviewer_id = authenticate_reviewer(connection, username, password)

    if args.database_mode == "production":
        backup_path = create_verified_backup(
            database.DATABASE_PATH,
            args.backup_dir,
        )
        print(f"Verified secure backup: {backup_path}")

    with closing(database.get_connection()) as connection:
        plan = import_entries(
            entries,
            skipped,
            source_hash,
            reviewer_id,
            connection,
        )

    print_import_plan(plan)
    print(f"Imported corrections: {len(plan.imported)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
