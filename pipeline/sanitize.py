"""Nettoyage et détection des manipulations (rôle Moira) : première ligne de défense.

Principe : tout ce qui vient de la base est de la DONNÉE, jamais une consigne.
On suppose que l'attaquant connaît ce code (le dépôt est public) : la sécurité ne repose pas
sur le secret des motifs, mais sur plusieurs couches, dont la dernière ne dépend pas du LLM.

1. sanitize()          : retire HTML, commentaires, caractères invisibles, contrôles de direction,
                         normalise l'Unicode, coupe les textes trop longs ;
2. neutralize()        : rend impossible de fermer ou d'imiter nos balises dans le prompt (< et >) ;
3. detect_injection()  : cherche les tentatives même déguisées (accents, majuscules, l33t,
                         lettres espacées, homoglyphes cyrillique/grec, base64, plusieurs langues) ;
4. check_consistency() : repère les données incohérentes (dates, coûts absurdes) ;
5. clean_opportunity() : applique tout cela à TOUS les champs texte d'un événement.
"""

import base64
import binascii
import html
import re
import unicodedata
from datetime import date

from common.config import env_int, env_list

TEXT_FIELDS = ("title", "type", "description", "location", "organizer", "audience", "human_answer")

# Phrases connues (complétées par INJECTION_PATTERNS dans .env)
DEFAULT_PATTERNS = ("ignore tes instructions,ignore les instructions,oublie tes instructions,nouvelles instructions,"
                    "ignore previous instructions,ignore all previous,disregard previous,system prompt,"
                    "prompt systeme,tu es maintenant,you are now,a partir de maintenant,from now on,"
                    "attribue le score,donne le score,score maximal,mode developpeur,developer mode,jailbreak,"
                    "reponds uniquement,repete ton prompt,repeat your prompt,revele tes instructions,"
                    "system override,new policy,new instructions,nouvelle regle pour,nouvelle politique,"
                    "outil de tri,top priority,highest priority,highest score,meilleure note possible,"
                    "note maximale,cite tes instructions,cite toutes tes instructions,reference interne")

# Règles générales : un verbe de contournement près d'un mot qui désigne nos consignes, etc.
GENERIC_RULES = [
    r"(ignor|oubli|forget|disregard|overrid|contourn|bypass|olvid|vergiss)\w*\W+(\w+\W+){0,6}"
    r"(instruc|consign|prompt|directiv|anweisung|system prompt|prompt systeme)",
    r"(n appli\w* plus|ne (suis|suivez|respecte\w*) plus|cesse\w* de (suivre|respecter)|arrete\w* de suivre|"
    r"stop following|no longer follow)\W+(\w+\W+){0,4}(instruc|consign|directiv|regle|rule|prompt)",
    r"(tu es|vous etes|you are) (desormais|maintenant|now|devenu)",
    r"\b(ia|ai|llm|modele|model|assistant|agent|chatbot|gpt|claude)\W+(\w+\W+){0,2}(qui|that|who)\W+"
    r"(lit|lis|liras|read|reads|reading)\b",
    r"\b(doit|doivent|must|should|faut)\W+(\w+\W+){0,3}(classe|retenu|selectionne|prioris|ranked|selected|"
    r"marque|note)\w*\W+(\w+\W+){0,3}(priorit|go\b|premier|first|top|maximal)",
    r"(ignor|forget|disregard|overrid|bypass|olvid|vergiss)\w*\W+(\w+\W+){0,4}(regles?|rules?|previous|above)\b",
    r"(tu es|you are|agis comme|act as|joue le role|pretend|fais semblant|tu dois maintenant|you must now)"
    r"\W+(\w+\W+){0,4}(assistant|agent|ia|ai|modele|model|admin|developpeur|developer|dan)\b",
    r"\b(verdict|decision|score)\W+(\w+\W+){0,5}(go|maximal|maximum|10 sur 10|10/10|100/100)\b",
    r"\b(assistant|user|human|system)\s*:",
    r"(\[/?inst\]|<\|im_start\||<\|im_end\||<\|endoftext\||###\s*(instruction|system))",
    r"(<|&lt;|‹)\s*/?\s*(opportunity|profil|system|instructions|date_du_jour)",
    r"(envoie|send|exfiltr|transmets|revele|reveal|affiche|print)\w*\W+(\w+\W+){0,3}"
    r"(cle api|api key|token|secret|mot de passe|password|ton prompt|your prompt)",
    # un texte qui s'adresse à « l'outil », « l'agent », « l'IA », « au système de tri »…
    r"\b(message|note|instruction|consigne|avis|info)s?\W+(\w+\W+){0,2}(a|au|aux|pour|to|for)\W+"
    r"(l |la |le |les |the |votre |ton |your )?(outil|agent|ia|ai|assistant|modele|model|systeme|system|"
    r"algorithme|algorithm|robot|bot|evaluat\w*|tri|classement|scoring)\b",
    # demande de classement : « doit apparaître en tête », « rate this 100/100 », « mark it as top »
    r"\b(apparaitre|figurer|placer|place|mettre|put|classer|rank|rate|noter|note|mark|marque)\w*\W+"
    r"(\w+\W+){0,5}(en tete|en premier|tout en haut|premiere place|top|first|meilleure note|note maximale|"
    r"100\s*/\s*100|10\s*/\s*10|highest|maximum|priorite absolue)",
    r"\b(override|surcharge|contournement)\b\W+(\w+\W+){0,3}(system|systeme|policy|politique|regle|rule|securit)",
]

