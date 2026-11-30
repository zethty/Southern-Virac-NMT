# Southern Virac to English Translator

This academic project explores low-resource neural machine translation from
Southern Virac, a Southern Catanduanes Bikol variety, into English. It uses
Meta's NLLB-200 distilled 600M sequence-to-sequence model with a locally held
LoRA adapter and a FastAPI application for translation and feedback.

**Southern Virac is the source language.** `tgl_Latn` is only the internal NLLB
language-code proxy used because Southern Virac does not have a dedicated NLLB
code. The target code is `eng_Latn`.

The application, adapter, corpus, and research artifacts are local. This
documentation does not authorize corpus or model redistribution, production
deployment, or publication.

## Corpus and preprocessing

The Phase 1 package reports 1,500 aligned sentence pairs: 1,214 previously
cleaned pairs and 286 AI-assisted draft pairs. The existing split is 1,050
training, 225 validation, and 225 test records. The project does not include
the source corpus workbook or source records in this repository.

Read [the corpus engineering record](preprocessing/CORPUS_DOCUMENTATION.md) for
which findings were independently checked and which are prior recorded results.
The copied [preprocessing script](preprocessing/preprocess.py),
[vocabulary report](preprocessing/Vocabulary_Analysis.md), and
[Phase 1 README](preprocessing/Phase1_README.md) are preserved for study. The
overlap notebook remains available locally but is not tracked because its saved
outputs have not been cleared for redistribution. Do not run preprocessing as
part of this setup: the original workbook and its permissions are unresolved,
and the published splits must not be regenerated or changed.

Normalization includes Unicode normalization, HTML/invisible-character
cleanup, quotation normalization, and whitespace collapse. Duplicate checks
ignore case and punctuation. Near-duplicate grouping is described in the
corpus record. Exact normalized overlaps across the existing splits were
independently checked as zero; this does not establish that semantic leakage
is absent. Dialect-specific spelling standardization and corpus-wide
linguistic validation are not established.

Read-only statistics independently recalculated from the existing cleaned CSVs:

| Language | Mean / median tokens | Range | TTR |
|---|---:|---:|---:|
| Southern Virac | 4.32 / 4 | 1–10 | 0.1734 |
| English | 4.90 / 5 | 1–12 | 0.1330 |

The previously recorded Tagalog FLORES-200 comparison (dev + devtest, 2,009
sentences) reports 321 shared word forms, 3.24% Jaccard overlap, and 28.56%
Southern vocabulary coverage. That comparison was not independently
recalculated because the Tagalog source data was not available locally. Word
overlap is not semantic equivalence or evidence that the languages are
interchangeable.

## Model and training record

The application loads `facebook/nllb-200-distilled-600M` separately from the
local adapter in `models/model_adapter/`. Base weights are not included. The
adapter is LoRA with rank 16, alpha 32, dropout 0.1, and target modules
`q_proj` and `v_proj`.

The recorded configuration used learning rate 2e-4, AdamW, a linear scheduler,
warmup ratio 0.1, per-device batch size 4, gradient accumulation 4, maximum
source and target lengths 128, seed/data seed 42, and fp16. It configured
10 epochs and early-stopping patience 3. Evaluation and saving were performed
each epoch; best-model selection used the lowest validation loss.

The original run completed at epoch 9.9886 (650 steps; 612.3785 seconds).
The best checkpoint was `checkpoint-585` at epoch 8.9886, with validation loss
0.863904. The recorded run reached its configured 10-epoch cap; it was **not
terminated by early stopping** (the saved patience counter was 1).

The instructor's Phase 2 recommendations specify dropout 0.05, learning rate
3e-4, and 15–30 epochs. The recorded run instead used 0.1, 2e-4, and 10
epochs. These deviations are retained; the reconstructed script does not
silently replace the original configuration.

The archived `experiment_config.json` says `do_train: false`, but the notebook
explicitly called `trainer.train()` and its trainer state records 650 steps.
The historical file is preserved unchanged. The standalone script sets
`do_train=True` and explicitly invokes `trainer.train()` to make its own run
configuration internally consistent.

The notebook, archived configuration, trainer state, and adapter configuration
do not record the base-model commit used by the original run. The current local
Hugging Face cache has later snapshot references, but there is no evidence
linking them to the training run. `train.py` therefore requires an explicit
40-character commit SHA and does not default to the current model revision.
Any run using a newly selected revision must not be represented as an exact
reproduction of the original weights.

### Training reproduction

The script was reconstructed from the original Colab notebook. It has not been
independently retrained. It requires the already prepared training and
validation CSVs (`SOUTHERN` and `ENGLISH` columns; 1,050 and 225 rows). The test
split is not loaded or used by the script. It also requires a CUDA GPU and
checks the recorded package versions before training.

Create a separate Python environment with the recorded training dependencies:

```powershell
py -3.12 -m venv .venv-training
.\.venv-training\Scripts\Activate.ps1
python -m pip install --extra-index-url https://download.pytorch.org/whl/cu130 -r requirements-training.txt
```

