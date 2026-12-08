"""Client LLM (rôle Maimouna). Seul fichier qui parle au fournisseur.

LLM_MODE=anthropic : appelle l'API Anthropic (clé LLM_API_KEY dans .env)
LLM_MODE=offline   : aucun appel, renvoie None (tests et démo sans clé)

Ce que garantit ce fichier :
- sortie JSON imposée : le modèle DOIT remplir un « outil » dont le format est fixé (tool_choice) ;
- cache local : une demande déjà payée n'est jamais repayée (table llm_cache) ;
- cache du fournisseur : le prompt système est marqué cache_control ;
- comptage des tokens à CHAQUE appel (entrée, sortie, cache) et coût estimé ;
- budget de tokens par cycle et par jour : au-delà, plus d'appel (un déluge d'événements piégés
  ne peut pas vider le budget) ;
- nouvelles tentatives si le fournisseur est surchargé, sans jamais faire planter le cycle.
"""

import hashlib
import json
import logging
import time
import urllib.error
import urllib.request
from datetime import date

from common.config import env_float, env_int, env_str
from state import store

log = logging.getLogger("agent5.llm")

API_URL = "https://api.anthropic.com/v1/messages"
RETRY_STATUS = {429, 500, 502, 503, 529}

_EMPTY = {"calls": 0, "cache_hits": 0, "tokens_in": 0, "tokens_out": 0,
          "cache_write": 0, "cache_read": 0, "cost_usd": 0.0}
USAGE = dict(_EMPTY)
CALLS: list[dict] = []          # détail de chaque appel du cycle (pour le journal Night Shift)


def reset_usage() -> None:
    """Remis à zéro au début de chaque cycle : les chiffres de cycle.end sont ceux DU cycle."""
    USAGE.clear()
    USAGE.update(_EMPTY)
    CALLS.clear()


def tokens_used() -> int:
    return USAGE["tokens_in"] + USAGE["tokens_out"] + USAGE["cache_write"] + USAGE["cache_read"]


def _cost(u: dict) -> float:
    """Coût estimé en dollars, avec les prix lus dans .env (par million de tokens)."""
    p_in, p_out = env_float("LLM_PRICE_IN_PER_MTOK", 1.0), env_float("LLM_PRICE_OUT_PER_MTOK", 5.0)
    return (u["tokens_in"] * p_in + u["cache_write"] * p_in * 1.25 + u["cache_read"] * p_in * 0.1
            + u["tokens_out"] * p_out) / 1_000_000


def _post(body: dict) -> dict:
    """Envoie la requête ; réessaie si le fournisseur est surchargé. Lève une erreur sinon."""
    retries = env_int("LLM_MAX_RETRIES", 3)
    for attempt in range(retries + 1):
        req = urllib.request.Request(API_URL, data=json.dumps(body).encode(), method="POST", headers={
            "x-api-key": env_str("LLM_API_KEY", ""), "anthropic-version": "2023-06-01",
            "content-type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=env_int("LLM_TIMEOUT_S", 60)) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code not in RETRY_STATUS or attempt == retries:
                raise RuntimeError(f"HTTP {e.code} : {e.read()[:200]!r}") from None
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt == retries:
                raise RuntimeError(f"réseau : {e}") from None
        wait = 2 ** attempt
        log.warning("llm.retry tentative=%d attente=%ds", attempt + 1, wait)
        time.sleep(wait)
    raise RuntimeError("inaccessible")


def call_tool(system: str, user: str, tool_name: str, tool_schema: dict,
              max_tokens: int = 2000) -> dict | None:
    """Fait remplir l'outil `tool_name` au modèle et renvoie son contenu (un dict), ou None.

    None veut dire : mode offline, budget épuisé ou erreur. L'appelant décide alors par règles.
    """
    if env_str("LLM_MODE", "offline") != "anthropic":
        return None
    model = env_str("LLM_MODEL", "claude-haiku-4-5")
    cache_key = hashlib.sha256(json.dumps([model, system, tool_schema, user]).encode()).hexdigest()
    cached = store.cache_get(cache_key)
    if cached is not None:
        USAGE["cache_hits"] += 1
        log.info("llm.cache_hit outil=%s tokens=0", tool_name)
        return cached
    day_key = "tokens_" + date.today().isoformat()
    day_used, day_budget = int(store.get_meta(day_key) or 0), env_int("TOKEN_BUDGET_PER_DAY", 200000)
    if day_used >= day_budget:                                   # protège contre un déluge d'événements
        log.warning("llm.budget_jour_epuise outil=%s utilisés=%d budget=%d", tool_name, day_used, day_budget)
        CALLS.append({"outil": tool_name, "modele": model, "statut": "ignore", "raison": "budget du jour épuisé"})
        return None
    budget = env_int("TOKEN_BUDGET_PER_CYCLE", 30000)
    if tokens_used() >= budget:
        log.warning("llm.budget_epuise outil=%s utilisés=%d budget=%d", tool_name, tokens_used(), budget)
        CALLS.append({"outil": tool_name, "modele": model, "statut": "ignore", "raison": "budget de tokens épuisé"})
        return None

    body = {
        "model": model,
        "max_tokens": max_tokens,
        "temperature": 0,                                        # décisions stables
        "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        "tools": [{"name": tool_name, "description": "Enregistre la réponse au format imposé.",
                   "input_schema": tool_schema}],
        "tool_choice": {"type": "tool", "name": tool_name},     # sortie JSON obligatoire
        "messages": [{"role": "user", "content": user}],
    }
    try:
        data = _post(body)
    except Exception as e:
        log.error("llm.error outil=%s erreur=%s", tool_name, e)
        CALLS.append({"outil": tool_name, "modele": model, "statut": "echec", "raison": str(e)[:300]})
        return None

    raw = data.get("usage", {})
    u = {"tokens_in": raw.get("input_tokens", 0), "tokens_out": raw.get("output_tokens", 0),
         "cache_write": raw.get("cache_creation_input_tokens") or 0,
         "cache_read": raw.get("cache_read_input_tokens") or 0}
    cost = _cost(u)
    USAGE["calls"] += 1
    for k, v in u.items():
        USAGE[k] += v
    USAGE["cost_usd"] += cost
    store.set_meta(day_key, str(day_used + sum(u.values())))
    CALLS.append({"outil": tool_name, "modele": model, "statut": "succes"} | u | {"cout_usd": round(cost, 6)})
    log.info("llm.call outil=%s modèle=%s tokens_in=%d tokens_out=%d cache_write=%d cache_read=%d coût=$%.5f",
             tool_name, model, u["tokens_in"], u["tokens_out"], u["cache_write"], u["cache_read"], cost)

    answer = next((b.get("input") for b in data.get("content", []) if b.get("type") == "tool_use"), None)
    if not isinstance(answer, dict):
        log.warning("llm.invalid_json outil=%s stop_reason=%s", tool_name, data.get("stop_reason"))
        return None
    store.cache_put(cache_key, answer)
    return answer
