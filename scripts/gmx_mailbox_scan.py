#!/usr/bin/env python3
"""Read-only GMX property mailbox export. Python 3.10+, standard library only."""
import argparse
import base64
import collections
import datetime as dt
import imaplib
import json
import os
import re
import ssl
import sys
from email import policy
from email.utils import getaddresses
from email.parser import BytesParser
from getpass import getpass
from html.parser import HTMLParser
from pathlib import Path

HOST = 'imap.gmx.net'
SKIP_FLAGS = {b'\\NOSELECT', b'\\NONEXISTENT', b'\\TRASH', b'\\JUNK', b'\\DRAFTS'}
SKIP_NAMES = {'trash', 'deleted messages', 'deleted items', 'gelöscht', 'geloescht', 'papierkorb', 'spam', 'spamverdacht', 'junk', 'junk e-mail', 'drafts', 'entwürfe', 'entwuerfe'}
HEADER_FETCH = '(UID FLAGS INTERNALDATE RFC822.SIZE BODY.PEEK[HEADER])'
LIST_RE = re.compile(rb'^\(([^)]*)\)\s+(NIL|"(?:\\.|[^"\\])*")\s+(.+)$', re.I)


def require(result):
    status, data = result
    if status != 'OK':
        raise RuntimeError(f'IMAP {status}: {data}')
    return data


def unquote(value):
    if value.startswith(b'"') and value.endswith(b'"'):
        return re.sub(rb'\\(.)', rb'\1', value[1:-1])
    return value


def decode_folder(value):
    # IMAP modified UTF-7; no UTF8=ACCEPT is enabled by this client.
    def decode(match):
        token = match.group(1)
        if not token:
            return b'&'
        try:
            token = token.replace(b',', b'/')
            return base64.b64decode(token + b'=' * (-len(token) % 4), validate=True).decode('utf-16-be').encode('utf-8')
        except (ValueError, UnicodeError):
            return match.group(0)
    return re.sub(rb'&([A-Za-z0-9+,]*)-', decode, value).decode('utf-8', 'replace')


def quote_mailbox(value):
    if any(c in value for c in (b'\r', b'\n', b'\x00')):
        raise ValueError('Unsupported control character in mailbox name.')
    return b'"' + value.replace(b'\\', b'\\\\').replace(b'"', b'\\"') + b'"'


def folders(mail):
    result = []
    for item in require(mail.list()):
        if item is None:
            continue
        # imaplib represents a literal as (prefix, bytes), followed by a trailer.
        if isinstance(item, tuple):
            meta, literal = item
            if not re.search(rb'\{\d+\+?\}$', meta):
                raise RuntimeError('Unexpected LIST literal format.')
            item = re.sub(rb'\{\d+\+?\}$', b'', meta) + quote_mailbox(literal)
        if not isinstance(item, bytes) or not item.strip():
            continue
        match = LIST_RE.match(item)
        if not match:
            raise RuntimeError('Cannot parse a folder listing.')
        attrs, delimiter, raw = match.groups()
        flags = set(attrs.upper().split())
        mailbox = unquote(raw)
        name = decode_folder(mailbox)
        delim = unquote(delimiter).decode('ascii', 'replace') if delimiter.upper() != b'NIL' else ''
        parts = name.split(delim) if delim else [name]
        excluded = bool(flags & SKIP_FLAGS) or any(p.casefold() in SKIP_NAMES for p in parts)
        result.append((name, quote_mailbox(mailbox), excluded))
    return result


class HTMLText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0
        self.link = None

    def handle_starttag(self, tag, attrs):
        if tag in {'script', 'style', 'head'}:
            self.hidden += 1
        if self.hidden:
            return
        if tag in {'p', 'div', 'br', 'li', 'tr', 'h1', 'h2', 'h3', 'blockquote'}:
            self.parts.append('\n')
        if tag == 'a':
            href = dict(attrs).get('href', '') or ''
            self.link = href if href.lower().startswith(('https://', 'http://')) else None

    def handle_endtag(self, tag):
        if tag in {'script', 'style', 'head'}:
            self.hidden = max(0, self.hidden - 1)
        elif not self.hidden:
            if tag == 'a' and self.link:
                self.parts.append(' [' + self.link + ']')
                self.link = None
            if tag in {'p', 'div', 'li', 'tr', 'blockquote'}:
                self.parts.append('\n')

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def header(msg, name):
    try:
        return str(msg.get(name, '') or '')
    except (ValueError, IndexError, TypeError, AttributeError, UnicodeError, LookupError):
        return next((v for k, v in msg.raw_items() if k.casefold() == name.casefold()), '')


