# Corpus engineering record

## Dataset and scope

The Phase 1 package reports 1,500 aligned Southern Virac–English pairs, comprising
1,214 previously cleaned pairs and 286 AI-assisted draft pairs. The 1,214/286
breakdown is a previously recorded project statement; it could not be independently
traced to source records because the original workbook and per-row provenance were
not available.

The checked-in Phase 1 files are not copied into this project. The split files used
for this read-only audit remain in the external Phase 1 package. No corpus records
were modified and no splits were regenerated.

## Independent checks on the existing CSVs

The following checks were run read-only against the existing
`corpus_cleaned.csv`, `train.csv`, `validation.csv`, and `test.csv`:

| File | Records | Invalid source/reference pairs | Duplicate normalized pairs |
|---|---:|---:|---:|
| Cleaned corpus | 1,500 | 0 | 0 |
| Training | 1,050 | 0 | 0 |
| Validation | 225 | 0 | 0 |
| Test | 225 | 0 | 0 |

The split counts are 70/15/15. The normalized pair set in the three splits equals
the normalized pair set in the cleaned corpus. Across every split pair, normalized
overlap was zero for bilingual pairs, Southern Virac source strings, and English
reference strings. These are exact normalized overlap checks; they do not rule out
semantic leakage.

The independent descriptive statistics below were recalculated from the existing
cleaned CSV:

| Language | Tokens | Types | TTR | Mean sentence length | Median | Min | Max |
|---|---:|---:|---:|---:|---:|---:|---:|
| Southern Virac | 6,482 | 1,124 | 0.1734 | 4.32 | 4 | 1 | 10 |
| English | 7,347 | 977 | 0.1330 | 4.90 | 5 | 1 | 12 |

Tokenization for these checks uses NFC, casefolding, and Unicode letter sequences;
digits and underscores are excluded. This documents the statistics, not linguistic
validity or a single authoritative dialect spelling.

Independently recalculated sentence-length frequencies (number of tokenized
sentences in each word-count bin):

| Word count | Southern Virac | English |
|---:|---:|---:|
| 1 | 1 | 3 |
| 2 | 69 | 48 |
| 3 | 394 | 251 |
| 4 | 575 | 434 |
| 5 | 209 | 315 |
| 6 | 97 | 209 |
| 7 | 52 | 118 |
| 8 | 73 | 58 |
| 9 | 14 | 17 |
| 10 | 16 | 33 |
| 11 | 0 | 11 |
| 12 | 0 | 3 |

The independent duplicate and cross-split check casefolded text, removed
punctuation, and collapsed whitespace before comparing bilingual pairs and
individual source/target strings. The original notebook's recorded check instead
uses NFKC before lowercasing and punctuation removal.

## Previously recorded preprocessing results and methods

The original Phase 1 preprocessing report records 1,500 input rows, 1,500 retained
pairs, zero invalid rows, zero normalized duplicate pairs removed, and split sizes
of 1,050 / 225 / 225. Those raw-workbook counts were not independently reproduced
because `Corpus_final.xlsx` was not available.

The copied `preprocess.py` applies Unicode NFC, removes HTML tags and zero-width
characters, standardizes quotation characters, and collapses whitespace. Its
duplicate comparison casefolds text and ignores punctuation. It groups repeated
normalized source or target strings and near-identical strings before a seeded
(42) 70/15/15 split. Its near-duplicate procedure uses character similarity at
least 0.90, a minimum normalized length of 15 characters, and a length ratio of at
least 0.82. This describes the source code and prior recorded run; no new
preprocessing run was performed. The code does not perform dialect-specific
spelling standardization and does not silently alter dialect spelling.

The separate notebook's leakage check normalizes with NFKC, lowercasing, punctuation
removal, and whitespace normalization. Its saved output is a prior recorded result.
The zero-overlap values above were independently checked against the current split
CSVs for this assessment. Exact string checks do not establish that semantically
similar sentences are absent across splits.

## Previously recorded Tagalog FLORES-200 comparison

`Vocabulary_Analysis.md` records comparison against Tagalog (`tgl_Latn`) FLORES-200
`dev` and `devtest`, totaling 2,009 sentences. It reports 52,813 Tagalog tokens,
9,113 unique forms, 321 forms shared with the Southern Virac vocabulary, Jaccard
overlap of 3.24%, and Southern vocabulary coverage of 28.56%.

These are previously recorded Colab results, not independently recalculated in this
audit: the Tagalog FLORES source data was not available locally. Exact word-form
overlap is not semantic equivalence, mutual intelligibility, or evidence that
Southern Virac is Tagalog. The compared corpora also differ in size, domain, and
sentence length.

## Provenance and linguistic review limitations

The Phase 1 README identifies a group-provided `Corpus_final.xlsx` and its
`Cleaned Corpus` worksheet, but the original workbook was unavailable for this
audit. Collection sources, source documents, permissions, per-row provenance, and
redistribution rights remain undocumented or unavailable. The 286 AI-assisted
draft pairs must not be described as community-sourced data. Evidence of
corpus-wide human linguistic validation and spelling-convention decisions was not
provided. The later project-member review of 30 selected translation errors is not
evidence that the full corpus was linguistically validated.

Do not publish the corpus or claim that semantic leakage has been ruled out.
