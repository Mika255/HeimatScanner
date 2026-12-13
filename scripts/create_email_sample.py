#!/usr/bin/env python3
"""Create a local development sample from an existing HeimatScanner export.

No network access. Never modifies source files. Python standard library only.
"""
import argparse
import collections
import datetime as dt
import json
import os
import random
import re
from pathlib import Path


def load_export(source):
    records = []
    with source.open(encoding='utf-8') as fp:
        for number, line in enumerate(fp, 1):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except ValueError as exc:
                raise ValueError(f'{source}:{number}: invalid JSON') from exc
            if not isinstance(rec, dict) or not {'folder', 'uid', 'subject'} <= rec.keys():
                raise ValueError(f'{source}:{number}: not a scanner record')
            records.append(rec)
    if not records:
        raise ValueError(f'{source}: empty export')
    return records


def discover(root):
    eligible = []
    for base in (root / 'scripts' / 'exports', root / 'exports'):
        if not base.is_dir():
            continue
        for source in base.rglob('emails.jsonl'):
            if 'samples' in source.relative_to(base).parts:
                continue
            try:
                summary = json.loads(source.with_name('summary.json').read_text(encoding='utf-8'))
                if (summary.get('scan_successful') is True
                        and summary['settings']['limit_per_folder'] is None
                        and summary['settings']['headers_only'] is False
                        and type(summary['exported_records']) is int
                        and summary['exported_records'] > 0):
                    eligible.append((summary['exported_records'], source.resolve()))
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                continue
    if not eligible:
        raise ValueError('No successful unlimited body export found. Use --source with the exact emails.jsonl path.')
    # Prefer the largest full export, not the most recently modified test scan.
    return max(set(eligible), key=lambda x: (x[0], x[1].stat().st_mtime_ns, str(x[1])))


def sender(rec):
    addresses = rec.get('from') or []
    if addresses and isinstance(addresses[0], dict):
        return str(addresses[0].get('email', '')).casefold()
    return ''


def category(rec):
    if str(rec['folder']).casefold() in {'gesendet', 'sent', 'sent items', 'sent messages', 'outbox'}:
        return 'sent'
    domain = sender(rec).rpartition('@')[2]
    if any(re.search(r'(^|\.)' + re.escape(d) + r'$', domain) for d in
           ('immobilienscout24.de', 'immoscout24.de', 'thinkimmo.com', 'immowelt.de', 'immonet.de', 'kleinanzeigen.de', 'immowelt.org')):
        return 'portal'
    return 'other'


def thread_ids(rec):
    result = set()
    for key in ('message_id', 'in_reply_to', 'references'):
        result.update(re.findall(r'<[^<>\s]+>', str(rec.get(key) or '')))
    return result


def sample_records(records, count, seed):
    rng = random.Random(seed)
    # Deduplicate copies by exact Message-ID (or mailbox identity if absent).
    unique = {}
    for rec in records:
        mid = str(rec.get('message_id') or '').strip()
        identity = ('id', mid) if mid else ('uid', rec['folder'], rec.get('uidvalidity'), rec['uid'])
        previous = unique.get(identity)
        # Prefer records with bodies and the sent copy when otherwise equivalent.
        rank = lambda r: (r.get('body_status') == 'complete', bool(r.get('body')), category(r) == 'sent')
        if previous is None or rank(rec) > rank(previous):
            unique[identity] = rec
    pool = list(unique.values())
    rng.shuffle(pool)
    count = min(count, len(pool))
    selected, used = [], set()

    def add(i):
        if i not in used and len(selected) < count:
            used.add(i)
            selected.append(pool[i])

    # Allocate about 80% to varied categories, reserving room for thread context.
    # If a category is absent its unused allocation is filled later.
    for cat, fraction in [('sent', .24), ('portal', .24), ('other', .32)]:
        groups = collections.defaultdict(collections.deque)
        for i, rec in enumerate(pool):
            if category(rec) == cat:
                groups[sender(rec)].append(i)
        goal = min(count, len(selected) + int(count * fraction))
        while groups and len(selected) < goal:
            for key in list(groups):
                add(groups[key].popleft())
                if not groups[key]:
                    del groups[key]
                if len(selected) >= goal:
                    break
    # Include related messages where standard threading headers permit it.
    ids = set().union(*(thread_ids(r) for r in selected))
    for i, rec in enumerate(pool):
        if i not in used and thread_ids(rec) & ids:
            add(i)
    for i in range(len(pool)):
        add(i)
        if len(selected) == count:
            break
    return selected, len(pool)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parent.parent,
                        help='Project root (default assumes script is in scripts/)')
    parser.add_argument('--source', type=Path, help='Explicit existing emails.jsonl; bypass auto-selection')
    parser.add_argument('--count', type=int, default=50)
    parser.add_argument('--seed', type=int, default=42)
    args = parser.parse_args()
    if args.count < 1:
        parser.error('--count must be positive')
    try:
        expected, source = (None, args.source.resolve()) if args.source else discover(args.root)
        records = load_export(source)
        if expected is not None and expected != len(records):
            raise ValueError(f'Export count mismatch: summary={expected}, file={len(records)}; inspect source before proceeding')
        selected, unique_count = sample_records(records, args.count, args.seed)
        output_dir = args.root / 'exports' / 'samples'
        output_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        stamp = dt.datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        target = output_dir / f'sample_{len(selected)}_{stamp}.jsonl'
        fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as fp:
                for rec in selected:
                    fp.write(json.dumps(rec, ensure_ascii=True) + '\n')
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        print(f'Source: {source}')
        print(f'Total records: {len(records)}; unique: {unique_count}')
        print(f'Sample size: {len(selected)}; categories: {dict(collections.Counter(map(category, selected)))}')
        print(f'Sample: {target.resolve()}')
        print('Original export unchanged. Review the sample for private information before sharing.')
    except (OSError, ValueError) as exc:
        parser.exit(1, f'Error: {exc}\n')


if __name__ == '__main__':
    main()
