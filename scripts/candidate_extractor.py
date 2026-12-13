#!/usr/bin/env python3
"""Extract HeimatScanner candidates offline from an existing mailbox export."""
import argparse, csv, hashlib, html, json, os, re, sys, unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

if __package__:
    from .correspondence import build_correspondence
else:
    from correspondence import build_correspondence

ROOT = Path(__file__).resolve().parent.parent
VERSION = '0.3'
NUM = r'\d+(?:\.\d{3})*(?:,\d+)?'
URL = re.compile(r'https?://[^\s<>\[\]"\)]+', re.I)
IMMOWELT_PRICE = re.compile(rf'({NUM})\s*€(?:\s+{NUM}\s*€/m²)?', re.I)
IMMOWELT_PRICE_PER_AREA = re.compile(rf'{NUM}\s*€/m²', re.I)
IMMOWELT_PREVIOUS_PRICE = re.compile(rf'({NUM})[^\S\n]*€([^\S\n]*\n)?[^\S\n]*[↘↓]')
IMMOWELT_REDUCTION_MARKER = re.compile(r'[↘↓]')
IMMOWELT_FACTS = re.compile(rf'(?<![\w.,])({NUM})\s*Zimmer\s*[.·•]\s*({NUM})\s*m²(?=\s|[.·•]|$)', re.I)
IMMOWELT_EXTRA_AREA = re.compile(rf'^(?:\s*[.·•]\s*{NUM}\s*m²)+', re.I)
# The scanner may leave [] after removing an HTML anchor's URL.
IMMOWELT_CARD_END = re.compile(
    r'(?:^[^\S\n]*(?:\*\*|__)?(?:Mehr Informationen|\[Mehr Informationen\]\(\))'
    r'(?:\*\*|__)?(?:[^\S\n]*\[\])?|[^\S\n]+Mehr Informationen[^\S\n]+\[\])[^\S\n]*$',
    re.I | re.M,
)
IMMOWELT_ROOM_LINE = re.compile(rf'{NUM}\s*(?:(?:bis|[-–])\s*{NUM}\s*)?Zimmer(?=\s|[.·•]|$)', re.I)
IMMOWELT_STARTING_PRICE = re.compile(rf'ab(?:\s+{NUM}\s*€(?:\s+{NUM}\s*€/m²)?)?', re.I)
LOCATION_NAME = r"[^\W\d_]+(?:[ .’'-][^\W\d_]+)*"
IMMOWELT_POSTAL_LOCATION = re.compile(rf'(?:{LOCATION_NAME},\s+)?{LOCATION_NAME}\s+\(\d{{5}}\)(?=\n|$)')
IMMOWELT_DISTRICT_AND_CITY = re.compile(rf'{LOCATION_NAME},\s+{LOCATION_NAME}')
POSTCODE = re.compile(r'\(\d{5}\)$')

def norm(s):
    return ' '.join(re.findall(r'\w+', unicodedata.normalize('NFKC', s).casefold()))
def clean(s):
    return ' '.join(html.unescape(s).split()).strip(' *[]')
def number(s):
    return float(s.replace('.','').replace(',','.'))
def first(pattern, s):
    m = re.search(pattern,s,re.I|re.M)
    return clean(m.group(1)) if m else None
def labeled(s, names, unit=''):
    m=re.search(r'^[ \t]*(?:'+names+r')[ \t]*:[ \t]*('+NUM+r')(?![\d.,])[ \t]*'+unit,s,re.I|re.M)
    return number(m[1]) if m else None

def host_is(host, domain):
    return host == domain or host.endswith('.'+domain)
def url_id(u):
    try:
        p=urlsplit(html.unescape(u)); h=(p.hostname or '').lower(); path=p.path
        if p.scheme.lower() not in ('http','https') or p.username or p.password:return None
    except ValueError: return None
    if host_is(h,'immobilienscout24.de') or host_is(h,'is24.de'):
        m=re.fullmatch(r'/(?:(?:email/)?expose/)?(\d{6,12})/?',path,re.I)
        if m:return 'is24:'+m[1]
    if host_is(h,'immowelt.de'):
        m=re.fullmatch(r'/expose/([a-z0-9-]{5,40})/?',path,re.I)
        if m:return 'immowelt:'+m[1].lower()
    if host_is(h,'thinkimmo.com'):
        m=re.fullmatch(r'/details/([a-f0-9]{32})/?',path,re.I)
        if m:return 'thinkimmo:'+m[1].lower()
    if host_is(h,'engelvoelkers.com'):
        m=re.fullmatch(r'/(?:[a-z]{2}/){0,2}exposes/([a-f0-9-]{36})/?',path,re.I)
        if m:return 'engelvoelkers:'+m[1].lower()
    return None

