"""Score par règles, sans LLM (rôle Mariam), puis détection des chevauchements."""

import logging
from datetime import date

from common.config import env_int, env_list, env_map
from models.schemas import BusinessOpportunity, Scored, StartupProfile

log = logging.getLogger("agent5.score")

# type d'événement -> objectif qu'il sert le mieux : lu dans .env (TYPE_OBJECTIVES), rien en dur
DEFAULT_TYPE_OBJECTIVES = ("meetup:clients,afterwork:clients,salon:clients,conference:notoriete,concours:notoriete,"
                           "appel_a_projets:financement,programme_acceleration:financement,"
                           "rencontre_investisseurs:financement,evenement_sportif:notoriete,webinaire:notoriete")


DEFAULT_POINTS = ("base:50,hors_budget:-40,hors_zone:-25,texte_suspect:-30,incoherent:-30,cout_inconnu:-10,"
                  "lieu_inconnu:-10,sert_objectif:20,dans_zone:15,gratuit:10,date_limite_proche:5")


def score_one(o: BusinessOpportunity, profile: StartupProfile, today: date) -> tuple[int, list[str]]:
    pts = {k: int(v) for k, v in env_map("SCORE_POINTS", DEFAULT_POINTS).items()}
    s, reasons = pts.get("base", 50), []
    if o.cost_eur is None:
        s += pts.get("cout_inconnu", 0)
        reasons.append("coût inconnu")
    elif profile.budget_eur is not None and o.cost_eur > profile.budget_eur:
        s += pts.get("hors_budget", 0)
        reasons.append(f"coût {o.cost_eur:.0f} € > budget {profile.budget_eur:.0f} €")
    elif o.cost_eur == 0:
        s += pts.get("gratuit", 0)
        reasons.append("gratuit")
    online = [x.lower() for x in env_list("ONLINE_LABELS", "en ligne,online,distanciel")]
    if (o.location or o.zone_id or o.online) and (profile.zones or profile.zone_ids):
        in_zone = (o.online or (o.zone_id is not None and o.zone_id in profile.zone_ids)
                   or (o.location or "").lower() in online
                   or any(z.lower() in (o.location or "").lower() for z in profile.zones))
        if in_zone:
            s += pts.get("dans_zone", 0)
            reasons.append(f"dans la zone ({(o.location or 'en ligne')[:40]})")
        else:
            s += pts.get("hors_zone", 0)
            reasons.append(f"hors zone ({(o.location or '?')[:40]})")
    if not (o.location or o.online):
        s += pts.get("lieu_inconnu", 0)
        reasons.append("lieu inconnu")
    if "suspect_injection" in o.flags:
        s += pts.get("texte_suspect", 0)
        reasons.append("texte suspect")
    if "incoherent" in o.flags:
        s += pts.get("incoherent", 0)
        reasons.append("données incohérentes")
    goal = env_map("TYPE_OBJECTIVES", DEFAULT_TYPE_OBJECTIVES).get(o.type.lower())
    if goal and goal in [x.value for x in profile.objectives]:
        s += pts.get("sert_objectif", 0)
        reasons.append(f"sert l'objectif {goal}")
    if o.registration_deadline and (o.registration_deadline - today).days <= env_int("DEADLINE_SOON_DAYS", 7):
        s += pts.get("date_limite_proche", 0)
        reasons.append("date limite proche")
    return max(0, min(100, s)), reasons


def score(opps: list[BusinessOpportunity], profile: StartupProfile, today: date,
          keys: dict[str, str]) -> list[Scored]:
    scored = []
    for o in opps:
        s, reasons = score_one(o, profile, today)
        scored.append(Scored(opportunity=o, key=keys[o.id], score=s, score_reasons=reasons))
    # à score égal : le moins cher d'abord (coût inconnu en dernier), puis la date limite la plus proche
    scored.sort(key=lambda x: (-x.score,
                               x.opportunity.cost_eur if x.opportunity.cost_eur is not None else float("inf"),
                               x.opportunity.registration_deadline or date.max))
    # TOP_K ne limite que les événements qui partiront au LLM ; les scores faibles sont refusés
    # automatiquement dès ce cycle (0 token), au lieu d'être repoussés au cycle suivant
    min_llm = env_int("MIN_SCORE_FOR_LLM", 50)
    top = [s for s in scored if s.score >= min_llm][:env_int("TOP_K", 10)] + [s for s in scored if s.score < min_llm]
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
