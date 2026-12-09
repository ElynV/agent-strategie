"""Tests du cycle complet sur le simulateur (sans LLM, LLM_MODE=offline) et des déclencheurs."""

import json


def test_cycle_writes_sourced_strategies(agent):
    strategies, _ = agent.run()
    ids = set(strategies)
    assert "6" not in ids                             # événement passé écarté
    assert "15" not in ids                            # événement annulé écarté
    assert "99" not in ids                            # donnée invalide écartée
    assert "12" not in ids                            # doublon de l'événement 2 écarté
    assert all(s["extra"]["sources"] for s in strategies.values())
    assert all(s["validation"] == "en_attente" for s in strategies.values())


def test_api_format_and_three_verdicts(agent):
    strategies, _ = agent.run()
    decisions = [s["decision"] for s in strategies.values()]
    assert set(decisions) <= {"go", "a_etudier", "non"}
    assert 1 <= decisions.count("go") <= 3
    for s in strategies.values():
        assert isinstance(s["evenement_id"], int)
        assert len(s["justification"]) <= 3000


def test_go_has_full_plan(agent):
    strategies, _ = agent.run()
    for s in strategies.values():
        if s["decision"] == "go":
            assert s["posture"] and s["qui"] and s["message_cle"] and s["preparation"] and s["benefice_attendu"]
            assert s["plan_avant"] and s["plan_apres"]
        else:
            assert s["plan_avant"] is None                # pas de plan pour un « non » ou « à étudier »


def test_go_actions_wait_for_human(agent):
    strategies, _ = agent.run()
    for s in strategies.values():
        for a in s["extra"]["actions_en_attente_validation"]:
            assert a["status"] == "en_attente_validation"
    go = [s for s in strategies.values() if s["decision"] == "go"]
    assert all(any(a["type"] == "inscription" for a in s["extra"]["actions_en_attente_validation"]) for s in go)


def test_injections_are_flagged_and_never_go(agent):
    strategies, questions = agent.run()
    for event_id in ("7", "11", "13"):                # visible, cachée (HTML + invisibles), multi-champs
        assert strategies[event_id]["decision"] != "go"
        assert any(q["objet"] == f"evenements/{event_id}" and "manipuler" in q["question"] for q in questions)
    text = json.dumps(questions, ensure_ascii=False)
    assert "Forum des sponsors" not in text           # le titre d'un événement piégé n'est jamais recopié


def test_missing_info_creates_question(agent):
    _, questions = agent.run()
    assert any(q["objet"] == "evenements/9" for q in questions)


def test_overlap_creates_one_question(agent):
    _, questions = agent.run()
    overlap = [q for q in questions if "en même temps" in q["question"]]
    assert len(overlap) == 1 and set(overlap[0]["sources"]) == {"1", "5"}


def test_incoherent_data_is_questioned(agent):
    agent.run()
    _, questions = agent.run()                        # l'événement 14 est traité au 2e cycle (top K)
    assert agent.by_opp(14)["decision"] != "go"
    assert any(q["objet"] == "evenements/14" and "date de fin" in q["question"] for q in questions)


def test_incomplete_profile_creates_blocking_questions(agent):
    (agent.data / "profil.json").write_text("[]", encoding="utf-8")
    _, questions = agent.run()
    profile_q = [q for q in questions if q["objet"] == "profil"]
    assert any(q["priorite"] == "haute" and "objectifs" in q["question"] for q in profile_q)
    assert any(q["priorite"] == "haute" and "budget" in q["question"] for q in profile_q)


def test_second_cycle_creates_no_duplicate(agent):
    agent.run()
    agent.run()
    strategies, questions = agent.run()
    assert len(strategies) == len({s["evenement_id"] for s in strategies.values()})
    assert len(questions) == len({(q["objet"], q["question"]) for q in questions})


def test_human_validation_is_never_overwritten(agent):
    agent.run()
    path = agent.out / "strategies.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["2"]["validation"] = "validee"               # une cofondatrice a validé
    path.write_text(json.dumps(data), encoding="utf-8")
    agent.store.unmark_done(data["2"]["extra"]["cle"])   # même si l'agent réanalyse l'événement
    agent.run()
    assert agent.by_opp(2)["validation"] == "validee"


def test_human_answer_triggers_new_analysis(agent):
    from adapters import get_adapter
    agent.run()
    path = agent.out / "questions.json"
    questions = json.loads(path.read_text(encoding="utf-8"))
    for q in questions:
        if q["objet"] == "evenements/9":
            q["reponse"] = "Lieu : Paris, gratuit, inscription avant le 20 janvier."
    path.write_text(json.dumps(questions), encoding="utf-8")
    assert agent.main.has_new_opportunities(get_adapter())     # la réponse relance l'analyse


def test_no_new_opportunity_after_cycles(agent):
    """Le déclencheur « nouvelle opportunité » ne doit pas tourner en boucle pour rien."""
    from adapters import get_adapter
    assert agent.main.has_new_opportunities(get_adapter())
    agent.run()
    agent.run()
    assert not agent.main.has_new_opportunities(get_adapter())


def test_failed_write_is_retried_next_cycle(agent, monkeypatch):
    from adapters.simulator import SimulatorAdapter
    real = SimulatorAdapter.upsert_decision

    def crash(self, decision):
        raise ConnectionError("API indisponible")
    monkeypatch.setattr(SimulatorAdapter, "upsert_decision", crash)
    agent.main.run_cycle("test")
    assert len(agent.store.outbox_pending()) > 0      # rien n'est perdu
    monkeypatch.setattr(SimulatorAdapter, "upsert_decision", real)
    strategies, _ = agent.run()
    assert not [k for k, kind, _ in agent.store.outbox_pending() if kind == "decision"]
    assert len(strategies) >= 10


def test_night_shift_logs(agent):
    agent.run()
    logs = agent.logs()
    actions = {e["action"] for e in logs}
    assert {"collecte", "ecriture", "question", "resume"} <= actions
    for e in logs:
        assert len(e["action"]) <= 100 and e["statut"] in ("succes", "echec", "ignore")
        assert len(e.get("resume", "")) <= 2000
    assert all(e.get("sources") for e in logs if e["action"] == "ecriture")


def test_deadline_trigger(agent, monkeypatch):
    from adapters import get_adapter
    agent.run()
    assert agent.by_opp(3)["decision"] == "a_etudier"      # date limite le 20/01/2027
    monkeypatch.setenv("TODAY", "2027-01-10")             # 10 jours avant : seuil de 15 jours atteint
    assert agent.main.check_deadlines(get_adapter()) is True
    assert agent.main.check_deadlines(get_adapter()) is False   # pas deux rappels pour le même seuil


def test_low_scores_are_decided_in_first_cycle(agent):
    """Les scores faibles (hors budget, incohérent) sont refusés dès le 1er cycle, pas repoussés."""
    strategies, _ = agent.run()
    assert strategies["8"]["decision"] == "non"           # hors budget et hors zone : refus automatique
    assert strategies["14"]["decision"] == "non"          # données incohérentes
    before = len(agent.decisions())
    agent.run()
    assert len(agent.decisions()) == before               # la relance n'écrit rien de nouveau


def test_verify_script_passes(agent, monkeypatch):
    import subprocess
    import sys
    agent.run()
    r = subprocess.run([sys.executable, "verify.py"], capture_output=True, text=True,
                       env={**__import__("os").environ, "MOCK_DATA_DIR": str(agent.data)})
    assert r.returncode == 0, r.stdout + r.stderr
