"""Offline regression tests. Run with python3 -m unittest -v test_gmx_mailbox_scan."""
import contextlib
import io
import json
import stat
import tempfile
import unittest
from email.message import EmailMessage
from email import policy
from email.parser import BytesParser
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import imaplib
import gmx_mailbox_scan as scanner


def example():
    m = EmailMessage()
    m['From'] = 'Agent <agent@example.com>'
    m['To'] = 'buyer@example.net'
    m['Subject'] = 'Exposé – München'
    m['Message-ID'] = '<example@example.com>'
    m.set_content('Wohnung in München.')
    m.add_alternative('<html><body><a href="https://example.com/listing/42?a=1&amp;b=2">Exposé</a><script>hidden</script></body></html>', subtype='html')
    m.add_attachment(b'PDF sample', maintype='application', subtype='pdf', filename='expose.pdf')
    return m.as_bytes(policy=policy.SMTP)


class FakeIMAP:
    def __init__(self, fail=None):
        self.fail = fail
        self.commands = []
        self.raw = example()
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def login(self, user, password): return 'OK', [b'logged in']
    def list(self):
        return 'OK', [b'(\\HasNoChildren) "/" INBOX', b'(\\Sent) "/" "Gesendet"', b'(\\Junk) "/" Spam', b'() "/" "Entw&APw-rfe"', (b'() "/" {11}', b'House & Co.'), b'']
    def select(self, folder, readonly=False):
        assert readonly, 'Must use EXAMINE'
        self.commands.append(('EXAMINE', folder))
        return 'OK', [b'2']
    def response(self, name): return name, [b'123']
    def uid(self, command, *args):
        self.commands.append((command, *args))
        if command == 'SEARCH': return 'OK', [b'1 2', b'2']
        assert command == 'FETCH' and 'BODY.PEEK[' in args[1]
        uid, query = args
        if self.fail == 'abort' and uid == b'2': raise imaplib.IMAP4.abort('connection lost')
        if self.fail == 'message' and uid == b'1': return 'NO', [b'message gone']
        header = self.raw.split(b'\r\n\r\n', 1)[0] + b'\r\n\r\n'
        data = header if '[HEADER]' in query else self.raw
        section = b'HEADER' if '[HEADER]' in query else b''
        prefix = b'1 (BODY[' + section + b'] {' + str(len(data)).encode() + b'}'
        trailer = b' UID ' + uid + b' flags (\\Flagged $MailFlagBit0 $MailFlagBit1) RFC822.SIZE ' + str(len(self.raw)).encode() + b' INTERNALDATE "13-Dec-2026 12:00:00 +0100")'
        return 'OK', [(prefix, data), trailer]


class ScannerTests(unittest.TestCase):
    def test_folder_names(self):
        f = scanner.folders(FakeIMAP())
        self.assertIn(('Entwürfe', b'"Entw&APw-rfe"', True), f)
        self.assertIn(('House & Co.', b'"House & Co."', False), f)
        self.assertEqual(scanner.decode_folder(b'A&-B'), 'A&B')
    def test_body_and_alternative_url(self):
        m = BytesParser(policy=policy.default).parsebytes(example())
        body, truncated, attachments, urls = scanner.extract_body(m, 1000)
        self.assertIn('München', body)
        self.assertFalse(truncated)
        self.assertEqual(attachments[0]['filename'], 'expose.pdf')
        self.assertIn('https://example.com/listing/42?a=1&b=2', urls)
    def test_truncation_retains_url(self):
        m = BytesParser(policy=policy.default).parsebytes(example())
        body, truncated, _, urls = scanner.extract_body(m, 4)
        self.assertEqual(len(body), 4)
        self.assertTrue(truncated)
        self.assertTrue(urls)
    def test_record_and_flags_after_literal(self):
        r = scanner.read_record(FakeIMAP(), b'1', 'INBOX', 123, SimpleNamespace(headers_only=False, max_message_mib=15, max_body_chars=1000))
        self.assertEqual(r['uid'], 1)
        self.assertIn('\\Flagged', r['flags'])
        self.assertEqual(r['body_status'], 'complete')
    def test_size_limit(self):
        fake = FakeIMAP()
        r = scanner.read_record(fake, b'1', 'INBOX', 123, SimpleNamespace(headers_only=False, max_message_mib=0, max_body_chars=1000))
        self.assertEqual(r['body_status'], 'skipped_size_limit')
        self.assertEqual(len(fake.commands), 1)
    def test_headers_only(self):
        fake = FakeIMAP()
        r = scanner.read_record(fake, b'1', 'INBOX', 123, SimpleNamespace(headers_only=True, max_message_mib=15, max_body_chars=1000))
        self.assertEqual(r['body_status'], 'headers_only')
        self.assertEqual(len(fake.commands), 1)
    def run_scan(self, fail=None, extra=()):
        with tempfile.TemporaryDirectory() as root:
            out = Path(root) / 'scan'
            fake = FakeIMAP(fail)
            with (patch.object(scanner.imaplib, 'IMAP4_SSL', return_value=fake),
                  patch.object(scanner, 'getpass', return_value='test-only'),
                  patch('builtins.input', return_value='scanner@example.test') as prompt,
                  patch('sys.argv', ['scan', '--folder', 'INBOX', '--output', str(out), *extra]),
                  contextlib.redirect_stdout(io.StringIO())):
                rc = scanner.main()
            if '--user' in extra:
                prompt.assert_not_called()
            else:
                prompt.assert_called_once()
            summary = json.loads((out/'summary.json').read_text())
            rows = [json.loads(s) for s in (out/'emails.jsonl').read_text().splitlines()]
            for path in (out/'summary.json', out/'emails.jsonl'):
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o700)
            return rc, summary, rows
    def test_full_scan(self):
        rc, summary, rows = self.run_scan()
        self.assertEqual(rc, 0)
        self.assertEqual(summary['account'], 'scanner@example.test')
        self.assertTrue(summary['scan_successful'])
        self.assertEqual(len(rows), 2)
        self.assertEqual(summary['repeated_message_id_records'], 1)
    def test_limit(self):
        rc, summary, rows = self.run_scan(extra=('--limit', '1'))
        self.assertEqual([r['uid'] for r in rows], [2])
    def test_explicit_user_bypasses_the_account_prompt(self):
        rc, summary, _ = self.run_scan(extra=('--user', 'explicit@example.test'))
        self.assertEqual(rc, 0)
        self.assertEqual(summary['account'], 'explicit@example.test')
    def test_message_error_continues(self):
        rc, summary, rows = self.run_scan('message')
        self.assertEqual(rc, 1)
        self.assertTrue(summary['scan_finished'])
        self.assertFalse(summary['scan_successful'])
        self.assertEqual([r['uid'] for r in rows], [2])
    def test_interruption_preserves_export(self):
        rc, summary, rows = self.run_scan('abort')
        self.assertEqual(rc, 1)
        self.assertFalse(summary['scan_finished'])
        self.assertEqual([r['uid'] for r in rows], [1])

if __name__ == '__main__': unittest.main()
