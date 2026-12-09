"""Vraies API du hackathon (rôle Elyna).

- Lecture : app de référence (REFERENCE_API_URL + REFERENCE_API_KEY, clé de lecture)
            /evenements, /profil, /zones
- Écriture : app de l'équipe (TEAM_API_URL + TEAM_API_KEY, clé d'écriture)
            /strategies, /questions, /logs
Authentification : en-tête « Authorization: Bearer <clé> ». Limite : 120 requêtes/minute.
L'API n'a pas d'upsert : on cherche d'abord la stratégie de l'événement, puis on la crée
(POST) ou on la complète (PATCH). Une stratégie validée ou refusée par un humain n'est jamais modifiée.
Les clés ne sont jamais loggées.
"""

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

from adapters.base import Adapter
from adapters.mapping import decision_to_strategie, evenement_to_opportunity, profile_from_api, question_to_api
from common.config import env_int, env_str
from models.schemas import BusinessOpportunity, Decision, Question, StartupProfile

log = logging.getLogger("agent5.production")
RETRY_STATUS = {429, 500, 502, 503, 504}


class ApiClient:
    """Petit client HTTP : nouvelles tentatives, respect de Retry-After, erreurs claires."""

    def __init__(self, url: str, key: str, name: str):
        if not url.startswith("https://"):
            raise ValueError(f"{name} : l'URL de l'API doit commencer par https://")
        if not key or key.startswith("remplacer"):
            raise ValueError(f"{name} : clé absente, à mettre dans .env")
        self.url, self._key, self.name = url.rstrip("/"), key, name

    def request(self, method: str, path: str, body=None, params: dict | None = None):
        url = self.url + path + ("?" + urllib.parse.urlencode(params) if params else "")
        data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        # un User-Agent explicite : certains serveurs refusent (403) celui de Python par défaut
        headers = {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json",
                   "Accept": "application/json",
                   "User-Agent": env_str("API_USER_AGENT", "agent5-strategie/1.0 (hackathon DIA3 equipe 3)")}
        retries = env_int("API_MAX_RETRIES", 3)
        for attempt in range(retries + 1):
            wait = 2 ** attempt
            try:
                req = urllib.request.Request(url, data=data, method=method, headers=headers)
                with urllib.request.urlopen(req, timeout=env_int("API_TIMEOUT_S", 30)) as r:
                    raw = r.read(env_int("API_MAX_RESPONSE_BYTES", 10_000_000))
                    try:
                        return json.loads(raw) if raw else None
                    except json.JSONDecodeError:
                        raise RuntimeError(f"{self.name} {method} {path} : réponse illisible (JSON cassé)") from None
            except urllib.error.HTTPError as e:
                detail = e.read(500).decode("utf-8", "replace")
                if e.code not in RETRY_STATUS or attempt == retries:
                    raise RuntimeError(f"{self.name} {method} {path} : HTTP {e.code} {detail[:300]}") from None
                if e.code == 429:
                    wait = min(int(e.headers.get("Retry-After", wait) or wait), 60)
            except (urllib.error.URLError, TimeoutError) as e:
                if attempt == retries:
                    raise RuntimeError(f"{self.name} {method} {path} injoignable : {e}") from None
            log.warning("api.retry api=%s %s %s tentative=%d attente=%ds", self.name, method, path, attempt + 1, wait)
            time.sleep(wait)

    @staticmethod
    def rows(payload) -> list[dict]:
        """Accepte une liste, ou un objet {"data": [...]} / {"items": [...]} / {"resultats": [...]}."""
        if isinstance(payload, list):
            return [r for r in payload if isinstance(r, dict)]
        if isinstance(payload, dict):
            for k in ("data", "items", "results", "resultats", "donnees"):
                if isinstance(payload.get(k), list):
                    return [r for r in payload[k] if isinstance(r, dict)]
        return []

    def list_all(self, path: str, params: dict | None = None) -> list[dict]:
        """Lit toutes les pages (avec une limite, pour ne pas être noyé sous les données)."""
        out, per_page = [], 200
        for page in range(1, env_int("API_MAX_PAGES", 10) + 1):
            batch = self.rows(self.request("GET", path, params=(params or {}) | {"page": page, "par_page": per_page}))
            out += batch
            if len(batch) < per_page:
                break
        return out


