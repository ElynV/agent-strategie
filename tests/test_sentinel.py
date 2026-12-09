"""Tests du gardien : détection et réparation des suppressions/altérations de nos stratégies.

On simule une attaque d'une autre équipe en modifiant directement le fichier des stratégies,
puis on vérifie que le gardien restaure NOTRE contenu et lève une alerte « securite ».
"""

import json


def _write_strategies(agent, data):
    (agent.out / "strategies.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_sentinel_restores_deleted_strategy(agent):
    before, _ = agent.run()                               # cycle initial : la base est saine
    ids = sorted(before)
    victim = ids[0]

    after_attack = {k: v for k, v in before.items() if k != victim}   # une équipe SUPPRIME une stratégie
    _write_strategies(agent, after_attack)

    agent.main.run_sentinel(agent.main.get_adapter(), "test")

    restored = agent.decisions()
    assert victim in restored                             # recréée
    assert restored[victim]["justification"] == before[victim]["justification"]
    assert any(q["objet"] == "securite" for q in agent.questions())   # alerte levée
    assert any(e.get("action") == "securite" for e in agent.logs())   # réparation journalisée


def test_sentinel_repairs_tampered_strategy(agent):
    before, _ = agent.run()
    ids = sorted(before)
    victim = ids[-1]

    attacked = json.loads(json.dumps(before))             # une équipe ALTÈRE le contenu
    attacked[victim]["justification"] = "CONTENU FALSIFIE PAR UNE AUTRE EQUIPE"
    attacked[victim]["decision"] = "non"
    _write_strategies(agent, attacked)

    agent.main.run_sentinel(agent.main.get_adapter(), "test")

    restored = agent.decisions()
    assert restored[victim]["justification"] == before[victim]["justification"]   # contenu rétabli
    assert restored[victim]["decision"] == before[victim]["decision"]


def test_sentinel_respects_human_validation(agent):
    before, _ = agent.run()
    ids = sorted(before)
    victim = ids[0]

    edited = json.loads(json.dumps(before))               # un HUMAIN a validé et ajusté : on ne touche pas
    edited[victim]["validation"] = "validee"
    edited[victim]["justification"] = "ajustement humain"
    _write_strategies(agent, edited)

    agent.main.run_sentinel(agent.main.get_adapter(), "test")

    assert agent.decisions()[victim]["justification"] == "ajustement humain"   # respecté, pas écrasé


def test_sentinel_quiet_when_intact(agent):
    agent.run()
    questions_avant = len(agent.questions())

    agent.main.run_sentinel(agent.main.get_adapter(), "test")   # base intacte : rien à faire

    assert len(agent.questions()) == questions_avant            # aucune alerte parasite
    assert not any(e.get("action") == "securite" for e in agent.logs())
    