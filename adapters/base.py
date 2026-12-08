"""Interface commune : le reste de l'agent ne connaît que ces 5 méthodes."""

from abc import ABC, abstractmethod
from datetime import datetime

from models.schemas import BusinessOpportunity, Decision, Question, StartupProfile


class Adapter(ABC):
    # ----- Lecture -----
    @abstractmethod
    def get_opportunities(self, since: datetime | None = None) -> list[BusinessOpportunity]:
        """Opportunités business de l'agent 4 (seulement les nouvelles si 'since' est donné)."""

    @abstractmethod
    def get_profile(self) -> StartupProfile:
        """Objectifs, budget, disponibilités et zones de la startup."""

    @abstractmethod
    def get_editorial_calendar(self) -> list[dict]:
        """Calendrier éditorial de l'agent 2 (facultatif)."""

    # ----- Écriture -----
    @abstractmethod
    def upsert_decision(self, decision: Decision) -> None:
        """Crée ou remplace la décision qui a la même clé : jamais de doublon."""

    @abstractmethod
    def log_question(self, question: Question) -> None:
        """Enregistre une question."""
