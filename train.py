"""Reconstructed Southern Virac NLLB-200 LoRA training procedure.

This script reproduces the recorded notebook settings. It was not independently
retrained during its creation. The original base-model revision was not recorded;
the caller must supply a pinned commit SHA rather than implicitly using ``main``.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
from pathlib import Path
from typing import Sequence


BASE_MODEL = "facebook/nllb-200-distilled-600M"
SOURCE_LANGUAGE_PROXY = "tgl_Latn"
TARGET_LANGUAGE = "eng_Latn"
MAX_SOURCE_LENGTH = 128
MAX_TARGET_LENGTH = 128
RANDOM_SEED = 42

RECORDED_VERSIONS = {
    "torch": "2.14.1+cu130",
    "transformers": "4.48.3",
    "peft": "0.14.0",
    "accelerate": "1.3.0",
    "datasets": "4.8.5",
    "sentencepiece": "0.2.2",
    "sacrebleu": "2.6.0",
}

RECONSTRUCTED_TRAINING_CONFIG = {
    "do_train": True,
    "do_eval": True,
    "num_train_epochs": 10,
    "learning_rate": 2e-4,
    "per_device_train_batch_size": 4,
    "per_device_eval_batch_size": 4,
    "gradient_accumulation_steps": 4,
    "weight_decay": 0.01,
    "warmup_ratio": 0.1,
    "warmup_steps": 0,
    "optimizer": "adamw_torch",
    "lr_scheduler_type": "linear",
    "fp16": True,
    "eval_strategy": "epoch",
    "save_strategy": "epoch",
    "logging_strategy": "steps",
    "logging_steps": 10,
    "predict_with_generate": True,
    "generation_max_length": 128,
    "generation_num_beams": 4,
    "max_source_length": 128,
    "max_target_length": 128,
    "load_best_model_at_end": True,
    "metric_for_best_model": "eval_loss",
    "greater_is_better": False,
    "save_steps": 500,
    "save_total_limit": 2,
    "early_stopping_patience": 3,
    "seed": 42,
    "data_seed": 42,
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Reconstruct the recorded NLLB-200 LoRA training run. "
            "Training and model downloads are not started by --help."
        )
    )
    parser.add_argument("--train-csv", type=Path, required=True)
    parser.add_argument("--validation-csv", type=Path, required=True)
    parser.add_argument("--checkpoint-dir", type=Path, required=True)
    parser.add_argument("--export-dir", type=Path, required=True)
    parser.add_argument(
        "--base-model-revision",
        required=True,
        help=(
            "Pinned 40-character Hugging Face commit SHA. The original run's "
            "revision is unknown; do not substitute a current revision as if "
            "it were the original."
        ),
    )
    return parser


def validate_arguments(args: argparse.Namespace) -> None:
    if not re.fullmatch(r"[0-9a-fA-F]{40}", args.base_model_revision):
        raise ValueError("--base-model-revision must be a 40-character commit SHA.")

    for name in ("train_csv", "validation_csv"):
        path = getattr(args, name)
        if not path.is_file():
            raise FileNotFoundError(f"{name.replace('_', '-')} does not exist: {path}")

    if args.train_csv.resolve() == args.validation_csv.resolve():
        raise ValueError("Training and validation CSV paths must be different.")

    checkpoint_dir = args.checkpoint_dir.resolve()
    export_dir = args.export_dir.resolve()
    if (
        checkpoint_dir == export_dir
        or checkpoint_dir in export_dir.parents
        or export_dir in checkpoint_dir.parents
    ):
        raise ValueError("Checkpoint and export directories must be separate.")

    for output_dir in (args.checkpoint_dir, args.export_dir):
        if output_dir.exists() and any(output_dir.iterdir()):
            raise FileExistsError(
                f"Refusing to overwrite a non-empty output directory: {output_dir}"
            )


def verify_recorded_versions(actual_versions: dict[str, str]) -> None:
    mismatches = {
        package: (expected, actual_versions.get(package))
        for package, expected in RECORDED_VERSIONS.items()
        if actual_versions.get(package) != expected
    }
    if mismatches:
        details = "; ".join(
            f"{package}: expected {expected}, found {actual}"
            for package, (expected, actual) in mismatches.items()
        )
        raise RuntimeError(
            "Training environment does not match the recorded versions: "
            + details
        )


def run_training(args: argparse.Namespace) -> None:
    import numpy as np
    import pandas as pd
    import accelerate
    import datasets
    import peft
    import sacrebleu
    import sentencepiece
    import torch
    import transformers
    from datasets import Dataset, DatasetDict
    from peft import LoraConfig, TaskType, get_peft_model
    from transformers import (
        AutoModelForSeq2SeqLM,
        AutoTokenizer,
        DataCollatorForSeq2Seq,
        EarlyStoppingCallback,
        Seq2SeqTrainer,
        Seq2SeqTrainingArguments,
        set_seed,
    )

    actual_versions = {
        "torch": torch.__version__,
        "transformers": transformers.__version__,
        "peft": peft.__version__,
        "accelerate": accelerate.__version__,
        "datasets": datasets.__version__,
        "sentencepiece": sentencepiece.__version__,
        "sacrebleu": sacrebleu.__version__,
    }
    verify_recorded_versions(actual_versions)

    if not torch.cuda.is_available():
        raise RuntimeError(
            "The recorded fp16 training configuration requires a CUDA device."
        )

    train_frame = pd.read_csv(args.train_csv)
    validation_frame = pd.read_csv(args.validation_csv)
    expected_columns = {"SOUTHERN", "ENGLISH"}
    for split_name, frame, expected_rows in (
        ("training", train_frame, 1050),
        ("validation", validation_frame, 225),
    ):
        if not expected_columns.issubset(frame.columns):
            raise ValueError(
                f"{split_name} CSV must contain SOUTHERN and ENGLISH columns."
            )
        if len(frame) != expected_rows:
            raise ValueError(
                f"{split_name} CSV has {len(frame)} rows; expected {expected_rows}."
            )
        selected = frame[["SOUTHERN", "ENGLISH"]]
        if selected.isna().any().any():
            raise ValueError(f"{split_name} CSV contains an empty source or target.")
        if selected.apply(
            lambda column: column.astype(str).str.strip().eq("")
        ).any().any():
            raise ValueError(f"{split_name} CSV contains a blank source or target.")

    dataset = DatasetDict(
        {
            "train": Dataset.from_pandas(train_frame, preserve_index=False),
            "validation": Dataset.from_pandas(
                validation_frame,
                preserve_index=False,
            ),
        }
    )

    tokenizer = AutoTokenizer.from_pretrained(
        BASE_MODEL,
        revision=args.base_model_revision,
        src_lang=SOURCE_LANGUAGE_PROXY,
        tgt_lang=TARGET_LANGUAGE,
    )
    model = AutoModelForSeq2SeqLM.from_pretrained(
        BASE_MODEL,
        revision=args.base_model_revision,
    )
    model.to(torch.device("cuda"))
    model.eval()

    lora_config = LoraConfig(
        task_type=TaskType.SEQ_2_SEQ_LM,
        inference_mode=False,
        r=16,
        lora_alpha=32,
        lora_dropout=0.1,
        target_modules=["q_proj", "v_proj"],
        bias="none",
    )
    model = get_peft_model(model, lora_config)

    tokenizer.src_lang = SOURCE_LANGUAGE_PROXY
    tokenizer.tgt_lang = TARGET_LANGUAGE

    def preprocess_function(examples: dict[str, list[str]]) -> dict[str, list[list[int]]]:
        model_inputs = tokenizer(
            examples["SOUTHERN"],
            max_length=MAX_SOURCE_LENGTH,
            truncation=True,
        )
        labels = tokenizer(
            text_target=examples["ENGLISH"],
            max_length=MAX_TARGET_LENGTH,
            truncation=True,
        )
        model_inputs["labels"] = labels["input_ids"]
        return model_inputs

    tokenized_datasets = dataset.map(
        preprocess_function,
        batched=True,
        remove_columns=dataset["train"].column_names,
    )
    data_collator = DataCollatorForSeq2Seq(
        tokenizer=tokenizer,
        model=model,
        padding=True,
        label_pad_token_id=-100,
        pad_to_multiple_of=8,
    )

    set_seed(RANDOM_SEED)
    model.generation_config.forced_bos_token_id = (
        tokenizer.convert_tokens_to_ids(TARGET_LANGUAGE)
    )
    model.generation_config.max_length = MAX_TARGET_LENGTH
    model.generation_config.num_beams = 4

    def compute_metrics(eval_preds: tuple[object, object]) -> dict[str, float]:
        predictions, labels = eval_preds
        if isinstance(predictions, tuple):
            predictions = predictions[0]
        predictions = np.where(
            predictions != -100,
            predictions,
            tokenizer.pad_token_id,
        )
        labels = np.where(
            labels != -100,
            labels,
            tokenizer.pad_token_id,
        )
        decoded_predictions = [
            text.strip()
            for text in tokenizer.batch_decode(
                predictions,
                skip_special_tokens=True,
            )
        ]
        decoded_labels = [
            text.strip()
            for text in tokenizer.batch_decode(
                labels,
                skip_special_tokens=True,
            )
        ]
        return {
            "bleu": round(
                sacrebleu.corpus_bleu(
                    decoded_predictions,
                    [decoded_labels],
                ).score,
                4,
            ),
            "chrf": round(
                sacrebleu.corpus_chrf(
                    decoded_predictions,
                    [decoded_labels],
                ).score,
                4,
            ),
        }

    args.checkpoint_dir.mkdir(parents=True, exist_ok=True)
    training_args = Seq2SeqTrainingArguments(
        output_dir=str(args.checkpoint_dir),
        overwrite_output_dir=False,
        do_train=True,
        do_eval=True,
        num_train_epochs=10,
        learning_rate=2e-4,
        per_device_train_batch_size=4,
        per_device_eval_batch_size=4,
        gradient_accumulation_steps=4,
        weight_decay=0.01,
        warmup_ratio=0.1,
        warmup_steps=0,
        optim="adamw_torch",
        lr_scheduler_type="linear",
        fp16=True,
        eval_strategy="epoch",
        save_strategy="epoch",
        logging_strategy="steps",
        logging_steps=10,
        predict_with_generate=True,
        generation_max_length=MAX_TARGET_LENGTH,
        generation_num_beams=4,
        load_best_model_at_end=True,
        metric_for_best_model="eval_loss",
        greater_is_better=False,
        save_steps=500,
        save_total_limit=2,
        report_to="none",
        seed=RANDOM_SEED,
        data_seed=RANDOM_SEED,
    )
    trainer = Seq2SeqTrainer(
        model=model,
        args=training_args,
        train_dataset=tokenized_datasets["train"],
        eval_dataset=tokenized_datasets["validation"],
        processing_class=tokenizer,
        data_collator=data_collator,
        compute_metrics=compute_metrics,
        callbacks=[EarlyStoppingCallback(early_stopping_patience=3)],
    )

    torch.cuda.empty_cache()
    train_output = trainer.train()

    best_checkpoint = trainer.state.best_model_checkpoint
    if best_checkpoint is None:
        raise RuntimeError("Training completed without a selected best checkpoint.")
    best_checkpoint_path = Path(best_checkpoint)
    if not best_checkpoint_path.is_dir():
        raise FileNotFoundError(
            f"The selected best checkpoint is missing: {best_checkpoint_path}"
        )

    args.export_dir.mkdir(parents=True, exist_ok=True)
    model_dir = args.export_dir / "model_adapter"
    model_dir.mkdir()
    trainer.model.save_pretrained(str(model_dir))
    tokenizer.save_pretrained(str(model_dir))
    trainer.model.generation_config.save_pretrained(str(model_dir))

    pd.DataFrame(trainer.state.log_history).to_csv(
        args.export_dir / "training_history.csv",
        index=False,
    )
    trainer.state.save_to_json(str(args.export_dir / "trainer_state.json"))
    shutil.copytree(
        best_checkpoint_path,
        args.export_dir / "best_checkpoint",
    )

    evaluation_history = [
        item
        for item in trainer.state.log_history
        if "eval_loss" in item and "epoch" in item
    ]
    if not evaluation_history:
        raise RuntimeError("Training completed without validation loss records.")
    best_evaluation = min(evaluation_history, key=lambda item: item["eval_loss"])
    export_config = {
        "base_model": BASE_MODEL,
        "base_model_revision_used": args.base_model_revision,
        "original_run_base_model_revision": None,
        "translation_direction": "Southern Virac to English",
        "source_language_proxy": SOURCE_LANGUAGE_PROXY,
        "target_language": TARGET_LANGUAGE,
        "training_samples": len(train_frame),
        "validation_samples": len(validation_frame),
        "lora_rank": 16,
        "lora_alpha": 32,
        "lora_dropout": 0.1,
        "lora_target_modules": ["q_proj", "v_proj"],
        "maximum_source_length": MAX_SOURCE_LENGTH,
        "maximum_target_length": MAX_TARGET_LENGTH,
        "training_configuration": RECONSTRUCTED_TRAINING_CONFIG,
        "do_train": True,
        "train_output_metrics": train_output.metrics,
        "actual_completed_epoch": trainer.state.epoch,
        "best_checkpoint": best_checkpoint_path.name,
        "best_checkpoint_epoch": best_evaluation["epoch"],
        "best_validation_loss": trainer.state.best_metric,
        "versions": actual_versions,
    }
    with (args.export_dir / "experiment_config.json").open(
        "w",
        encoding="utf-8",
    ) as config_file:
        json.dump(export_config, config_file, indent=2, default=str)

    with (args.export_dir / "environment_versions.json").open(
        "w",
        encoding="utf-8",
    ) as versions_file:
        json.dump(actual_versions, versions_file, indent=2)

    print(f"Training completed at epoch {trainer.state.epoch:.6f}.")
    print(
        f"Best checkpoint: {best_checkpoint_path.name} "
        f"(epoch {best_evaluation['epoch']:.6f})."
    )
    print(f"Adapter export: {model_dir}")


def main(argv: Sequence[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    validate_arguments(args)
    run_training(args)


if __name__ == "__main__":
    main()