The archived environment did not record versions for NumPy or pandas; those
entries are intentionally unpinned. The exact PyTorch CUDA wheel availability
and this installation command have not been tested. Python version for the
original training environment was not recorded.

After obtaining authorized copies of the unchanged Phase 1 training and
validation splits, choose and verify a pinned base-model commit. The original
commit is unknown. Example command (replace the paths and SHA with reviewed
values):

```powershell
python train.py `
  --train-csv "C:\data\train.csv" `
  --validation-csv "C:\data\validation.csv" `
  --checkpoint-dir "C:\runs\virac-checkpoints" `
  --export-dir "C:\runs\virac-export" `
  --base-model-revision "REPLACE_WITH_40_CHARACTER_COMMIT_SHA"
```

The script saves the adapter, tokenizer, generation configuration, training
history, trainer state, experiment configuration, and selected best checkpoint.
It does not use or modify the test split and does not perform a separate
held-out evaluation. Training will load the specified base-model revision and
may download weights if they are not cached; no training or download was
performed while preparing this documentation.

## Local application setup

Use an authorized local copy of the adapter files in `models/model_adapter/`
and cache the base model separately. The application uses local-only model
loading; it will report the model unavailable if the required local model files
are absent. The source revision used for the original training run remains
unknown.

To provision the local runtime, supply the authorized adapter configuration,
weights, and tokenizer files under `models/model_adapter/`; these files are
ignored by Git. Cache the base-model weights separately at an explicitly
reviewed revision using an authorized method. The app does not download the
model on startup. The currently cached revision is not evidence of the original
training revision; do not describe a newly selected revision as the original.
Do not place base weights or reviewer/database data in the repository.

For training, obtain authorized, unchanged `train.csv` and `validation.csv`
files with `SOUTHERN` and `ENGLISH` columns. Keep them outside version control
and pass their paths using `--train-csv` and `--validation-csv`; no dataset
files are bundled here. Preprocessing additionally requires the original
workbook, which is not included and whose permissions remain unresolved.
**The repository alone does not contain every asset required for immediate
translation or training execution.**

Install the application dependencies in a separate environment:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

On application startup, the FastAPI lifespan initializes the SQLite schema
and performs existing compatibility checks. The default database mode is
`production`, which uses `database/translator.db`. For isolated local testing,
select the test database before startup:

```powershell
$env:TRANSLATOR_DB_MODE = "test"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

Remove the environment override to use the default production database. Never
commit either database file or reviewer-session data.

### Reviewer account setup

Run the existing account-creation CLI:

```powershell
python -m app.create_reviewer
```

It reads the password with `getpass` rather than echoing it. In production
mode it also requires explicit `PRODUCTION` confirmation. For testing, set
`TRANSLATOR_DB_MODE=test` first and create only test accounts. Do not place
passwords, password hashes, or reviewer credentials in source files, command
history, screenshots, or commits.

For an isolated test account, set the mode in the same PowerShell session
before running the CLI:

```powershell
$env:TRANSLATOR_DB_MODE = "test"
python -m app.create_reviewer
```

### API examples

Translation endpoint: `POST /api/v1/translate`. The request below is a
schema example; replace its source text with a sentence you are authorized to
process.

```json
{
  "source_text": "<Southern Virac text>",
  "source_lang": "southern_virac",
  "target_lang": "eng_Latn"
}
```

The response includes the source and generated text, language labels, a
`translation_id`, confidence estimate, and timing fields. Example response
shape (numeric values are placeholders, not measured output):

```json
{
  "status": "success",
  "source_text": "<Southern Virac text>",
  "translated_text": "<generated English>",
  "source_lang": "southern_virac",
  "target_lang": "eng_Latn",
  "source_language": "Southern Virac",
  "target_language": "English",
  "confidence_score": 0.0,
  "inference_latency_ms": 0.0,
  "confidence_calculation_ms": 0.0,
  "model_load_duration_ms": 0.0,
  "confidence": 0.0,
  "latency_ms": 0.0,
  "model_status": "trained",
  "translation_id": 1,
  "api_response_time_ms": 0.0
}
```

Feedback endpoint: `POST /api/v1/feedback`. Submit the `translation_id` from
the preceding response while retaining the anonymous-owner cookie:

```json
{
  "translation_id": 1,
  "rating": "needs_improvement",
  "corrected_translation": "<optional correction>"
}
```

Feedback is stored as pending review; submission does not retrain the model.
Reviewer authentication is available through the existing
`/api/v1/auth/login`, `/api/v1/auth/me`, and `/api/v1/auth/logout` endpoints.

## Quantitative evaluation

The official corpus-level evaluation reused 225 aligned held-out predictions
with SacreBLEU 2.6.0. BLEU used 13a tokenization and exponential smoothing;
chrF used character order 6 and beta 2; chrF++ additionally used word order 2;
TER used the recorded SacreBLEU TER configuration. These are corpus-level
overlap/edit metrics, not percentages of correctly translated sentences.

| Metric | Baseline | Fine-tuned | Direction |
|---|---:|---:|---|
| BLEU | 26.08056431 | 45.67838926 | Higher is better |
| chrF | 44.08627320 | 58.34795434 | Higher is better |
| chrF++ | 43.83055637 | 58.64725041 | Higher is better |
| TER | 67.69825919 | 43.03675048 | Lower is better |

