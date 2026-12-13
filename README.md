# HeimatScanner

HeimatScanner organizes property listings and correspondence from a GMX mailbox so Apple Mail can remain the daily interface. The current workflow reads a local mailbox export and uses deterministic rules to identify and group property observations. It preserves source message keys, observed flags, and price history.

## Start locally

Use Python 3.10 or later. From the project directory, run the tests and extraction offline. The scripts use the Python standard library.

```sh
python3 -B -m unittest discover -s scripts -v
python3 -B scripts/candidate_extractor.py \
  --input scripts/exports/gmx_scan_20261213_171003_374186/emails.jsonl
```

The full historical export contains 1,566 records. There is also a 10-message scanner test export under `scripts/exports/` and a representative 100-message sample under `exports/samples/`. Run full validations against the historical export shown above.

Each extraction creates a fresh directory under `exports/candidates/`. The summary records counts and the input SHA-256. The JSON outputs contain candidate observations, email review items, duplicate suggestions, identity conflicts, and correspondence links. The CSV offers a flat view of the candidates for manual review.

## Project files

| File | Purpose |
| --- | --- |
| `scripts/gmx_mailbox_scan.py` | Read-only GMX IMAP export over TLS |
| `scripts/create_email_sample.py` | Deterministic sampling from an existing export |
| `scripts/candidate_extractor.py` | Offline extraction and conservative identity grouping |
| `scripts/correspondence.py` | Header-based thread reconstruction and property associations |
| `scripts/gmx_flag_test.py` | Explicitly confirmed green-flag test on one designated message |
| `scripts/test_*.py` | Offline regression tests |

Keep the raw export, derived data, and credentials local. The project Git ignore rules cover the data directories and common credential files. Use the existing export for development. Treat unresolved identities and duplicate suggestions as review items. Preserve manually assigned flags and require an approved dry run before any mailbox changes.

The mailbox scanner prompts for the GMX account and reads the password through a hidden prompt. It uses GMX's IMAP endpoint over TLS and saves the retrieved data locally. The extraction and correspondence commands have no network calls. Keep custom export locations outside version control.

## Full archive validation

| Metric | v0.2 | v0.3 |
| --- | ---: | ---: |
| Emails parsed | 1,101 | 1,116 |
| Emails excluded by template | 65 | 65 |
| Emails needing review | 400 | 385 |
| Partial Immowelt alerts needing review | 23 | 8 |
| Property observations | 1,198 | 1,213 |
| Candidate groups with explicit IDs | 345 | 345 |
| Unresolved candidate groups | 767 | 782 |
| Duplicate review items | 878 | 386 |
| Quarantined identity conflicts | 2 | 2 |

The v0.3 audit spot-checked 32 Immowelt emails and compared the extracted fields of 34 cards with their source text. The sample covered ordinary alerts, multi-card alerts, price reductions with and without a listing button, and starting-price and development layouts. The extractor recovered 15 price reductions and filled five previously missing locations and three previously missing titles. It kept the eight remaining partial alerts in review.

The archive's Immowelt alerts yielded no reliable listing ID. The extractor groups repeated Immowelt cards into one review item when their normalized titles and postcode-bearing locations, room counts, and areas match. It keeps each underlying candidate and its observed prices. Of the 386 duplicate review items, 193 are these repeated-card groups. The remaining items use weaker title or subject evidence. Reversing the full input order produced identical results. The spot check measures how fields match their source email, and the duplicate suggestions still require property-level verification.

## Correspondence report

`correspondence.json` records connections supported by archived In-Reply-To and References headers. Each connection names the source and referenced mailbox records and identifies the header that supplies the evidence. A thread can associate a previously unassigned message when its headers resolve unambiguously and its property evidence points to one candidate with an explicit listing ID. A missing archived reference puts the connected thread in review. Messages with missing references also appear in a separate diagnostic list. The candidate observations and price history remain in `candidates.json`.

The [implementation and validation plan](docs/correspondence-plan.md) describes the linking rules and checks.

The full archive produced 14 connected threads covering 47 emails. One previously unassigned reply linked to a property. Its In-Reply-To and References both point to the archived listing message, and the subjects match after removing the reply prefix. The other 13 threads remain in review. Eighty-four emails reference at least one Message-ID missing from the archive. All exported email records came from Inbox. Sent-folder behavior is covered by synthetic tests.
