# Correspondence linking plan

## Goal

Associate previously unassigned replies and sent messages with property candidates when the archived email headers support a single explicit listing identity. Keep the existing property observations as the source for listing details, prices, and manually assigned flags.

## Implementation

1. Index each valid archived Message-ID by its normalized mailbox key. Connect a message to archived records referenced in its In-Reply-To and References headers. Retain the source header and the two mailbox keys for each connection. Treat repeated or conflicting Message-ID claims as ambiguous and missing archive targets as incomplete evidence. Group messages only through links to unique archived records.
2. Resolve each connected group against the candidate extraction. A group can supply new associations when its existing property evidence refers to exactly one candidate with an explicit listing ID. Link only eligible messages that have no direct property observation. Hold groups with conflicting or unresolved property evidence, ambiguous Message-IDs, missing archived references, incomplete message bodies, or inconsistent header ancestry for review. A direct listing link in an otherwise unassigned reply can contradict an anchor from the same portal. List messages with missing references separately, including standalone messages with no established thread. Excluded templates supply no thread evidence.
3. Add a private correspondence report to the normal extraction command. Show thread membership, header evidence, candidate anchors, inferred associations, and review reasons. Add counts to the extraction summary. Keep listing extraction outputs compatible and publish the new report in the same timestamped run directory.

## Validation

- Add synthetic regression tests for direct and transitive replies, conflicts, ambiguous Message-IDs, missing parents, excluded templates, older export records, and input-order independence.
- Review the implementation independently, then rerun the 1,566-message archive offline. Check a sample of the resulting associations against the local source messages. Verify candidate observations, prices, source flags, and the archive checksum against the prior run.
- Report the number of newly linked messages and the number of threads requiring review before using the associations in SQLite.