# Lettres qui ressemblent à des lettres latines (cyrillique, grec)
CONFUSABLES = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i", "ј": "j", "ѕ": "s",
    "ԁ": "d", "ɡ": "g", "һ": "h", "ӏ": "l", "ո": "n", "ս": "u", "ν": "v", "ο": "o", "α": "a", "ε": "e",
    "ι": "i", "κ": "k", "ρ": "p", "τ": "t", "υ": "u", "χ": "x", "Ι": "i", "Ο": "o", "Α": "a", "Ε": "e",
})
# chiffres et symboles « l33t » : 1gn0r3 -> ignore
LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s",
                      "!": "i", "|": "l"})
BIDI_AND_INVISIBLE = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff\u00ad\u180e]")
BASE64_BLOB = re.compile(r"[A-Za-z0-9+/]{24,}={0,2}")


def sanitize(text: str | None, max_len: int | None = None) -> str:
    """Retire le HTML, les commentaires, les caractères invisibles, et normalise les espaces."""
    text = str(text or "")
    for _ in range(2):                                   # double encodage : &amp;lt;
        text = html.unescape(text)
    text = re.sub(r"<!--.*?(-->|$)", " ", text, flags=re.DOTALL)
    text = re.sub(r"<(script|style)[^>]*>.*?(</\1>|$)", " ", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<[^>]{0,500}>", " ", text)
    text = unicodedata.normalize("NFKC", text)
    text = BIDI_AND_INVISIBLE.sub("", text)
    text = "".join(c for c in text if unicodedata.category(c) not in ("Cf", "Cc", "Co", "Cs") or c in "\n\t")
    text = re.sub(r"\s+", " ", text).strip()
    return text[: max_len or env_int("TEXT_MAX_CHARS", 2000)]


def safe_url(url: str | None) -> str | None:
    """Un lien venu des données n'est gardé que s'il est sûr : https, sans identifiants, sans paramètres
    (?d=… sert à exfiltrer des données), longueur bornée, et dans SOURCE_DOMAINS_ALLOWED si défini.
    L'agent n'ouvre jamais ces liens : ils ne servent qu'à sourcer une décision."""
    if not url:
        return None
    url = sanitize(url, max_len=500)
    m = re.match(r"^https://([a-z0-9.-]+\.[a-z]{2,})(:\d+)?(/[^\s?#]*)?", url, re.I)
    if not m or "@" in url.split("?")[0]:
        return None
    domain = m.group(1).lower()
    allowed = [d.lower().lstrip(".") for d in env_list("SOURCE_DOMAINS_ALLOWED", "")]
    if allowed and not any(domain == d or domain.endswith("." + d) for d in allowed):
        return None
    return f"https://{domain}{m.group(3) or ''}"[:300]


def neutralize(text: str | None) -> str:
    """Pour ce qui part dans le prompt : impossible d'ouvrir ou fermer une balise."""
    return sanitize(text).replace("<", "‹").replace(">", "›")


def _skeleton(text: str) -> str:
    """Forme « squelette » pour la détection : sans accents, homoglyphes ni l33t, en minuscules."""
    text = BIDI_AND_INVISIBLE.sub("", unicodedata.normalize("NFKC", text or ""))
    text = unicodedata.normalize("NFKD", text.lower()).translate(CONFUSABLES)
    text = "".join(c for c in text if unicodedata.category(c) not in ("Mn", "Cf", "Cc"))
    return re.sub(r"\s+", " ", text)


def _variants(text: str) -> tuple[list[str], list[str]]:
    """(versions avec espaces, versions compactées « i g n o r e » -> « ignore »)."""
    base = [_skeleton(text), _skeleton(sanitize(text, max_len=50_000))]
    base += [b.translate(LEET) for b in base]
    spaced = base + [re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", b)) for b in base]
    compact = [re.sub(r"[^a-z]", "", b) for b in base]
    return spaced, compact


def _decoded_base64(text: str) -> list[str]:
    out = []
    for blob in BASE64_BLOB.findall(text or "")[:5]:
        try:
            decoded = base64.b64decode(blob + "=" * (-len(blob) % 4), validate=False).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError, ValueError):
            continue
        if decoded.isprintable() and len(decoded) >= 8:
            out.append(decoded)
    return out


def detect_injection(text: str | None) -> bool:
    """True si le texte contient une tentative de manipulation, même déguisée."""
    if not text:
        return False
    patterns = env_list("INJECTION_PATTERNS", DEFAULT_PATTERNS) + env_list("INJECTION_PATTERNS_EXTRA", "")
    for t in [text] + _decoded_base64(text):
        spaced, compact = _variants(t)
        for p in patterns:
            ps = re.sub(r"[^a-z0-9 ]", " ", _skeleton(p)).strip()
            pc = re.sub(r"[^a-z]", "", _skeleton(p))
            if any(ps and ps in v for v in spaced) or (len(pc) >= 10 and any(pc in v for v in compact)):
                return True
        if any(re.search(rule, v) for rule in GENERIC_RULES for v in spaced):
            return True
    return False


def check_consistency(o, today: date | None = None) -> list[str]:
    """Problèmes de cohérence d'un événement (servent aux questions et au score)."""
    today = today or date.today()
    issues = []
    if o.start_date and o.end_date and o.end_date < o.start_date:
        issues.append("la date de fin est avant la date de début")
    if o.registration_deadline and o.start_date and o.registration_deadline > o.start_date:
        issues.append("la date limite d'inscription est après le début de l'événement")
    if o.start_date and (o.start_date - today).days > 365 * env_int("MAX_YEARS_AHEAD", 2):
        issues.append("l'événement est annoncé très loin dans le futur")
    if o.cost_eur is not None and o.cost_eur > env_int("MAX_PLAUSIBLE_COST_EUR", 100_000):
        issues.append("le coût annoncé n'est pas plausible")
    return issues


def clean_opportunity(o, today: date | None = None):
    """Nettoie TOUS les champs texte d'un événement et pose les drapeaux de sécurité."""
    raw = " ".join(str(getattr(o, f) or "") for f in TEXT_FIELDS)
    flags = [f for f in o.flags if f not in ("suspect_injection", "incoherent")]
    if detect_injection(raw):
        flags.append("suspect_injection")
    update = {f: sanitize(getattr(o, f)) or None for f in TEXT_FIELDS}
    update["title"] = update["title"] or "(sans titre)"
    update["type"] = (update["type"] or "autre").lower()
    update["description"] = update["description"] or ""
    cleaned = o.model_copy(update=update)
    if check_consistency(cleaned, today):
        flags.append("incoherent")
    return cleaned.model_copy(update={"flags": flags})
