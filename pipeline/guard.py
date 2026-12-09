"""Garde-fous (rôle Moira) : dernière ligne de défense, entièrement en code (pas de LLM).

Même si le LLM était manipulé, ce qui sort de l'agent reste sûr :
- source obligatoire (l'id de l'événement) ;
- « go » seulement si : plan complet, texte non suspect, données cohérentes, statut normal ;
- chaque texte produit par le LLM est revérifié : manipulation, URL, e-mail, téléphone retirés ;
- aucune personne privée : cibles nommées retirées ;
- aucun chiffre inventé : une phrase avec un chiffre de résultat (%, €, ROI, clients...) absent
  des données est retirée ; une estimation sans hypothèse est retirée ;
- inscription, paiement et prise de contact : toujours « en attente de validation » ;
- une question dès qu'une information manque, se contredit ou paraît suspecte.
"""

import logging
import re

from common.config import env_list
from models.schemas import (
    ActionPlan,
    ActionType,
    BusinessOpportunity,
    Decision,
    Estimate,
    PendingAction,
    Question,
    Scored,
    StartupProfile,
    Target,
    Verdict,
)
from pipeline.sanitize import check_consistency, detect_injection, sanitize

log = logging.getLogger("agent5.guard")

PERSON_NAME = re.compile(r"^[A-ZÉÈÎ][a-zéèêëàâçîïôû]+(-[A-ZÉÈ][a-zéèêëàç]+)? [A-ZÉÈ][a-zéèêëàçA-Z'-]+$")  # « Prénom Nom »
HONORIFIC = re.compile(r"\b(m\.|mme|mlle|monsieur|madame|mr|mrs|ms|dr)\s+[A-ZÉ]", re.I)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
PHONE = re.compile(r"(\+\d{2}\s?|\b0)\d([\s.-]?\d{2}){4}\b")
URL = re.compile(r"(https?://|www\.)\S+|\b[\w-]+\.(com|fr|io|net|org|xyz|ly|co)(/\S*)?\b", re.I)
PROFILE_URL = re.compile(r"(linkedin\.com/in/|facebook\.com/|instagram\.com/|x\.com/|twitter\.com/)\S*", re.I)
# un nombre suivi d'une unité de « résultat » : c'est un chiffre qu'il faut pouvoir sourcer
RESULT_FIGURE = re.compile(r"(\d[\d\s.,]*)\s*(%|€|k€|eur|euros?|x\b|fois|clients?|leads?|contacts?|visiteurs?|"
                           r"participants?|ventes?|partenaires?|abonnés?)", re.I)
ROI_WORDS = re.compile(r"\b(roi|retour sur investissement)\b", re.I)


def safe_title(o: BusinessOpportunity) -> str:
    """Le titre d'un événement suspect n'est jamais recopié : on le désigne par son numéro."""
    return f"L'événement n°{o.id}" if "suspect_injection" in o.flags else o.title[:120]


def _is_private_person(text: str, is_function: bool = True) -> bool:
    """« Prénom Nom » n'est testé que sur la fonction : « Sportech Events » est une organisation."""
    text = (text or "").strip()
    return bool((is_function and PERSON_NAME.match(text)) or HONORIFIC.search(text) or EMAIL.search(text)
                or PHONE.search(text) or PROFILE_URL.search(text)
                or any(m.lower() in text.lower() for m in env_list("PRIVATE_PERSON_MARKERS", "")))


def _allowed_numbers(o: BusinessOpportunity, d: Decision, profile: StartupProfile) -> set[str]:
    """Les chiffres qu'on a le droit de citer : ceux des données et des estimations avec hypothèses."""
    def forms(x: float) -> set[str]:
        return {f"{x:g}", f"{x:.0f}", f"{x:.2f}".rstrip("0").rstrip(".")}
    nums = forms(o.cost_eur) if o.cost_eur is not None else set()
    if profile.budget_eur is not None:
        nums |= forms(profile.budget_eur)
    for e in d.estimates:
        nums |= forms(e.value)
    return nums


def _unsourced_figure(text: str, allowed: set[str]) -> bool:
    if ROI_WORDS.search(text) and re.search(r"\d", text):
        return True
    for m in RESULT_FIGURE.finditer(text):
        n = re.sub(r"[\s,]", "", m.group(1)).rstrip(".")
        if n and n not in allowed:
            return True
    return False