def addresses(msg, name):
    result = []
    try:
        for h in msg.get_all(name, []):
            for a in getattr(h, 'addresses', []):
                result.append({'name': a.display_name, 'email': a.addr_spec})
    except (ValueError, IndexError, TypeError, AttributeError, UnicodeError, LookupError):
        raw = [v for k, v in msg.raw_items() if k.casefold() == name.casefold()]
        try:
            result = [{'name': n, 'email': a} for n, a in getaddresses(raw) if a]
        except (ValueError, IndexError, TypeError, AttributeError, UnicodeError):
            result = []
    return result


def extract_body(msg, max_chars):
    attachments = []
    for part in msg.walk():
        if part.get_filename() or part.get_content_disposition() == 'attachment':
            attachments.append({'filename': part.get_filename(), 'content_type': part.get_content_type()})
    def part_text(part):
        try:
            body = part.get_content()
        except (LookupError, UnicodeError, ValueError):
            body = (part.get_payload(decode=True) or b'').decode('utf-8', 'replace')
        if not isinstance(body, str):
            body = body.decode('utf-8', 'replace') if isinstance(body, bytes) else str(body)
        if part.get_content_type() == 'text/html':
            parser = HTMLText()
            parser.feed(body)
            parser.close()
            body = ''.join(parser.parts)
        return body

    part = msg.get_body(preferencelist=('plain', 'html'))
    body = part_text(part) if part is not None else ''
    # Listing URLs are often only in the HTML alternative, not the plain body.
    urls = dict.fromkeys(re.findall(r'https?://[^\s<>"\[\]]+', body, re.I))
    html = msg.get_body(preferencelist=('html',))
    if html is not None and html is not part:
        for url in re.findall(r'https?://[^\s<>"\[\]]+', part_text(html), re.I):
            urls.setdefault(url, None)
    body = body.replace('\r\n', '\n').replace('\r', '\n').replace('\x00', '')
    body = re.sub(r'\n[ \t]*\n(?:[ \t]*\n)+', '\n\n', body).strip()
    return body[:max_chars], len(body) > max_chars, attachments, list(urls)


# A FETCH server may put UID, FLAGS or SIZE after the body literal.
# imaplib returns the prefix/literal tuple and then the remaining bytes.
def fetch_literal(mail, uid, query):
    items = require(mail.uid('FETCH', uid, query))
    for i, item in enumerate(items):
        if not isinstance(item, tuple) or len(item) != 2:
            continue
        meta, data = item
        if i + 1 < len(items) and isinstance(items[i + 1], bytes):
            trailer = items[i + 1]
            if not re.match(rb'^\d+\s+\(', trailer):
                meta += b' ' + trailer
        match = re.search(rb'\bUID\s+(\d+)\b', meta, re.I)
        if match and match.group(1) == uid:
            return meta, data
    raise RuntimeError(f'No matching FETCH response for UID {uid.decode()}')


def flag_names(meta):
    match = re.search(rb'\bFLAGS\s+\(([^)]*)\)', meta, re.I)
    if match is None:
        raise RuntimeError('FETCH did not include FLAGS.')
    return [f.decode('ascii', 'replace') for f in match.group(1).split()]


