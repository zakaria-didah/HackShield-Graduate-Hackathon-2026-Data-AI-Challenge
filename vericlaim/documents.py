"""Extract only from the supplied synthetic document and annotated illustration formats."""
import re
import unicodedata
from decimal import Decimal
from xml.etree import ElementTree as ET

from .evidence import ClaimError, clause_key, fact, iso_date, money, read_text, supported_clause


def normalize(text):
    return ''.join(c for c in unicodedata.normalize('NFKD', text.casefold())
                   if not unicodedata.combining(c))


def zone(text):
    for token, side in [('gauche|left', 'left'), ('droite?|right', 'right'),
                        ('avant|front', 'front'), ('arriere|rear', 'rear')]:
        if re.search(r'\b(' + token + r')\b', text):
            return side
    return None


def extract_svg(text, ref, index):
    if '<!DOCTYPE' in text or '<!ENTITY' in text:
        raise ValueError('Unsupported SVG declaration')
    root = ET.fromstring(text)
    ns = '{http://www.w3.org/2000/svg}'
    if root.tag != ns + 'svg':
        raise ValueError('Expected an SVG illustration')
    captions = ' '.join(''.join(node.itertext()) for node in root.iter()
                        if node.tag in {ns + 'title', ns + 'desc', ns + 'text'})
    caption = normalize(captions)
    clear = bool(re.search(r'\b(intacte?|sans dommage|aucun dommage)\b', caption))
    marked = bool(re.search(r'\b(zone rouge|dommage lateral|damage marked)\b', caption))
    if clear == marked:
        raise ClaimError('low_quality', 'SVG damage annotations are missing or ambiguous')
    damage = 'clear' if clear else 'marked'
    side = zone(caption) or 'unknown'
    return fact(f'ev-image-{index}', 'image', ref + '#title,desc,text',
                f'Synthetic SVG annotation reports {damage} damage status ({side} view).',
                damage=damage, zone=side)


def extract_estimate(text, ref, index):
    content = normalize(text)
    amounts = re.findall(r'^\s*montant total ttc\s*:\s*(\d+(?:[,.]\d{1,2})?)\s*eur\s*$', content, re.M)
    dates = re.findall(r'^\s*date du devis\s*:\s*(\S+)\s*$', content, re.M)
    if len(amounts) != 1 or len(dates) != 1 or not iso_date(dates[0]):
        raise ValueError('Estimate requires one readable EUR total and one ISO issue date')
    amount = float(Decimal(amounts[0].replace(',', '.')))
    if not money(amount):
        raise ValueError('Invalid repair amount')
    return fact(f'ev-estimate-{index}', 'pdf', ref + '#Montant total TTC,Date du devis',
                f'Repair estimate issued {dates[0]} totals EUR {amount:.2f}.', amount_eur=amount, date=dates[0])


def contract_facts(path):
    text = read_text(path)
    pattern = r'^## Clause (C-\d+) - [^\n]+\n+(.*?)(?=^## |\Z)'
    rows = []
    seen = set()
    for match in re.finditer(pattern, text, re.M | re.S):
        code, body = match[1], match[2].strip()
        if code in seen or not supported_clause(code, body):
            raise ClaimError('unsupported_contract', f'Duplicate or unrecognized contract wording for {code}')
        seen.add(code)
        rows.append(fact(clause_key(code), 'contract', f'{path.name}#L{text.count(chr(10), 0, match.start()) + 1}',
                         body, clause_id=code))
    return rows


def attachment_fact(path, ref, index):
    try:
        text = read_text(path)
        if path.suffix.lower() == '.svg':
            return extract_svg(text, ref, index)
        return extract_estimate(text, ref, index)
    except ClaimError:
        raise
    except (ValueError, OSError, ET.ParseError) as exc:
        raise ClaimError('extraction_failed', f'Attachment could not be read: {exc}') from exc
