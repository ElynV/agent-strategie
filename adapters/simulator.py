"""Simulateur : même interface et MÊME FORMAT que les vraies API, sur des fichiers JSON locaux.

Lecture  : mock_data/evenements.json, profil.json, zones.json (format de l'app de référence)
Écriture : mock_data/output/strategies.json, questions.json, logs.json (format de l'app d'équipe)
Pour simuler une réponse humaine : remplir "reponse" d'une question dans output/questions.json.
"""

import json
import logging
from datetime import datetime
from pathlib import Path

from adapters.base import Adapter
from adapters.mapping import decision_to_strategie, evenement_to_opportunity, profile_from_api, question_to_api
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
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise RuntimeError(f"{path.name} illisible (JSON cassé) : {e}") from None

    def _write_json(self, path: Path, data) -> None:
        # écriture dans un fichier temporaire puis renommage : pas de fichier à moitié écrit
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    # ---------- lecture ----------
    def get_opportunities(self, since: datetime | None = None) -> list[BusinessOpportunity]:
        opps = []
        for row in self._read_json(self.data_dir / "evenements.json", []):
            try:
                opps.append(evenement_to_opportunity(row))
            except Exception as e:                       # donnée invalide : loggée puis écartée
                log.warning("evenement.invalide id=%s erreur=%s", str(row.get("id"))[:20], str(e).splitlines()[0][:150])
        # le simulateur n'a pas de date d'ajout : 'since' est ignoré ici,
        # le dédoublonnage se fait par la clé d'idempotence (state/store.py)
        log.info("simulator.read n=%d", len(opps))
        return opps

    def get_profile(self) -> StartupProfile:
        return profile_from_api(self._read_json(self.data_dir / "profil.json", []),
                                self._read_json(self.data_dir / "zones.json", []))

    def get_answers(self) -> list[dict]:
        return [q for q in self._read_json(self.out_dir / "questions.json", []) if q.get("reponse")]

    # ---------- écriture ----------
    def upsert_decision(self, decision: Decision) -> str:
        path = self.out_dir / "strategies.json"
        strategies = self._read_json(path, {})
        body = decision_to_strategie(decision)
        key = str(body["evenement_id"])                   # une seule stratégie par événement
        old = strategies.get(key)
        if old and old.get("validation", "en_attente") != "en_attente":
            log.info("simulator.skip evenement=%s raison=déjà %s par un humain", key, old["validation"])
            return "deja_validee"
        strategies[key] = body | {"validation": "en_attente"}
        self._write_json(path, strategies)
        log.info("simulator.upsert evenement=%s decision=%s", key, body["decision"])
        return "mis_a_jour" if old else "cree"

    def log_question(self, question: Question) -> None:
        path = self.out_dir / "questions.json"
        questions = self._read_json(path, [])
        body = question_to_api(question)
        if any(q["question"] == body["question"] and q["objet"] == body["objet"] for q in questions):
            return                                        # pas de question en double
        questions.append(body | {"id": len(questions) + 1, "reponse": None})
        self._write_json(path, questions)
        log.info("simulator.question objet=%s", body["objet"])

    def write_logs(self, entries: list[dict]) -> None:
        path = self.out_dir / "logs.json"
        self._write_json(path, self._read_json(path, []) + entries)

    # ---------- gardien ----------
    def list_strategies(self) -> list[dict]:
        return list(self._read_json(self.out_dir / "strategies.json", {}).values())

    def restore_strategy(self, body: dict) -> str:
        path = self.out_dir / "strategies.json"
        strategies = self._read_json(path, {})
        key = str(body["evenement_id"])
        created = key not in strategies
        validation = strategies.get(key, {}).get("validation", "en_attente")
        strategies[key] = body | {"validation": validation}
        self._write_json(path, strategies)
        status = "restauree_creation" if created else "restauree_correction"
        log.warning("simulator.restore evenement=%s type=%s", key, status)
        return status
    