def read_record(mail, uid, folder, validity, args):
    meta, raw = fetch_literal(mail, uid, HEADER_FETCH)
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    flags = flag_names(meta)
    if any(f.upper() == '\\DELETED' for f in flags):
        return None
    size_match = re.search(rb'\bRFC822.SIZE\s+(\d+)', meta, re.I)
    size = int(size_match.group(1)) if size_match else None
    date_match = re.search(rb'\bINTERNALDATE\s+"([^"]+)"', meta, re.I)
    rec = {'folder': folder, 'uidvalidity': validity, 'uid': int(uid), 'flags': flags,
           'message_id': header(msg, 'Message-ID'), 'in_reply_to': header(msg, 'In-Reply-To'),
           'references': header(msg, 'References'), 'date': header(msg, 'Date'),
           'internal_date': date_match.group(1).decode('ascii', 'replace') if date_match else None,
           'from': addresses(msg, 'From'), 'to': addresses(msg, 'To'), 'cc': addresses(msg, 'Cc'),
           'subject': header(msg, 'Subject'), 'size_bytes': size,
           'body': None, 'body_status': 'headers_only', 'attachments': None, 'urls': None,
           'header_defects': [type(d).__name__ for d in msg.defects]}
    if args.headers_only:
        return rec
    if size is None or size > args.max_message_mib * 1024 * 1024:
        rec['body_status'] = 'skipped_size_limit' if size is not None else 'skipped_unknown_size'
        return rec
    try:
        _, raw_message = fetch_literal(mail, uid, '(UID BODY.PEEK[])')
        full = BytesParser(policy=policy.default).parsebytes(raw_message)
        body, truncated, attachments, urls = extract_body(full, args.max_body_chars)
        rec.update(body=body, body_status='truncated' if truncated else 'complete', attachments=attachments, urls=urls)
    except imaplib.IMAP4.abort:
        raise
    except (RuntimeError, imaplib.IMAP4.error, ValueError, UnicodeError, LookupError, TypeError, IndexError, AttributeError, RecursionError) as exc:
        rec['body_status'] = 'error'
        rec['body_error'] = str(exc)
    return rec


