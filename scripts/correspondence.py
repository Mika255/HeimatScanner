"""Link archived correspondence without changing extracted listing observations."""
import hashlib
import json
import re
from collections import defaultdict
from graphlib import CycleError, TopologicalSorter


REPORT_VERSION = "1"
REFERENCE_HEADERS = (("in_reply_to", "In-Reply-To"), ("references", "References"))
ATOM = r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"
DOT_ATOM = rf"{ATOM}(?:\.{ATOM})*"
MESSAGE_ID = re.compile(rf"<({DOT_ATOM})@({DOT_ATOM})>")
HEADER_MARKUP = re.compile(r'\\.|[<>()"]')
FOLDING_SPACE = re.compile(r"(?:[ \t]|\r?\n(?=[ \t]))*")


def header_parts(value):
    """Yield spans of bracketed IDs and balanced comments from a header."""
    comment_depth = angle_depth = 0
    quoted = False
    for match in HEADER_MARKUP.finditer(value):
        token = match[0]
        if angle_depth:
            if token == "<":
                angle_depth += 1
            elif token == ">":
                angle_depth -= 1
                if angle_depth == 0 and (identifier := MESSAGE_ID.fullmatch(value, start, match.end())):
                    yield start, match.end(), (identifier[1], identifier[2].lower())
        elif comment_depth:
            if token == "(":
                comment_depth += 1
            elif token == ")":
                comment_depth -= 1
                if comment_depth == 0:
                    yield start, match.end(), None
        elif quoted:
            if token == '"':
                quoted = False
        elif token == "(":
            start = match.start()
            comment_depth = 1
        elif token == '"':
            quoted = True
        elif token == "<":
            start = match.start()
            angle_depth = 1


def message_ids(value):
    """Yield bracketed ASCII dot-atom IDs outside comments and quoted text."""
    if isinstance(value, str):
        for _, _, identifier in header_parts(value):
            if identifier is not None:
                yield identifier


def owner_ids(value):
    """Return a valid owner ID and all recognizable claims in its header."""
    if not isinstance(value, str):
        return None, set()
    ids = []
    end = 0
    valid = True
    for start, next_end, identifier in header_parts(value):
        if not FOLDING_SPACE.fullmatch(value, end, start):
            valid = False
        if identifier is not None:
            ids.append(identifier)
        end = next_end
    if valid and len(ids) == 1 and FOLDING_SPACE.fullmatch(value, end):
        return ids[0], set(ids)
    return None, set(ids)


def has_header_cycle(keys, evidence):
    dependencies = {key: {target for target, _ in evidence.get(key, ())} for key in keys}
    try:
        TopologicalSorter(dependencies).prepare()
    except CycleError:
        return True
    return False


