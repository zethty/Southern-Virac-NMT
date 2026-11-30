# Southern Virac Bikol–English parallel corpus — Phase 1

Status: computational preprocessing completed; linguistic and sourcing review pending confirmation.

## Sources
Input: group-provided Corpus_final.xlsx, Cleaned Corpus worksheet. The conversation records 1,214 previously cleaned pairs and 286 added AI-assisted draft pairs (50 + 236). Original collection sources, permissions and per-row provenance have not been supplied; the group must document them and confirm which additions were human-validated. AI assistance must not be described as community-sourced data.

## Cleaning and splitting
Unicode NFC, whitespace normalization, HTML/invisible character removal and quotation standardization were applied. Case and punctuation were ignored for duplicate comparison only. No invalid or duplicate bilingual pairs were removed in this run. Repeated normalized source or target strings and near-identical strings (character similarity >= 0.90, minimum length 15) were grouped before seeded splitting (42). Exact normalized overlap across splits is zero; semantic overlap is not guaranteed absent. Single-word entries are retained pending review; no dialect spelling or translation was silently changed.

## Files
corpus_cleaned.csv: 1500 pairs; train.csv: 1050; validation.csv: 225; test.csv: 225. All UTF-8 with SOUTHERN and ENGLISH headers. Vocabulary_Analysis.md and frequency/length CSVs provide descriptive statistics. Do not use test data for training or tuning.

## Reproduce
Install openpyxl, then run `python preprocess.py /path/to/Corpus_final.xlsx`. In Colab, upload the script and original workbook, then run `!python preprocess.py Corpus_final.xlsx`.

## Outstanding before claiming full Phase 1 completion
Confirm native-speaker review and spelling conventions; document actual collection sources; review standalone words against sentence-pair requirement;  If rows are replaced or removed, rerun preprocessing and splitting. The project instructions do not prescribe ZIP packaging; confirm LMS acceptance.

## Task 1.4 reference analysis
FLORES-200 Tagalog dev + devtest, 2,009 sentences. See Vocabulary_Analysis.md, vocabulary_overlap_results.csv, shared_vocabulary.csv and 02_Vocabulary_Overlap_Analysis.ipynb. Both baseline and overlap use the same letter-sequence tokenizer. The preprocessing script regenerates baseline statistics separately; the notebook reproduces reference overlap with internet access.
