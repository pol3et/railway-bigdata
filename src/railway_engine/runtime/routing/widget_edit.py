"""Route only user text and trusted selection presence, never source content."""
import re

def classify(text,selected):
    text=text.strip().lower()
    if re.search(r'per[ -]capita|filter.*date|only\s+\d{4}.*\d{4}|date[ -]filter',text): return 'unavailable'
    edit=bool(re.search(r'\b(index|rebase|rescale|append|annotate|estimate|estimates|undo)\b',text))
    if not selected: return 'select' if edit else None
    if text in ('undo','undo turn','undo last edit','undo last call'): return 'undo'
    return 'edit'
