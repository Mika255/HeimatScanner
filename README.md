# HeimatScanner

HeimatScanner is a local-first assistant for buying a home. It turns German property alerts and broker correspondence from a GMX mailbox into a property-by-property record. The goal is to make the search easier to manage in Apple Mail, where the conversations already happen.

## Product goal

Buying a home can mean following the same listing across several portals, tracking price changes, and remembering which brokers still owe a reply. HeimatScanner aims to give each property one history that brings together the original listings, prices, enquiries, and replies.

The intended daily workflow is simple. Open Apple Mail to see which properties are worth a closer look, where a reply is due, and which conversations have moved to a viewing or negotiation. Review uncertain matches and proposed status changes before they affect the mailbox. Property decisions and manually assigned flags stay under the buyer’s control.

## What works today

- **Export from GMX.** Read messages over IMAP with TLS and save them in a local archive. The scanner opens mailboxes in read-only mode.
- **Extract listing details offline.** Rule-based parsers pull listing IDs, titles, locations, asking prices, and other fields from supported templates. They retain source message keys and observed prices.
- **Group listings conservatively.** Explicit listing IDs can connect observations. Similar listings and conflicting identifiers go to review.
- **Link replies to properties.** The linker uses archived reply headers and requires one explicit property candidate. Missing parents, conflicting evidence, and ambiguous threads go to review.

The current release is a set of Python command-line tools. Apple Mail flag synchronization and buying-criteria evaluation are planned. Only a green flag has been verified on one designated test email.

## Run locally

Use Python 3.10 or later. The scripts use the standard library. Run the tests from the repository root.

~~~sh
python3 -B -m unittest discover -s scripts -v
~~~

If you already have a HeimatScanner export, pass its local path to the extractor.

~~~sh
python3 -B scripts/candidate_extractor.py --input /path/to/emails.jsonl
~~~

To create a small GMX test export, scan the latest 10 Inbox messages. The scanner prompts for your email address and takes the password through a hidden prompt.

~~~sh
python3 -B scripts/gmx_mailbox_scan.py --folder INBOX --limit 10
~~~

The scanner prints the location of the new export. Each extraction writes a new timestamped directory under `exports/candidates/`.

| File | What it contains |
| --- | --- |
| `candidates.json` and `candidates.csv` | Property candidates and a spreadsheet-friendly view |
| `correspondence.json` | Threads, header evidence, and links to property candidates |
| `review_emails.json`, `merge_suggestions.json`, and `identity_conflicts.json` | Items that need a decision or further investigation |
| `summary.json` | Run counts and a checksum of the source export |

## Privacy

Extraction, sampling, and correspondence linking run offline. The GMX scan and flag test connect to GMX. Keep mailbox exports, generated reports, and account credentials local. Git ignores the standard data and export directories, common credential files, and the report filenames.

## Roadmap

1. Validate correspondence with a small sample of real Sent mail. The historical validation archive contained Inbox messages, and outgoing messages were covered with synthetic tests.
2. Store candidates, price history, correspondence links, and review decisions in SQLite.
3. Evaluate properties against the buyer’s criteria and show the source evidence behind each assessment.
4. Preview and approve proposed mailbox changes before applying Apple Mail flags. Preserve manual flags and overrides.

See the [correspondence implementation plan](docs/correspondence-plan.md) for the linking rules and validation approach.

<details>
<summary>Offline validation results</summary>

The v0.3 parser processed a 1,566-message local archive and produced 1,213 observations. It found 345 candidate groups with explicit IDs and 782 unresolved groups. An Immowelt audit compared 34 cards with their source text across 32 emails. The update recovered 15 price-reduction alerts and reduced duplicate review items from 878 to 386. The archive’s Immowelt alerts yielded no reliable listing IDs, so the duplicate suggestions still require property-level verification.

The correspondence run found 14 threads across 47 messages. It linked one previously unassigned reply and held 13 threads for review. These results describe coverage in one archive.

</details>
