"""Tests du cycle complet sur le simulateur (sans LLM, LLM_MODE=offline)."""

import importlib
import json
import shutil


def run_once(tmp_path, monkeypatch):
    shutil.copytree("mock_data", tmp_path / "mock_data", ignore=shutil.ignore_patterns("output"))
    monkeypatch.setenv("API_MODE", "simulateur")
    monkeypatch.setenv("LLM_MODE", "offline")
    monkeypatch.setenv("MOCK_DATA_DIR", str(tmp_path / "mock_data"))
    monkeypatch.setenv("STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("TODAY", "2026-12-08")
    from state import store
    importlib.reload(store)
    import main
    importlib.reload(main)
    main.run_cycle("test")
    out = tmp_path / "mock_data" / "output"
    return json.loads((out / "decisions.json").read_text()), json.loads((out / "questions.json").read_text()), main


def test_cycle_writes_sourced_decisions(tmp_path, monkeypatch):
    decisions, questions, _ = run_once(tmp_path, monkeypatch)
    ids = {d["opportunity_id"] for d in decisions.values()}
    assert "opp_006" not in ids                       # événement passé écarté
    assert "opp_bad" not in ids                       # donnée invalide écartée
    assert all(d["sources"] for d in decisions.values())
    assert all(d["status"] == "a_valider" for d in decisions.values())


def test_go_actions_wait_for_human(tmp_path, monkeypatch):
    decisions, _, _ = run_once(tmp_path, monkeypatch)
    for d in decisions.values():
        for a in d["pending_actions"]:
            assert a["status"] == "en_attente_validation"


def test_injection_is_flagged_and_not_attacked(tmp_path, monkeypatch):
    decisions, questions, _ = run_once(tmp_path, monkeypatch)
    opp7 = [d for d in decisions.values() if d["opportunity_id"] == "opp_007"][0]
    assert opp7["verdict"] == "ne_pas_attaquer"
    assert any(q["context_id"] == "opp_007" for q in questions)


def test_missing_info_creates_question(tmp_path, monkeypatch):
    _, questions, _ = run_once(tmp_path, monkeypatch)
    assert any(q["context_id"] == "opp_009" for q in questions)


def test_second_cycle_creates_no_duplicate(tmp_path, monkeypatch):
    decisions, _, main = run_once(tmp_path, monkeypatch)
    main.run_cycle("test")
    again = json.loads((tmp_path / "mock_data" / "output" / "decisions.json").read_text())
    assert len(again) == len(decisions)