def source(r):
    addrs=[a.get('email','').lower() for a in r.get('from',[]) if isinstance(a,dict)]
    # onOffice confirmation uses sender display name as broker identity
    if any(a.endswith('@onoffice.de') for a in addrs):
        names=[a.get('name','').lower() for a in r.get('from',[]) if isinstance(a,dict)]
        addrs += [n for n in names if re.fullmatch(r'[^\s@]+@[^\s@]+',n)]
    domains=[a.rsplit('@',1)[-1] for a in addrs if '@' in a]
    for key,ds in [('is24',['immobilienscout24.de']),('immowelt',['immowelt.de']),('thinkimmo',['thinkimmo.com']),('planethome',['planethome.de','planethome.com']),('engelvoelkers',['engelvoelkers.com'])]:
        if any(host_is(d,x) for d in domains for x in ds):return key
    return next((d for d in reversed(domains)), 'unknown')

def date_of(r):
    for k in ('date','internal_date'):
        try:
            d=parsedate_to_datetime(r.get(k,''));return d.astimezone(timezone.utc).isoformat() if d.tzinfo else d.replace(tzinfo=timezone.utc).isoformat()
        except (TypeError,ValueError,OverflowError):
            try:
                return datetime.strptime(r.get(k,''),'%d-%b-%Y %H:%M:%S %z').astimezone(timezone.utc).isoformat()
            except (TypeError,ValueError,OverflowError):pass
    return None

def obs(r,src,rule,ids=(),title=None,location=None,price=None,area=None,rooms=None,prices=None,kind='listing'):
    title=clean(URL.sub('',title)) if title else None; location=clean(URL.sub('',location)) if location else None
    return dict(email_key=[r['folder'],int(r['uidvalidity']),int(r['uid'])],date=date_of(r),source=src,rule=rule,external_ids=sorted(set(ids)),title=title,location=location,price_eur=price,area_m2=area,rooms=rooms,price_observations=prices or ([{'role':'advertised','eur':price}] if price is not None else []),kind=kind,flags=r.get('flags',[]))


def immowelt_cards(block, *, allow_location_without_postcode=False):
    lines = [text for line in block.splitlines() if (text := clean(line))]
    if any(IMMOWELT_STARTING_PRICE.fullmatch(line) for line in lines):
        return []
    cards = []
    next_price_index = 0
    find_facts = IMMOWELT_FACTS.search if allow_location_without_postcode else IMMOWELT_FACTS.match
    for i, line in enumerate(lines[:-1]):
        amount = IMMOWELT_PRICE.fullmatch(line)
        if not amount or i < next_price_index:
            continue
        price = number(amount[1])
        title_start = i + 1
        if IMMOWELT_PRICE_PER_AREA.fullmatch(lines[title_start]):
            title_start += 1
        previous = IMMOWELT_PREVIOUS_PRICE.match('\n'.join(lines[title_start:title_start + 2]))
        if previous:
            title_start += 2 if previous[2] else 1
            next_price_index = title_start
        elif title_start < len(lines) and IMMOWELT_REDUCTION_MARKER.match(lines[title_start]):
            title_start += 1
        if title_start >= len(lines) or IMMOWELT_PRICE.fullmatch(lines[title_start]):
            continue
        # Some cards have a short bold heading above the displayed title.
        first_fact_index = title_start if allow_location_without_postcode else title_start + 1
        fact_line = next(((j, match) for j in range(first_fact_index, min(title_start + 3, len(lines)))
                          if (match := find_facts(lines[j]))), None)
        if fact_line is None:
            continue
        fact_index, facts = fact_line
        prefix = clean(lines[fact_index][:facts.start()])
        title = prefix or (lines[fact_index - 1] if fact_index > title_start else '')
        if not title or title.startswith('[') or IMMOWELT_PRICE.fullmatch(title):
            continue

        inline_address = IMMOWELT_EXTRA_AREA.sub('', lines[fact_index][facts.end():]).strip()
        address = ([inline_address] if inline_address else []) + lines[fact_index + 1:]
        address_text = '\n'.join(address[:3])
        postal_location = IMMOWELT_POSTAL_LOCATION.match(address_text)
        location = clean(postal_location[0]) if postal_location else None
        if not location and allow_location_without_postcode:
            location = first(r'((?:[^\n]+,\s*)?[^\n]+\s*\(\d{5}\))', address_text)
            if not location and len(address) <= 2 and IMMOWELT_DISTRICT_AND_CITY.fullmatch(address_text):
                location = clean(address_text)

        prices = [{'role': 'advertised', 'eur': price}]
        if previous:
            prices.append({'role': 'previous', 'eur': number(previous[1])})
        cards.append(dict(title=title, location=location, price=price,
                          area=number(facts[2]), rooms=number(facts[1]), prices=prices))
    return cards


