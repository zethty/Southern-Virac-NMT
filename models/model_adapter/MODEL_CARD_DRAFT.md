# Southern Virac to English LoRA Adapter

**Local academic draft only — not approved for redistribution or publication.**

## Model

- Base model: [`facebook/nllb-200-distilled-600M`](https://huggingface.co/facebook/nllb-200-distilled-600M)
- Task: Southern Virac to English translation.
- Architecture: NLLB-200 distilled 600M sequence-to-sequence model with a PEFT LoRA adapter.
- Language codes: `tgl_Latn` is an internal NLLB source-language proxy; the actual source language is Southern Virac. Target: `eng_Latn`.
- Adapter configuration: rank 16, alpha 32, dropout 0.1, target modules `q_proj` and `v_proj`.
- Recorded parameter counts: 615,073,792 base parameters; 617,433,088 total
  after PEFT wrapping; 2,359,296 trainable parameters (0.3821%).
- Generation configuration: maximum length 128, four beams, deterministic decoding, forced `eng_Latn` target token.

Base weights are not included in this adapter directory. The application loads
the base model separately and expects local model files.

## Intended use

This is an experimental academic artifact for research on low-resource
Southern Virac–English translation. It has not been independently evaluated by
linguistic experts. It should not be used for certified, medical, legal,
safety-critical, or other high-consequence translation, and must not be
represented as a production-ready model.

## Training record

The original Colab run used:

- Learning rate 2e-4; AdamW optimizer; linear scheduler; warmup ratio 0.1.
- Per-device batch size 4; gradient accumulation 4.
- Maximum source and target sequence lengths 128.
- Configured 10 epochs; early-stopping patience 3; seed/data seed 42; fp16.
- Evaluation and checkpoint saving each epoch; best checkpoint selected by
  minimum validation loss.

The run completed at epoch 9.9886, with best checkpoint `checkpoint-585` at
epoch 8.9886, validation loss 0.863904, and training runtime 612.3785 seconds.
The recorded run reached its
configured epoch cap; it was not terminated by early stopping. The archived
configuration has `do_train: false`, while the notebook explicitly invoked
`trainer.train()` and the trainer state records 650 steps. The historical
configuration was not overwritten.

The instructor-recommended dropout 0.05, learning rate 3e-4, and 15–30 epochs
differ from the actual settings above. No quantization was applied. The
original base-model commit was not recorded or recovered; a current cached
revision is not treated as the original.

## Evaluation

The held-out corpus evaluation used 225 aligned test records and SacreBLEU
2.6.0. These are corpus-level metric scores, not sentence-level accuracy
percentages.

| Metric | Zero-shot NLLB baseline | Fine-tuned V1 |
|---|---:|---:|
| BLEU | 26.08056431 | 45.67838926 |
| chrF | 44.08627320 | 58.34795434 |
| chrF++ | 43.83055637 | 58.64725041 |
| TER | 67.69825919 | 43.03675048 |

CPU benchmark: 225/225 requests succeeded; 225/225 outputs matched the saved
fine-tuned predictions. Mean generation latency was 3,965 ms and mean complete
HTTP latency was 4,023 ms. The 300 ms target was unmet (0/225 below target).
Thread telemetry and the benchmark start timestamp were incomplete.

The project member confirmed 30 selected outputs as mistranslations:
17 semantic, 10 lexical, 2 syntactic, 1 morphological/aspect, and 0
untranslated OOV errors among the selected cases. The set is curated and cannot
be generalized to all 225 test sentences. Independent linguistic-expert
validation and inter-rater agreement are not claimed.

For Sentence ID 121, project-member review identified one reference requiring
semantic correction.
The original and validated wording remain in the local-only review artifact;
the sentence-level text is omitted from this draft pending corpus
redistribution clearance.

## Application and Translation Memory

The local FastAPI application uses fine-tuned V1 for unmatched inputs and
displays reviewer-approved Translation Memory results separately from model
predictions. Approved feedback and authenticated imports use NFC/casefolded,
whitespace-normalized source keys; unresolved conflicting corrections fall
back to V1. Model confidence is uncalibrated, and retrieved corrections have
no model confidence or inference-latency values.

The authorized production import added 21 corrections to the dedicated
`translation_memory_imports` table. Nine pre-existing approved feedback
corrections were preserved; lookup coverage was verified for all 30 reviewed
sentences. These sentences include held-out examples, so 30/30 retrieval
coverage is not neural translation accuracy and must not be reported as a V1
evaluation result. A clean database can import all 30 entries directly from
the validated CSV with reviewer authorization; it does not depend on
production feedback.

## Data and limitations

The project reports 1,500 aligned pairs (1,050 train, 225 validation, 225
test). Project-member confirmation is that 326 of 1,500 pairs (21.73%) were
AI-assisted. The remaining 1,174 pairs (78.27%) are not assigned a confirmed
collection methodology. The 326 AI-assisted pairs were personally reviewed
and manually validated by the project members, who are Virac locals familiar
with the dialect. This is
project-member linguistic validation, not independent expert validation; no
inter-rater agreement is claimed. The historical 1,214/286 grouping is
superseded for AI-assistance reporting.

The actual AI-assisted drafting and manual review process differs from the
source-based corpus mining methodology described in the official project
instructions. The original workbook, collection sources, per-record
provenance, permissions, and corpus redistribution rights are unavailable.
Do not claim source mining, community sourcing, or compliance with
source/provenance requirements.

The confidence score exposed by the application is an uncalibrated model
estimate, not translation accuracy. The internal `tgl_Latn` proxy does not
make Southern Virac Tagalog.

## Attribution and license status

The upstream NLLB-200 model card lists CC-BY-NC and describes the model as
research-use, not for production deployment. Cite NLLB Team et al. (2022),
“No Language Left Behind: Scaling Human-Centered Machine Translation”
([arXiv:2207.04672](https://arxiv.org/abs/2207.04672)), and the upstream model
card when permitted.

FLORES-200 Tagalog was used for the vocabulary-overlap comparison, not as a
training corpus. Its dataset card states CC BY-SA 4.0; see the
[FLORES-200 card](https://huggingface.co/datasets/facebook/flores).

**Adapter license: not assigned.** The applicable terms for distributing
adapter weights derived from the base model, and the rights to the project
corpus, require review. Do not publish, upload, or redistribute this adapter
or the corpus while those conditions remain unresolved.
