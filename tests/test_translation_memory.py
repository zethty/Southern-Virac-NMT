import hashlib
import os
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

os.environ["TRANSLATOR_DB_MODE"] = "test"
os.environ["TRANSLATOR_COOKIE_SECURE"] = "false"
os.environ["TRANSLATOR_ENV"] = "test"

from fastapi import Response

import app.main as app_main
from app.database import (
    DATABASE_DIR,
    DATABASE_MODE,
    DATABASE_PATH,
    create_anonymous_owner,
    create_reviewer,
    get_approved_translation_candidates,
    get_connection,
    get_translation,
    get_translation_history,
    initialize_database,
    save_feedback,
    save_translation,
    update_feedback_status,
)
from app.translation_memory import (
    find_approved_correction,
    normalize_source_text,
)


TABLES = (
    "translation_history",
    "translation_feedback",
    "reviewers",
    "reviewer_sessions",
    "anonymous_browser_owners",
)


def snapshot_test_tables():
    with closing(get_connection()) as connection:
        return {
            table: [
                tuple(row)
                for row in connection.execute(
                    f"SELECT * FROM {table} ORDER BY id"
                ).fetchall()
            ]
            for table in TABLES
        }


def file_digest(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.digest()


class TranslationMemoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if (
            DATABASE_MODE != "test"
            or DATABASE_PATH.resolve()
            != (DATABASE_DIR / "translator_test.db").resolve()
        ):
            raise AssertionError(
                "Translation Memory tests require translator_test.db."
            )

        initialize_database()
        cls.baseline_snapshot = snapshot_test_tables()
        cls.production_path = DATABASE_DIR / "translator.db"
        cls.production_digest = (
            file_digest(cls.production_path)
            if cls.production_path.exists()
            else None
        )

        cls.prefix = f"tm{uuid.uuid4().hex[:10]}"
        cls.translation_ids = []
        cls.feedback_ids = []
        cls.owner_ids = []

        cls.owner_id, cls.owner_token = create_anonymous_owner()
        cls.owner_ids.append(cls.owner_id)
        cls.other_owner_id, _ = create_anonymous_owner()
        cls.owner_ids.append(cls.other_owner_id)
        cls.reviewer_id = create_reviewer(
            username=f"{cls.prefix}_reviewer",
            password="Translation-Memory-Test-Password-2026",
            full_name="Translation Memory Test Reviewer",
        )

        cls.normalized_source = (
            f"  {cls.prefix.upper()}  MÁKA   Ko'á.  "
        )
        cls.pending_source = f"{cls.prefix} pending phrase?"
        cls.rejected_source = f"{cls.prefix} rejected phrase!"
        cls.empty_source = f"{cls.prefix} empty correction"
        cls.mock_source = f"{cls.prefix} mock phrase"
        cls.duplicate_source = f"{cls.prefix} duplicate phrase?"
        cls.conflict_source = f"{cls.prefix} conflicting phrase"
        cls.language_source = f"{cls.prefix} other language"
        cls.immediate_source = f"{cls.prefix} immediate approval"

        cls.add_feedback(
            "normalized",
            cls.normalized_source,
            "Approved normalized correction",
            "approved",
        )
        cls.pending_feedback_id = cls.add_feedback(
            "pending",
            cls.pending_source,
            "Pending correction",
        )
        cls.add_feedback(
            "rejected",
            cls.rejected_source,
            "Rejected correction",
            "rejected",
        )
        cls.add_feedback(
            "empty",
            cls.empty_source,
            "",
            "approved",
        )
        cls.add_feedback(
            "mock",
            cls.mock_source,
            "Mock correction",
            "approved",
            model_status="mock",
        )
        cls.add_feedback(
            "duplicate_one",
            cls.duplicate_source,
            "Same approved correction",
            "approved",
        )
        cls.add_feedback(
            "duplicate_two",
            cls.duplicate_source.upper(),
            "Same approved correction",
            "approved",
        )
        cls.add_feedback(
            "conflict_one",
            cls.conflict_source,
            "First conflicting meaning",
            "approved",
        )
        cls.add_feedback(
            "conflict_two",
            cls.conflict_source.upper(),
            "Second conflicting meaning",
            "approved",
        )
        cls.add_feedback(
            "language",
            cls.language_source,
            "Other target correction",
            "approved",
            target_language="Filipino",
        )
        cls.add_feedback(
            "source_language",
            cls.language_source.upper(),
            "Other source correction",
            "approved",
            source_language="Other language",
        )
        cls.immediate_feedback_id = cls.add_feedback(
            "immediate",
            cls.immediate_source,
            "Newly approved correction",
        )

    @classmethod
    def add_feedback(
        cls,
        label,
        source_text,
        corrected_translation,
        review_status="pending",
        model_status="trained",
        source_language="Southern Virac",
        target_language="English",
    ):
        translation_id = save_translation(
            {
                "source_text": source_text,
                "translated_text": f"Original {label}",
                "source_language": source_language,
                "target_language": target_language,
                "confidence": 0.5,
                "latency_ms": 10.0,
                "model_status": model_status,
            },
            owner_id=cls.owner_id,
        )
        cls.translation_ids.append(translation_id)

        if model_status == "mock":
            with closing(get_connection()) as connection:
                with connection:
                    cursor = connection.execute("""
                        INSERT INTO translation_feedback (
                            translation_id,
                            rating,
                            corrected_translation,
                            review_status,
                            reviewed_by,
                            reviewed_at
                        )
                        VALUES (?, 'needs_improvement', ?, ?, ?, CURRENT_TIMESTAMP)
                    """, (
                        translation_id,
                        corrected_translation,
                        review_status,
                        cls.reviewer_id,
                    ))
                    feedback_id = cursor.lastrowid
        elif not corrected_translation:
            with closing(get_connection()) as connection:
                with connection:
                    cursor = connection.execute("""
                        INSERT INTO translation_feedback (
                            translation_id,
                            rating,
                            corrected_translation
                        )
                        VALUES (?, 'needs_improvement', ?)
                    """, (translation_id, corrected_translation))
                    feedback_id = cursor.lastrowid
        else:
            feedback_id = save_feedback(
                translation_id=translation_id,
                rating="needs_improvement",
                corrected_translation=corrected_translation,
                owner_id=cls.owner_id,
            )

        if feedback_id is None:
            raise AssertionError("Unable to create Translation Memory fixture.")
        cls.feedback_ids.append(feedback_id)

        if review_status != "pending" and model_status != "mock":
            update_feedback_status(
                feedback_id,
                review_status,
                cls.reviewer_id,
            )

        return feedback_id

    @classmethod
    def tearDownClass(cls):
        with closing(get_connection()) as connection:
            with connection:
                for translation_id in cls.translation_ids:
                    connection.execute(
                        "DELETE FROM translation_history WHERE id = ?",
                        (translation_id,),
                    )
                for owner_id in cls.owner_ids:
                    connection.execute(
                        "DELETE FROM anonymous_browser_owners WHERE id = ?",
                        (owner_id,),
                    )
                connection.execute(
                    "DELETE FROM reviewers WHERE id = ?",
                    (cls.reviewer_id,),
                )

        if snapshot_test_tables() != cls.baseline_snapshot:
            raise AssertionError(
                "Translation Memory fixtures changed existing test records."
            )

        if (
            cls.production_digest is not None
            and file_digest(cls.production_path) != cls.production_digest
        ):
            raise AssertionError(
                "Translation Memory tests changed the production database."
            )

    def test_normalization_applies_nfc_casefold_whitespace_and_period_rules(self):
        composed = "  MÁKA\tKo'á. "
        decomposed = "ma\u0301ka   ko'a\u0301"
        self.assertEqual(
            normalize_source_text(composed),
            normalize_source_text(decomposed),
        )
        self.assertEqual(normalize_source_text("Sentence."), "sentence")
        self.assertEqual(normalize_source_text("Sentence.."), "sentence.")
        self.assertEqual(normalize_source_text("Sentence..."), "sentence...")
        self.assertEqual(normalize_source_text("Sentence...."), "sentence....")
        self.assertEqual(normalize_source_text("Sentence…"), "sentence…")
        self.assertEqual(normalize_source_text("Sentence?"), "sentence?")
        self.assertEqual(normalize_source_text("Sentence!"), "sentence!")
        self.assertEqual(normalize_source_text("One.Two."), "one.two")
        self.assertEqual(normalize_source_text("ñ"), "ñ")
        self.assertNotEqual(
            normalize_source_text("ñ"),
            normalize_source_text("n"),
        )

    def test_approved_correction_matches_case_whitespace_unicode_and_period(self):
        source = (
            f" {self.prefix.upper()}\tma\u0301ka  ko'a\u0301 "
        )
        self.assertEqual(
            find_approved_correction(source, "Southern Virac", "English"),
            "Approved normalized correction",
        )

    def test_pending_rejected_and_empty_corrections_are_excluded(self):
        for source in (
            self.pending_source,
            self.rejected_source,
            self.empty_source,
        ):
            with self.subTest(source=source):
                self.assertIsNone(
                    find_approved_correction(
                        source,
                        "Southern Virac",
                        "English",
                    )
                )

    def test_mock_translation_corrections_are_excluded(self):
        self.assertIsNone(
            find_approved_correction(
                self.mock_source,
                "Southern Virac",
                "English",
            )
        )

    def test_duplicate_identical_approved_corrections_are_unambiguous(self):
        self.assertEqual(
            find_approved_correction(
                self.duplicate_source,
                "Southern Virac",
                "English",
            ),
            "Same approved correction",
        )

    def test_conflicting_approved_corrections_do_not_select_a_winner(self):
        self.assertIsNone(
            find_approved_correction(
                self.conflict_source,
                "Southern Virac",
                "English",
            )
        )

    def test_language_pair_is_part_of_the_lookup(self):
        self.assertIsNone(
            find_approved_correction(
                self.language_source,
                "Southern Virac",
                "English",
            )
        )

    def test_approval_is_available_on_the_next_lookup(self):
        self.assertIsNone(
            find_approved_correction(
                self.immediate_source,
                "Southern Virac",
                "English",
            )
        )
        update_feedback_status(
            self.immediate_feedback_id,
            "approved",
            self.reviewer_id,
        )
        self.assertEqual(
            find_approved_correction(
                self.immediate_source,
                "Southern Virac",
                "English",
            ),
            "Newly approved correction",
        )

    def test_candidates_expose_only_source_and_approved_correction(self):
        candidates = get_approved_translation_candidates(
            "Southern Virac",
            "English",
        )
        self.assertTrue(candidates)
        self.assertTrue(all(
            set(candidate) == {
                "source_text",
                "corrected_translation",
                "normalized_source_key",
            }
            for candidate in candidates
        ))

    def test_home_prevents_stale_script_that_rejects_memory_responses(self):
        response = app_main.home()
        project = Path(__file__).resolve().parents[1]
        html = (project / "templates" / "index.html").read_text(
            encoding="utf-8",
        )

        self.assertEqual(response.headers.get("cache-control"), "no-store")
        self.assertIn('/static/style.css?v=reviewer-badge-1', html)
        self.assertIn('/static/script.js?v=tm-response-2', html)

    def test_memory_hit_skips_model_and_preserves_history_and_feedback(self):
        request = app_main.TranslationRequest(
            source_text=(
                f"{self.prefix.upper()} ma\u0301ka ko'a\u0301"
            ),
            source_lang="southern_virac",
            target_lang="eng_Latn",
        )
        with patch.object(app_main, "translate_text") as model:
            result = app_main.translate(
                request,
                Response(),
                self.owner_token,
            )

        self.translation_ids.append(result["translation_id"])
        model.assert_not_called()
        self.assertEqual(result["translated_text"], "Approved normalized correction")
        self.assertEqual(result["translation_source"], "translation_memory")
        self.assertEqual(result["model_status"], "translation_memory")
        self.assertIsNone(result["confidence_score"])
        self.assertIsNone(result["confidence"])
        self.assertIsNone(result["inference_latency_ms"])
        self.assertIsNone(result["latency_ms"])
        self.assertGreaterEqual(result["api_response_time_ms"], 0)
        self.assertNotIn("reviewer_id", result)
        self.assertNotIn("reviewer_name", result)

        history_record = get_translation(
            result["translation_id"],
            self.owner_id,
        )
        self.assertEqual(
            history_record["model_status"],
            "translation_memory",
        )
        self.assertIsNone(history_record["confidence"])
        self.assertIsNone(history_record["latency_ms"])
        self.assertIsNone(get_translation(
            result["translation_id"],
            self.other_owner_id,
        ))

        feedback_id = save_feedback(
            translation_id=result["translation_id"],
            rating="needs_improvement",
            corrected_translation="A new pending correction",
            owner_id=self.owner_id,
        )
        self.feedback_ids.append(feedback_id)

        history = get_translation_history(100, self.owner_id)
        self.assertIn(
            result["translation_id"],
            {record["id"] for record in history},
        )

    def test_unmatched_and_conflicting_inputs_fall_back_to_model(self):
        for source in (
            f"{self.prefix} unmatched source",
            self.conflict_source,
        ):
            with self.subTest(source=source):
                request = app_main.TranslationRequest(
                    source_text=source,
                    source_lang="southern_virac",
                    target_lang="eng_Latn",
                )
                fixture = {
                    "status": "success",
                    "source_text": source,
                    "translated_text": "Model fixture translation",
                    "source_lang": "southern_virac",
                    "target_lang": "eng_Latn",
                    "source_language": "Southern Virac",
                    "target_language": "English",
                    "confidence_score": 0.75,
                    "inference_latency_ms": 12.5,
                    "confidence_calculation_ms": 0.1,
                    "model_load_duration_ms": 0.0,
                    "confidence": 0.75,
                    "latency_ms": 12.5,
                    "model_status": "trained",
                }
                with patch.object(
                    app_main,
                    "translate_text",
                    return_value=fixture,
                ) as model:
                    result = app_main.translate(
                        request,
                        Response(),
                        self.owner_token,
                    )

                self.translation_ids.append(result["translation_id"])
                model.assert_called_once_with(source)
                self.assertEqual(result["translation_source"], "model")
                self.assertEqual(result["confidence_score"], 0.75)
                self.assertEqual(result["inference_latency_ms"], 12.5)
