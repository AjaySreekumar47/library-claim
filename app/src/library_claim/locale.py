"""Narrow deterministic rehearsal locale; other locales use the quoted live tool."""
import re

def intake_locale(text):
    if re.fullmatch(r'(?:the\s+)?United States[, .;]*(?:and\s+)?(?:US dollars|USD)[.!]?',text.strip(),re.I):
        return {'country':'US','currency':'USD'}
    return None
