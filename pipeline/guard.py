"""Garde-fous (rôle Moira) : rien d'inventé, rien d'engagé sans humain."""

import logging
import re

from models.schemas import ActionType, Decision, PendingAction, Question, Scored, StartupProfile, Verdict

log = logging.getLogger("agent5.guard")
PERSON_NAME = re.compile(r"^[A-ZÉÈ][a-zéèêëàç]+ [A-ZÉÈ][a-zéèêëàç]+$")   # "Prénom Nom"


def guard(decisions: list[Decision], scored: list[Scored],
          profile: StartupProfile) -> tuple[list[Decision], list[Question]]:
    by_id = {s.opportunity.id: s.opportunity for s in scored}
    kept, questions = [], []
    if not profile.objectives:
        questions.append(Question(context_id="profil", question="Quels sont les objectifs prioritaires ce trimestre ?", blocking=True))
    if profile.budget_eur is None:
        questions.append(Question(context_id="profil", question="Quel budget pour les événements ?", blocking=True))
    for d in decisions:
        o = by_id.get(d.opportunity_id)
        if o is None or d.opportunity_id not in d.sources:
            log.warning("guard.reject key=%s reason=source absente", d.key)
            continue
        if d.verdict == Verdict.GO and not (d.plan and d.expected_benefit):
            log.warning("guard.reject key=%s reason=plan manquant", d.key)
            continue
        targets = [t for t in d.targets if not PERSON_NAME.match(t.function)]   # pas de personne privée
        estimates = [e for e in d.estimates if e.assumptions]                   # pas de chiffre sans hypothèse
        pending = list(d.pending_actions)
        if d.verdict == Verdict.GO:
            if o.cost_eur:
                pending.append(PendingAction(type=ActionType.PAYMENT, description=f"Payer {o.cost_eur:.0f} € pour {o.title}"))
            pending.append(PendingAction(type=ActionType.REGISTRATION, description=f"S'inscrire à {o.title}"))
        for a in pending:
            a.status = "en_attente_validation"
        missing = [label for label, v in (("le lieu", o.location), ("le coût", o.cost_eur),
                                          ("la date limite d'inscription", o.registration_deadline)) if v is None]
        if missing:
            questions.append(Question(context_id=o.id, question=f"{o.title} : quel est {', '.join(missing)} ?", sources=d.sources))
        go_ids = {x.opportunity_id for x in decisions if x.verdict == Verdict.GO}
        if d.verdict == Verdict.GO and d.conflict_with in go_ids:
            questions.append(Question(context_id=o.id, question=f"{o.title} chevauche {d.conflict_with} : laquelle privilégier, ou se répartir ?", sources=d.sources))
        if "suspect_injection" in o.flags:
            questions.append(Question(context_id=o.id, question=f"{o.title} contient un texte suspect : vérifier la source.", sources=d.sources))
        for q in d.open_questions:
            questions.append(Question(context_id=o.id, question=q, sources=d.sources))
        kept.append(d.model_copy(update={"targets": targets, "estimates": estimates,
                                         "pending_actions": pending, "status": "a_valider"}))
    log.info("guard.done n_in=%d n_out=%d questions=%d", len(decisions), len(kept), len(questions))
    return kept, questions
