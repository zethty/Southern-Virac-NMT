import logging
import math
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import torch
from peft import PeftModel
from transformers import (
    AutoModelForSeq2SeqLM,
    AutoTokenizer,
    GenerationConfig,
)


LOGGER = logging.getLogger(__name__)
BASE_MODEL = "facebook/nllb-200-distilled-600M"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
ADAPTER_PATH = PROJECT_ROOT / "models" / "model_adapter"
SOURCE_LANG = "tgl_Latn"
TARGET_LANG = "eng_Latn"
DEVICE = torch.device("cpu")


class TranslationModelUnavailable(RuntimeError):
    """Raised when the trained translation model cannot serve a request."""


class TranslationInferenceError(RuntimeError):
    """Raised when model generation does not produce a valid translation."""


@dataclass(frozen=True)
class _ModelBundle:
    model: Any
    tokenizer: Any
    generation_config: GenerationConfig
    load_duration_ms: float


_model_bundle: _ModelBundle | None = None
_model_status = "not_loaded"
_model_load_duration_ms: float | None = None
_model_load_lock = threading.Lock()
_inference_lock = threading.Lock()


def _load_model_bundle() -> _ModelBundle:
    global _model_bundle, _model_status, _model_load_duration_ms

    if _model_bundle is not None:
        return _model_bundle

    with _model_load_lock:
        if _model_bundle is not None:
            return _model_bundle
        if _model_status == "unavailable":
            raise TranslationModelUnavailable(
                "The translation model is unavailable."
            )

        _model_status = "loading"
        started_ns = time.perf_counter_ns()
        try:
            torch.set_num_threads(min(4, os.cpu_count() or 1))
            tokenizer = AutoTokenizer.from_pretrained(
                str(ADAPTER_PATH),
                src_lang=SOURCE_LANG,
                tgt_lang=TARGET_LANG,
                local_files_only=True,
            )
            generation_config = GenerationConfig.from_pretrained(
                str(ADAPTER_PATH),
                local_files_only=True,
            )

            target_token_id = tokenizer.convert_tokens_to_ids(TARGET_LANG)
            if generation_config.forced_bos_token_id != target_token_id:
                raise ValueError(
                    "Exported generation configuration has an unexpected target."
                )

            base_model_arguments: dict[str, Any] = {
                "local_files_only": True,
                "torch_dtype": torch.float32,
                "low_cpu_mem_usage": True,
            }
            base_model_revision = os.getenv(
                "TRANSLATOR_BASE_MODEL_REVISION"
            )
            if base_model_revision:
                base_model_arguments["revision"] = base_model_revision
            base_model = AutoModelForSeq2SeqLM.from_pretrained(
                BASE_MODEL,
                **base_model_arguments,
            )
            model = PeftModel.from_pretrained(
                base_model,
                str(ADAPTER_PATH),
                is_trainable=False,
                local_files_only=True,
            )
            model.to(DEVICE)
            model.eval()
        except Exception as error:
            _model_load_duration_ms = round(
                (time.perf_counter_ns() - started_ns) / 1_000_000,
                2,
            )
            _model_status = "unavailable"
            LOGGER.error(
                "Translation model initialization failed (%s).",
                type(error).__name__,
            )
            raise TranslationModelUnavailable(
                "The translation model is unavailable."
            ) from error

        _model_load_duration_ms = round(
            (time.perf_counter_ns() - started_ns) / 1_000_000,
            2,
        )
        _model_bundle = _ModelBundle(
            model=model,
            tokenizer=tokenizer,
            generation_config=generation_config,
            load_duration_ms=_model_load_duration_ms,
        )
        _model_status = "ready"
        return _model_bundle


def get_model_readiness() -> dict[str, str | float | None]:
    return {
        "model_status": _model_status,
        "model_load_duration_ms": _model_load_duration_ms,
    }