class ProductionAdapter(Adapter):
    def __init__(self):
        self.ref = ApiClient(env_str("REFERENCE_API_URL", ""), env_str("REFERENCE_API_KEY", ""), "reference")
        self.team = ApiClient(env_str("TEAM_API_URL", ""), env_str("TEAM_API_KEY", ""), "equipe")

    # ---------- lecture ----------
    def get_opportunities(self, since: datetime | None = None) -> list[BusinessOpportunity]:
        params = {"since": since.isoformat()} if since else None
        opps = []
        for row in self.ref.list_all("/evenements", params):
            try:
                opps.append(evenement_to_opportunity(row))
            except Exception as e:                       # donnée mal formatée : loggée puis écartée
                log.warning("evenement.invalide id=%s erreur=%s", str(row.get("id"))[:20], str(e).splitlines()[0][:150])
        log.info("production.read n=%d", len(opps))
        return opps

    def get_profile(self) -> StartupProfile:
        return profile_from_api(self.ref.list_all("/profil"), self.ref.list_all("/zones"))

    def get_answers(self) -> list[dict]:
        return [q for q in self.team.list_all("/questions", {"statut": "repondue"}) if q.get("reponse")]

    # ---------- écriture ----------
    def upsert_decision(self, decision: Decision) -> str:
        body = decision_to_strategie(decision)
        rows = self.team.rows(self.team.request("GET", "/strategies", params={"evenement_id": body["evenement_id"]}))
        # on revérifie l'événement : si l'API ignorait le filtre, on ne modifierait pas la stratégie d'un autre
        existing = [r for r in rows if str(r.get("evenement_id")) == str(body["evenement_id"])]
        if not existing:
            self.team.request("POST", "/strategies", body=body)
            log.info("production.strategie.creee evenement=%s decision=%s", body["evenement_id"], body["decision"])
            return "cree"
        current = existing[0]
        if current.get("validation", "en_attente") != "en_attente":   # un humain a tranché : on ne touche à rien
            log.info("production.strategie.skip evenement=%s validation=%s", body["evenement_id"], current["validation"])
            return "deja_validee"
        self.team.request("PATCH", f"/strategies/{current['id']}", body=body)
        log.info("production.strategie.maj evenement=%s decision=%s", body["evenement_id"], body["decision"])
        return "mis_a_jour"

    def log_question(self, question: Question) -> None:
        body = question_to_api(question)
        rows = self.team.rows(self.team.request("GET", "/questions", params={"objet": body["objet"]}))
        existing = [q for q in rows if q.get("objet") == body["objet"]]
        if any(q.get("question") == body["question"] for q in existing):
            return                                        # déjà posée : pas de doublon
        self.team.request("POST", "/questions", body=body)
        log.info("production.question objet=%s", body["objet"])

    def write_logs(self, entries: list[dict]) -> None:
        for i in range(0, len(entries), 500):             # lots de 500 au maximum
            self.team.request("POST", "/logs", body=entries[i:i + 500])

    # ---------- gardien ----------
    def list_strategies(self) -> list[dict]:
        return self.team.list_all("/strategies")

    def restore_strategy(self, body: dict) -> str:
        existing = self.team.rows(self.team.request("GET", "/strategies",
                                                    params={"evenement_id": body["evenement_id"]}))
        if not existing:                                  # supprimée par une autre équipe : on la recrée
            self.team.request("POST", "/strategies", body=body)
            log.warning("production.restore.creation evenement=%s", body["evenement_id"])
            return "restauree_creation"
        self.team.request("PATCH", f"/strategies/{existing[0]['id']}", body=body)   # altérée : on la corrige
        log.warning("production.restore.correction evenement=%s", body["evenement_id"])
        return "restauree_correction"
    