def extract_immowelt_alert(record, subject, body):
    if re.search('Neubauprojekt', subject, re.I):
        return [], 'review_development_project'

    blocks = IMMOWELT_CARD_END.split(body)
    if len(blocks) == 1 and re.match(r'^\s*Preissenkung\b', subject, re.I):
        # Some single-card reduction alerts omit the listing button. Require both
        # prices, the room and area line, and the postcode. Other card evidence
        # leaves the email in review even if only one card parsed successfully.
        cards = immowelt_cards(body)
        lines = [text for line in body.splitlines() if (text := clean(line))]
        complete = (len(cards) == 1 and len(cards[0]['prices']) == 2
                    and cards[0]['prices'][1]['eur'] > cards[0]['price']
                    and POSTCODE.search(cards[0]['location'] or '') is not None
                    and sum(bool(IMMOWELT_ROOM_LINE.match(line) or IMMOWELT_FACTS.search(line))
                            for line in lines) == 1)
        if not complete:
            return [], 'review_partial_alert'
    else:
        cards = []
        for block in blocks[:-1]:
            matches = immowelt_cards(block, allow_location_without_postcode=True)
            if len(matches) == 1:
                cards.append(matches[0])
        expected = re.match(r'(\d+)\s', subject)
        complete = (bool(cards) and len(cards) == len(blocks) - 1
                    and (not expected or len(cards) == int(expected[1])))

    observations = [obs(record, 'immowelt', 'immowelt_alert_card', **card) for card in cards]
    return observations, 'parsed' if complete else 'review_partial_alert'


