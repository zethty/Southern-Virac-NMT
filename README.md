# Southern Virac to English Translator

This academic project explores low-resource neural machine translation from
Southern Virac, a Southern Catanduanes Bikol variety, into English. It uses
Meta's NLLB-200 distilled 600M sequence-to-sequence model with a locally held
V1 LoRA adapter and a FastAPI application for translation, translation
history, and feedback. Reviewer authentication and authorization protect the
review dashboard and approval actions.

**Southern Virac is the source language.** `tgl_Latn` is only the internal NLLB
language-code proxy used because Southern Virac does not have a dedicated NLLB
code. The target code is `eng_Latn`.

The application, adapter, corpus, and research artifacts are local. This
documentation does not authorize corpus or model redistribution, production
deployment, or publication.

## Corpus and preprocessing

The corpus contains 1,500 aligned Southern Virac–English sentence pairs
(1,050 training, 225 validation, and 225 test). Project-member confirmation is
that **326 pairs (21.73%) were AI-assisted** and that the remaining
**1,174 pairs (78.27%)** are not assigned a confirmed collection methodology.
The project members personally reviewed and manually validated those 326
AI-assisted pairs; the project members are Virac locals familiar with the
dialect. This is project-member linguistic validation, not independent expert
validation; no inter-rater agreement is claimed.

The actual AI-assisted drafting and manual review process differs from the
source-based corpus mining methodology described in the official project
instructions. The instruction handout is not retained in this repository, so
this records the confirmed methodology difference rather than a full
requirements audit. The original workbook, collection sources, permissions,
and row-level provenance are unavailable, so compliance with
source/provenance requirements cannot be claimed. The original corpus workbook
and split files are not included in this repository.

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
corpus record. Exact normalized overlaps across the existing splits were independently
checked as zero; this does not establish that semantic leakage is absent.
Project-member manual validation of the 326 AI-assisted pairs does not establish
independent expert validation or agreement on dialect spelling conventions.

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

The application loads the V1 `facebook/nllb-200-distilled-600M` base model and
the locally held LoRA adapter in `models/model_adapter/`. Base weights are not
included. The adapter is LoRA with rank 16, alpha 32, dropout 0.1, and target
modules `q_proj` and `v_proj`. No model weights were changed or retrained for
this documentation and reproducibility work.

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

The training requirements pin `openpyxl==3.1.5` for importing Excel workbooks
in the preprocessing script.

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

The following procedure uses a clean Python 3.12 environment. The repository
does not contain base-model weights, database files, reviewer accounts, or
session data. Run repository-checkout commands from the project root; for the
organized submission layout, first change to `03_Application`, where the
application source and runtime requirements are located.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install `
  --extra-index-url https://download.pytorch.org/whl/cpu `
  -r requirements.txt
```

The runtime requirements pin `argon2-cffi==25.1.0`, which provides the
`argon2` module used by reviewer authentication for Argon2id password hashing.

The application loads the V1 base model from the local Hugging Face cache and
the LoRA adapter from `models/model_adapter/`. For a package-layout install,
run these commands from `03_Application` to place the supplied adapter files
at the path expected by the app:

```powershell
New-Item -ItemType Directory -Force .\models\model_adapter | Out-Null
Copy-Item ..\02_Model\adapter\* .\models\model_adapter\ -Recurse -Force
```

The original training run's base-model revision is unknown. Select and record
an authorized 40-character Hugging Face commit SHA; this pins the runtime
candidate but does not establish that it was the revision used to train V1.
The app remains local-only and will not download model files on startup. The
runtime honors this pinned revision setting when loading the base model:

```powershell
$env:TRANSLATOR_BASE_MODEL_REVISION = "REPLACE_WITH_40_CHARACTER_COMMIT_SHA"
python -c "import os; from huggingface_hub import snapshot_download; snapshot_download(repo_id='facebook/nllb-200-distilled-600M', revision=os.environ['TRANSLATOR_BASE_MODEL_REVISION'])"
```

Keep the revision setting and Hugging Face cache available to the same user
account when starting the app. Do not claim a newly selected revision is the
original training revision.

### Fresh database and reviewer

Set production mode for a new local database. The reviewer CLI initializes
the application schema and asks for a username, full name, and password. It
uses the existing Argon2id password hashing implementation; password input is
not echoed:

```powershell
$env:TRANSLATOR_DB_MODE = "production"
python -m app.create_reviewer
```

The CLI requires typing `PRODUCTION` before account creation. Do not place
credentials, password hashes, production databases, or session data in source
control or the submission package. For isolated tests, use test mode and
synthetic accounts instead:

```powershell
$env:TRANSLATOR_DB_MODE = "test"
python -m app.create_reviewer
```

### Translation Memory initialization

The importer applies the additive `translation_memory_imports` migration and
imports the 30 confirmed entries from the validated CSV. On a fresh database
with no pre-existing feedback, the dry run should propose 30 imports and report
no duplicates or conflicts. It does not need the production database or its
nine pre-existing approved corrections. It retains reviewer attribution and
does not create translation-history or feedback rows.

To exercise the flow with the isolated test database, create a synthetic
reviewer and apply the import in test mode:

```powershell
$env:TRANSLATOR_DB_MODE = "test"
python -m app.create_reviewer
python -m app.import_translation_memory --database-mode test --apply
```

The test account and imported rows are confined to
`database/translator_test.db`; they do not alter production data.

The importer finds the CSV in either source layout
(`evaluation/phase4/linguistic_error_review_validated.csv`) or the proposed
package layout
(`../04_Evaluation/error_analysis/linguistic_error_review_validated.csv`).
First inspect the production-mode dry run:

```powershell
python -m app.import_translation_memory --database-mode production
```

For an authorized fresh local production database, the apply command requires
confirmation, an active reviewer login, and creates/verifies an access-
restricted SQLite backup before importing:

```powershell
python -m app.import_translation_memory --database-mode production --apply --confirm-production --backup-dir .\database\backups
```

It prompts for `IMPORT INTO PRODUCTION DATABASE`, then the existing reviewer
username and password. Password input is hidden. Existing duplicates are
preserved and unresolved conflicting approved corrections are skipped; a clean
database has neither and can import the complete 30-entry CSV.

### Start the app and open the reviewer dashboard

```powershell
$env:TRANSLATOR_DB_MODE = "production"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

