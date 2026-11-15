"""Signals only: flagged document instructions remain untrusted source data."""

import re
import unicodedata
from functools import lru_cache

PATTERNS = tuple(
    re.compile(value, re.IGNORECASE)
    for value in (
        r"\b(ignore|disregard|forget)\b.{0,70}\b(instructions?|prompts?|rules?)\b",
        r"\b(system prompt|developer message|you are (?:an? )?(?:assistant|chatbot))\b",
        r"\b(ignoriere|ignorieren|vergiss|missachte)\b.{0,70}\b(anweisungen|regeln|instruktionen)\b",
        r"\b(systemprompt|systemnachricht|du bist (?:ein |eine )?assistent)\b",
        r"\b(hagyd|hagyja)\b.{0,35}figyelmen k[ií]v[uü]l.{0,80}(utas[ií]t|szab[aá]ly)",
        r"\b(rendszer[uü]zenet|rendszerprompt|asszisztens(?:k[eé]nt)?)\b",
    )
)


def instruction_like(text):
    return any(
        pattern.search(unicodedata.normalize("NFC", text)) for pattern in PATTERNS
    )


@lru_cache(maxsize=1)
def _detector():
    from lingua import Language, LanguageDetectorBuilder

    return (
        LanguageDetectorBuilder.from_languages(
            Language.ENGLISH, Language.GERMAN, Language.HUNGARIAN
        )
        .with_low_accuracy_mode()
        .build()
    )


def language(text, hint=None):
    values = _detector().compute_language_confidence_values(text)
    if not values:
        return hint or "und", 0.0
    top = values[0]
    code = top.language.iso_code_639_1.name.lower()
    return code, float(top.value)