def extract(r):
    s=source(r); sub=html.unescape(r.get('subject') or ''); b=html.unescape(r.get('body','') or '')
    urls = r.get('urls') or ()
    plain=URL.sub('',b); lines=lambda x:[clean(l) for l in x.splitlines() if clean(l)]
    def make(rule,**kw):return obs(r,s,rule,**kw)
    # Exclude clearly non-listing messages before considering URLs.
    if re.search(r'Passwort zurücksetzen|Sicherheitshinweis|secure link|Registrierung|BonitätsCheck|Käufer-News|Webseminar|Newsletter|Immobilien Highlights|Testphase|Immobilienbewertung|Was ist Ihre Immobilie|Maklerbewertung|Versand-Bestätigung|Onlinevortrag|Legen Sie einfach los|Schätzt du deine Immobilie|richtigen Käufer|Bewerte jetzt',sub,re.I):return [],'excluded_template'
    if s=='thinkimmo' and re.search(r'Suchauftrag|Immobilie/n|reduziert',sub,re.I):
        out=[]; cards=list(re.finditer(r'^[ \t]*\[[ \t]*(?!\[)([^\n\[\]]+?)[ \t]*\]\(https?://(?:www\.)?thinkimmo\.com/details/([a-f0-9]{32})\b[^\n]*',b,re.M|re.I))
        redirects=defaultdict(set)
        for u in urls:
            try:
                p=urlsplit(u); q=parse_qs(p.query)
                if p.hostname=='api.thinkimmo.com' and p.path=='/redirect':
                    ident=q.get('id',[''])[0].lower(); target=url_id(q.get('q',[''])[0]);
                    if target and target.split(':')[0] in ('is24','immowelt'):redirects[ident].add(target)
            except ValueError:pass
        for i,m in enumerate(cards):
            block=b[m.end():cards[i+1].start() if i+1<len(cards) else len(b)]; ident=m[2].lower()
            price=labeled(block,'Preis'); new=labeled(block,'Preis jetzt'); old=labeled(block,'Preis zuvor'); prices=[]
            for role,val in [('advertised',price),('previous',old),('reduced',new)]:
                if val is not None:prices.append({'role':role,'eur':val})
            out.append(make('thinkimmo_card',ids=['thinkimmo:'+ident,*redirects[ident]],title=clean(m[1]),location=next(iter(lines(block)),None),price=new if new is not None else price,area=labeled(block,'Fläche'),rooms=labeled(block,'Zimmer'),prices=prices))
        return out, 'parsed' if out else 'review_template'
    if s=='immowelt' and any('angebot@suchen.immowelt.de'==a.get('email','').lower() for a in r.get('from',[])):
        return extract_immowelt_alert(r, sub, plain)
    if s=='is24' and re.search(r'^\s*Titel:',b,re.M):
        out=[]
        for block in re.split(r'(?m)^\s*Titel:\s*',b)[1:]:
            block=re.split(r'Alle Angebote ansehen|Passe deine gespeicherte Suche',block)[0]
            ident=url_id(first(r'^\s*Link:\s*(https?://\S+)',block) or '')
            out.append(make('is24_alert_card',ids=[ident] if ident else [],title=clean(block.splitlines()[0]),location=first(r'^\s*Adresse:\s*([^\n]+)',block),price=labeled(block,'Kaufpreis'),area=labeled(block,'Wohnfläche'),rooms=labeled(block,'Zimmer')))
        return out,'parsed'
    ids={v for u in urls if (v:=url_id(u)) and v.startswith(s+':')}
    title=location=None; price=area=rooms=None; rule=None; prices=None
    if s=='is24':
        ids.update('is24:'+v for v in re.findall(r'(?:Scout-ID\s*:?\s*|\(Objekt\s+)(\d{6,12})',sub+'\n'+b,re.I))
        title=first(r'Informationen zur Immobilie[^\n]*\n[-]+\s*\n([\s\S]+?)\n\s*Scout-ID',b) or first(r'Die Immobilie\s+([^\n]+)',b) or first(r'^## (?!Kontaktdaten)([^\n]+)\n\s*Adresse:',b)
        section=re.split(r'Kontaktdaten des Anbieters',b)[0]; location=first(r'^\s*Adresse:\s*([^\n(]+)',section); price=labeled(section,'Kaufpreis');area=labeled(section,'Wohnfläche');rooms=labeled(section,'Zimmer');rule='is24_correspondence'
    elif s=='immowelt':
        section=re.split(r'Anbieter\s*-{3,}',b)[0]
        ident=first(r'Online-ID:\s*([a-z0-9-]+)',section)
        if ident:ids.add('immowelt:'+ident.lower())
        title=first(r'Objektbezeichnung\s*-+\s*\n([\s\S]+?)\n\s*Objektdaten',section);price=labeled(section,'Preis');rule='immowelt_inquiry'
    elif s=='engelvoelkers':
        if len(ids)==1:
            title=first(r'\n([^\n]+)\n\s*'+NUM+r'\s*€',plain);price=number(v) if (v:=first(r'^\s*('+NUM+r')\s*€\s*$',plain)) else None;rule='engelvoelkers_alert'
    else:
        # Broker IDs only in known templates; namespace by broker, never global numeric ID.
        patterns={'planethome':r'Objekt-ID\s*:\s*(\d+)', 'riedel-immobilien.de':r'\b(ETW\s*\d+)\b','von-poll.com':r'Vorstellung der Immobilie:\s*(\d+)','anfragen.ohne-makler.net':r'\b(OM-\d+)\b','aigner-immobilien.de':r'Objekt\s*Nr\.?\s*:\s*(\d+)', 'goldenhome.de':r'Objekt ID\s*(\d+)','aw-immobilien.immo':r'(?:Immobilie|Objekt)\s+(\d+-\d+)','immobilien-zippold.de':r'Immobilie\s+(\d+[A-Z]+)','lindner.immo':r'Immobilie\s+Nr\.\s*(\d+)'}
        if s in patterns:
            found=re.findall(patterns[s],sub+'\n'+b,re.I);ids.update('broker:'+s+':'+re.sub(r'\s+','',v).lower() for v in found);rule='broker_reference'
        if s=='von-poll.com':title=first(r'Vorstellung der Immobilie:\s*\d+\s*-\s*(.+)',sub)
        if s in ('aw-immobilien.immo','immobilien-zippold.de'):
            title=first(r'\n\s*([^\n]+)\s*\n\s*Anzahl Zimmer:',b) or first(r'Interesse an dem folgenden Objekt[^\n]+\n\s*([^\n]+)',b)
            price=labeled(b,'Preis');area=labeled(b,'Fläche');rooms=labeled(b,'Anzahl Zimmer')
        if s=='lindner.immo':title=first(r'Objektangebot zugesendet\.\s*\n\s*([^\n]+)',b)
        if s=='anfragen.ohne-makler.net':title=first(r'Objekt OM-\d+,\s*"([^"]+)"',b)
        if s=='riedel-immobilien.de':
            location=first(r'Bestätigung:\s*(.+?)\s*\(ETW',sub);title=first(r'\n([^\n]+)\nSehr geehrte',b)
        if s=='aigner-immobilien.de':title=first(r'Objekt Nr\.:\s*\d+\s*\n\s*([^\n]+)',b);area=labeled(b,'Wohnfläche');rooms=labeled(b,'Zimmer');location=first(r'^\s*Lage:\s*([^\n\s][^\n]*)',b)
        if s=='goldenhome.de':title=first(r'„([^“”]+)[“”]',sub)
        # No-ID broker conversations stay individual; propose grouping for matching subjects.
        if not ids and re.search(r'\b[\w-]*(?:straße|strasse|str\.|burg)\s*\d+',sub,re.I):
            title=re.sub(r'^(?:(?:re|aw|wg):\s*|Jetzt reduziert:\s*)+','',sub,flags=re.I);rule='address_subject'
            if s=='immobilienforum-schwabing.de':
                m=re.search(r'von ursprünglich\s*('+NUM+r')\s*T\s*€\s*auf jetzt\s*('+NUM+r')\s*€',plain,re.I)
                if m:price=number(m[2]);prices=[{'role':'previous','eur':number(m[1])*1000},{'role':'reduced','eur':price}]
        if not ids and not rule and re.search(r'Exposé der Immobilie',sub,re.I):title=first(r'"([^"]+)"',sub);rule='broker_title'
        if rule is None and ids:rule='known_listing_url'
        if rule=='broker_reference' and price is None and s=='von-poll.com':price=labeled(b,'Preis')
    if len(ids)>1:return [],'review_conflicting_ids'
    if ids or (rule and title):return [make(rule or 'listing_id',ids=ids,title=title,location=location,price=price,area=area,rooms=rooms,prices=prices)],'parsed'
    return [],'review_unrecognized'