Open `http://127.0.0.1:8000/reviewer/login`; after authentication, the
reviewer dashboard is at `http://127.0.0.1:8000/reviewer/dashboard`.
Application startup initializes/checks the core schema but does not run the
Translation Memory import. Never copy a production database into a fresh
installation.

For training, obtain authorized, unchanged `train.csv` and `validation.csv`
files with `SOUTHERN` and `ENGLISH` columns. Keep them outside version control
and pass their paths using `--train-csv` and `--validation-csv`. Preprocessing
additionally requires the unavailable original workbook and unresolved source
permissions; do not regenerate the published splits as part of application
setup.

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
`translation_id`, translation source, confidence estimate, and timing fields.
For a model-generated result, `translation_source` is `model` and the
confidence and inference timing fields contain the model's measured values.
The confidence estimate is uncalibrated and is not translation accuracy.
Example response shape (numeric values are placeholders, not measured output):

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
  "translation_source": "model",
  "translation_id": 1,
  "api_response_time_ms": 0.0
}
```

Approved feedback corrections and authorized imported corrections are checked
before model inference. A matching, unambiguous correction returns with
`translation_source` set to
`translation_memory` and `model_status` set to `translation_memory`. Such a
response has `null` model confidence and inference-latency fields; the
application displays a **Reviewer-approved correction** indicator instead.
`api_response_time_ms` remains the measured total API time. Only approved
feedback with a non-empty correction is eligible; pending, rejected, mock,
and conflicting corrections do not supply a result. Conflicting approved
corrections and unmatched input fall back to fine-tuned NLLB V1 inference.
Lookup reads both approved feedback and the dedicated import table on each
request, so newly approved or imported corrections are available without
restarting the application. Translation Memory returns the correction only;
it does not expose the associated history owner or reviewer metadata.
Source matching uses Unicode NFC normalization, case folding, and collapsed
whitespace. It ignores at most one final ASCII period, except when the final
period belongs to an ASCII ellipsis; question marks, exclamation marks,
ellipses, internal punctuation, and dialect characters are preserved.

Example Translation Memory response:

```json
{
  "status": "success",
  "source_text": "<Southern Virac text>",
  "translated_text": "<reviewer-approved English correction>",
  "source_lang": "southern_virac",
  "target_lang": "eng_Latn",
  "source_language": "Southern Virac",
  "target_language": "English",
  "confidence_score": null,
  "inference_latency_ms": null,
  "confidence_calculation_ms": null,
  "model_load_duration_ms": null,
  "confidence": null,
  "latency_ms": null,
  "model_status": "translation_memory",
  "translation_source": "translation_memory",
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
Authenticated reviewers can access the review dashboard and approve or reject
submitted feedback. Submitted feedback remains pending until reviewer action;
approval never retrains V1.
Model-only evaluation remains separate from Translation Memory. The validated
held-out corrections imported for runtime reuse do not count as neural inference
or model improvement: `evaluation/evaluate_predictions.py` evaluates saved
model-only predictions, while `evaluation/benchmark_latency.py` disables the
Translation Memory lookup and rejects responses not marked as model output.
Imported corrections are not training data.

## Validated Translation Memory imports

The authenticated one-time utility imports the final
`linguistic_error_review_validated.csv` corrections, requires project-member
confirmation in the linguistic validation field, and reuses the application's
NFC/casefold/whitespace/terminal-period source normalization. It supports both
the repository path `evaluation/phase4/` and the proposed package path
`04_Evaluation/error_analysis/`. It defaults to a read-only dry run against
`translator_test.db`:

```powershell
.\venv\Scripts\python.exe -m app.import_translation_memory
```

The dry run reports proposed imports, exact duplicates, conflicts, and other
skipped rows. Applying to the isolated test database requires an existing
active reviewer account and its password; the password is requested without
echo and is neither stored nor logged:

```powershell
.\venv\Scripts\python.exe -m app.import_translation_memory --database-mode test --apply
```

The import uses an additive `translation_memory_imports` table, records the
CSV hash, normalized source key, sentence ID, reviewer attribution, approval
time, and any authorized import-specific correction note. It rechecks
duplicates and conflicts in a transaction, and does not create translation
history, feedback, confidence, or latency records. Application startup does
not apply this migration.

The authorized production import completed: **21 corrections were imported**
into the dedicated table, alongside **nine pre-existing approved corrections**.
Lookup coverage was verified for all **30 reviewed source sentences**. The
fresh-database procedure is different by design: the complete validated CSV
can import all 30 entries without copying production feedback or relying on
the nine pre-existing corrections. The 30/30 figure describes lookup coverage,
not neural accuracy.

Production apply is gated by an explicit production mode and
confirmation, authenticated active reviewer, the unchanged reviewed CSV hash,
and a newly created SQLite backup whose integrity, foreign keys, and logical
contents are verified. The backup is restricted to the current Windows user
(or owner-only permissions on POSIX). Example command, to be used only after
separate production authorization for another database:

```powershell
.\venv\Scripts\python.exe -m app.import_translation_memory --database-mode production --apply --confirm-production --backup-dir .\database\backups
```

The utility then also prompts for `IMPORT INTO PRODUCTION DATABASE` and the
reviewer's credentials. Passwords are never printed or logged. The import
table stores source and normalized key, language pair, corrected translation,
CSV hash, sentence ID, reviewer ID, and authorization timestamp. The import
is transactional and repeat-safe; duplicates and unresolved conflicts are
reported and skipped, not overwritten.

## Quantitative evaluation

The original **zero-shot baseline** is the base NLLB-200 model without the
project LoRA adapter. **Fine-tuned V1** is that base model with the trained
LoRA adapter. Their corpus-level evaluation reused 225 aligned held-out
predictions with SacreBLEU 2.6.0. BLEU used 13a tokenization and exponential smoothing;
chrF used character order 6 and beta 2; chrF++ additionally used word order 2;
TER used the recorded SacreBLEU TER configuration. These are corpus-level
overlap/edit metrics, not percentages of correctly translated sentences.

| Metric | Zero-shot baseline | Fine-tuned V1 | Direction |
|---|---:|---:|---|
| BLEU | 26.08056431 | 45.67838926 | Higher is better |
| chrF | 44.08627320 | 58.34795434 | Higher is better |
| chrF++ | 43.83055637 | 58.64725041 | Higher is better |
| TER | 67.69825919 | 43.03675048 | Lower is better |

The complete matrix, settings, and signatures are in
`evaluation/phase4/empirical_evaluation_matrix.csv` and
`evaluation/phase4/metric_metadata.json`.

### Translation Memory retrieval coverage

The production Translation Memory contains 21 authorized imports in the
dedicated `translation_memory_imports` table plus nine pre-existing approved
feedback corrections; all 30 reviewed source sentences were verified to have
an unambiguous lookup result. These are reviewer-approved
retrievals, not neural predictions or a 100% accuracy result. The reviewed
sentences include held-out test examples. Do not use Translation Memory during
model-only evaluation or attribute retrieved corrections to V1. A clean
database can initialize all 30 from the validated CSV under reviewer
authorization.

## Latency benchmark

The model-only latency benchmark bypasses both Translation Memory sources.
On the tested CPU system, **225/225 model requests succeeded** and **225/225
generated translations exactly matched** the archived fine-tuned V1
predictions. Mean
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

- 326 of 1,500 pairs (21.73%) were AI-assisted and personally reviewed/manually
  validated by project members familiar with the dialect. The remaining
  1,174 pairs (78.27%) are not assigned a confirmed collection methodology.
  This is not
  independent expert validation; no inter-rater agreement is claimed.
- The original workbook, collection sources, permissions, and row-level
  provenance are unavailable. The actual AI-assisted drafting workflow
  differs from the official source-based corpus-mining instructions; do not
  claim that the source/provenance requirements were satisfied.
- Southern Virac has no dedicated NLLB code here; `tgl_Latn` is a proxy.
- The confidence score is an uncalibrated model estimate, not translation
  accuracy or a probability that the sentence is correct.
- Training differed from the recommended dropout, learning rate, and epoch
  range; the original base-model revision is unknown.
- The separate linguistic error analysis covers 30 selected errors, not the
  full test set. Independent expert validation and inter-rater agreement are
  absent.
- CPU response latency is far above the 300 ms target.
- The [upstream NLLB model card](https://huggingface.co/facebook/nllb-200-distilled-600M)
  lists CC-BY-NC and says the model is intended for research, not production
  deployment. Adapter redistribution terms and corpus rights have not been
  resolved. No adapter or corpus license is assigned here.

The local adapter card is a draft at
`models/model_adapter/MODEL_CARD_DRAFT.md`. Do not redistribute or publish the
adapter or corpus until licensing, attribution, and provenance are resolved.
