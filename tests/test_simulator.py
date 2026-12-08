"""Tests de la partie d'Elyna : simulateur, idempotence et état."""

import importlib

from adapters.simulator import SimulatorAdapter
from models.schemas import Decision, Question, decision_key


def make_decision(key="k1", verdict="attaquer"):
    return Decision(key=key, opportunity_id="opp_001", verdict=verdict, priority=1, score=80,
                    justification="Test", sources=["opp_001"])


def test_reads_valid_opportunities_and_skips_invalid():
    opps = SimulatorAdapter("mock_data").get_opportunities()
    ids = [o.id for o in opps]
    assert "opp_001" in ids
    assert "opp_bad" not in ids          # coût négatif : écarté


def test_reads_profile():
    profile = SimulatorAdapter("mock_data").get_profile()
    assert profile.budget_eur == 1500


def test_upsert_never_creates_duplicates(tmp_path):
    sim = SimulatorAdapter(str(tmp_path))
    sim.upsert_decision(make_decision(verdict="attaquer"))
    sim.upsert_decision(make_decision(verdict="ne_pas_attaquer"))   # même clé
    import json
    data = json.loads((tmp_path / "output" / "decisions.json").read_text())
    assert len(data) == 1
    assert data["k1"]["verdict"] == "ne_pas_attaquer"


def test_question_not_duplicated(tmp_path):
    sim = SimulatorAdapter(str(tmp_path))
    q = Question(context_id="opp_009", question="Quel est le lieu ?")
    sim.log_question(q)
    sim.log_question(q)
    import json
    assert len(json.loads((tmp_path / "output" / "questions.json").read_text())) == 1


def test_decision_key_is_stable():
    opp = SimulatorAdapter("mock_data").get_opportunities()[0]
    assert decision_key(opp, "v1") == decision_key(opp, "v1")
    assert decision_key(opp, "v1") != decision_key(opp, "v2")


def test_store_done_and_outbox(tmp_path, monkeypatch):
    monkeypatch.setenv("STATE_DB", str(tmp_path / "state.db"))
    from state import store
    importlib.reload(store)
    assert not store.is_done("k1")
    store.outbox_put("k1", "decision", {"a": 1})
    assert len(store.outbox_pending()) == 1
    store.outbox_remove("k1")
    store.mark_done("k1")
    assert store.is_done("k1") and store.outbox_pending() == []