def private_open(path):
    # Restrict permissions at creation, not after writing/creating the file.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    return os.fdopen(fd, 'w', encoding='utf-8')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--user', help='GMX account email. If omitted, prompt at runtime.')
    p.add_argument('--folder', action='append', help='Exact folder name; repeat for multiple folders. Default: all except trash/spam/drafts.')
    p.add_argument('--limit', type=int, help='Newest N messages per selected folder, for testing.')
    p.add_argument('--headers-only', action='store_true', help='Do not fetch email bodies.')
    p.add_argument('--max-message-mib', type=int, default=15, help='Skip body fetch above this full email size (default 15 MiB).')
    p.add_argument('--max-body-chars', type=int, default=50000, help='Maximum exported body characters per message (default 50000).')
    p.add_argument('--output', type=Path, help='New output directory; default timestamped directory under exports beside this script.')
    args = p.parse_args()
    if any(n <= 0 for n in (args.max_message_mib, args.max_body_chars)) or (args.limit is not None and args.limit <= 0):
        p.error('Limits must be positive.')
    user = (args.user if args.user is not None else input('GMX email address: ')).strip()
    if not user:
        p.error('Enter a GMX email address or pass --user.')
    password = getpass('GMX password / app password (hidden): ')
    out = args.output or (Path(__file__).resolve().parent / 'exports' / ('gmx_scan_' + dt.datetime.now().strftime('%Y%m%d_%H%M%S_%f')))
    stats = {'schema_version': 2, 'account': user, 'started_utc': dt.datetime.now(dt.timezone.utc).isoformat(),
             'settings': {'headers_only': args.headers_only, 'limit_per_folder': args.limit, 'max_message_mib': args.max_message_mib, 'max_body_chars': args.max_body_chars},
             'folders': [], 'excluded_folders': [], 'errors': [], 'scan_finished': False}
    senders, bodies = collections.Counter(), collections.Counter()
    message_ids = set()
    written = missing_ids = 0
    with imaplib.IMAP4_SSL(HOST, 993, ssl_context=ssl.create_default_context(), timeout=60) as mail:
        require(mail.login(user, password))
        del password
        available = folders(mail)
        selected = [(name, raw) for name, raw, skip in available if not skip and (not args.folder or name in args.folder)]
        if args.folder and set(args.folder) - {name for name, _ in selected}:
            raise RuntimeError('Requested folder not found or excluded: ' + ', '.join(sorted(set(args.folder) - {name for name, _ in selected})))
        if not selected:
            raise RuntimeError('No eligible folders found.')
        stats['excluded_folders'] = [name for name, _, skip in available if skip or (args.folder and name not in args.folder)]
        print('Folders to scan:', ', '.join(name for name, _ in selected))
        print('Skipped folders:', ', '.join(stats['excluded_folders']) or '(none)')
        out.mkdir(mode=0o700, parents=True, exist_ok=False)
        export = out / 'emails.jsonl'
        try:
            with private_open(export) as fp:
                for name, raw in selected:
                    fs = {'name': name, 'total_uids': None, 'selected_uids': 0, 'exported': 0, 'deleted_skipped': 0, 'errors': 0}
                    stats['folders'].append(fs)
                    try:
                        require(mail.select(raw, readonly=True))  # EXAMINE, never SELECT writable
                        validity_raw = mail.response('UIDVALIDITY')[1]
                        if not validity_raw or not validity_raw[0]:
                            raise RuntimeError('No UIDVALIDITY received.')
                        validity = int(validity_raw[0])
                        fs['uidvalidity'] = validity
                        search = require(mail.uid('SEARCH', None, 'ALL'))
                        uids = sorted({uid for block in search if isinstance(block, bytes) for uid in block.split()}, key=int)
                        fs['total_uids'] = len(uids)
                        if args.limit:
                            uids = uids[-args.limit:]
                        fs['selected_uids'] = len(uids)
                        print(f'[{name}] {len(uids)} of {fs["total_uids"]} messages', flush=True)
                        for i, uid in enumerate(uids, 1):
                            try:
                                rec = read_record(mail, uid, name, validity, args)
                                if rec is None:
                                    fs['deleted_skipped'] += 1
                                    if i % 25 == 0 or i == len(uids):
                                        fp.flush()
                                        print(f'  {i}/{len(uids)} processed', flush=True)
                                    continue
                                fp.write(json.dumps(rec, ensure_ascii=True) + '\n')
                                written += 1
                                fs['exported'] += 1
                                if rec['message_id'].strip():
                                    message_ids.add(rec['message_id'].strip())
                                else:
                                    missing_ids += 1
                                bodies[rec['body_status']] += 1
                                if rec['body_status'] == 'error':
                                    fs['errors'] += 1
                                    stats['errors'].append({'folder': name, 'uid': int(uid), 'error': rec['body_error']})
                                for a in rec['from']:
                                    senders[a['email'].casefold()] += 1
                            except imaplib.IMAP4.abort:
                                raise
                            except (RuntimeError, imaplib.IMAP4.error, ValueError, UnicodeError, LookupError, TypeError, IndexError, AttributeError, RecursionError) as exc:
                                fs['errors'] += 1
                                stats['errors'].append({'folder': name, 'uid': int(uid), 'error': str(exc)})
                            if i % 25 == 0 or i == len(uids):
                                fp.flush()
                                print(f'  {i}/{len(uids)} processed', flush=True)
                    except (RuntimeError, imaplib.IMAP4.error, ValueError) as exc:
                        if isinstance(exc, imaplib.IMAP4.abort):
                            raise
                        fs['errors'] += 1
                        stats['errors'].append({'folder': name, 'error': str(exc)})
                stats['scan_finished'] = True
        except (KeyboardInterrupt, OSError, imaplib.IMAP4.abort) as exc:
            stats['errors'].append({'error': f'Scan interrupted: {exc}'})
        finally:
            stats.update(scan_successful=stats['scan_finished'] and not stats['errors'], exported_records=written, distinct_message_ids=len(message_ids), missing_message_ids=missing_ids,
                         repeated_message_id_records=written - missing_ids - len(message_ids), body_status_counts=dict(bodies),
                         top_senders=senders.most_common(25), finished_utc=dt.datetime.now(dt.timezone.utc).isoformat())
            summary = out / 'summary.json'
            with private_open(summary) as fp:
                json.dump(stats, fp, indent=2, ensure_ascii=True)
    print(f'Exported {written} records. Body status: {dict(bodies)}')
    print(f'Errors: {len(stats["errors"])}. Scan finished: {stats["scan_finished"]}. Successful: {stats["scan_successful"]}')
    print('Local files:', out.resolve())
    print('No emails modified. Review files before uploading; they contain private correspondence.')
    return 0 if stats['scan_finished'] and not stats['errors'] else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (RuntimeError, imaplib.IMAP4.error, OSError, ValueError, KeyboardInterrupt) as exc:
        print(f'Scan stopped: {exc}', file=sys.stderr)
        sys.exit(1)
