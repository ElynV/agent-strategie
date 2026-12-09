"""Traduction entre le format officiel des API et nos classes internes (rôle Elyna).

Un seul endroit connaît les noms de champs de l'API : si la documentation change, on ne
modifie que ce fichier. Utilisé à la fois par le simulateur et par l'adaptateur de production,
donc testé avec les fausses données.

Entrées  : /evenements, /profil, /zones   (app de référence, lecture seule)
Sorties  : /strategies, /questions, /logs (app de l'équipe)
"""

import re
import unicodedata
from datetime import date

from common.config import env_map
from models.schemas import BusinessOpportunity, Decision, Objective, Question, StartupProfile
from pipeline.sanitize import detect_injection, safe_url

DEFAULT_OBJECTIVE_KEYWORDS = ("client:clients,commercial:clients,vente:clients,prospect:clients,"
                              "financ:financement,lever:financement,investiss:financement,subvention:financement,"
                              "notoriet:notoriete,visibilit:notoriete,marque:notoriete,communaut:notoriete")


def _date(value) -> date | None:
    """Accepte "2027-01-21" ou "2027-01-21T09:00:00Z" ; renvoie None si illisible."""
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _num(value) -> float | None:
    try:
        return None if value is None or value == "" else float(value)
    except (TypeError, ValueError):
        return None


# ---------- entrées ----------

def evenement_to_opportunity(row: dict) -> BusinessOpportunity:
    """Un événement de l'API -> BusinessOpportunity. Seuls les champs utiles sont gardés :
    intervenants, criteres, score de l'agent 4, extra... ne sont jamais lus (surface d'attaque)."""
    sources = row.get("sources") if isinstance(row.get("sources"), list) else []
    lieu = ", ".join(str(x) for x in (row.get("lieu"), row.get("ville")) if x)
    return BusinessOpportunity(
        id=str(row["id"]),
        title=str(row.get("nom") or ""),
        type=str(row.get("type") or "autre"),
        start_date=_date(row.get("date_debut")),
        end_date=_date(row.get("date_fin")),
        registration_deadline=_date(row.get("date_limite_inscription")),
        location=lieu or ("en ligne" if row.get("en_ligne") else None),
        zone_id=str(row["zone_id"]) if row.get("zone_id") is not None else None,
        online=bool(row.get("en_ligne")),
        cost_eur=_num(row.get("prix_euros")),
        organizer=row.get("organisateur"),
        description=str(row.get("description") or ""),
        audience=row.get("public_attendu"),
        status=str(row.get("statut") or "a_venir"),
        source_url=safe_url(row.get("url_source") or (str(sources[0]) if sources else None)),
    )


def profile_from_api(profil_rows: list[dict], zone_rows: list[dict]) -> StartupProfile:
    """Les rubriques de /profil et les zones actives de /zones -> StartupProfile."""
    keywords = env_map("OBJECTIVE_KEYWORDS", DEFAULT_OBJECTIVE_KEYWORDS)
    objectives, budget, availability, flags = [], None, [], []
    for r in profil_rows:
        if r.get("deleted_at"):
            continue
        if detect_injection(f"{r.get('titre') or ''} {r.get('contenu') or ''}"):   # donnée, jamais consigne
            if "suspect_injection" not in flags:
                flags.append("suspect_injection")
            continue
        text = unicodedata.normalize("NFKD", f"{r.get('titre') or ''} {r.get('contenu') or ''}".lower())
        rubrique, text = r.get("rubrique"), "".join(c for c in text if not unicodedata.combining(c))
        if rubrique == "objectifs":
            for k, obj in keywords.items():
                if k in text and obj in [o.value for o in Objective] and Objective(obj) not in objectives:
                    objectives.append(Objective(obj))
        elif rubrique == "budget" and budget is None:
            budget = _num(r.get("valeur"))
            if budget is None:                        # « 1 500 € » écrit dans le texte
                m = re.search(r"(\d[\d\s.]*)\s*(€|eur)", text)
                budget = _num(re.sub(r"[\s.]", "", m.group(1))) if m else None
        elif rubrique == "disponibilites" and r.get("contenu"):
            availability.append(str(r["contenu"]))
    zones = sorted((z for z in zone_rows if z.get("active", True) and not z.get("deleted_at")
                    and not detect_injection(str(z.get("nom") or ""))), key=lambda z: z.get("priorite") or 2)
    return StartupProfile(objectives=objectives, budget_eur=budget,
                          availability=" ; ".join(availability)[:1000] or None,
                          zones=[str(z.get("nom")) for z in zones if z.get("nom")],
                          zone_ids=[str(z["id"]) for z in zones if z.get("id") is not None], flags=flags)


# ---------- sorties ----------

def _bullets(items: list[str]) -> str | None:
    return "\n".join(f"- {x}" for x in items)[:3000] or None


def decision_to_strategie(d: Decision) -> dict:
    """Decision -> entrée /strategies. Les champs de validation humaine ne sont JAMAIS envoyés."""
    hours = next((e for e in d.estimates if "heure" in e.unit.lower()), None)
    assumptions = [a for e in d.estimates for a in e.assumptions]
    event_id = int(d.opportunity_id) if d.opportunity_id.isdigit() else d.opportunity_id
    plan = d.plan
    return {
        "evenement_id": event_id,
        "decision": d.verdict.value,
        "justification": d.justification[:3000],
        "objectif": d.objective.value if d.objective else None,
        "posture": d.posture.value if d.posture else None,
        "qui": d.who,
        "message_cle": d.angle,
        "interlocuteurs_cibles": [f"{t.function} ({t.organization})" for t in d.targets],
        "preparation": d.preparation,
        "plan_avant": _bullets(plan.before) if plan else None,
        "plan_pendant": _bullets(plan.during) if plan else None,
        "plan_apres": _bullets(plan.after) if plan else None,
        "a_couvrir_en_communication": d.cover_in_communication,
        "cout_estime_euros": d.cost_eur,
        "temps_estime_heures": hours.value if hours else None,
        "hypotheses": " ; ".join(assumptions)[:3000] or None,
        "benefice_attendu": d.expected_benefit,
        "indicateurs": d.indicators,
        "extra": {
            "cle": d.key, "priorite": d.priority, "score_regles": d.score, "score_llm": d.llm_score,
            "decide_par": d.decided_by, "sources": d.sources, "chevauche": d.conflict_with,
            "actions_en_attente_validation": [a.model_dump(mode="json") for a in d.pending_actions],
            "estimations": [e.model_dump(mode="json") for e in d.estimates],
            "questions": d.open_questions, "corrections_garde_fous": d.warnings,
        },
    }


def question_to_api(q: Question) -> dict:
    objet = q.context_id if q.context_id in ("profil", "securite") else f"evenements/{q.context_id}"
    return {"question": q.question[:2000], "objet": objet, "sources": q.sources[:50],
            "priorite": "haute" if q.blocking else "normale", "statut": "ouverte", "extra": {"cle": q.key()}}
    