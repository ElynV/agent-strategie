"""Simulateur : même interface que la vraie API, mais sur des fichiers JSON locaux.

Lecture  : mock_data/opportunities.json et mock_data/profile.json
Écriture : mock_data/output/decisions.json et mock_data/output/questions.json
"""

import json
import logging
from datetime import datetime
from pathlib import Path

from pydantic import ValidationError

from adapters.base import Adapter
from models.schemas import BusinessOpportunity, Decision, Question, StartupProfile

log = logging.getLogger("agent5.simulator")


class SimulatorAdapter(Adapter):
    def __init__(self, data_dir: str = "mock_data"):
        self.data_dir = Path(data_dir)
        self.out_dir = self.data_dir / "output"
        self.out_dir.mkdir(parents=True, exist_ok=True)

    # ---------- outils internes ----------
    def _read_json(self, path: Path, default):
        if not path.exists():
            return default
        return json.loads(path.read_text(encoding="utf-8"))

    def _write_json(self, path: Path, data) -> None:
        # écriture dans un fichier temporaire puis renommage : pas de fichier à moitié écrit
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    # ---------- lecture ----------
    def get_opportunities(self, since: datetime | None = None) -> list[BusinessOpportunity]:
        rows = self._read_json(self.data_dir / "opportunities.json", [])
        opps = []
        for row in rows:
            try:
                opps.append(BusinessOpportunity.model_validate(row))
            except ValidationError as e:
                # une donnée invalide est loggée puis écartée : le cycle continue
                log.warning("opportunity.invalid id=%s error=%s", row.get("id"), e.errors()[0]["msg"])
        # le simulateur n'a pas de date d'ajout : 'since' est ignoré ici,
        # le dédoublonnage se fait par la clé d'idempotence (state/store.py)
        log.info("simulator.read n=%d", len(opps))
        return opps

    def get_profile(self) -> StartupProfile:
        return StartupProfile.model_validate(self._read_json(self.data_dir / "profile.json", {}))

    def get_editorial_calendar(self) -> list[dict]:
        return self._read_json(self.data_dir / "editorial_calendar.json", [])

    # ---------- écriture ----------
    def upsert_decision(self, decision: Decision) -> None:
        path = self.out_dir / "decisions.json"
        decisions = self._read_json(path, {})
        decisions[decision.key] = decision.model_dump(mode="json")   # même clé = remplacée
        self._write_json(path, decisions)
        log.info("simulator.upsert key=%s verdict=%s", decision.key, decision.verdict.value)

    def log_question(self, question: Question) -> None:
        path = self.out_dir / "questions.json"
        questions = self._read_json(path, [])
        item = question.model_dump(mode="json")
        if item not in questions:                                    # pas de question en double
            questions.append(item)
            self._write_json(path, questions)
        log.info("simulator.question context=%s", question.context_id)
