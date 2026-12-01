"""Benchmark the integrated translator over the held-out test set.

Runs one local Uvicorn worker in this process, uses translator_test.db, and
requires the existing model cache. No model or generation settings are changed.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import platform
import socket
import statistics
import sys
import threading
import time
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from queue import Empty, Queue
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
EXPECTED_GROUPS = {
    "5-7": (5, 7, 59),
    "8": (8, 8, 56),
    "9-10": (9, 10, 74),
    "11-18": (11, 18, 36),
}
TARGET_LATENCY_MS = 300.0
MINIMUM_FREE_MEMORY_GIB = 4.5
PORT = 8767


def _disable_translation_memory(app_module: Any) -> Any:
    original_lookup = app_module.find_approved_correction

    def no_memory_lookup(*_args: Any, **_kwargs: Any) -> None:
        return None

    app_module.find_approved_correction = no_memory_lookup
    return original_lookup


RAW_FIELDS = [
    "measurement_type",
    "sentence_id",
    "source_text",
    "token_length_group",
    "source_tokens_including_language_and_special_excluding_padding",
    "generated_sequence_tokens_including_specials",
    "generated_content_tokens_excluding_specials",
    "generation_special_token_count",
    "saved_finetuned_prediction",
    "actual_generated_translation",
    "api_translated_text",
    "prediction_exact_match",
    "confidence_score",
    "generation_latency_ms",
    "confidence_calculation_ms",
    "api_route_response_ms",
    "http_response_latency_ms",
    "http_status",
    "request_success",
    "failure",
    "model_load_duration_ms",
    "process_rss_mib",
    "system_available_memory_mib",
]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def verify_dataset(
    comparison: list[dict[str, str]],
    test: list[dict[str, str]],
) -> None:
    if len(comparison) != 225 or len(test) != 225:
        raise ValueError("Both input files must contain exactly 225 records.")
    required_comparison = {
        "SOUTHERN",
        "REFERENCE_ENGLISH",
        "BASELINE_TRANSLATION",
        "FINETUNED_TRANSLATION",
    }
    if not required_comparison.issubset(comparison[0]):
        raise ValueError("Prediction CSV is missing required columns.")

    for row_number, (prediction, reference) in enumerate(
        zip(comparison, test), start=1
    ):
        if prediction["SOUTHERN"] != reference["SOUTHERN"]:
            raise ValueError(f"Source mismatch at held-out row {row_number}.")
        if prediction["REFERENCE_ENGLISH"] != reference["ENGLISH"]:
            raise ValueError(f"Reference mismatch at held-out row {row_number}.")
        if not prediction["FINETUNED_TRANSLATION"].strip():
            raise ValueError(f"Empty saved fine-tuned output at row {row_number}.")


def group_for_token_count(token_count: int | None) -> str:
    if token_count is None:
        return "unassigned"
    for name, (lower, upper, _) in EXPECTED_GROUPS.items():
        if lower <= token_count <= upper:
            return name
    return "outside-approved-groups"


def _database_state(database: Any) -> dict[str, Any]:
    with closing(database.get_connection()) as connection:
        table_names = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        counts: dict[str, int] = {}
        digest = hashlib.sha256()
        for table in table_names:
            escaped = table.replace('"', '""')
            rows = connection.execute(
                f'SELECT * FROM "{escaped}" ORDER BY rowid'
            ).fetchall()
            counts[table] = len(rows)
            for row in rows:
                digest.update(
                    json.dumps(
                        [value.hex() if isinstance(value, bytes) else value
                         for value in tuple(row)],
                        ensure_ascii=False,
                        default=str,
                    ).encode("utf-8")
                )
                digest.update(b"\n")
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        foreign_key_errors = len(
            connection.execute("PRAGMA foreign_key_check").fetchall()
        )
    return {
        "counts": counts,
        "content_digest_internal": digest.hexdigest(),
        "integrity": integrity,
        "foreign_key_error_count": foreign_key_errors,
    }


def _table_ids(database: Any, table: str) -> set[int]:
    if table not in ("translation_history", "anonymous_browser_owners"):
        raise ValueError("Unexpected table requested for ID snapshot.")
    with closing(database.get_connection()) as connection:
        return {
            int(row[0])
            for row in connection.execute(f"SELECT id FROM {table}")
        }


def _write_svg(summary_rows: list[dict[str, Any]], path: Path) -> None:
    width, height = 960, 560
    left, right, top, bottom = 90, 35, 75, 120
    plot_width = width - left - right
    plot_height = height - top - bottom
    latency_values = [
        float(row["mean_generation_latency_ms"])
        for row in summary_rows
        if row["token_length_group"] != "Overall"
        and row["mean_generation_latency_ms"] is not None
    ] + [
        float(row["median_generation_latency_ms"])
        for row in summary_rows
        if row["token_length_group"] != "Overall"
        and row["median_generation_latency_ms"] is not None
    ]
    max_value = max([TARGET_LATENCY_MS, *latency_values], default=TARGET_LATENCY_MS)
    y_max = max(TARGET_LATENCY_MS * 1.2, max_value * 1.15)

    def y(value: float) -> float:
        return top + plot_height * (1 - value / y_max)

    pieces = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">',
        "<style>text{font-family:Arial,sans-serif;fill:#222}"
        ".axis{stroke:#555;stroke-width:1}.grid{stroke:#ddd;stroke-width:1}"
        ".mean{fill:#4c78a8}.median{fill:#f2a541}"
        ".target{stroke:#c33;stroke-width:2;stroke-dasharray:7 5}</style>",
        '<rect width="100%" height="100%" fill="white"/>',
        '<text x="480" y="32" text-anchor="middle" font-size="20">'
        "Inference latency by source-token length</text>",
        f'<line x1="{left}" y1="{top}" x2="{left}" y2="{top + plot_height}" class="axis"/>',
        f'<line x1="{left}" y1="{top + plot_height}" x2="{left + plot_width}" '
        'y2="{top + plot_height}" class="axis"/>',
        f'<text x="24" y="{top + plot_height / 2}" text-anchor="middle" '
        f'transform="rotate(-90 24 {top + plot_height / 2})" font-size="13">'
        "Milliseconds</text>",
    ]
    for tick in range(0, 6):
        value = y_max * tick / 5
        yy = y(value)
        pieces.append(
            f'<line x1="{left}" y1="{yy:.1f}" x2="{left + plot_width}" '
            f'y2="{yy:.1f}" class="grid"/>'
        )
        pieces.append(
            f'<text x="{left - 10}" y="{yy + 4:.1f}" text-anchor="end" '
            f'font-size="11">{value:.0f}</text>'
        )

    threshold_y = y(TARGET_LATENCY_MS)
    pieces.extend([
        f'<line x1="{left}" y1="{threshold_y:.1f}" x2="{left + plot_width}" '
        f'y2="{threshold_y:.1f}" class="target"/>',
        f'<text x="{left + plot_width - 5}" y="{threshold_y - 6:.1f}" '
        'text-anchor="end" font-size="11" fill="#c33">300 ms target</text>',
    ])

    groups = [
        row for row in summary_rows
        if row["token_length_group"] != "Overall"
    ]
    band = plot_width / max(1, len(groups))
    bar_width = min(45, band * 0.24)
    for index, row in enumerate(groups):
        center = left + band * (index + 0.5)
        for key, css_class, offset in (
            ("mean_generation_latency_ms", "mean", -bar_width / 2),
            ("median_generation_latency_ms", "median", bar_width / 2),
        ):
            value = row[key]
            if value is None:
                continue
            bar_height = plot_height * float(value) / y_max
            x = center + offset - bar_width / 2
            yy = top + plot_height - bar_height
            pieces.append(
                f'<rect x="{x:.1f}" y="{yy:.1f}" width="{bar_width:.1f}" '
                f'height="{bar_height:.1f}" class="{css_class}"/>'
            )
        pieces.append(
            f'<text x="{center:.1f}" y="{top + plot_height + 24}" '
            f'text-anchor="middle" font-size="12">{row["token_length_group"]} tokens</text>'
        )
        pieces.append(
            f'<text x="{center:.1f}" y="{top + plot_height + 43}" '
            f'text-anchor="middle" font-size="11">n={row["observations"]}</text>'
        )

    pieces.extend([
        '<rect x="310" y="500" width="14" height="14" class="mean"/>',
        '<text x="331" y="512" font-size="12">Mean</text>',
        '<rect x="400" y="500" width="14" height="14" class="median"/>',
        '<text x="421" y="512" font-size="12">Median</text>',
        "</svg>",
    ])
    path.write_text("\n".join(pieces), encoding="utf-8")


def _summary_row(group_name: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    generation_values = [
        float(row["generation_latency_ms"])
        for row in rows
        if row["generation_latency_ms"] is not None
    ]
    http_values = [
        float(row["http_response_latency_ms"])
        for row in rows
        if row["http_response_latency_ms"] is not None
    ]
    confidence_values = [
        float(row["confidence_calculation_ms"])
        for row in rows
        if row["confidence_calculation_ms"] is not None
    ]
    successful = [row for row in rows if row["request_success"]]
    target_met = [
        row for row in successful
        if row["generation_latency_ms"] is not None
        and float(row["generation_latency_ms"]) < TARGET_LATENCY_MS
    ]
    n = len(rows)

    def average(values: list[float]) -> float | None:
        return statistics.mean(values) if values else None

    def median(values: list[float]) -> float | None:
        return statistics.median(values) if values else None

    def deviation(values: list[float]) -> float | None:
        return statistics.stdev(values) if len(values) > 1 else None

    return {
        "token_length_group": group_name,
        "observations": n,
        "successful_observations": len(successful),
        "failed_observations": n - len(successful),
        "generation_latency_observations": len(generation_values),
        "mean_generation_latency_ms": average(generation_values),
        "median_generation_latency_ms": median(generation_values),
        "minimum_generation_latency_ms": min(generation_values) if generation_values else None,
        "maximum_generation_latency_ms": max(generation_values) if generation_values else None,
        "standard_deviation_generation_latency_ms": deviation(generation_values),
        "mean_complete_http_response_latency_ms": average(http_values),
        "mean_confidence_calculation_ms": average(confidence_values),
        "successful_observations_under_300ms": len(target_met),
        "under_300ms_percent_of_all_observations": (
            len(target_met) / n * 100 if n else None
        ),
        "under_300ms_percent_of_successful_observations": (
            len(target_met) / len(successful) * 100 if successful else None
        ),
    }


def _save_summary(
    raw_rows: list[dict[str, Any]],
    output_dir: Path,
) -> list[dict[str, Any]]:
    test_rows = [
        row for row in raw_rows if row["measurement_type"] == "test"
    ]
    group_rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in test_rows:
        group_rows[row["token_length_group"]].append(row)

    summaries = [
        _summary_row(name, group_rows.get(name, []))
        for name in EXPECTED_GROUPS
    ]
    summaries.append(_summary_row("Overall", test_rows))
    path = output_dir / "latency_summary.csv"
    fields = list(summaries[0])
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(summaries)
    _write_svg(summaries, output_dir / "latency_vs_token_length.svg")
    return summaries


def _write_raw_row(
    writer: csv.DictWriter,
    stream: Any,
    row: dict[str, Any],
) -> None:
    writer.writerow(row)
    stream.flush()


def main() -> int:
    import psutil
    import requests
    import torch
    import uvicorn

    os.environ["TRANSLATOR_DB_MODE"] = "test"
    os.environ["TRANSLATOR_ENV"] = "test"
    os.environ["TRANSLATOR_COOKIE_SECURE"] = "false"
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["TOKENIZERS_PARALLELISM"] = "false"
    sys.path.insert(0, str(ROOT))

    import app.database as database
    import app.main as app_main
    import app.translator as translator

    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--comparison-csv", type=Path, required=True)
    parser.add_argument("--test-csv", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--minimum-free-gib", type=float, default=MINIMUM_FREE_MEMORY_GIB)
    parser.add_argument("--port", type=int, default=PORT)
    args = parser.parse_args()
    run_started_at_utc = datetime.now(timezone.utc).isoformat()

    if database.DATABASE_MODE != "test" or database.DATABASE_PATH.name != "translator_test.db":
        raise RuntimeError("API benchmark must use translator_test.db.")
    if not database.DATABASE_PATH.exists():
        raise FileNotFoundError("translator_test.db does not exist.")
    for output_name in (
        "raw_latency_measurements.csv",
        "latency_summary.csv",
        "latency_vs_token_length.svg",
        "latency_metadata.json",
        "prediction_discrepancies.csv",
    ):
        if (args.output_dir / output_name).exists():
            raise FileExistsError(f"Refusing to overwrite {output_name}.")

    comparison = read_csv(args.comparison_csv)
    test = read_csv(args.test_csv)
    verify_dataset(comparison, test)
    args.output_dir.mkdir(parents=True, exist_ok=True)

    adapter_dir = ROOT / "models" / "model_adapter"
    protected_files = {
        "generation_config.json": adapter_dir / "generation_config.json",
        "adapter_config.json": adapter_dir / "adapter_config.json",
        "adapter_model.safetensors": adapter_dir / "adapter_model.safetensors",
    }
    artifact_hashes_before = {
        name: sha256_file(path) for name, path in protected_files.items()
    }
    input_hashes_before = {
        "comparison_csv": sha256_file(args.comparison_csv),
        "test_csv": sha256_file(args.test_csv),
    }
    database_before = _database_state(database)
    baseline_history_ids = _table_ids(database, "translation_history")
    baseline_owner_ids = _table_ids(database, "anonymous_browser_owners")
    production_path = ROOT / "database" / "translator.db"
    production_hash_before = sha256_file(production_path)

    process = psutil.Process()
    memory_before = psutil.virtual_memory()
    torch_threads_before_load = torch.get_num_threads()
    torch_interop_threads = torch.get_num_interop_threads()
    if memory_before.available / (1024 ** 3) < args.minimum_free_gib:
        raise RuntimeError(
            f"Insufficient available RAM before model loading: "
            f"{memory_before.available / (1024 ** 3):.2f} GiB; "
            f"required {args.minimum_free_gib:.2f} GiB."
        )

    output_dir = args.output_dir.resolve()
    raw_path = output_dir / "raw_latency_measurements.csv"
    raw_rows: list[dict[str, Any]] = []
    run_status = "running"
    run_error: str | None = None
    server: Any = None
    server_thread: threading.Thread | None = None
    session: Any = None
    load_duration_ms: float | None = None
    active_adapters: Any = None
    generation_config_record: dict[str, Any] | None = None
    model_ready_memory: dict[str, float] | None = None
    torch_threads_request_thread: int | None = None
    torch_interop_threads_request_thread: int | None = None
    warmup_record: dict[str, Any] | None = None
    captured_generations: Queue[dict[str, Any]] = Queue()
    request_context = threading.local()
    patched_tokenizer_class: type | None = None
    original_tokenizer_call: Any = None
    original_confidence = translator.confidence_from_generation
    original_translate = translator.translate_text
    original_main_translate = app_main.translate_text
    original_memory_lookup = app_main.find_approved_correction
    model_bundle: Any = None
    server_started = False
    discrepancy_rows: list[dict[str, Any]] = []
    attempted_test_rows = 0

    with raw_path.open("x", encoding="utf-8", newline="") as raw_stream:
        writer = csv.DictWriter(raw_stream, fieldnames=RAW_FIELDS)
        writer.writeheader()
        raw_stream.flush()

        def capture_confidence(model: Any, generation: Any, tokenizer: Any):
            result = original_confidence(model, generation, tokenizer)
            if getattr(request_context, "active", False):
                sequences = generation.sequences
                sequence = sequences[0].detach().cpu().tolist()
                special_ids = set(tokenizer.all_special_ids)
                generated_text = tokenizer.decode(
                    sequence,
                    skip_special_tokens=True,
                ).strip()
                input_count = getattr(request_context, "source_token_count", None)
                captured_generations.put({
                    "source_token_count": input_count,
                    "generated_sequence_token_count": len(sequence),
                    "generated_content_token_count": sum(
                        token_id not in special_ids for token_id in sequence
                    ),
                    "generation_special_token_count": sum(
                        token_id in special_ids for token_id in sequence
                    ),
                    "actual_generated_translation": generated_text,
                    "confidence_score": result[0],
                    "confidence_calculation_ms": result[1],
                })
            return result

        def instrumented_translate(text: str):
            nonlocal model_bundle, load_duration_ms, active_adapters
            nonlocal generation_config_record, model_ready_memory
            nonlocal torch_threads_request_thread
            nonlocal torch_interop_threads_request_thread
            model_bundle = translator._load_model_bundle()
            load_duration_ms = model_bundle.load_duration_ms
            active_value = getattr(model_bundle.model, "active_adapters", None)
            active_adapters = (
                active_value() if callable(active_value) else active_value
            )
            config = model_bundle.generation_config
            generation_config_record = {
                key: getattr(config, key, None)
                for key in (
                    "max_length",
                    "num_beams",
                    "forced_bos_token_id",
                    "do_sample",
                    "temperature",
                    "top_k",
                    "top_p",
                    "length_penalty",
                    "early_stopping",
                )
            }
            if not getattr(request_context, "instrumentation_installed", False):
                nonlocal patched_tokenizer_class, original_tokenizer_call
                patched_tokenizer_class = type(model_bundle.tokenizer)
                original_tokenizer_call = patched_tokenizer_class.__call__

                def capture_tokenizer_call(tokenizer_self: Any, *call_args: Any, **kwargs: Any):
                    encoded = original_tokenizer_call(tokenizer_self, *call_args, **kwargs)
                    if tokenizer_self is model_bundle.tokenizer and getattr(
                        request_context, "active", False
                    ):
                        input_ids = encoded["input_ids"]
                        attention_mask = encoded.get("attention_mask")
                        if attention_mask is not None:
                            request_context.source_token_count = int(
                                attention_mask[0].sum().item()
                            )
                        else:
                            request_context.source_token_count = int(
                                input_ids.shape[-1]
                            )
                    return encoded

                patched_tokenizer_class.__call__ = capture_tokenizer_call
                translator.confidence_from_generation = capture_confidence
                request_context.instrumentation_installed = True
                memory = psutil.virtual_memory()
                torch_threads_request_thread = torch.get_num_threads()
                torch_interop_threads_request_thread = (
                    torch.get_num_interop_threads()
                )
                model_ready_memory = {
                    "process_rss_mib": process.memory_info().rss / (1024 ** 2),
                    "system_available_memory_mib": memory.available / (1024 ** 2),
                }

            request_context.active = True
            request_context.source_token_count = None
            try:
                return original_translate(text)
            finally:
                request_context.active = False

        app_main.translate_text = instrumented_translate

        def one_request(
            client: Any,
            measurement_type: str,
            sentence_id: int | None,
            row: dict[str, str],
        ) -> dict[str, Any]:
            nonlocal attempted_test_rows
            source = row["SOUTHERN"]
            payload = {
                "source_text": source,
                "source_lang": "southern_virac",
                "target_lang": "eng_Latn",
            }
            started_ns = time.perf_counter_ns()
            http_status: int | None = None
            response_data: dict[str, Any] = {}
            error = ""
            http_latency: float | None = None
            try:
                response = client.post(
                    f"http://127.0.0.1:{args.port}/api/v1/translate",
                    json=payload,
                    headers={"Origin": f"http://127.0.0.1:{args.port}"},
                    timeout=180,
                )
                http_latency = (time.perf_counter_ns() - started_ns) / 1_000_000
                http_status = response.status_code
                try:
                    response_data = response.json()
                except ValueError:
                    error = "Response body was not valid JSON."
            except Exception as exception:
                http_latency = (time.perf_counter_ns() - started_ns) / 1_000_000
                error = type(exception).__name__

            try:
                capture = captured_generations.get_nowait()
            except Empty:
                capture = {}

            api_translation = response_data.get("translated_text", "")
            actual_translation = capture.get(
                "actual_generated_translation",
                api_translation,
            )
            success = (
                http_status == 200
                and response_data.get("status") == "success"
                and bool(api_translation)
                and response_data.get("translation_source") == "model"
                and response_data.get("model_status") != "translation_memory"
            )
            if not success and not error:
                error = str(response_data.get(
                    "detail",
                    "Response was not a model-only translation.",
                ))
            if not capture and success:
                error = "Generation instrumentation did not capture token counts."
                success = False

            source_tokens = capture.get("source_token_count")
            row_result: dict[str, Any] = {
                "measurement_type": measurement_type,
                "sentence_id": sentence_id if sentence_id is not None else "",
                "source_text": source,
                "token_length_group": group_for_token_count(source_tokens),
                "source_tokens_including_language_and_special_excluding_padding": source_tokens,
                "generated_sequence_tokens_including_specials": capture.get(
                    "generated_sequence_token_count", ""
                ),
                "generated_content_tokens_excluding_specials": capture.get(
                    "generated_content_token_count", ""
                ),
                "generation_special_token_count": capture.get(
                    "generation_special_token_count", ""
                ),
                "saved_finetuned_prediction": row.get("FINETUNED_TRANSLATION", ""),
                "actual_generated_translation": actual_translation,
                "api_translated_text": api_translation,
                "prediction_exact_match": (
                    actual_translation == row.get("FINETUNED_TRANSLATION", "")
                    if actual_translation and measurement_type == "test"
                    else ""
                ),
                "confidence_score": response_data.get(
                    "confidence_score",
                    capture.get("confidence_score", ""),
                ),
                "generation_latency_ms": response_data.get(
                    "inference_latency_ms", ""
                ),
                "confidence_calculation_ms": response_data.get(
                    "confidence_calculation_ms",
                    capture.get("confidence_calculation_ms", ""),
                ),
                "api_route_response_ms": response_data.get(
                    "api_response_time_ms", ""
                ),
                "http_response_latency_ms": http_latency,
                "http_status": http_status if http_status is not None else "",
                "request_success": success,
                "failure": error,
                "model_load_duration_ms": response_data.get(
                    "model_load_duration_ms", load_duration_ms or ""
                ),
                "process_rss_mib": process.memory_info().rss / (1024 ** 2),
                "system_available_memory_mib": (
                    psutil.virtual_memory().available / (1024 ** 2)
                ),
            }
            raw_rows.append(row_result)
            _write_raw_row(writer, raw_stream, row_result)

            if measurement_type == "test":
                attempted_test_rows += 1
                if success and actual_translation != row["FINETUNED_TRANSLATION"]:
                    discrepancy_rows.append({
                        "sentence_id": sentence_id,
                        "source_text": source,
                        "saved_finetuned_prediction": row["FINETUNED_TRANSLATION"],
                        "actual_generated_translation": actual_translation,
                        "api_translated_text": api_translation,
                    })
            if not success:
                raise RuntimeError(
                    f"{measurement_type} request failed"
                    + (f" with HTTP {http_status}" if http_status else "")
                    + (f": {error}" if error else ".")
                )
            return row_result

        try:
            original_memory_lookup = _disable_translation_memory(app_main)
            with socket.socket() as port_check:
                port_check.bind(("127.0.0.1", args.port))

            config = uvicorn.Config(
                app_main.app,
                host="127.0.0.1",
                port=args.port,
                workers=1,
                access_log=False,
                log_level="warning",
                lifespan="on",
            )
            server = uvicorn.Server(config)
            server_thread = threading.Thread(
                target=server.run,
                name="phase4-uvicorn-worker",
                daemon=True,
            )
            server_thread.start()
            deadline = time.monotonic() + 60
            while not server.started and server_thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.1)
            if not server.started:
                raise RuntimeError("Single-worker benchmark server did not start.")
            server_started = True

            startup_db = _database_state(database)
            if startup_db["content_digest_internal"] != database_before["content_digest_internal"]:
                raise RuntimeError(
                    "Application startup changed baseline test-database records."
                )

            session = requests.Session()
            health = session.get(
                f"http://127.0.0.1:{args.port}/api/v1/health",
                timeout=10,
            )
            if health.status_code != 200:
                raise RuntimeError("Health endpoint failed before model loading.")
            if health.json().get("model_status") != "not_loaded":
                raise RuntimeError("Unexpected model readiness before benchmark.")

            current_memory = psutil.virtual_memory()
            if current_memory.available / (1024 ** 3) < args.minimum_free_gib:
                raise RuntimeError(
                    f"Available memory fell below the threshold before model "
                    f"loading: {current_memory.available / (1024 ** 3):.2f} GiB."
                )

            warmup_record = one_request(
                session,
                "warmup",
                None,
                comparison[0],
            )
            if not warmup_record["request_success"]:
                raise RuntimeError("Warm-up request was unsuccessful.")

            for index, row in enumerate(comparison, start=1):
                available_gib = psutil.virtual_memory().available / (1024 ** 3)
                if available_gib < 1.0:
                    raise RuntimeError(
                        f"Stopping safely: only {available_gib:.2f} GiB RAM "
                        "remained available during inference."
                    )
                one_request(session, "test", index, row)
                if index % 25 == 0:
                    print(f"Completed {index}/225 held-out requests.")
            run_status = "complete"
        except BaseException as exception:
            run_status = (
                "interrupted" if isinstance(exception, KeyboardInterrupt) else "failed"
            )
            run_error = f"{type(exception).__name__}: {exception}"
            print(f"Benchmark stopped: {run_error}")
        finally:
            if server is not None:
                server.should_exit = True
            if server_thread is not None:
                server_thread.join(timeout=60)
                if server_thread.is_alive():
                    run_status = "failed"
                    run_error = "Benchmark server did not shut down within 60 seconds."
            if session is not None:
                session.close()

            if patched_tokenizer_class is not None and original_tokenizer_call is not None:
                patched_tokenizer_class.__call__ = original_tokenizer_call
            translator.confidence_from_generation = original_confidence
            translator.translate_text = original_translate
            app_main.translate_text = original_main_translate
            app_main.find_approved_correction = original_memory_lookup

            try:
                new_owner_ids = (
                    _table_ids(database, "anonymous_browser_owners")
                    - baseline_owner_ids
                )
                for owner_id in sorted(new_owner_ids):
                    database.clear_anonymous_owner(owner_id)
                database.cleanup_expired_anonymous_owners()
            except Exception as cleanup_error:
                run_status = "cleanup_failed"
                run_error = (
                    (run_error + "; " if run_error else "")
                    + f"Database cleanup failed: {type(cleanup_error).__name__}"
                )

            database_after = _database_state(database)
            production_hash_after = sha256_file(production_path)
            artifact_hashes_after = {
                name: sha256_file(path) for name, path in protected_files.items()
            }
            input_hashes_after = {
                "comparison_csv": sha256_file(args.comparison_csv),
                "test_csv": sha256_file(args.test_csv),
            }
            summaries = _save_summary(raw_rows, output_dir)
            discrepancies_path = output_dir / "prediction_discrepancies.csv"
            with discrepancies_path.open("w", encoding="utf-8", newline="") as stream:
                fields = [
                    "sentence_id",
                    "source_text",
                    "saved_finetuned_prediction",
                    "actual_generated_translation",
                    "api_translated_text",
                ]
                writer_discrepancies = csv.DictWriter(stream, fieldnames=fields)
                writer_discrepancies.writeheader()
                writer_discrepancies.writerows(discrepancy_rows)

            successful = [
                row for row in raw_rows
                if row["measurement_type"] == "test" and row["request_success"]
            ]
            exact_matches = sum(
                row["prediction_exact_match"] is True for row in successful
            )
            source_group_counts = Counter(
                row["token_length_group"]
                for row in raw_rows
                if row["measurement_type"] == "test"
            )
            memory_after = psutil.virtual_memory()
            metadata = {
                "run_status": run_status,
                "failure": run_error,
                "started_at_utc": run_started_at_utc,
                "completed_at_utc": datetime.now(timezone.utc).isoformat(),
                "host": {
                    "cpu_model": os.getenv(
                        "PHASE4_CPU_MODEL",
                        platform.processor(),
                    ),
                    "logical_processors": os.cpu_count(),
                    "physical_processors": psutil.cpu_count(logical=False),
                    "operating_system": platform.platform(),
                    "python_version": sys.version,
                    "pytorch_version": torch.__version__,
                    "torch_threads_before_model_load": torch_threads_before_load,
                    "torch_threads_in_request_worker": torch_threads_request_thread,
                    "torch_interop_threads_in_request_worker": (
                        torch_interop_threads_request_thread
                    ),
                    "torch_threads_after_run_main_thread": torch.get_num_threads(),
                    "torch_interop_threads_after_run_main_thread": (
                        torch_interop_threads
                    ),
                    "thread_environment": {
                        name: os.getenv(name)
                        for name in (
                            "OMP_NUM_THREADS",
                            "MKL_NUM_THREADS",
                            "OPENBLAS_NUM_THREADS",
                        )
                    },
                    "system_ram_total_mib": psutil.virtual_memory().total / (1024 ** 2),
                    "system_ram_available_before_loading_mib": (
                        memory_before.available / (1024 ** 2)
                    ),
                    "system_ram_available_after_run_mib": (
                        memory_after.available / (1024 ** 2)
                    ),
                    "minimum_free_ram_threshold_gib": args.minimum_free_gib,
                },
                "server": {
                    "worker_count": 1,
                    "server_and_driver_process_id": os.getpid(),
                    "model_loaded_once": model_bundle is not None,
                    "model_load_duration_ms": load_duration_ms,
                    "model_active_adapters": active_adapters,
                    "generation_config": generation_config_record,
                    "model_process_rss_after_load_mib": (
                        model_ready_memory.get("process_rss_mib")
                        if model_ready_memory else None
                    ),
                    "system_available_memory_after_load_mib": (
                        model_ready_memory.get("system_available_memory_mib")
                        if model_ready_memory else None
                    ),
                    "exported_file_sha256_before": artifact_hashes_before,
                    "exported_file_sha256_after": artifact_hashes_after,
                    "exported_files_unchanged": (
                        artifact_hashes_before == artifact_hashes_after
                    ),
                },
                "token_count_convention": {
                    "source": (
                        "Actual API tokenizer input attention-mask count; includes "
                        "tgl_Latn and source EOS/special tokens, excludes padding."
                    ),
                    "generated_sequence": (
                        "Actual generation.sequences length; includes decoder start, "
                        "forced eng_Latn, EOS, and any padding tokens."
                    ),
                    "generated_content": (
                        "Count of generated sequence IDs excluding tokenizer.all_special_ids."
                    ),
                    "length_groups": EXPECTED_GROUPS,
                    "observed_group_counts": dict(source_group_counts),
                },
                "instrumentation": (
                    "Captures exact token counts from API tokenization and generated "
                    "sequences after the generation and confidence timers stop."
                ),
                "measurement": {
                    "test_records_expected": 225,
                    "test_requests_attempted": attempted_test_rows,
                    "successful_test_requests": len(successful),
                    "failed_test_requests": attempted_test_rows - len(successful),
                    "exact_matches_to_saved_predictions": exact_matches,
                    "prediction_discrepancy_count": len(discrepancy_rows),
                    "prediction_discrepancy_sentence_ids": [
                        row["sentence_id"] for row in discrepancy_rows
                    ],
                    "warmup_measurement": warmup_record,
                    "target_latency_ms_strictly_less_than": TARGET_LATENCY_MS,
                },
                "database": {
                    "mode": database.DATABASE_MODE,
                    "path": str(database.DATABASE_PATH),
                    "before": {
                        "counts": database_before["counts"],
                        "integrity": database_before["integrity"],
                        "foreign_key_error_count": database_before["foreign_key_error_count"],
                    },
                    "after": {
                        "counts": database_after["counts"],
                        "integrity": database_after["integrity"],
                        "foreign_key_error_count": database_after["foreign_key_error_count"],
                    },
                    "baseline_rows_unchanged": (
                        database_before["content_digest_internal"]
                        == database_after["content_digest_internal"]
                    ),
                    "production_database_sha256_before": production_hash_before,
                    "production_database_sha256_after": production_hash_after,
                    "production_database_unchanged": (
                        production_hash_before == production_hash_after
                    ),
                },
                "input_artifacts": {
                    "comparison_csv": str(args.comparison_csv.resolve()),
                    "test_csv": str(args.test_csv.resolve()),
                    "sha256_before": input_hashes_before,
                    "sha256_after": input_hashes_after,
                    "inputs_unchanged": input_hashes_before == input_hashes_after,
                },
                "output_files": {
                    "raw_measurements": str(raw_path),
                    "summary": str(output_dir / "latency_summary.csv"),
                    "visualization": str(output_dir / "latency_vs_token_length.svg"),
                    "prediction_discrepancies": str(discrepancies_path),
                },
            }
            (output_dir / "latency_metadata.json").write_text(
                json.dumps(metadata, indent=2, ensure_ascii=False, default=str) + "\n",
                encoding="utf-8",
            )

    print(f"Benchmark status: {run_status}")
    print(f"Raw measurements: {raw_path}")
    print(f"Summary: {output_dir / 'latency_summary.csv'}")
    print(f"Visualization: {output_dir / 'latency_vs_token_length.svg'}")
    print(f"Metadata: {output_dir / 'latency_metadata.json'}")
    for row in summaries:
        print(
            f"{row['token_length_group']}: n={row['observations']}, "
            f"success={row['successful_observations']}, "
            f"mean inference={row['mean_generation_latency_ms']}"
        )
    if run_status != "complete":
        return 2
    if attempted_test_rows != 225:
        print("Benchmark did not process all 225 held-out records.")
        return 2
    if source_group_counts != Counter({
        name: values[2] for name, values in EXPECTED_GROUPS.items()
    }):
        print("Observed token-length group counts differ from the approved counts.")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