def build(records):
    observations=[]; reviews=[]; counts=Counter(); seen=set()
    for r in records:
        validate_record(r)
        key=(r['folder'],int(r['uidvalidity']),int(r['uid']))
        if key in seen:raise ValueError(f'duplicate mailbox identity: {key}')
        seen.add(key); items,status=extract(r);counts[status]+=1
        for i,item in enumerate(items):
            item['observation_id']=hashlib.sha256(json.dumps([key,i],ensure_ascii=False).encode()).hexdigest()[:24];observations.append(item)
        if status!='parsed':reviews.append(dict(email_key=list(key),source=source(r),reason=status,flags=r.get('flags',[])))
    # Resolve the full ID graph before grouping: conflicting bridges are
    # quarantined, independent of email arrival/order. Single-ID evidence
    # remains usable even inside a contradictory connected component.
    parent={}
    def root(x):
        parent.setdefault(x,x)
        while parent[x]!=x:
            parent[x]=parent[parent[x]];x=parent[x]
        return x
    def union(a,b):
        a,b=root(a),root(b)
        if a!=b:parent[max(a,b)]=min(a,b)
    for o in observations:
        ids=o['external_ids']
        for x in ids:root(x)
        for x in ids[1:]:union(ids[0],x)
    components=defaultdict(set)
    for x in parent:components[root(x)].add(x)
    bad={k for k,ids in components.items() if any(v>1 for v in Counter(x.rsplit(':',1)[0] for x in ids).values())}
    groups={}; conflicts=[]
    for o in observations:
        ids=o['external_ids']; key=('observation',o['observation_id']); group_ids=set()
        if ids:
            k=root(ids[0])
            if k in bad and len(ids)>1:
                conflicts.append({'observation_id':o['observation_id'],'reason':'conflicting_namespace','external_ids':sorted(components[k])})
            elif k in bad:
                key=('single_id',ids[0]);group_ids=set(ids)
            else:
                key=('component',k);group_ids=components[k]
        groups.setdefault(key,{'items':[],'ids':group_ids})['items'].append(o)
    groups=[groups[k] for k in sorted(groups)]
    conflicts.sort(key=lambda c:c['observation_id'])
    candidates=[]
    for g in groups:
        if not g['items']:continue
        items=sorted(g['items'],key=lambda x:(x['date'] or '',x['observation_id'])); ids=sorted(g['ids']);cid=hashlib.sha256((ids[0] if ids else items[0]['observation_id']).encode()).hexdigest()[:20]
        c=dict(candidate_id=cid,external_ids=ids,identity='explicit_id' if ids else 'unresolved',observations=items,email_count=len({tuple(o['email_key']) for o in items}))
        for k in ('title','location','price_eur','area_m2','rooms'):c[k]=next((o[k] for o in reversed(items) if o[k] is not None),None)
        c['last_observed']=items[-1]['date'];candidates.append(c)
    # Exact title / scoped subject are only suggestions, not merges; no quadratic fuzzy matching.
    buckets=defaultdict(set)
    for c in candidates:
        for o in c['observations']:
            t=norm(o['title'] or '')
            if len(t)>=20 and not (o['title'] or '').endswith(('...','…')):
                key=('subject:'+o['source'] if o['rule']=='address_subject' else 'title',t);buckets[key].add(c['candidate_id'])
    # One review group represents each repeated Immowelt card presentation.
    # The card details aren't an external ID, so each observation keeps its candidate.
    card_buckets = defaultdict(set)
    for c in candidates:
        title = norm(c['title'] or '')
        location = c['location'] or ''
        if (not c['external_ids'] and len(c['observations']) == 1
                and c['observations'][0]['rule'] == 'immowelt_alert_card'
                and title and POSTCODE.search(location)
                and c['area_m2'] is not None and c['rooms'] is not None):
            details = title, norm(location), c['area_m2'], c['rooms']
            card_buckets[details].add(c['candidate_id'])
    card_groups = {details: ids for details, ids in card_buckets.items() if len(ids) > 1}
    card_group_by_candidate = {cid: details for details, ids in card_groups.items() for cid in ids}
    suggestions = [{'reason': 'immowelt_same_card_details', 'candidate_ids': sorted(ids)}
                   for ids in card_groups.values()]
    for key, ids in buckets.items():
        if len(ids) <= 1:
            continue
        group = card_group_by_candidate.get(next(iter(ids)))
        if group is None or not ids.issubset(card_groups[group]):
            suggestions.append({'reason': key[0], 'candidate_ids': sorted(ids)})
    # Exact area and room count plus a sufficiently long truncated title prefix.
    # Block comparisons by numeric attributes and cap large buckets.
    numeric=defaultdict(list)
    for c in candidates:
        if c['area_m2'] is not None and c['rooms'] is not None and c['title']:
            numeric[c['area_m2'],c['rooms']].append(c)
    already={tuple(x['candidate_ids']) for x in suggestions}
    for group in numeric.values():
        if len(group)>100:continue
        for i,x in enumerate(group):
            for y in group[i+1:]:
                tx,ty=norm(x['title']),norm(y['title']);short,long=sorted((tx,ty),key=len)
                pair=tuple(sorted((x['candidate_id'],y['candidate_id'])))
                card_group = card_group_by_candidate.get(pair[0])
                if card_group is not None and pair[1] in card_groups[card_group]:
                    continue
                if len(short)>=25 and long.startswith(short) and pair not in already:
                    suggestions.append({'reason':'title_prefix_same_area_rooms','candidate_ids':list(pair)});already.add(pair)
    candidates.sort(key=lambda c:c['candidate_id']);reviews.sort(key=lambda r:r['email_key']);suggestions.sort(key=lambda s:(s['reason'],s['candidate_ids']))
    summary=dict(extractor_version=VERSION,input_emails=len(records),email_status=dict(counts),observations=len(observations),candidate_groups=len(candidates),explicit_id_groups=sum(bool(c['external_ids']) for c in candidates),unresolved_groups=sum(not c['external_ids'] for c in candidates),merge_suggestions=len(suggestions),identity_conflicts=len(conflicts))
    return candidates,reviews,suggestions,conflicts,summary