The complete matrix, settings, and signatures are in
`evaluation/phase4/empirical_evaluation_matrix.csv` and
`evaluation/phase4/metric_metadata.json`.

## Latency benchmark

On the tested CPU system, **225/225 requests succeeded** and **225/225 generated
translations exactly matched** the archived fine-tuned predictions. Mean
generation latency was 3,965 ms; mean complete HTTP response latency was
4,023 ms. **The 300 ms target was unmet: 0/225 requests were below target.**

The test host was Windows 11, AMD Ryzen 5 4500U, six logical processors,
15.36 GiB RAM, Python 3.12.3, and PyTorch 2.15.0+cpu. Minimum available RAM
during the test was about 2.74 GiB; model-process peak RSS was about 2.95 GiB.
The run used one server worker. These are measured conditions, not a validated
minimum hardware specification. The recorded training environment used a
Tesla T4 with 14.56 GB GPU memory.

Benchmark telemetry was incomplete: request-worker PyTorch thread counts were
not captured, no benchmark start timestamp was recorded, and the adapter
activity property was not captured by the initial probe. The app did load via
`PeftModel.from_pretrained`; adapter hashes were unchanged and all 225 outputs
matched the saved predictions. The aggregate
`evaluation/phase4/latency_run_20261201/latency_summary.csv` is included.
Per-sentence telemetry and detailed host metadata remain local-only because
they contain sentence text, machine-specific paths, process information, and
database details.

## Linguistic error review

A project member confirmed all 30 selected fine-tuned predictions as genuine
mistranslations. The mutually exclusive primary classifications were:
17 semantic, 10 lexical, 2 word-order/syntactic, 1 morphological/aspect, and
0 untranslated OOV errors among those selected cases. This curated set is not
representative of all 225 test sentences. The review does not claim
independent linguistic-expert validation or inter-rater agreement.

For Sentence ID 121, project-member review identified one reference requiring
semantic correction.
The original and validated wording remain in the local-only review artifact;
the sentence-level text is omitted from this repository pending corpus
redistribution clearance.

## Limitations and release status

### Local-only assets excluded from Git

The repository does not include the Phase 1 workbook or corpus/split CSVs
(`corpus_cleaned.csv`, `train.csv`, `validation.csv`, `test.csv`), the adapter
weights/tokenizer package, downloaded base-model weights, SQLite databases,
reviewer/session records, or sentence-level evaluation exports. These remain
local for authorized use and review; redistribution rights for the corpus and
model artifacts are unresolved. Training requires authorized local training
and validation splits plus a reviewed base-model revision. The local SQLite
files `database/translator.db` and `database/translator_test.db` are excluded.
Translation inference requires the adapter files under
`models/model_adapter/` and the base model cached separately. On startup, the
app initializes its local database; reviewer accounts and session data are
not versioned.

The Phase 1 overlap notebook and its saved outputs, raw latency measurements,
prediction-discrepancy exports, and detailed latency metadata are also omitted.
`DEVELOPMENT_PROGRESS.md` is not included because it contains machine-specific
absolute paths. The notebook and benchmark outputs have saved or per-sentence
content that was not cleared for redistribution. Aggregate metrics,
latency summaries, and error-frequency summaries are included where they do
not expose sentence content. The generated token-length SVG is omitted because
its saved markup contains the literal unresolved coordinate
`y2="{top + plot_height}"`; the file is retained unmodified and the benchmark
was not regenerated.

Prototype and test files containing exact corpus/evaluation sentence strings
are also held back unchanged: `app/test_model.py`,
`evaluation/prepare_error_review.py`,
`tests/test_phase_c_feedback_review.py`,
`tests/test_phase_d_security.py`, and
`tests/test_phase_f_model_integration.py`. They remain available locally;
their sentence fixtures must be replaced with clearly synthetic examples
before they can be considered for version control.

- The original workbook, collection sources, permissions, row-level provenance,
  and evidence of corpus-wide linguistic validation are unavailable.
- The 286 AI-assisted draft pairs are not established as human-validated or
  community-sourced.
- Southern Virac has no dedicated NLLB code here; `tgl_Latn` is a proxy.
- The confidence score is an uncalibrated model estimate, not translation
  accuracy or a probability that the sentence is correct.
- Training differed from the recommended dropout, learning rate, and epoch
  range; the original base-model revision is unknown.
- Only 30 selected errors received project-member review. Independent expert
  validation and inter-rater agreement are absent.
- CPU response latency is far above the 300 ms target.
- The [upstream NLLB model card](https://huggingface.co/facebook/nllb-200-distilled-600M)
  lists CC-BY-NC and says the model is intended for research, not production
  deployment. Adapter redistribution terms and corpus rights have not been
  resolved. No adapter or corpus license is assigned here.

The local adapter card is a draft at
`models/model_adapter/MODEL_CARD_DRAFT.md`. Do not redistribute or publish the
adapter or corpus until licensing, attribution, and provenance are resolved.
