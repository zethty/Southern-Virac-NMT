# Southern Virac Bikol–English parallel corpus — Phase 1

Status: computational preprocessing completed; project-member linguistic review confirmed; sourcing and permissions remain unresolved.

## Sources
Input: group-provided `Corpus_final.xlsx`, `Cleaned Corpus` worksheet. Project-member confirmation is that 326 of 1,500 pairs (21.73%) were AI-assisted and that these pairs were personally reviewed and manually validated by the project members, who are Virac locals familiar with the dialect. The remaining 1,174 pairs (78.27%) are not assigned a confirmed collection methodology. This is project-member validation, not independent expert validation; no inter-rater agreement is claimed. The historical 1,214/286 composition and the earlier 286-draft count are superseded for AI-assistance reporting. Original collection sources, permissions, and per-row provenance have not been supplied. The actual AI-assisted drafting workflow differs from the source-based corpus-mining methodology in the official project instructions. The instruction handout is not retained here, so no complete requirements audit is claimed. Do not claim that sourcing requirements were met or describe AI assistance as community sourcing.

## Cleaning and splitting
Unicode NFC, whitespace normalization, HTML/invisible character removal and quotation standardization were applied. Case and punctuation were ignored for duplicate comparison only. No invalid or duplicate bilingual pairs were removed in this run. Repeated normalized source or target strings and near-identical strings (character similarity >= 0.90, minimum length 15) were grouped before seeded splitting (42). Exact normalized overlap across splits is zero; semantic overlap is not guaranteed absent. Single-word entries are retained pending review; no dialect spelling or translation was silently changed.

## Files
corpus_cleaned.csv: 1500 pairs; train.csv: 1050; validation.csv: 225; test.csv: 225. All UTF-8 with SOUTHERN and ENGLISH headers. Vocabulary_Analysis.md and frequency/length CSVs provide descriptive statistics. Do not use test data for training or tuning.

## Reproduce
Install openpyxl, then run `python preprocess.py /path/to/Corpus_final.xlsx`. In Colab, upload the script and original workbook, then run `!python preprocess.py Corpus_final.xlsx`.

## Outstanding before claiming full Phase 1 completion
Document actual collection sources, permissions, and row-level provenance if they can be recovered; document spelling conventions; review standalone words against the sentence-pair requirement; obtain instructor clarification on the methodology difference. Project-member review is confirmed, but independent expert review and inter-rater agreement are not established. If rows are replaced or removed, rerun preprocessing and splitting only with authorization; preserve the current corpus and splits otherwise. The project instructions do not prescribe ZIP packaging; confirm LMS acceptance.

## Task 1.4 reference analysis
FLORES-200 Tagalog dev + devtest, 2,009 sentences. See Vocabulary_Analysis.md, vocabulary_overlap_results.csv, shared_vocabulary.csv and 02_Vocabulary_Overlap_Analysis.ipynb. Both baseline and overlap use the same letter-sequence tokenizer. The preprocessing script regenerates baseline statistics separately; the notebook reproduces reference overlap with internet access.