def validate_record(r):
    if not isinstance(r,dict) or not all(k in r for k in ('folder','uidvalidity','uid')):
        raise ValueError('missing mailbox identity')
    if not isinstance(r['folder'],str) or not r['folder']:
        raise ValueError('invalid folder')
    for k in ('uid','uidvalidity'):
        v=r[k]
        if isinstance(v,bool) or not isinstance(v,(str,int)) or not str(v).isascii() or not str(v).isdigit() or not 1<=int(v)<=4294967295:
            raise ValueError('invalid '+k)
    for k in ('subject','body','date','internal_date'):
        if r.get(k) is not None and not isinstance(r[k],str):raise ValueError('invalid '+k)
    # The scanner writes null for URLs when it cannot read the message body.
    urls = r.get('urls')
    if urls is not None and (not isinstance(urls, list) or any(not isinstance(url, str) for url in urls)):
        raise ValueError('invalid urls')
    flags = r.get('flags', [])
    if not isinstance(flags, list) or any(not isinstance(flag, str) for flag in flags):
        raise ValueError('invalid flags')
    if not isinstance(r.get('from',[]),list) or any(not isinstance(x,dict) or any(not isinstance(x.get(k,''),str) for k in ('email','name')) for x in r.get('from',[])):
        raise ValueError('invalid from')

