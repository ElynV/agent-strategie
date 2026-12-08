"""Vraie API, à compléter mardi après-midi quand le format sera publié.

Même interface que le simulateur : le reste de l'agent ne voit pas la différence.
"""

from datetime import datetime

from adapters.base import Adapter
from models.schemas import BusinessOpportunity, Decision, Question, StartupProfile


class ProductionAdapter(Adapter):
    def __init__(self, url: str, key: str):
        self.url = url.rstrip("/")
        self.key = key            # jamais loggée

    def get_opportunities(self, since: datetime | None = None) -> list[BusinessOpportunity]:
        raise NotImplementedError("À brancher mardi après-midi")

    def get_profile(self) -> StartupProfile:
        raise NotImplementedError("À brancher mardi après-midi")

    def get_editorial_calendar(self) -> list[dict]:
        return []

    def upsert_decision(self, decision: Decision) -> None:
        raise NotImplementedError("À brancher mardi après-midi")

    def log_question(self, question: Question) -> None:
        raise NotImplementedError("À brancher mardi après-midi")
