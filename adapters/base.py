"""Interface commune : le reste de l'agent ne connaît que ces méthodes."""

from abc import ABC, abstractmethod
from datetime import datetime

from models.schemas import BusinessOpportunity, Decision, Question, StartupProfile


class Adapter(ABC):
    # ----- Lecture (app de référence) -----
    @abstractmethod
    def get_opportunities(self, since: datetime | None = None) -> list[BusinessOpportunity]:
        """Événements de l'agent 4 (seulement les nouveaux si 'since' est donné)."""

    @abstractmethod
    def get_profile(self) -> StartupProfile:
        """Objectifs, budget, disponibilités et zones de la startup."""

    # ----- Lecture (app de l'équipe) -----
    @abstractmethod
    def get_answers(self) -> list[dict]:
        """Questions auxquelles une cofondatrice a répondu : [{"objet": ..., "reponse": ...}]."""

    # ----- Écriture (app de l'équipe) -----
    @abstractmethod
    def upsert_decision(self, decision: Decision) -> str:
        """Crée ou met à jour LA stratégie de l'événement : jamais de doublon.
        Ne touche jamais une stratégie déjà validée ou refusée par un humain.
        Renvoie "cree", "mis_a_jour" ou "deja_validee"."""

    @abstractmethod
    def log_question(self, question: Question) -> None:
        """Enregistre une question (sans doublon)."""

    @abstractmethod
    def write_logs(self, entries: list[dict]) -> None:
        """Écrit des entrées de journal au format Night Shift."""

    # ----- Gardien : surveillance et réparation de nos propres écritures -----
    @abstractmethod
    def list_strategies(self) -> list[dict]:
        """Relit TOUTES les stratégies de l'app de l'équipe (pour détecter suppressions et altérations)."""

    @abstractmethod
    def restore_strategy(self, body: dict) -> str:
        """Réécrit telle quelle une stratégie que l'agent avait produite (après suppression/altération).
        Contrairement à upsert_decision, ne consulte pas l'état humain : c'est une réparation forcée.
        Renvoie "restauree_creation", "restauree_correction" ou "inchangee"."""
        