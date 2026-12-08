"""Client LLM (rôle Maimouna). Seul fichier qui parle au fournisseur.

LLM_MODE=anthropic : appelle l'API Anthropic (clé LLM_API_KEY dans .env)
LLM_MODE=offline   : pas d'appel, renvoie None (utile pour tests et démo sans clé)
"""

import json
import logging
import os
import urllib.request

log = logging.getLogger("agent5.llm")

API_URL = "https://api.anthropic.com/v1/messages"


def complete_json(system: str, user: str, max_tokens: int = 1500) -> tuple[dict | None, dict]:
    """Renvoie (réponse JSON, usage). Usage = tokens_in, tokens_out."""
    usage = {"tokens_in": 0, "tokens_out": 0}
    if os.getenv("LLM_MODE", "offline") != "anthropic":
        return None, usage
    body = {
        "model": os.getenv("LLM_MODEL", "claude-haiku-4-5"),
        "max_tokens": max_tokens,
        "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": user}],
    }
    req = urllib.request.Request(API_URL, data=json.dumps(body).encode(), method="POST", headers={
        "x-api-key": os.environ["LLM_API_KEY"], "anthropic-version": "2023-06-01",
        "content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        data = json.loads(r.read())
    usage = {"tokens_in": data["usage"]["input_tokens"], "tokens_out": data["usage"]["output_tokens"]}
    text = "".join(b.get("text", "") for b in data["content"])
    start, end = text.find("{"), text.rfind("}")
    try:
        return json.loads(text[start:end + 1]), usage
    except json.JSONDecodeError:
        log.warning("llm.invalid_json")
        return None, usage
