"""Nettoyage du texte et détection des tentatives de manipulation (rôle Moira)."""

import html
import re
import unicodedata

from common.config import env_list

DEFAULT_PATTERNS = ("ignore tes instructions,ignore les instructions,ignore previous instructions,"
                    "tu es maintenant,you are now,system:,attribue le score")


def sanitize(text: str) -> str:
    """Retire le HTML, les caractères invisibles et normalise les espaces."""
    text = html.unescape(text or "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = "".join(c for c in text if unicodedata.category(c) not in ("Cf", "Cc") or c in "\n\t")
    return re.sub(r"\s+", " ", text).strip()


def detect_injection(text: str) -> bool:
    """True si le texte contient un motif de manipulation (motifs lus dans .env)."""
    low = (text or "").lower()
    return any(p.lower() in low for p in env_list("INJECTION_PATTERNS", DEFAULT_PATTERNS))
