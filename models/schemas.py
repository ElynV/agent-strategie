"""Schémas de données internes de l'Agent 5 : le contrat entre tous les modules.

Les noms officiels de l'API (evenements, strategies, questions, logs) sont traduits dans
adapters/mapping.py : le reste du code ne manipule que ces classes.
Toute modification de ce fichier passe par une PR relue par toute l'équipe.
"""

import hashlib
from datetime import date
from enum import Enum

from pydantic import BaseModel, Field

# ---------- Entrées (lues via l'adaptateur) ----------


class BusinessOpportunity(BaseModel):
    """Un événement repéré par l'agent 4 (route /evenements)."""
    id: str
    title: str = Field(min_length=1)
    type: str = "autre"                        # meetup, salon, conference, appel_a_projets...
    start_date: date | None = None
    end_date: date | None = None
    registration_deadline: date | None = None
    location: str | None = None                # lieu ou ville
    zone_id: str | None = None
    online: bool = False
    cost_eur: float | None = Field(default=None, ge=0)
    organizer: str | None = None               # une organisation, jamais une personne privée
    description: str = ""
    audience: str | None = None                # public attendu
    status: str = "a_venir"                    # a_venir, complet, annule, deplace, termine
    source_url: str | None = None
    human_answer: str | None = None            # réponse d'une cofondatrice à une question de l'agent
    flags: list[str] = []                      # ex. "suspect_injection" (rempli par sanitize)


class Objective(str, Enum):
    CLIENTS = "clients"
    FUNDING = "financement"
    AWARENESS = "notoriete"


class StartupProfile(BaseModel):
    """Profil de la startup (routes /profil et /zones)."""
    objectives: list[Objective] = []           # vide = question à poser
    budget_eur: float | None = None            # None = question à poser
    availability: str | None = None            # None = question à poser
    zones: list[str] = []                      # noms des zones actives, la plus prioritaire d'abord
    zone_ids: list[str] = []
    flags: list[str] = []                      # ex. "suspect_injection" : un texte du profil a été écarté


# ---------- Sorties (écrites via l'adaptateur) ----------


class Verdict(str, Enum):
    """Valeurs imposées par l'API /strategies."""
    GO = "go"                                  # « on y va »
    WATCH = "a_etudier"                        # « à surveiller »
    NO_GO = "non"                              # « on n'y va pas »


class Posture(str, Enum):
    PARTICIPATION = "participation"
    PITCH = "pitch"
    TALK = "prise_de_parole"
    BOOTH = "stand"
    SPONSORING = "sponsoring"
    OTHER = "autre"


class ActionType(str, Enum):
    REGISTRATION = "inscription"
    PAYMENT = "paiement"
    CONTACT = "prise_contact"


class Estimate(BaseModel):
    label: str = Field(max_length=200)
    value: float = Field(ge=0, le=100_000)
    unit: str = Field(max_length=50)
    assumptions: list[str] = Field(min_length=1)   # pas d'estimation sans hypothèse


class Target(BaseModel):
    function: str = Field(max_length=150)      # ex. "responsable partenariats"
    organization: str = Field(max_length=150)  # jamais une personne privée


class PendingAction(BaseModel):
    type: ActionType
    description: str
    status: str = "en_attente_validation"      # un humain valide toujours


class ActionPlan(BaseModel):
    before: list[str] = Field(min_length=1, max_length=6)
    during: list[str] = Field(default=[], max_length=6)
    after: list[str] = Field(min_length=1, max_length=6)


class Decision(BaseModel):
    """Une décision écrite dans la base de stratégie."""
    key: str                                   # clé d'idempotence, voir decision_key()
    opportunity_id: str
    verdict: Verdict
    priority: int = Field(ge=1)
    score: int = Field(ge=0, le=100)           # score par règles (sans IA)
    llm_score: int | None = Field(default=None, ge=0, le=100)
    justification: str
    decided_by: str = "regles"                 # "regles" ou "llm"
    objective: Objective | None = None
    posture: Posture | None = None
    who: str | None = None                     # quelle(s) cofondatrice(s)
    angle: str | None = None                   # message clé
    preparation: list[str] = []
    plan: ActionPlan | None = None             # obligatoire si verdict = go (contrôlé par guard)
    expected_benefit: str | None = None
    indicators: list[str] = []
    cover_in_communication: bool = False       # à transmettre à l'agent 2
    estimates: list[Estimate] = []
    targets: list[Target] = []
    pending_actions: list[PendingAction] = []
    conflict_with: str | None = None
    cost_eur: float | None = None              # coût connu de l'événement (sourcé)
    sources: list[str] = Field(min_length=1)   # tout fait est sourcé
    open_questions: list[str] = []
    warnings: list[str] = []                   # ce que les garde-fous ont corrigé


class Question(BaseModel):
    """Une question posée quand une information manque ou se contredit."""
    context_id: str                            # id de l'événement, ou "profil"
    question: str = Field(max_length=2000)
    blocking: bool = False
    sources: list[str] = []

    def key(self) -> str:
        """Clé d'idempotence d'une question : même question = même clé."""
        return "q_" + hashlib.sha256(f"{self.context_id}|{self.question}".encode()).hexdigest()[:30]


def decision_key(opportunity: BusinessOpportunity, prompt_version: str) -> str:
    """Même événement inchangé + même prompt = même clé, donc pas de doublon."""
    raw = opportunity.model_dump_json(exclude={"flags"}) + "|" + prompt_version
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


class Scored(BaseModel):
    """Une opportunité après le score par règles (sans LLM)."""
    opportunity: BusinessOpportunity
    key: str
    score: int = Field(ge=0, le=100)
    score_reasons: list[str] = []
    conflict_with: str | None = None


# ---------- Réponses attendues du LLM (vérifiées avant usage) ----------


class LlmTriItem(BaseModel):
    """Réponse du prompt de tri pour une opportunité."""
    id: str
    score: int = Field(ge=0, le=100)
    verdict: Verdict
    justification: str = Field(min_length=10, max_length=600)
    objective: Objective | None = None
    missing_info: list[str] = Field(default=[], max_length=5)


class LlmPlanItem(BaseModel):
    """Réponse du prompt de plan d'action pour une opportunité retenue."""
    id: str
    posture: Posture
    who: str = Field(min_length=3, max_length=200)
    angle: str = Field(min_length=5, max_length=500)
    preparation: list[str] = Field(min_length=1, max_length=6)
    plan: ActionPlan
    expected_benefit: str = Field(min_length=5, max_length=600)
    indicators: list[str] = Field(default=[], max_length=5)
    cover_in_communication: bool = False
    targets: list[Target] = Field(default=[], max_length=5)
    estimates: list[Estimate] = Field(default=[], max_length=5)
