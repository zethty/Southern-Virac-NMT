# Corpus vocabulary and preprocessing report

Input rows: 1500; retained: 1500; invalid: 0; normalized duplicate pairs removed: 0.
Split sizes: 1050 / 225 / 225. Exact normalized source and target overlap across splits: zero. Semantic leakage is not ruled out.

| Language | Tokens | Types | TTR | Mean length | Median | Min | Max |
|---|---:|---:|---:|---:|---:|---:|---:|
| SOUTHERN | 6482 | 1124 | 0.1734 | 4.32 | 4.0 | 1 | 10 |
| ENGLISH | 7347 | 977 | 0.1330 | 4.90 | 5.0 | 1 | 12 |

Tokenization: NFC, casefolding, Unicode letter sequences excluding digits and underscores; hyphens and apostrophes split word forms.

## Tagalog reference overlap

FLORES-200, tgl_Latn, dev and devtest (2,009 sentences). Source: https://github.com/facebookresearch/flores/tree/main/flores200 ; archive: https://tinyurl.com/flores200dataset .
Tagalog tokens: 52,813; unique forms: 9,113. Shared forms: 321; Southern-only: 803; Tagalog-only: 8,792; union: 9,916.
Jaccard = 321/9916 = 3.24%; Southern coverage = 321/1124 = 28.56%.
Reference results are from the supplied Colab run; the Tagalog download was not independently rerun. Exact word-form overlap is not semantic equivalence or mutual intelligibility. Corpus size, domain and sentence length differ.

Linguistic accuracy, spelling consistency, standalone entries and source provenance require human confirmation.