def build_correspondence(records, candidates, email_reviews, *, listing_id_for_url):
    """Return a private report and its summary counts from validated input records."""
    reviews = {tuple(review["email_key"]): review["reason"] for review in email_reviews}
    records_by_key = {
        (record["folder"], int(record["uidvalidity"]), int(record["uid"])): record
        for record in records
    }
    active = {key for key in records_by_key if reviews.get(key) != "excluded_template"}
    owners = defaultdict(set)
    owner_claims = defaultdict(set)
    for key, record in records_by_key.items():
        owner, claims = owner_ids(record.get("message_id"))
        if owner is not None:
            owners[owner].add(key)
        for claim in claims:
            owner_claims[claim].add(key)

    neighbors = defaultdict(set)
    evidence = defaultdict(set)
    ambiguous_ids = {identifier for identifier in owners if len(owner_claims[identifier]) > 1}
    ambiguous_owners = {key for identifier in ambiguous_ids for key in owner_claims[identifier]}
    ambiguous_references = set()
    missing_parents = set()
    self_references = set()
    for key in active:
        record = records_by_key[key]
        for field, header in REFERENCE_HEADERS:
            for identifier in message_ids(record.get(field)):
                targets = owners.get(identifier)
                if targets is None:
                    missing_parents.add(key)
                elif identifier in ambiguous_ids:
                    ambiguous_references.add(key)
                else:
                    target = next(iter(targets))
                    if target == key:
                        self_references.add(key)
                    elif target in active:
                        neighbors[key].add(target)
                        neighbors[target].add(key)
                        evidence[key].add((target, header))

    ambiguous = ambiguous_owners | ambiguous_references

    candidates_by_key = defaultdict(set)
    explicit_ids_by_candidate = {
        candidate["candidate_id"]: set(candidate["external_ids"])
        for candidate in candidates if candidate["identity"] == "explicit_id"
    }
    for candidate in candidates:
        for observation in candidate["observations"]:
            key = tuple(observation["email_key"])
            if key in active:
                candidates_by_key[key].add(candidate["candidate_id"])

    threads, links, visited = [], [], set()
    for key in sorted(neighbors.keys() | ambiguous_references):
        if key in visited:
            continue
        members = {key}
        pending = [key]
        while pending:
            current = pending.pop()
            for neighbor in neighbors.get(current, ()):
                if neighbor not in members:
                    members.add(neighbor)
                    pending.append(neighbor)
        visited.update(members)
        keys = sorted(members)

        related_candidates = {candidate_id for key in keys for candidate_id in candidates_by_key.get(key, ())}
        anchor_keys = [
            key for key in keys if explicit_ids_by_candidate.keys() & candidates_by_key.get(key, ())
        ]
        review_reasons = {
            reviews[key] for key in keys if key in reviews and reviews[key] != "review_unrecognized"
        }
        if members & ambiguous:
            review_reasons.add("ambiguous_message_id")
        if members & missing_parents:
            review_reasons.add("missing_archived_parent")
        if any(records_by_key[key].get("body_status") not in (None, "", "complete") for key in keys):
            review_reasons.add("incomplete_message_body")
        if members & self_references or has_header_cycle(keys, evidence):
            review_reasons.add("inconsistent_thread_headers")
        if not related_candidates:
            review_reasons.add("no_candidate")
        elif len(related_candidates) > 1:
            review_reasons.add("multiple_candidates")
        elif not anchor_keys:
            review_reasons.add("unresolved_candidate")
        else:
            candidate_id = next(iter(related_candidates))
            explicit_ids = explicit_ids_by_candidate[candidate_id]
            namespaces = {identifier.rsplit(":", 1)[0] for identifier in explicit_ids}
            unobserved_url_ids = {
                identifier
                for key in keys if key not in candidates_by_key
                for url in records_by_key[key].get("urls") or ()
                if (identifier := listing_id_for_url(url))
            }
            if any(identifier.rsplit(":", 1)[0] in namespaces for identifier in unobserved_url_ids - explicit_ids):
                review_reasons.add("conflicting_listing_url")

        thread_id = hashlib.sha256(json.dumps(keys, ensure_ascii=False).encode()).hexdigest()[:20]
        status = "review" if review_reasons else "anchored"
        if not review_reasons:
            candidate_id = next(iter(related_candidates))
            for key in keys:
                if key not in candidates_by_key:
                    links.append({"thread_id": thread_id, "email_key": list(key), "candidate_id": candidate_id})
                    status = "linked"
        threads.append({
            "thread_id": thread_id,
            "email_keys": [list(key) for key in keys],
            "header_evidence": [
                {"from_email_key": list(key), "to_email_key": list(target), "header": header}
                for key in keys for target, header in sorted(evidence.get(key, ()))
            ],
            "candidate_ids": sorted(related_candidates),
            "anchor_email_keys": [list(key) for key in anchor_keys],
            "status": status,
            "review_reasons": sorted(review_reasons),
        })

    report = {
        "report_version": REPORT_VERSION,
        "threads": threads,
        "links": links,
        "missing_parent_email_keys": [list(key) for key in sorted(missing_parents)],
    }
    counts = {
        "threads": len(threads),
        "newly_linked_emails": len(links),
        "review_threads": sum(thread["status"] == "review" for thread in threads),
        "emails_with_missing_parent_refs": len(missing_parents),
    }
    return report, counts
