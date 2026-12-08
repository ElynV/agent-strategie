"""Décision (rôle Maimouna). Le LLM ne voit que les opportunités au-dessus du seuil.

En dessous du seuil : refus automatique, sans LLM (0 token).
En mode offline : décision par règles, pour tester sans clé.
"""

import json
import logging
from pathlib import Path

from common.config import env_int, env_str
from llm.client import complete_json
from models.schemas import ActionPlan, Decision, Objective, Scored, StartupProfile, Target, Verdict

log = logging.getLogger("agent5.decide")
USAGE = {"tokens_in": 0, "tokens_out": 0, "calls": 0}


def _as_llm_input(s: Scored) -> str:
    o = s.opportunity
    fields = {"id": o.id, "titre": o.title, "type": o.type, "début": str(o.start_date),
              "fin": str(o.end_date), "date_limite": str(o.registration_deadline), "lieu": o.location,
              "coût_eur": o.cost_eur, "organisateur": o.organizer, "score_règles": s.score}
    if "suspect_injection" not in o.flags:                 # pas de description si suspecte
        fields["description"] = o.description[:300]
    return f'<opportunity id="{o.id}">{json.dumps(fields, ensure_ascii=False)}</opportunity>'


def _offline(s: Scored, go: bool) -> dict:
    """Décision par règles quand LLM_MODE=offline : seules les meilleures sont attaquées."""
    o = s.opportunity
    if not go:
        return {"id": o.id, "verdict": "ne_pas_attaquer",
                "justification": "Moins prioritaire que les opportunités retenues : " + ", ".join(s.score_reasons) + ".",
                "open_questions": []}
    return {"id": o.id, "verdict": "attaquer",
            "justification": "Retenue par les règles : " + ", ".join(s.score_reasons) + ".",
            "objective": None, "angle": f"Se présenter comme startup sport auprès de {o.organizer}.",
            "plan": {"before": ["Préparer un pitch de 2 minutes", "Valider la participation avec une cofondatrice"],
                     "during": ["Rencontrer les responsables partenariats présents"],
                     "after": ["Relancer les contacts pris sous 7 jours"]},
            "expected_benefit": "Visibilité et contacts dans l'écosystème sport.",
            "targets": [{"function": "responsable partenariats", "organization": o.organizer or "organisateur"}],
            "open_questions": []}


def decide(scored: list[Scored], profile: StartupProfile) -> list[Decision]:
    threshold = env_int("MIN_SCORE_FOR_LLM", 50)
    to_llm = [s for s in scored if s.score >= threshold]
    decisions = []
    for rank, s in enumerate(scored, start=1):              # refus automatiques
        if s.score < threshold:
            decisions.append(Decision(
                key=s.key, opportunity_id=s.opportunity.id, verdict=Verdict.NO_GO, priority=rank,
                score=s.score, justification="Score insuffisant : " + ", ".join(s.score_reasons) + ".",
                conflict_with=s.conflict_with, sources=[s.opportunity.id] + ([s.opportunity.source_url] if s.opportunity.source_url else [])))
    if not to_llm:
        return decisions
    system = Path(f"llm/prompts/decide_{env_str('PROMPT_VERSION', 'v1')}.txt").read_text(encoding="utf-8")
    user = ("Profil : " + profile.model_dump_json() + "\n" + "\n".join(_as_llm_input(s) for s in to_llm))
    answer, usage = complete_json(system, user)              # UN seul appel pour toutes
    if answer is not None:
        USAGE["calls"] += 1
    USAGE["tokens_in"] += usage["tokens_in"]
    USAGE["tokens_out"] += usage["tokens_out"]
    by_id = {d["id"]: d for d in (answer or {}).get("decisions", [])}
    max_go, go_score = env_int("MAX_GO_PER_CYCLE", 3), env_int("GO_SCORE", 80)
    for rank, s in enumerate(to_llm, start=1):
        d = by_id.get(s.opportunity.id) or _offline(s, go=rank <= max_go and s.score >= go_score)
        o = s.opportunity
        try:
            decisions.append(Decision(
                key=s.key, opportunity_id=o.id, verdict=Verdict(d["verdict"]), priority=rank, score=s.score,
                justification=d["justification"],
                objective=Objective(d["objective"]) if d.get("objective") in [x.value for x in Objective] else None,
                angle=d.get("angle"), plan=ActionPlan(**d["plan"]) if d.get("plan") else None,
                expected_benefit=d.get("expected_benefit"),
                targets=[Target(**t) for t in d.get("targets", [])],
                conflict_with=s.conflict_with, open_questions=d.get("open_questions", []),
                sources=[o.id] + ([o.source_url] if o.source_url else [])))
        except Exception as e:
            log.warning("decide.invalid id=%s error=%s", o.id, e)
    log.info("decide.done n_llm=%d tokens_in=%d tokens_out=%d", len(to_llm), USAGE["tokens_in"], USAGE["tokens_out"])
    return decisions
