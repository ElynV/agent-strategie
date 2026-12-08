"""Schémas de données de l'Agent 5 : le contrat entre tous les modules.

Toute modification de ce fichier passe par une PR relue par toute l'équipe.
"""

import hashlib
from datetime import date
from enum import Enum

from pydantic import BaseModel, Field


# ---------- Entrées (lues via l'adaptateur) ----------

class BusinessOpportunity(BaseModel):
    """Une opportunité business repérée par l'agent 4."""
    id: str
    title: str
    type: str                                  # salon, conférence, rencontre...
    start_date: date | None = None
    end_date: date | None = None
    registration_deadline: date | None = None
    location: str | None = None
    cost_eur: float | None = Field(default=None, ge=0)
    organizer: str | None = None               # une organisation, jamais une personne privée
    description: str = ""
    source_url: str | None = None
    flags: list[str] = []                      # ex. "suspect_injection" (rempli par Moira)


class Objective(str, Enum):
    CLIENTS = "clients"
    FUNDING = "financement"
    AWARENESS = "notoriete"


class StartupProfile(BaseModel):
    """Profil et objectifs de la startup."""
    objectives: list[Objective] = []           # vide = question à poser
    budget_eur: float | None = None            # None = question à poser
    availability: str | None = None            # disponibilités des cofondatrices
    zones: list[str] = []


# ---------- Sorties (écrites via l'adaptateur) ----------

class Verdict(str, Enum):
    GO = "attaquer"
    NO_GO = "ne_pas_attaquer"


class ActionType(str, Enum):
    REGISTRATION = "inscription"
    PAYMENT = "paiement"
    CONTACT = "prise_contact"


class Estimate(BaseModel):
    label: str
    value: float
    unit: str
    assumptions: list[str] = Field(min_length=1)   # pas d'estimation sans hypothèse


class Target(BaseModel):
    function: str                              # ex. "responsable partenariats"
    organization: str                          # jamais une personne privée


class PendingAction(BaseModel):
    type: ActionType
    description: str
    status: str = "en_attente_validation"      # un humain valide toujours


class ActionPlan(BaseModel):
    before: list[str] = Field(min_length=1)
    during: list[str] = []
    after: list[str] = Field(min_length=1)


class Decision(BaseModel):
    """Une décision écrite dans la base de stratégie."""
    key: str                                   # clé d'idempotence, voir decision_key()
    opportunity_id: str
    verdict: Verdict
    priority: int = Field(ge=1)
    score: int = Field(ge=0, le=100)
    justification: str
    objective: Objective | None = None
    angle: str | None = None
    plan: ActionPlan | None = None             # obligatoire si verdict = attaquer (contrôlé par Moira)
    expected_benefit: str | None = None
    estimates: list[Estimate] = []
    targets: list[Target] = []
    pending_actions: list[PendingAction] = []
    conflict_with: str | None = None
    sources: list[str] = Field(min_length=1)   # tout fait est sourcé
    status: str = "a_valider"
    open_questions: list[str] = []


class Question(BaseModel):
    """Une question posée quand une information manque ou se contredit."""
    context_id: str                            # id de l'opportunité ou clé de la décision
    question: str
    blocking: bool = False
    sources: list[str] = []


def decision_key(opportunity: BusinessOpportunity, prompt_version: str) -> str:
    """Même opportunité inchangée + même prompt = même clé, donc pas de doublon."""
    raw = opportunity.model_dump_json(exclude={"flags"}) + "|" + prompt_version
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


class Scored(BaseModel):
    """Une opportunité après le score par règles (sans LLM)."""
    opportunity: BusinessOpportunity
    key: str                                   # clé d'idempotence de la future décision
    score: int = Field(ge=0, le=100)
    score_reasons: list[str] = []
    conflict_with: str | None = None