def confidence_from_generation(
    model: Any,
    generation: Any,
    tokenizer: Any,
) -> tuple[float, float]:
    """Return lexical-token probability geometric mean and its calculation time.

    Beam-aware, normalized transition log-probabilities are aligned with generated
    token IDs. Special tokens, including the forced English token, are omitted.
    """
    started_ns = time.perf_counter_ns()
    scores = getattr(generation, "scores", None)
    beam_indices = getattr(generation, "beam_indices", None)
    sequences = getattr(generation, "sequences", None)
    if not scores or beam_indices is None or sequences is None:
        raise TranslationInferenceError(
            "Generation did not return beam-aligned token scores."
        )
    if sequences.ndim != 2 or sequences.shape[0] < 1:
        raise TranslationInferenceError("Generation returned no sequences.")

    try:
        transition_scores = model.compute_transition_scores(
            sequences,
            scores,
            beam_indices,
            normalize_logits=True,
        )
    except Exception as error:
        raise TranslationInferenceError(
            "Generation token scores could not be calculated."
        ) from error

    if transition_scores.ndim != 2 or transition_scores.shape[0] < 1:
        raise TranslationInferenceError(
            "Generation returned invalid transition scores."
        )

    # Encoder-decoder outputs begin with decoder_start_token_id; transition
    # score column zero belongs to the first token generated after that prefix.
    token_ids = sequences[0, 1:1 + transition_scores.shape[1]].tolist()
    log_probabilities = transition_scores[0].tolist()
    if len(token_ids) != len(log_probabilities):
        raise TranslationInferenceError(
            "Generated tokens and transition scores were misaligned."
        )

    special_token_ids = set(getattr(tokenizer, "all_special_ids", ()))
    special_token_ids.update(
        token_id
        for token_id in (
            getattr(tokenizer, "pad_token_id", None),
            getattr(tokenizer, "eos_token_id", None),
            tokenizer.convert_tokens_to_ids(TARGET_LANG),
        )
        if token_id is not None
    )

    lexical_log_probabilities = []
    for token_id, log_probability in zip(token_ids, log_probabilities):
        if token_id in special_token_ids:
            continue
        value = float(log_probability)
        if not math.isfinite(value):
            raise TranslationInferenceError(
                "Generation returned a non-finite token score."
            )
        lexical_log_probabilities.append(min(value, 0.0))

    if not lexical_log_probabilities:
        raise TranslationInferenceError(
            "Generation returned no lexical tokens to score."
        )

    mean_log_probability = (
        math.fsum(lexical_log_probabilities)
        / len(lexical_log_probabilities)
    )
    confidence = math.exp(mean_log_probability)
    if not math.isfinite(confidence):
        raise TranslationInferenceError(
            "Generation confidence was not finite."
        )

    confidence = min(1.0, max(0.0, confidence))
    calculation_ms = (
        time.perf_counter_ns() - started_ns
    ) / 1_000_000
    return confidence, round(calculation_ms, 3)


def translate_text(text: str) -> dict[str, Any]:
    bundle = _load_model_bundle()
    inputs = bundle.tokenizer(
        text,
        return_tensors="pt",
        truncation=True,
        max_length=128,
    )
    inputs = {name: value.to(DEVICE) for name, value in inputs.items()}

    try:
        with _inference_lock:
            started_ns = time.perf_counter_ns()
            with torch.inference_mode():
                generation = bundle.model.generate(
                    **inputs,
                    generation_config=bundle.generation_config,
                    return_dict_in_generate=True,
                    output_scores=True,
                )
            inference_latency_ms = (
                time.perf_counter_ns() - started_ns
            ) / 1_000_000

            confidence, confidence_calculation_ms = (
                confidence_from_generation(
                    bundle.model,
                    generation,
                    bundle.tokenizer,
                )
            )
            translated_text = bundle.tokenizer.decode(
                generation.sequences[0],
                skip_special_tokens=True,
            ).strip()
    except TranslationInferenceError:
        raise
    except Exception as error:
        LOGGER.error(
            "Translation inference failed (%s).",
            type(error).__name__,
        )
        raise TranslationInferenceError(
            "The translation model could not complete inference."
        ) from error

    if not translated_text:
        raise TranslationInferenceError(
            "The translation model returned an empty translation."
        )

    return {
        "status": "success",
        "source_text": text,
        "translated_text": translated_text,
        "source_lang": "southern_virac",
        "target_lang": TARGET_LANG,
        "source_language": "Southern Virac",
        "target_language": "English",
        "confidence_score": confidence,
        "inference_latency_ms": round(inference_latency_ms, 2),
        "confidence_calculation_ms": confidence_calculation_ms,
        "model_load_duration_ms": bundle.load_duration_ms,
        "confidence": confidence,
        "latency_ms": round(inference_latency_ms, 2),
        "model_status": "trained",
    }
