"""Recalculate corpus metrics from saved predictions without running inference.

Requires SacreBLEU 2.6.0. Example:
python evaluation/evaluate_predictions.py \
  --comparison-csv path/to/translation_comparison.csv \
  --test-csv path/to/original/test.csv \
  --recorded-results-csv path/to/final_model_comparison.csv \
  --output-dir evaluation/phase4
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
from typing import Any

import sacrebleu
from sacrebleu.metrics import BLEU, CHRF, TER


EXPECTED_SACREBLEU_VERSION = "2.6.0"
EXPECTED_RECORDS = 225

METRIC_SETTINGS: dict[str, dict[str, Any]] = {
    "BLEU": {
        "lowercase": False,
        "force": False,
        "tokenize": "13a",
        "smooth_method": "exp",
        "smooth_value": None,
        "max_ngram_order": 4,
        "effective_order": False,
        "trg_lang": "",
    },
    "chrF": {
        "char_order": 6,
        "word_order": 0,
        "beta": 2,
        "lowercase": False,
        "whitespace": False,
        "eps_smoothing": False,
    },
    "chrF++": {
        "char_order": 6,
        "word_order": 2,
        "beta": 2,
        "lowercase": False,
        "whitespace": False,
        "eps_smoothing": False,
    },
    "TER": {
        "normalized": False,
        "no_punct": False,
        "asian_support": False,
        "case_sensitive": False,
    },
}


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def verify_inputs(
    comparison: list[dict[str, str]],
    test: list[dict[str, str]],
    expected_records: int,
) -> None:
    if len(comparison) != expected_records or len(test) != expected_records:
        raise ValueError(
            f"Expected {expected_records} rows in both inputs; received "
            f"{len(comparison)} predictions and {len(test)} test records."
        )

    required_comparison = {
        "SOUTHERN",
        "REFERENCE_ENGLISH",
        "BASELINE_TRANSLATION",
        "FINETUNED_TRANSLATION",
    }
    required_test = {"SOUTHERN", "ENGLISH"}
    if not required_comparison.issubset(comparison[0]):
        raise ValueError("Prediction CSV is missing required columns.")
    if not required_test.issubset(test[0]):
        raise ValueError("Test CSV is missing required columns.")

    for index, (prediction, reference) in enumerate(zip(comparison, test), 1):
        if prediction["SOUTHERN"] != reference["SOUTHERN"]:
            raise ValueError(f"Source mismatch at sentence row {index}.")
        if prediction["REFERENCE_ENGLISH"] != reference["ENGLISH"]:
            raise ValueError(f"Reference mismatch at sentence row {index}.")
        for column in ("SOUTHERN", "REFERENCE_ENGLISH",
                       "BASELINE_TRANSLATION", "FINETUNED_TRANSLATION"):
            if not prediction[column].strip():
                raise ValueError(
                    f"Empty {column} value at sentence row {index}."
                )


def read_recorded_scores(path: Path | None) -> dict[str, dict[str, float]]:
    if path is None:
        return {}
    rows = read_csv(path)
    scores: dict[str, dict[str, float]] = {}
    for row in rows:
        name = row["Metric"]
        if name in ("BLEU", "chrF"):
            scores[name] = {
                "baseline": float(row["Baseline"]),
                "finetuned": float(row["Fine-tuned"]),
            }
    return scores


def metric_instances() -> dict[str, Any]:
    return {
        "BLEU": BLEU(**METRIC_SETTINGS["BLEU"]),
        "chrF": CHRF(**METRIC_SETTINGS["chrF"]),
        "chrF++": CHRF(**METRIC_SETTINGS["chrF++"]),
        "TER": TER(**METRIC_SETTINGS["TER"]),
    }


def calculate(
    comparison: list[dict[str, str]],
    recorded: dict[str, dict[str, float]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    references = [row["REFERENCE_ENGLISH"] for row in comparison]
    systems = {
        "baseline": [row["BASELINE_TRANSLATION"] for row in comparison],
        "finetuned": [row["FINETUNED_TRANSLATION"] for row in comparison],
    }
    matrix: list[dict[str, Any]] = []
    signatures: dict[str, str] = {}

    for name, metric in metric_instances().items():
        baseline = metric.corpus_score(systems["baseline"], [references]).score
        finetuned = metric.corpus_score(systems["finetuned"], [references]).score
        if not math.isfinite(baseline) or not math.isfinite(finetuned):
            raise ValueError(f"{name} returned a non-finite score.")

        difference = finetuned - baseline
        relative_change = difference / baseline * 100 if baseline else None
        relative_improvement = (
            (baseline - finetuned) / baseline * 100
            if name == "TER" and baseline
            else relative_change
        )
        previous = recorded.get(name, {})
        matrix.append({
            "Metric": name,
            "Baseline": baseline,
            "Fine-tuned": finetuned,
            "Absolute difference (fine-tuned - baseline)": difference,
            "Relative change (%)": relative_change,
            "Relative improvement (%)": relative_improvement,
            "Previously reported baseline": previous.get("baseline"),
            "Baseline recalculation difference": (
                baseline - previous["baseline"]
                if "baseline" in previous else None
            ),
            "Previously reported fine-tuned": previous.get("finetuned"),
            "Fine-tuned recalculation difference": (
                finetuned - previous["finetuned"]
                if "finetuned" in previous else None
            ),
            "Signature": str(metric.get_signature()),
        })
        signatures[name] = str(metric.get_signature())

    metadata = {
        "sacrebleu_version": sacrebleu.__version__,
        "records": len(comparison),
        "prediction_order_preserved": True,
        "references_verified_against_test_csv": True,
        "metric_settings": METRIC_SETTINGS,
        "metric_signatures": signatures,
        "interpretation": {
            "BLEU": "Higher is better.",
            "chrF": "Higher is better.",
            "chrF++": "Higher is better; word_order=2.",
            "TER": "Lower is better.",
            "scores_are_translation_accuracy_percentages": False,
        },
    }
    return matrix, metadata


def write_outputs(
    matrix: list[dict[str, Any]],
    metadata: dict[str, Any],
    output_dir: Path,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    matrix_path = output_dir / "empirical_evaluation_matrix.csv"
    metadata_path = output_dir / "metric_metadata.json"

    with matrix_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(matrix[0]))
        writer.writeheader()
        writer.writerows(matrix)

    metadata_path.write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {matrix_path}")
    print(f"Wrote {metadata_path}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--comparison-csv", type=Path, required=True)
    parser.add_argument("--test-csv", type=Path, required=True)
    parser.add_argument("--recorded-results-csv", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--expected-records", type=int, default=EXPECTED_RECORDS)
    return parser.parse_args()


def main() -> None:
    if sacrebleu.__version__ != EXPECTED_SACREBLEU_VERSION:
        raise SystemExit(
            f"Expected SacreBLEU {EXPECTED_SACREBLEU_VERSION}; "
            f"found {sacrebleu.__version__}."
        )
    args = parse_args()
    comparison = read_csv(args.comparison_csv)
    test = read_csv(args.test_csv)
    verify_inputs(comparison, test, args.expected_records)
    recorded = read_recorded_scores(args.recorded_results_csv)
    matrix, metadata = calculate(comparison, recorded)
    write_outputs(matrix, metadata, args.output_dir)
    for row in matrix:
        print(
            f"{row['Metric']}: baseline={row['Baseline']:.8f}, "
            f"fine-tuned={row['Fine-tuned']:.8f}, "
            f"delta={row['Absolute difference (fine-tuned - baseline)']:.8f}"
        )


if __name__ == "__main__":
    main()
