#!/usr/bin/env python3
"""Test a green IMAP flag on one explicitly designated GMX test email."""
import imaplib
import ssl
import sys
from email import policy
from email.parser import BytesParser
from getpass import getpass

HOST = 'imap.gmx.net'
SUBJECT = 'IMAP-FLAG-TEST'
GREEN = {b'\\FLAGGED', b'$MAILFLAGBIT0', b'$MAILFLAGBIT1'}
COLOR_FLAGS = GREEN | {b'$MAILFLAGBIT2'}


def require(result):
    status, data = result
    if status != 'OK':
        raise RuntimeError(f'IMAP {status}: {data}')
    return data


def get_flags(mail, uid):
    data = require(mail.uid('FETCH', uid, '(FLAGS)'))
    for item in data:
        if isinstance(item, bytes) and b'FLAGS (' in item.upper():
            return {f.upper() for f in imaplib.ParseFlags(item)}
    raise RuntimeError('No flags returned for test email.')


def select(mail, readonly):
    require(mail.select('INBOX', readonly=readonly))
    data = mail.response('UIDVALIDITY')[1]
    if not data or data[0] is None:
        raise RuntimeError('Server did not return UIDVALIDITY.')
    return data[0]


def find_test(mail):
    data = require(mail.uid('SEARCH', None, 'HEADER', 'Subject', f'"{SUBJECT}"'))
    matches = []
    for uid in (data[0] or b'').split():
        headers = require(mail.uid('FETCH', uid, '(BODY.PEEK[HEADER.FIELDS (SUBJECT)])'))
        for item in headers:
            if isinstance(item, tuple):
                msg = BytesParser(policy=policy.default).parsebytes(item[1])
                if str(msg.get('Subject', '')).strip() == SUBJECT:
                    matches.append(uid)
                    break
    if len(matches) != 1:
        raise RuntimeError(f'Expected exactly one test email in INBOX, found {len(matches)}. No changes made.')
    return matches[0]


def connect(user, password):
    mail = imaplib.IMAP4_SSL(HOST, 993, ssl_context=ssl.create_default_context(), timeout=20)
    try:
        require(mail.login(user, password))
    except Exception:
        mail.shutdown()
        raise
    return mail


def main():
    user = input('GMX email address: ').strip()
    password = getpass('GMX password / app password (hidden): ')
    with connect(user, password) as mail:
        validity = select(mail, readonly=False)
        permanent = mail.response('PERMANENTFLAGS')[1]
        print('PERMANENTFLAGS:', permanent)
        uid = find_test(mail)
        before = get_flags(mail, uid)
        print('Test email UID:', uid.decode())
        print('Before:', sorted(before))
        if before & COLOR_FLAGS or b'\\DELETED' in before:
            raise RuntimeError('Test email is already flagged, has colour keywords, or is deleted. Clear its flag in Apple Mail or use a fresh test email.')
        if input('Set GREEN on this one test email? [y/N]: ').strip().lower() != 'y':
            print('Cancelled. No changes made.')
            return
        if get_flags(mail, uid) & (COLOR_FLAGS | {b'\\DELETED'}):
            raise RuntimeError('Test email changed during confirmation. No changes made.')
        require(mail.uid('STORE', uid, '+FLAGS.SILENT', r'(\Flagged $MailFlagBit0 $MailFlagBit1)'))
        print('After STORE:', sorted(get_flags(mail, uid)))
    with connect(user, password) as mail:
        if select(mail, readonly=True) != validity:
            raise RuntimeError('UIDVALIDITY changed; cannot verify the same UID safely.')
        after = get_flags(mail, uid)
        print('After reconnect:', sorted(after))
        if after & COLOR_FLAGS == GREEN:
            print('PASS: GMX persisted the green flag. Check Apple Mail.')
        else:
            print('FAIL: GMX did not preserve the expected colour flags. Check Apple Mail and remove any test flag manually.')


if __name__ == '__main__':
    try:
        main()
    except (RuntimeError, imaplib.IMAP4.error, OSError) as exc:
        print(f'Test stopped: {exc}', file=sys.stderr)
        sys.exit(1)
