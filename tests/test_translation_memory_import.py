import io
import os
import sqlite3
import shutil
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest.mock import patch

os.environ["TRANSLATOR_DB_MODE"] = "test"
os.environ["TRANSLATOR_COOKIE_SECURE"] = "false"
os.environ["TRANSLATOR_ENV"] = "test"

from fastapi import Response

from app import database
import app.main as app_main
from app.import_translation_memory import (
    APPROVED_CSV_SHA256,
    authenticate_reviewer,
    build_import_plan,
    create_verified_backup,
    import_entries,
    main as importer_main,
    read_validated_csv,
    resolve_default_csv,
)
from app.translation_memory import find_approved_correction


PROJECT_ROOT = Path(__file__).resolve().parents[1]
VALIDATED_CSV = (
    PROJECT_ROOT
    / "evaluation"
    / "phase4"
    / "linguistic_error_review_validated.csv"
)

DUPLICATE_IDS = {"9", "24", "142"}
CONFLICT_CORRECTIONS = {
    "1": "Will I even see that?",
    "29": "It is already late in the morning",
    "31": "Are you eating rice?",
    "73": "good evening",
    "91": "The chili pepper is spicy.",
    "121": "The gathering is done",
}


class TranslationMemoryImportTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.database_path = (
            Path(self.temporary_directory.name) / "isolated-translator.db"
        )
        self.database_path_patch = patch.object(
            database,
            "DATABASE_PATH",
            self.database_path,
        )
        self.database_path_patch.start()
        database.initialize_database()

        self.owner_id, self.owner_token = database.create_anonymous_owner()
        self.reviewer_id = database.create_reviewer(
            username="import-test-reviewer",
            password="Only-For-Isolated-Import-Tests-2026",
            full_name="Isolated Import Reviewer",
        )
        self.entries, self.skipped, self.csv_hash = read_validated_csv(
            VALIDATED_CSV
        )
        self._seed_existing_feedback()

    def tearDown(self):
        self.database_path_patch.stop()
        self.temporary_directory.cleanup()

    def _seed_existing_feedback(self):
        entries_by_id = {
            entry.sentence_id: entry
            for entry in self.entries
        }
        existing_ids = DUPLICATE_IDS | set(CONFLICT_CORRECTIONS)
        for sentence_id in sorted(existing_ids, key=int):
            entry = entries_by_id[sentence_id]
            correction = (
                entry.corrected_translation
                if sentence_id in DUPLICATE_IDS
                else CONFLICT_CORRECTIONS[sentence_id]
            )
            translation_id = database.save_translation(
                {
                    "source_text": entry.source_text,
                    "translated_text": "Synthetic original translation",
                    "source_language": "Southern Virac",
                    "target_language": "English",
                    "confidence": 0.5,
                    "latency_ms": 10.0,
                    "model_status": "trained",
                },
                owner_id=self.owner_id,
            )
            feedback_id = database.save_feedback(
                translation_id=translation_id,
                rating="needs_improvement",
                corrected_translation=correction,
                owner_id=self.owner_id,
            )
            database.update_feedback_status(
                feedback_id,
                "approved",
                self.reviewer_id,
            )

    def _count_records(self):
        with closing(database.get_connection()) as connection:
            return (
                connection.execute(
                    "SELECT COUNT(*) FROM translation_history"
                ).fetchone()[0],
                connection.execute(
                    "SELECT COUNT(*) FROM translation_feedback"
                ).fetchone()[0],
            )

    def _authenticated_reviewer_id(self):
        with closing(database.get_connection()) as connection:
            return authenticate_reviewer(
                connection,
                "import-test-reviewer",
                "Only-For-Isolated-Import-Tests-2026",
            )

    def _apply(self):
        with closing(database.get_connection()) as connection:
            return import_entries(
                self.entries,
                self.skipped,
                self.csv_hash,
                self._authenticated_reviewer_id(),
                connection,
            )

    def test_dry_run_classifies_validated_rows_and_authorized_corrections(self):
        self.assertEqual(resolve_default_csv(PROJECT_ROOT), VALIDATED_CSV)
        self.assertEqual(self.csv_hash, APPROVED_CSV_SHA256)
        self.assertEqual(len(self.entries), 30)
        self.assertEqual(self.skipped, [])

        output = io.StringIO()
        with redirect_stdout(output):
            importer_main([
                "--database-mode",
                "test",
                "--csv",
                str(VALIDATED_CSV),
            ])
        self.assertIn("Proposed imports (21)", output.getvalue())
        self.assertIn("Duplicates skipped (3)", output.getvalue())
        self.assertIn("Conflicts skipped (6)", output.getvalue())
        self.assertIn("Dry run only", output.getvalue())

        with closing(database.get_connection()) as connection:
            candidates = database.get_approved_translation_candidates(
                "Southern Virac",
                "English",
                connection=connection,
            )
        plan = build_import_plan(self.entries, self.skipped, candidates)

        self.assertEqual(len(plan.proposed), 21)
        self.assertEqual(len(plan.duplicates), 3)
        self.assertEqual(len(plan.conflicts), 6)
        self.assertEqual(
            {entry.sentence_id for entry in plan.proposed},
            {
                "8", "20", "48", "59", "71", "99", "100", "111",
                "116", "139", "145", "147", "160", "167", "171",
                "176", "179", "184", "199", "216", "220",
            },
        )
        self.assertEqual(
            {
                entry.sentence_id
                for entry, _ in plan.duplicates
            },
            DUPLICATE_IDS,
        )
        self.assertEqual(
            {
                entry.sentence_id
                for entry, _ in plan.conflicts
            },
            set(CONFLICT_CORRECTIONS),
        )
        corrections = {
            entry.sentence_id: entry
            for entry in plan.proposed
        }
        self.assertEqual(
            corrections["100"].corrected_translation,
            "You're short-tempered.",
        )
        self.assertIn("grammar correction", corrections["100"].correction_note)
        self.assertEqual(
            corrections["216"].corrected_translation,
            "Go ahead and cook the rice.",
        )
        self.assertIn(
            "punctuation correction",
            corrections["216"].correction_note,
        )

    def test_import_is_repeat_safe_attributed_and_does_not_create_history(self):
        before_counts = self._count_records()
        with closing(database.get_connection()) as connection:
            reviewer_id = authenticate_reviewer(
                connection,
                "import-test-reviewer",
                "Only-For-Isolated-Import-Tests-2026",
            )
        first = self._apply()
        self.assertEqual(len(first.imported), 21)
        self.assertEqual(len(first.duplicates), 3)
        self.assertEqual(len(first.conflicts), 6)
        self.assertEqual(self._count_records(), before_counts)

        with closing(database.get_connection()) as connection:
            records = connection.execute("""
                SELECT sentence_id, corrected_translation, source_csv_hash,
                       reviewer_id, authorized_at, correction_note
                FROM translation_memory_imports
            """).fetchall()
        self.assertEqual(len(records), 21)
        imported = {record["sentence_id"]: record for record in records}
        self.assertEqual(
            imported["100"]["corrected_translation"],
            "You're short-tempered.",
        )
        self.assertEqual(
            imported["216"]["corrected_translation"],
            "Go ahead and cook the rice.",
        )
        self.assertEqual(imported["100"]["reviewer_id"], reviewer_id)
        self.assertTrue(imported["100"]["authorized_at"])
        self.assertEqual(imported["100"]["source_csv_hash"], self.csv_hash)
        self.assertIn("grammar correction", imported["100"]["correction_note"])
        self.assertIn(
            "punctuation correction",
            imported["216"]["correction_note"],
        )

        second = self._apply()
        self.assertEqual(second.imported, [])
        self.assertEqual(len(second.duplicates), 24)
        self.assertEqual(len(second.conflicts), 6)
        self.assertEqual(self._count_records(), before_counts)

    def test_imported_and_feedback_corrections_share_translation_memory(self):
        self._apply()
        imported_entry = next(
            entry for entry in self.entries if entry.sentence_id == "8"
        )
        self.assertEqual(
            find_approved_correction(
                imported_entry.source_text,
                "Southern Virac",
                "English",
            ),
            imported_entry.corrected_translation,
        )
        self.assertIsNone(
            find_approved_correction(
                imported_entry.source_text,
                "Southern Virac",
                "Filipino",
            )
        )

        duplicate_entry = next(
            entry for entry in self.entries if entry.sentence_id == "9"
        )
        self.assertEqual(
            find_approved_correction(
                duplicate_entry.source_text,
                "Southern Virac",
                "English",
            ),
            duplicate_entry.corrected_translation,
        )

        conflicting_entry = next(
            entry for entry in self.entries if entry.sentence_id == "20"
        )
        conflicting_translation_id = database.save_translation(
            {
            "source_text": conflicting_entry.source_text,
            "translated_text": "Synthetic model translation",
            "source_language": "Southern Virac",
            "target_language": "English",
            "confidence": 0.4,
            "latency_ms": 8.0,
            "model_status": "trained",
            },
            owner_id=self.owner_id,
        )
        conflicting_feedback_id = database.save_feedback(
            translation_id=conflicting_translation_id,
            rating="needs_improvement",
            corrected_translation="A different approved meaning",
            owner_id=self.owner_id,
        )
        database.update_feedback_status(
            conflicting_feedback_id,
            "approved",
            self.reviewer_id,
        )
        self.assertIsNone(
            find_approved_correction(
            conflicting_entry.source_text,
            "Southern Virac",
            "English",
            )
        )

        request = app_main.TranslationRequest(
            source_text=imported_entry.source_text,
            source_lang="southern_virac",
            target_lang="eng_Latn",
        )
        response = Response()
        with patch.object(app_main, "translate_text") as model:
            result = app_main.translate(
                request,
                response,
                self.owner_token,
            )

        model.assert_not_called()
        self.assertEqual(result["translation_source"], "translation_memory")
        self.assertEqual(result["model_status"], "translation_memory")
        self.assertEqual(
            result["translated_text"],
            imported_entry.corrected_translation,
        )
        self.assertIsNone(result["confidence_score"])
        self.assertIsNone(result["inference_latency_ms"])
        self.assertGreaterEqual(result["api_response_time_ms"], 0)
        feedback_id = database.save_feedback(
            translation_id=result["translation_id"],
            rating="needs_improvement",
            corrected_translation="An ordinary pending correction",
            owner_id=self.owner_id,
        )
        self.assertIsNotNone(database.get_feedback_by_id(feedback_id))

    def test_fresh_database_imports_all_30_from_package_layout(self):
        package_root = Path(self.temporary_directory.name) / "submission"
        application_root = package_root / "03_Application"
        csv_path = (
            package_root
            / "04_Evaluation"
            / "error_analysis"
            / "linguistic_error_review_validated.csv"
        )
        csv_path.parent.mkdir(parents=True)
        shutil.copyfile(VALIDATED_CSV, csv_path)
        self.assertEqual(resolve_default_csv(application_root), csv_path)

        fresh_database_path = (
            Path(self.temporary_directory.name) / "fresh-translator.db"
        )
        with patch.object(database, "DATABASE_PATH", fresh_database_path):
            database.initialize_database()
            reviewer_id = database.create_reviewer(
                username="fresh-import-reviewer",
                password="Fresh-Import-Reviewer-Only-2026",
                full_name="Fresh Import Reviewer",
            )
            output = io.StringIO()
            with (
                patch(
                    "app.import_translation_memory.DEFAULT_CSV",
                    resolve_default_csv(application_root),
                ),
                patch("builtins.input", return_value="fresh-import-reviewer"),
                patch(
                    "app.import_translation_memory.getpass.getpass",
                    return_value="Fresh-Import-Reviewer-Only-2026",
                ),
                redirect_stdout(output),
            ):
                importer_main([
                    "--database-mode",
                    "test",
                    "--apply",
                ])

            self.assertIn("Proposed imports (30)", output.getvalue())
            self.assertIn("Imported corrections: 30", output.getvalue())
            with closing(database.get_connection()) as connection:
                imported = connection.execute("""
                    SELECT sentence_id, corrected_translation, reviewer_id
                    FROM translation_memory_imports
                """).fetchall()
                history_count = connection.execute(
                    "SELECT COUNT(*) FROM translation_history"
                ).fetchone()[0]
                feedback_count = connection.execute(
                    "SELECT COUNT(*) FROM translation_feedback"
                ).fetchone()[0]

            self.assertEqual(len(imported), 30)
            self.assertEqual(history_count, 0)
            self.assertEqual(feedback_count, 0)
            self.assertEqual(
                {row["reviewer_id"] for row in imported},
                {reviewer_id},
            )
            imported_corrections = {
                row["sentence_id"]: row["corrected_translation"]
                for row in imported
            }
            self.assertEqual(
                imported_corrections["100"],
                "You're short-tempered.",
            )
            self.assertEqual(
                imported_corrections["216"],
                "Go ahead and cook the rice.",
            )
            for entry in self.entries:
                self.assertEqual(
                    find_approved_correction(
                        entry.source_text,
                        "Southern Virac",
                        "English",
                    ),
                    entry.corrected_translation,
                    entry.sentence_id,
                )

    def test_model_only_benchmark_bypasses_both_memory_sources(self):
        self._apply()
        entry = next(entry for entry in self.entries if entry.sentence_id == "8")
        original_lookup = app_main.find_approved_correction
        try:
            from evaluation.benchmark_latency import (
                _disable_translation_memory,
            )

            original_lookup = _disable_translation_memory(app_main)
            model_result = {
                "status": "success",
                "source_text": entry.source_text,
                "translated_text": "Model-only synthetic result",
                "source_lang": "southern_virac",
                "target_lang": "eng_Latn",
                "source_language": "Southern Virac",
                "target_language": "English",
                "confidence_score": 0.75,
                "inference_latency_ms": 11.0,
                "confidence_calculation_ms": 0.1,
                "model_load_duration_ms": 0.0,
                "confidence": 0.75,
                "latency_ms": 11.0,
                "model_status": "trained",
            }
            request = app_main.TranslationRequest(
                source_text=entry.source_text,
                source_lang="southern_virac",
                target_lang="eng_Latn",
            )
            with patch.object(
                app_main,
                "translate_text",
                return_value=model_result,
            ) as model:
                result = app_main.translate(
                    request,
                    Response(),
                    self.owner_token,
                )
            model.assert_called_once_with(entry.source_text)
            self.assertEqual(result["translation_source"], "model")
            self.assertEqual(result["model_status"], "trained")
        finally:
            app_main.find_approved_correction = original_lookup

    def test_reviewer_authentication_rejects_bad_password_and_inactive_user(self):
        with closing(database.get_connection()) as connection:
            with self.assertRaises(PermissionError):
                authenticate_reviewer(
                    connection,
                    "import-test-reviewer",
                    "wrong password",
                )
            connection.execute(
                "UPDATE reviewers SET is_active = 0 WHERE id = ?",
                (self.reviewer_id,),
            )
            connection.commit()
            with self.assertRaises(PermissionError):
                authenticate_reviewer(
                    connection,
                    "import-test-reviewer",
                    "Only-For-Isolated-Import-Tests-2026",
                )

    def test_transaction_rolls_back_partial_import_on_failure(self):
        with closing(database.get_connection()) as connection:
            database.migrate_translation_memory_imports(connection)
            connection.execute("""
                CREATE TRIGGER fail_synthetic_import
                BEFORE INSERT ON translation_memory_imports
                WHEN NEW.sentence_id = '20'
                BEGIN
                    SELECT RAISE(ABORT, 'synthetic rollback fixture');
                END
            """)
            connection.commit()

            with self.assertRaises(sqlite3.IntegrityError):
                import_entries(
                    self.entries,
                    self.skipped,
                    self.csv_hash,
                    self._authenticated_reviewer_id(),
                    connection,
                )
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM translation_memory_imports"
                ).fetchone()[0],
                0,
            )

    def test_verified_backup_works_on_isolated_database(self):
        backup_root = Path(self.temporary_directory.name) / "backups"
        backup_path = create_verified_backup(
            self.database_path,
            backup_root,
        )
        self.assertTrue(backup_path.is_file())
        with closing(sqlite3.connect(str(backup_path))) as connection:
            self.assertEqual(
                connection.execute("PRAGMA integrity_check").fetchone()[0],
                "ok",
            )
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM translation_feedback"
                ).fetchone()[0],
                len(DUPLICATE_IDS) + len(CONFLICT_CORRECTIONS),
            )

    def test_application_startup_does_not_apply_import_migration(self):
        with closing(database.get_connection()) as connection:
            table = connection.execute("""
                SELECT 1
                FROM sqlite_master
                WHERE type = 'table'
                    AND name = 'translation_memory_imports'
            """).fetchone()
        self.assertIsNone(table)


if __name__ == "__main__":
    unittest.main()
