"""Outils partagés par les tests : chaque test a ses propres fausses données et sa propre mémoire."""

import importlib
import json
import shutil

import pytest


@pytest.fixture
def agent(tmp_path, monkeypatch):
    """Prépare un agent isolé (simulateur, sans LLM, date fixée) et renvoie un objet pour le piloter."""
    shutil.copytree("mock_data", tmp_path / "mock_data", ignore=shutil.ignore_patterns("output"))
    monkeypatch.setenv("API_MODE", "simulateur")
    monkeypatch.setenv("LLM_MODE", "offline")
    monkeypatch.setenv("MOCK_DATA_DIR", str(tmp_path / "mock_data"))
    monkeypatch.setenv("STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("TODAY", "2026-12-08")
    monkeypatch.setenv("LOG_FILE", "")
    from state import store
    importlib.reload(store)
    import main
    importlib.reload(main)

    class Agent:
        out = tmp_path / "mock_data" / "output"
        data = tmp_path / "mock_data"

        def run(self):
            main.run_cycle("test")
            return self.decisions(), self.questions()

        def _read(self, name, default):
            path = self.out / name
            return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default

        def decisions(self):
            """Stratégies écrites, au format de l'API, rangées par id d'événement."""
            return self._read("strategies.json", {})

        def questions(self):
            return self._read("questions.json", [])

        def logs(self):
            return self._read("logs.json", [])

        def by_opp(self, opp_id):
            return self.decisions()[str(opp_id)]

    a = Agent()
    a.main, a.store = main, store
    return a