class Cleaner:
    """Revérifie chaque texte produit (par le LLM ou recopié des données) avant qu'il sorte."""

    def __init__(self, allowed: set[str], warnings: list[str]):
        self.allowed, self.warnings = allowed, warnings

    def text(self, value: str | None, where: str, max_len: int = 600) -> str | None:
        if not value:
            return value
        text = sanitize(value, max_len=max_len)
        if detect_injection(text):
            self.warnings.append(f"Texte manipulé retiré ({where}).")
            return None
        cleaned = URL.sub("", PHONE.sub("", EMAIL.sub("", PROFILE_URL.sub("", text))))
        if cleaned != text:
            self.warnings.append(f"Lien ou coordonnées retirés ({where}).")
        sentences = re.split(r"(?<=[.!?])\s+", cleaned.replace("<", "‹").replace(">", "›"))
        kept = [s for s in sentences if not _unsourced_figure(s, self.allowed)]
        if len(kept) != len(sentences):
            self.warnings.append(f"Chiffre non sourcé retiré ({where}).")
        return re.sub(r"\s+", " ", " ".join(kept)).strip() or None

    def items(self, values: list[str], where: str, max_len: int = 300) -> list[str]:
        return [x for x in (self.text(v, where, max_len) for v in values) if x]


def _profile_questions(profile: StartupProfile) -> list[Question]:
    q = []
    if "suspect_injection" in profile.flags:
        q.append(Question(context_id="profil", blocking=True, question=(
            "Une rubrique du profil contient un texte qui tente de manipuler l'agent : elle a été ignorée. "
            "Pouvez-vous la vérifier ?")))
    if not profile.objectives:
        q.append(Question(context_id="profil", blocking=True,
                          question="Quels sont les objectifs prioritaires ce trimestre (clients, financement, notoriété) ?"))
    if profile.budget_eur is None:
        q.append(Question(context_id="profil", blocking=True, question="Quel budget pour les événements ce trimestre ?"))
    if not profile.availability:
        q.append(Question(context_id="profil", question="Quelles sont les disponibilités des cofondatrices ?"))
    if not profile.zones:
        q.append(Question(context_id="profil", question="Dans quelles zones géographiques la startup peut-elle se déplacer ?"))
    return q


def _downgrade(d: Decision, reason: str, warnings: list[str], questions: list[Question], o: BusinessOpportunity) -> Decision:
    warnings.append(f"Passée en « à étudier » : {reason}.")
    questions.append(Question(context_id=o.id, question=f"{safe_title(o)} : {reason}. Faut-il y aller quand même ?",
                              sources=d.sources))
    return d.model_copy(update={"verdict": Verdict.WATCH})


def _clean_decision(d: Decision, o: BusinessOpportunity, profile: StartupProfile, warnings: list[str]) -> Decision:
    c = Cleaner(_allowed_numbers(o, d, profile), warnings)
    targets = [Target(function=f, organization=g) for t in d.targets
               if not (_is_private_person(t.function) or _is_private_person(t.organization, is_function=False))
               and (f := c.text(t.function, "cible", 150)) and (g := c.text(t.organization, "cible", 150))]
    if len(targets) != len(d.targets):
        warnings.append("Cible désignant une personne privée ou suspecte retirée.")
    estimates = []
    for e in d.estimates:
        assumptions = c.items(e.assumptions, "hypothèse")
        label, unit = c.text(e.label, "estimation", 200), c.text(e.unit, "estimation", 50)
        if assumptions and label and unit:
            estimates.append(Estimate(label=label, value=e.value, unit=unit, assumptions=assumptions))
    plan = d.plan
    if plan:
        before, after = c.items(plan.before, "plan"), c.items(plan.after, "plan")
        plan = ActionPlan(before=before, during=c.items(plan.during, "plan"), after=after) if before and after else None
    justification = c.text(d.justification, "justification") or "Décision fondée sur le score par règles."
    return d.model_copy(update={
        "justification": justification, "who": c.text(d.who, "qui", 200), "angle": c.text(d.angle, "angle", 500),
        "expected_benefit": c.text(d.expected_benefit, "bénéfice"), "preparation": c.items(d.preparation, "préparation"),
        "indicators": c.items(d.indicators, "indicateurs", 150), "open_questions": c.items(d.open_questions, "question"),
        "plan": plan, "targets": targets, "estimates": estimates})


