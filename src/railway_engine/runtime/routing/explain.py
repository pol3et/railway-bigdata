"""Closed E0 causal-change triggers. Only the current user's text enters here.

The EN/DE evaluation examples are frozen in tests/engine/RR/explain_trigger.jsonl.
This recognizes an unavailable intent; it makes no causal or coverage claim.
"""
import re
import unicodedata


_LEADS = re.compile(
    r'^(?:why\b|what (?:caused|causes|explains)\b|what do our reports attribute\b|'
    r'warum\b|wodurch erklärt sich\b|welche (?:ursachen|gründe)\b|miért\b)', re.I)
_CHANGE = re.compile(
    r'\b(?:fall|fell|fallen|rise|rose|risen|drop|dropped|decline|declined|increase|increased|'
    r'decrease|decreased|change|changed|changes|growth|grew|'
    r'sank|sinken|fiel|fallen|stieg|steigen|rückgang|anstieg|änderung|verändert|'
    r'csökkent|csökkenés|nőtt|növekedés|változott|változás)\b', re.I)
_HELP = re.compile(
    r'\b(?:query|queries|error|failed|indexed|index|rebase|rescale|bar chart|'
    r'fehler|abfrage|indexiert|balkendiagramm|lekérdezés|hibás|indexelt)\b', re.I)


def is_explanation(text):
    text = unicodedata.normalize('NFKC', text).strip()
    return bool(_LEADS.search(text) and _CHANGE.search(text) and not _HELP.search(text))


# Reviewed surface forms from the design examples, mapped to catalogue aliases.
# This is deliberately finite: unknown entities/qualifiers require clarification.
_SUBJECT_FORMS = {
    'austrian': 'Austria', 'hungarian': 'Hungary', 'österreichs': 'Österreich',
    'ungarns': 'Ungarn', 'gütermenge': 'Güterverkehr', 'schienengüterverkehr': 'Güterverkehr',
    'ausztriában': 'Ausztria', 'magyarországon': 'Magyarország',
}
_LINK_WORDS = set('''why what did does do caused causes explains our reports attribute
    the this that these series chart curve it its in of for from to between and rail railway
    s so drastically sharply much strongly change changes please
    warum wodurch erklärt sich welche ursachen gründe nennen unsere berichte gibt es
    für der die das den dem dieser diese dieses reihe kurve im in von bis zwischen und so stark
    miért az a ez sor ben ban en évben annual annually yearly quarterly
    jährlich jährliche jährlichen vierteljährlich quartalsweise éves negyedéves'''.split())


def explanation_terms(text, catalogue):
    from .statistics import subject_terms
    text = unicodedata.normalize('NFKC', text)
    text = re.sub(r'\w+', lambda m: _SUBJECT_FORMS.get(m[0].casefold(), m[0]), text)
    found, _, used, _, words = subject_terms(text, catalogue)
    unknown = [word for i, word in enumerate(words) if i not in used and word not in _LINK_WORDS
               and not _CHANGE.fullmatch(word) and not re.fullmatch(r'\d{4}|q[1-4]', word)]
    frequencies = set()
    if set(words) & {'annual', 'annually', 'yearly', 'jährlich', 'jährliche', 'jährlichen', 'éves'}:
        frequencies.add('A')
    if set(words) & {'quarterly', 'vierteljährlich', 'quartalsweise', 'negyedéves'}:
        frequencies.add('Q')
    return found, frequencies, unknown
