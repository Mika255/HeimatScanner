import hashlib
import json
import tempfile
import unittest
from email.message import EmailMessage
from pathlib import Path
from candidate_extractor import build, extract, read_records, safe_cell, url_id, main, date_of, labeled
from gmx_mailbox_scan import extract_body
from unittest.mock import patch


def email(uid=1, sender='myscout@immobilienscout24.de', subject='', body='', urls=(), flags=()):
    return dict(folder='INBOX',uidvalidity=1,uid=uid,subject=subject,body=body,urls=list(urls),from_ignored=None,flags=list(flags),date='Fri, 06 Nov 2026 10:00:00 +0000', **{'from':[{'email':sender,'name':''}]})


def immowelt_alert(body, subject='1 neues Angebot', uid=1):
    return email(uid, sender='angebot@suchen.immowelt.de', subject=subject, body=body)


class ExtractorTests(unittest.TestCase):
    def test_is24_alert_ignores_search_budget(self):
        r=email(body='Ihre Suche bis 1.400.000 €\nTitel: Wohnung\nLink: https://push.search.is24.de/email/expose/123456789?token=private\nAdresse: München\nKaufpreis: 790.000 €\nWohnfläche: 89,55 m²\nZimmer: 3\nAlle Angebote ansehen')
        a,status=extract(r);self.assertEqual(status,'parsed');self.assertEqual(a[0]['price_eur'],790000);self.assertEqual(a[0]['area_m2'],89.55);self.assertEqual(a[0]['external_ids'],['is24:123456789'])
    def test_short_is24_url(self):
        self.assertEqual(url_id('https://www.immobilienscout24.de/123456789?secret=1'),'is24:123456789')
        self.assertIsNone(url_id('https://immobilienscout24.de.evil.test/expose/123456789'))
    def test_multiple_immowelt(self):
        r=email(sender='angebot@suchen.immowelt.de',subject='2 alternative Angebote',body='1.193.900 € 8.500 €/m²\nHaus A\n4 Zimmer . 140,46 m²\nMünchen (80999)\nMehr Informationen\n970.000 € 8.094 €/m²\nHaus B\n4 Zimmer . 119,84 m²\nMünchen (80999)\nMehr Informationen')
        a,status=extract(r);self.assertEqual(status,'parsed');self.assertEqual([o['price_eur'] for o in a],[1193900,970000]);self.assertEqual(a[1]['title'],'Haus B')
    def test_immowelt_price_reduction_without_listing_button(self):
        body = (
            'Der Preis wurde um 40.000 € gesenkt!\n'
            'https://click.by.immowelt.de/?qs=synthetic\n'
            '650.000 €\n690.000 € ↘ 6%\nHelle Wohnung am Park...\n'
            '3,5 Zimmer · 89,4 m²\nWestend,\nBeispielstadt\n(12345)\n'
            'Weitere Immobilien ansehen\n750.000 €\n'
        )
        observations, status = extract(immowelt_alert(body, 'Preissenkung für deine Immobilie'))
        self.assertEqual(status, 'parsed')
        (card,) = observations
        self.assertEqual(card['title'], 'Helle Wohnung am Park...')
        self.assertEqual(card['location'], 'Westend, Beispielstadt (12345)')
        self.assertEqual(card['price_eur'], 650000)
        self.assertEqual(card['area_m2'], 89.4)
        self.assertEqual(card['rooms'], 3.5)
        self.assertEqual(card['price_observations'], [
            {'role': 'advertised', 'eur': 650000},
            {'role': 'previous', 'eur': 690000},
        ])
        self.assertEqual(card['external_ids'], [])

    def test_immowelt_unbounded_reduction_requires_unambiguous_card_evidence(self):
        body = '650.000 €\n690.000 € ↘ 6%\nHelle Wohnung\n3 Zimmer · 89 m²\nBeispielstadt (12345)'
        for variant in (
            body.replace(' (12345)', ''),
            body.replace('Beispielstadt (12345)', 'Weitere Angebote\nKontakt\nBeispielstadt (12345)'),
            body.replace('690.000', '650.000'),
            body.replace('690.000 € ↘ 6%', '↘'),
            f'{body}\n{body}',
            f'{body}\nab 550.000 €\nProjektwohnung\n2 bis 4 Zimmer\nBeispielstadt (34567)',
            f'{body}\n2 Zimmer · 60 m²\nBeispielstadt (34567)',
            f'{body}\n750.000 €\nZweite Wohnung 2 Zimmer · 78 m²\nMusterstadt (54321)',
        ):
            with self.subTest(variant=variant):
                self.assertEqual(extract(immowelt_alert(variant, 'Preissenkung für deine Immobilie')),
                                 ([], 'review_partial_alert'))
        self.assertEqual(extract(immowelt_alert(body)), ([], 'review_partial_alert'))

    def test_immowelt_card_with_no_postcode_and_currency_in_title(self):
        for separator in (' ', '\n'):
            with self.subTest(separator=separator):
                body = ('690.000 €\n8.000 €/m²\nWohnungsangebot\n'
                        '+++ 2,00 % Provision +++ Wohnung am Park...\n'
                        f'3 Zimmer · 86 m²\nNeu-Westend,{separator}Beispielstadt\nMehr Informationen\n'
                        '700.000 € ↘ 2%\n')
                observations, status = extract(immowelt_alert(body))
                self.assertEqual(status, 'parsed')
                (card,) = observations
                self.assertEqual(card['title'], '+++ 2,00 % Provision +++ Wohnung am Park...')
                self.assertEqual(card['location'], 'Neu-Westend, Beispielstadt')
                self.assertEqual(card['price_observations'], [{'role': 'advertised', 'eur': 690000}])

    def test_immowelt_partial_alert_does_not_assign_a_starting_price(self):
        for prefix in ('ab ', 'ab\n'):
            with self.subTest(prefix=prefix):
                body = (f'{prefix}600.000 €\nNeubauwohnungen\n3 Zimmer · 63 m²\nBeispielstadt (12345)\n'
                        'Mehr Informationen\n'
                        '690.000 €\nBalkonwohnung\n3 Zimmer · 86 m²\nBeispielstadt (12345)\nMehr Informationen')
                observations, status = extract(immowelt_alert(body, '2 neue Angebote'))
                self.assertEqual(status, 'review_partial_alert')
                (card,) = observations
                self.assertEqual((card['title'], card['price_eur']), ('Balkonwohnung', 690000))

    def test_immowelt_html_button_and_inline_card_fields(self):
        for separator in (' ', '</p><p>'):
            with self.subTest(separator=separator):
                message = EmailMessage()
                message.set_content(
                    f'<p>650.000 €</p><p>Helle Wohnung 3 Zimmer · 89 m² Beispielstadt (12345){separator}'
                    '<a href="https://click.by.immowelt.de/?qs=synthetic">Mehr Informationen</a></p>',
                    subtype='html',
                )
                body, _, _, urls = extract_body(message, 5000)
                alert = immowelt_alert(body)
                alert['urls'] = urls
                observations, status = extract(alert)
                self.assertEqual(status, 'parsed')
                (card,) = observations
                self.assertEqual((card['title'], card['location'], card['rooms'], card['area_m2']),
                                 ('Helle Wohnung', 'Beispielstadt (12345)', 3, 89))

    def test_immowelt_previous_price_with_split_arrow_or_descriptive_discount(self):
        for previous in ('690.000 €\n↘ 6 % günstiger', '690.000 € ↘ −6 %'):
            with self.subTest(previous=previous):
                body = (f'650.000 €\n{previous}\nHelle Wohnung\n'
                        '3 Zimmer · 89 m²\nBeispielstadt (12345)\n[Mehr Informationen](https://example.test/)')
                observations, status = extract(immowelt_alert(body))
                self.assertEqual(status, 'parsed')
                (card,) = observations
                self.assertEqual(card['price_eur'], 650000)
                self.assertEqual(card['price_observations'], [
                    {'role': 'advertised', 'eur': 650000},
                    {'role': 'previous', 'eur': 690000},
                ])

    def test_immowelt_repeated_cards_form_one_advisory_group(self):
        body = ('690.000 €\nHelle Wohnung mit Dachterrasse am Park...\n'
                '3 Zimmer · 86 m²\nBeispielstadt (12345)\nMehr Informationen')
        records = [immowelt_alert(body.replace('690.000', price), uid=i)
                   for i, price in enumerate(('690.000', '660.000', '650.000'), 1)]
        records.append(immowelt_alert(body.replace('12345', '54321'), uid=4))
        candidates, _, suggestions, _, summary = build(records)
        self.assertEqual(summary['unresolved_groups'], 4)
        self.assertEqual([c['email_count'] for c in candidates], [1, 1, 1, 1])
        matching = sorted(c['candidate_id'] for c in candidates if c['location'].endswith('(12345)'))
        self.assertEqual([s for s in suggestions if s['reason'] == 'immowelt_same_card_details'],
                         [{'reason': 'immowelt_same_card_details', 'candidate_ids': matching}])
        self.assertFalse(any(set(s['candidate_ids']) < set(matching) for s in suggestions))
        self.assertEqual(build(records), build(records[::-1]))

    def test_immowelt_short_title_with_matching_card_details(self):
        body = '690.000 €\nHaus mit Garten\n4 Zimmer · 110 m²\nBeispielstadt (12345)\nMehr Informationen'
        candidates, _, suggestions, _, summary = build([immowelt_alert(body), immowelt_alert(body, uid=2)])
        self.assertEqual(summary['unresolved_groups'], 2)
        self.assertEqual(suggestions, [{
            'reason': 'immowelt_same_card_details',
            'candidate_ids': [candidate['candidate_id'] for candidate in candidates],
        }])
    def test_thinkimmo_two_cards_and_private_links(self):
        a='a'*32;b='b'*32
        body=f'[ First property ](https://thinkimmo.com/details/{a}?e=secret)\n80639 München\nPreis: 799.000 €\nPreis zuvor: 799.000 €\nPreis jetzt: 780.000 €\nFläche: 89m²\nZimmer: 3\n [[is24] is24](https://api.thinkimmo.com/redirect?q=x) [Interessant](https://thinkimmo.com/details/{a}?favorite=true)\n[ Second property ](https://thinkimmo.com/details/{b}?e=secret)\n80636 München\nPreis: 500.000 €\nFläche: 80m²\nZimmer: 3'
        urls=[f'https://api.thinkimmo.com/redirect?q=https%3A%2F%2Fwww.immobilienscout24.de%2Fexpose%2F123456789&id={a}']
        o,status=extract(email(sender='suchauftrag@thinkimmo.com',subject='2 neue Immobilie/n für Deinen Suchauftrag',body=body,urls=urls));self.assertEqual(status,'parsed');self.assertEqual(len(o),2);self.assertEqual(o[0]['title'],'First property');self.assertIn('is24:123456789',o[0]['external_ids']);self.assertNotIn('is24:123456789',o[1]['external_ids']);self.assertIn({'role':'reduced','eur':780000},o[0]['price_observations']);self.assertEqual(o[0]['price_eur'],780000);self.assertNotIn('secret',json.dumps(o))
    def test_merge_shared_id_preserves_flags(self):
        r=[email(i,subject='(Objekt 123456789)',flags=['\\Flagged'] if i==1 else []) for i in [1,2]]
        c,_,_,_,s=build(r);self.assertEqual(len(c),1);self.assertEqual(c[0]['email_count'],2);self.assertIn('\\Flagged',c[0]['observations'][0]['flags']+c[0]['observations'][1]['flags'])
    def test_address_subject_suggestion_only(self):
        r=[email(i,sender='agent@lhomes.de',subject='Re: Musterstraße 27, Beispielstadt.') for i in [1,2]]
        c,_,s,_,_=build(r);self.assertEqual(len(c),2);self.assertEqual(len(s),1)
    def test_broker_namespace(self):
        r=[email(1,sender='a@planethome.de',subject='Objekt-ID: 746761'),email(2,sender='a@planethome.com',subject='Objekt-ID: 746761'),email(3,sender='a@goldenhome.de',subject='Objekt ID 746761')]
        c,_,_,_,_=build(r);self.assertEqual(len(c),2)
    def test_conflicting_ids(self):
        r=email(subject='(Objekt 123456789)',urls=['https://www.immobilienscout24.de/expose/987654321'])
        a,s=extract(r);self.assertFalse(a);self.assertEqual(s,'review_conflicting_ids')
    def test_security_email_excluded(self):
        o,s=extract(email(subject='Passwort zurücksetzen',urls=['https://www.immobilienscout24.de/expose/123456789']));self.assertFalse(o);self.assertEqual(s,'excluded_template')
    def test_csv_formula(self):
        self.assertEqual(safe_cell(' =1+1'),"' =1+1");self.assertEqual(safe_cell(123),123)
    def test_duplicate_identity_rejected(self):
        with self.assertRaises(ValueError):build([email(),email()])
    def test_cli_preserves_input(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'emails.jsonl';p.write_text(json.dumps(email(subject='(Objekt 123456789)'))+'\n');h=hashlib.sha256(p.read_bytes()).digest()
            out=Path(d)/'out'
            with patch('sys.argv',['candidate_extractor.py','--input',str(p),'--output-dir',str(out)]):self.assertEqual(main(),0)
            self.assertEqual(hashlib.sha256(p.read_bytes()).digest(),h);self.assertEqual(len(list(out.glob('*/summary.json'))),1)
    def test_invalid_input(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'bad.jsonl';p.write_text('{bad}')
            with self.assertRaises(ValueError):read_records(p)

    def test_conflicting_bridge_order_independent(self):
        a='a'*32
        def bridge(uid, ident):
            return email(uid,sender='suchauftrag@thinkimmo.com',subject='Suchauftrag',body=f'[ Property A ](https://thinkimmo.com/details/{a})\nMünchen\nPreis: 500.000 €',urls=[f'https://api.thinkimmo.com/redirect?q=https%3A%2F%2Fwww.immobilienscout24.de%2Fexpose%2F{ident}&id={a}'])
        rows=[bridge(1,'123456789'),bridge(2,'987654321'),email(3,subject='(Objekt 123456789)'),email(4,subject='(Objekt 987654321)')]
        a1,_,_,conflicts,summary=build(rows)
        a2,_,_,conflicts2,_=build(list(reversed(rows)))
        self.assertEqual(a1,a2);self.assertEqual(conflicts,conflicts2)
        self.assertEqual(len(conflicts),2);self.assertEqual(len(a1),4)
        self.assertEqual(summary['explicit_id_groups'],2)
    def test_same_id_valid_bridge_merges(self):
        h='b'*32
        b=email(1,sender='suchauftrag@thinkimmo.com',subject='Suchauftrag',body=f'[ Property ](https://thinkimmo.com/details/{h})\nMünchen',urls=[f'https://api.thinkimmo.com/redirect?q=https%3A%2F%2Fwww.immobilienscout24.de%2Fexpose%2F123456789&id={h.upper()}'])
        c,_,_,conflicts,_=build([b,email(2,subject='(Objekt 123456789)')]);self.assertEqual(len(c),1);self.assertFalse(conflicts)
    def test_uid_string_normalization(self):
        a=email();b=email();b['uid']='1';b['uidvalidity']='1'
        with self.assertRaises(ValueError):build([a,b])
    def test_invalid_uid_and_urls(self):
        for k,v in [('uid',True),('uid',0),('uid',2**32),('urls','not a list'),('from',[None])]:
            with self.subTest(k=k,v=v):
                r=email();r[k]=v
                with self.assertRaises(ValueError):build([r])
    def test_null_subject(self):
        r=email();r['subject']=None;self.assertEqual(build([r])[-1]['input_emails'],1)
    def test_scanner_records_without_message_bodies(self):
        records = [
            email(1, subject='(Objekt 123456789)'),
            email(2, sender='other@example.test', subject='Anfrage'),
        ]
        for record in records:
            record.update(body=None, urls=None, body_status='skipped_size_limit')
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'emails.jsonl'
            source.write_text(''.join(json.dumps(record) + '\n' for record in records), encoding='utf-8')
            candidates, reviews, _, _, summary = build(read_records(source))
        self.assertEqual(summary['input_emails'], 2)
        self.assertEqual(candidates[0]['external_ids'], ['is24:123456789'])
        self.assertEqual([review['reason'] for review in reviews], ['review_unrecognized'])
    def test_internal_date_fallback(self):
        r=email();r['date']=None;r['internal_date']='06-Nov-2026 10:06:02 +0000';self.assertEqual(date_of(r),'2026-11-06T10:06:02+00:00')
    def test_non_web_url_rejected(self):
        self.assertIsNone(url_id('ftp://www.immobilienscout24.de/expose/123456789'))
        self.assertIsNone(url_id('https://user:password@www.immobilienscout24.de/expose/123456789'))
    def test_incomplete_number_not_accepted(self):
        self.assertIsNone(labeled('Preis: 790.00 €','Preis'))
        self.assertEqual(labeled('Preis: 790.000 €','Preis'),790000)

if __name__=='__main__':unittest.main()