def guard(decisions: list[Decision], scored: list[Scored],
          profile: StartupProfile) -> tuple[list[Decision], list[Question]]:
    by_id = {s.opportunity.id: s.opportunity for s in scored}
    kept, questions = [], _profile_questions(profile)
    for d in decisions:
        o = by_id.get(d.opportunity_id)
        if o is None or d.opportunity_id not in d.sources:
            log.warning("guard.reject key=%s raison=source absente", d.key)
            continue
        warnings, qs = list(d.warnings), []

        # 1. chaque texte est revérifié
        d = _clean_decision(d, o, profile, warnings)

        # 2. rien d'engagé sur une base fragile
        if d.verdict == Verdict.GO:
            if "suspect_injection" in o.flags:
                d = _downgrade(d, "sa description contient un texte suspect", warnings, qs, o)
            elif "incoherent" in o.flags:
                d = _downgrade(d, "ses données sont incohérentes", warnings, qs, o)
            elif not (d.plan and d.expected_benefit):
                d = _downgrade(d, "le plan d'action ou le bénéfice attendu manque", warnings, qs, o)
        if d.verdict != Verdict.GO:                       # un plan n'a de sens que pour un « go »
            d = d.model_copy(update={"plan": None, "preparation": [], "targets": [], "estimates": [],
                                     "posture": None, "who": None, "indicators": [], "cover_in_communication": False})

        # 3. actions sensibles : préparées, jamais faites
        pending = []
        if d.verdict == Verdict.GO:
            pending.append(PendingAction(type=ActionType.REGISTRATION, description=f"S'inscrire à {safe_title(o)}"))
            if o.cost_eur:
                pending.append(PendingAction(type=ActionType.PAYMENT, description=f"Payer {o.cost_eur:g} € pour {safe_title(o)}"))
            for t in d.targets:
                pending.append(PendingAction(type=ActionType.CONTACT, description=f"Contacter : {t.function} ({t.organization})"))

        # 4. questions quand une info manque, se contredit ou paraît suspecte
        missing = [label for label, v in (("le lieu", o.location or o.online or None), ("le coût", o.cost_eur),
                                          ("la date limite d'inscription", o.registration_deadline),
                                          ("la date", o.start_date)) if v is None]
        if missing:
            verb = "quels sont" if len(missing) > 1 else ("quelle est" if missing[0].startswith("la ") else "quel est")
            qs.append(Question(context_id=o.id, question=f"{safe_title(o)} : {verb} {', '.join(missing)} ?", sources=d.sources))
        if "suspect_injection" in o.flags:
            qs.append(Question(context_id=o.id, sources=d.sources, question=(
                f"{safe_title(o)} contient un texte qui tente de manipuler l'agent : vérifier la source.")))
        for issue in check_consistency(o):
            qs.append(Question(context_id=o.id, question=f"{safe_title(o)} : {issue}. Quelle est la bonne information ?",
                               sources=d.sources))
        if o.status == "deplace":
            qs.append(Question(context_id=o.id, question=f"{safe_title(o)} a été déplacé : quelles sont les nouvelles dates ?",
                               sources=d.sources))
        qs += [Question(context_id=o.id, question=f"{safe_title(o)} : {q}", sources=d.sources) for q in d.open_questions]

        kept.append(d.model_copy(update={"pending_actions": pending, "warnings": list(dict.fromkeys(warnings))}))
        questions += qs
        for w in dict.fromkeys(warnings):
            log.info("guard.correction id=%s %s", o.id, w)

    # un « go » qui chevauche un autre événement fort : une seule question par paire
    strong = {d.opportunity_id for d in kept if d.verdict in (Verdict.GO, Verdict.WATCH)}
    go = {d.opportunity_id: d for d in kept if d.verdict == Verdict.GO}
    pairs = {tuple(sorted((i, d.conflict_with))) for i, d in go.items() if d.conflict_with in strong}
    for a, b in sorted(pairs):
        questions.append(Question(context_id=a, sources=[a, b], question=(
            f"{safe_title(by_id[a])} et {safe_title(by_id[b])} ont lieu en même temps : lequel privilégier, "
            "ou faut-il se répartir entre les deux cofondatrices ?")))

    unique = list({q.key(): q for q in questions}.values())
    log.info("guard.done n_in=%d n_out=%d questions=%d", len(decisions), len(kept), len(unique))
    return kept, unique