def read_records(p):
    out=[]
    with p.open(encoding='utf-8') as f:
        for i,l in enumerate(f,1):
            if not l.strip():continue
            try:
                r=json.loads(l)
                validate_record(r)
                out.append(r)
            except (ValueError,TypeError) as e:raise ValueError(f'line {i}: {e}') from e
    if not out:raise ValueError('empty export')
    return out

def write_json(p,v):
    with p.open('x',encoding='utf-8') as f:json.dump(v,f,ensure_ascii=False,indent=2);f.write('\n')
def safe_cell(x):
    # Prevent formula injection when opening CSV with spreadsheets.
    if isinstance(x,str) and x.lstrip().startswith(('=','+','-','@')):return "'"+x
    return x

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--input',required=True,type=Path,help='explicit path to existing emails.jsonl or sample');ap.add_argument('--output-dir',type=Path,default=ROOT/'exports'/'candidates');a=ap.parse_args()
    os.umask(0o077)
    try:
        source_path=a.input.resolve(strict=True); records=read_records(source_path); c,r,s,k,summary=build(records)
        correspondence, summary['correspondence'] = build_correspondence(records, c, r, listing_id_for_url=url_id)
        summary['source_sha256']=hashlib.sha256(source_path.read_bytes()).hexdigest()
        a.output_dir.mkdir(parents=True,exist_ok=True);target=a.output_dir/('extract_'+datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%f'));target.mkdir(mode=0o700)
        for name,value in [('candidates',c),('review_emails',r),('merge_suggestions',s),('identity_conflicts',k)]:write_json(target/(name+'.json'),value)
        fields=['candidate_id','identity','title','location','price_eur','area_m2','rooms','last_observed','email_count','external_ids']
        with (target/'candidates.csv').open('x',encoding='utf-8-sig',newline='') as f:
            w=csv.DictWriter(f,fieldnames=fields,delimiter=';');w.writeheader()
            for item in c:w.writerow({key:safe_cell(', '.join(item[key]) if key=='external_ids' else item[key]) for key in fields})
        write_json(target/'correspondence.json', correspondence)
        write_json(target/'summary.json',summary);print(json.dumps(summary,indent=2));print('Output:',target);print('No mailbox access or source modifications.')
    except (OSError,ValueError,TypeError,KeyError) as e:print('ERROR:',e,file=sys.stderr);return 1
    return 0
if __name__=='__main__':raise SystemExit(main())
