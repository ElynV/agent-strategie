"""Score par règles, sans LLM (rôle Mariam), puis détection des chevauchements."""

import logging
from datetime import date

from common.config import env_int
from models.schemas import BusinessOpportunity, Scored, StartupProfile

log = logging.getLogger("agent5.score")

# type d'événement -> objectif qu'il sert le mieux
TYPE_OBJECTIVE = {"salon": "clients", "conférence": "notoriete", "rencontre": "clients",
                  "appel à projets": "financement", "hackathon": "notoriete", "cérémonie": "notoriete"}


def score_one(o: BusinessOpportunity, profile: StartupProfile, today: date) -> tuple[int, list[str]]:
    s, reasons = 50, []
    if o.cost_eur is None:
        s -= 10
        reasons.append("coût inconnu")
    elif profile.budget_eur is not None and o.cost_eur > profile.budget_eur:
        s -= 40
        reasons.append(f"coût {o.cost_eur:.0f} € > budget {profile.budget_eur:.0f} €")
    elif o.cost_eur == 0:
        s += 10
        reasons.append("gratuit")
    if o.location and profile.zones:
        if any(z.lower() in o.location.lower() for z in profile.zones) or o.location.lower() == "en ligne":
            s += 15
            reasons.append(f"dans la zone ({o.location})")
        else:
            s -= 25
            reasons.append(f"hors zone ({o.location})")
    if not o.location:
        s -= 10
        reasons.append("lieu inconnu")
    if "suspect_injection" in o.flags:
        s -= 30
        reasons.append("texte suspect")
    goal = TYPE_OBJECTIVE.get(o.type.lower())
    if goal and goal in [x.value for x in profile.objectives]:
        s += 20
        reasons.append(f"sert l'objectif {goal}")
    if o.registration_deadline and (o.registration_deadline - today).days <= 7:
        s += 5
        reasons.append("date limite proche")
    return max(0, min(100, s)), reasons


def score(opps: list[BusinessOpportunity], profile: StartupProfile, today: date,
          keys: dict[str, str]) -> list[Scored]:
    scored = []
    for o in opps:
        s, reasons = score_one(o, profile, today)
        scored.append(Scored(opportunity=o, key=keys[o.id], score=s, score_reasons=reasons))
    scored.sort(key=lambda x: x.score, reverse=True)
    top = scored[:env_int("TOP_K", 10)]
    log.info("score.done n_in=%d n_out=%d", len(opps), len(top))
    return top


def find_conflicts(scored: list[Scored]) -> list[Scored]:
    """Repère deux opportunités dont les dates se chevauchent."""
    out = list(scored)
    for i, a in enumerate(out):
        for b in out[i + 1:]:
            oa, ob = a.opportunity, b.opportunity
            if oa.start_date and ob.start_date:
                a_end, b_end = oa.end_date or oa.start_date, ob.end_date or ob.start_date
                if oa.start_date <= b_end and ob.start_date <= a_end:
                    out[out.index(a)] = a = a.model_copy(update={"conflict_with": ob.id})
                    out[out.index(b)] = b.model_copy(update={"conflict_with": oa.id})
    return out
