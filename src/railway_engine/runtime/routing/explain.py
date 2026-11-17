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
