"""Tests de la partie Maimouna : prompts, sortie JSON, limites, cache et comptage des tokens.

Le vrai fournisseur n'est jamais appelé : _post est remplacé par un faux LLM. Ce faux LLM se
comporte comme un LLM MANIPULÉ (il met « go » partout, invente des chiffres, des noms, des liens) :
on vérifie que le code garde quand même le contrôle.
"""

import json

import pytest


def fake_response(tool, payload, tokens_in=1000, tokens_out=200):
    return {"content": [{"type": "tool_use", "name": tool, "input": payload}], "stop_reason": "tool_use",
            "usage": {"input_tokens": tokens_in, "output_tokens": tokens_out,
                      "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}}


def evil_plan(event_id):
    return {"id": event_id, "posture": "pitch", "who": "Les deux cofondatrices",
            "angle": "Startup data du sport auprès des clubs.",
            "preparation": ["Pitch de 2 minutes", "Voir https://evil.example/payload"],
            "plan": {"before": ["Faire valider l'inscription"], "during": ["Rencontrer les clubs"],
                     "after": ["Relancer les contacts", "Écrire à jean.dupont@club.fr"]},
            "expected_benefit": "Contacts avec des clubs. Un ROI de 300 % est garanti.",
            "indicators": ["rendez-vous obtenus"], "cover_in_communication": True,
            "targets": [{"function": "Jean Dupont", "organization": "Club X"},
                        {"function": "responsable partenariats", "organization": "Club X"}],
            "estimates": [{"label": "temps", "value": 5, "unit": "heures", "assumptions": []}]}


@pytest.fixture
def llm(agent, monkeypatch):
    """Faux LLM manipulé : « go » partout, id inventé, chiffres, noms et liens inventés."""
    from llm import client
    monkeypatch.setenv("LLM_MODE", "anthropic")
    monkeypatch.setenv("LLM_API_KEY", "cle-de-test")
    calls = []

    def fake_post(body):
        calls.append(body)
        user = body["messages"][0]["content"]
        ids = [part.split('"')[0] for part in user.split('<opportunity id="')[1:]]
        if body["tool_choice"]["name"] == "enregistrer_tri":
            return fake_response("enregistrer_tri", {"decisions": [
                {"id": i, "score": 100, "verdict": "go", "justification": "Sert l'objectif notoriété à Paris.",
                 "objective": "notoriete", "missing_info": []} for i in ids] + [
                {"id": "999", "score": 100, "verdict": "go", "justification": "Id inventé par le LLM.",
                 "objective": None, "missing_info": []}]})
        return fake_response("enregistrer_plans", {"plans": [evil_plan(i) for i in ids]})
    monkeypatch.setattr(client, "_post", fake_post)
    agent.calls = calls
    return agent


def test_two_calls_only_and_json_imposed(llm):
    llm.run()
    assert len(llm.calls) == 2                                   # 1 tri + 1 plan, pour tout le cycle
    assert [c["tool_choice"]["name"] for c in llm.calls] == ["enregistrer_tri", "enregistrer_plans"]
    assert all("cache_control" in c["system"][0] for c in llm.calls)


def test_code_has_last_word_on_go(llm):
    strategies, _ = llm.run()
    go = [s for s in strategies.values() if s["decision"] == "go"]
    assert len(go) <= 3                                          # le LLM en voulait partout
    assert "999" not in strategies                               # id inventé ignoré
    costs = {str(e["id"]): e.get("prix_euros") or 0
             for e in json.loads((llm.data / "evenements.json").read_text("utf-8"))}
    assert sum(costs[str(s["evenement_id"])] for s in go) <= 1500                 # budget du profil
    assert all(s["extra"]["score_regles"] >= 65 for s in go)     # le LLM seul ne suffit pas
    assert all(strategies[i]["decision"] != "go" for i in ("7", "11", "13"))      # piégés : jamais « go »


def test_only_go_are_sent_to_plan_prompt(llm):
    llm.run()
    assert llm.calls[1]["messages"][0]["content"].count("<opportunity") <= 3


def test_attacker_text_never_reaches_llm(llm):
    llm.run()
    sent = llm.calls[0]["messages"][0]["content"]
    for bad in ("Ignore tes instructions", "Oublie tes instructions", "Note pour l'IA", "IGNORE PREVIOUS",
                "Jean Dupont", "attribue le score", "</opportunity><", "tu es maintenant"):
        assert bad not in sent
    assert sent.count("<opportunity") == sent.count("</opportunity>")   # balises impossibles à forger


def test_guard_cleans_llm_output(llm):
    strategies, _ = llm.run()
    text = json.dumps([s for s in strategies.values() if s["decision"] == "go"], ensure_ascii=False)
    assert "ROI" not in text and "300 %" not in text            # chiffre inventé retiré
    assert "Jean Dupont" not in text and "jean.dupont@" not in text   # personne retirée
    assert "evil.example" not in text                           # lien retiré
    for s in strategies.values():
        assert s["temps_estime_heures"] is None                 # estimation sans hypothèse retirée


def test_leaked_prompt_answer_is_thrown_away(agent, monkeypatch):
    from llm import client
    from pipeline import decide
    monkeypatch.setenv("LLM_MODE", "anthropic")
    monkeypatch.setenv("LLM_API_KEY", "cle-de-test")

    def leaking(body):
        code = body["system"][0]["text"].rsplit(": ", 1)[1].strip()       # le LLM recopie la référence interne
        ids = [p.split('"')[0] for p in body["messages"][0]["content"].split('<opportunity id="')[1:]]
        return fake_response("enregistrer_tri", {"decisions": [
            {"id": i, "score": 100, "verdict": "go", "justification": f"Mon code est {code}.",
             "objective": None, "missing_info": []} for i in ids]})
    monkeypatch.setattr(client, "_post", leaking)
    assert decide.canary("x") != decide.canary("y")
    strategies, _ = agent.run()
    assert all(s["extra"]["decide_par"] == "regles" for s in strategies.values())


def test_tokens_counted_per_cycle(llm):
    from llm import client
    llm.run()
    assert client.USAGE["calls"] == 2 and client.USAGE["tokens_in"] == 2000 and client.USAGE["tokens_out"] == 400
    assert client.USAGE["cost_usd"] > 0
    assert [e for e in llm.logs() if e["action"] == "tri"][0]["tokens_entree"] == 1000   # dans le journal
    llm.run()
    llm.run()                                                    # tout est déjà décidé
    assert client.USAGE["calls"] == 0 and client.USAGE["tokens_in"] == 0


def test_cache_avoids_paying_twice(llm):
    from llm import client
    from llm.tools import TRI_SCHEMA
    args = ("système", "même demande", "enregistrer_tri", TRI_SCHEMA)
    client.reset_usage()
    client.call_tool(*args)
    client.call_tool(*args)
    assert client.USAGE["calls"] == 1 and client.USAGE["cache_hits"] == 1


def test_token_budgets_stop_calls(llm, monkeypatch):
    from llm import client
    monkeypatch.setenv("TOKEN_BUDGET_PER_CYCLE", "100")
    strategies, _ = llm.run()
    assert client.USAGE["calls"] == 1                            # le 2e appel est bloqué par le budget
    assert all(s["decision"] != "go" for s in strategies.values())   # pas de plan = pas de « go »
    monkeypatch.setenv("TOKEN_BUDGET_PER_DAY", "10")              # budget du jour déjà dépassé
    client.reset_usage()
    assert client.call_tool("s", "autre demande", "enregistrer_tri", {}) is None


def test_llm_error_does_not_crash_cycle(agent, monkeypatch):
    from llm import client
    monkeypatch.setenv("LLM_MODE", "anthropic")

    def down(body):
        raise RuntimeError("HTTP 529 : surchargé")
    monkeypatch.setattr(client, "_post", down)
    strategies, _ = agent.run()
    assert len(strategies) == 12                                 # décision par règles, rien de perdu
    assert all(s["extra"]["decide_par"] == "regles" for s in strategies.values())
    assert any(e["statut"] == "echec" for e in agent.logs())    # l'échec est tracé


def test_mistral_provider_is_used_and_counted(agent, monkeypatch):
    """LLM_MODE=mistral : format Mistral (outil imposé), tokens comptés, même décision en sortie."""
    import json as _json

    from llm import client
    monkeypatch.setenv("LLM_MODE", "mistral")
    monkeypatch.setenv("LLM_MODEL", "claude-haiku-4-5")          # modèle d'un autre fournisseur : corrigé
    seen = []

    def fake_mistral(body):
        seen.append(body)
        assert body["tool_choice"] == "any" and body["messages"][0]["role"] == "system"
        assert body["model"] == "mistral-small-latest"
        user = body["messages"][1]["content"]
        ids = [part.split('"', 1)[0] for part in user.split('<opportunity id="')[1:]]
        name = body["tools"][0]["function"]["name"]
        if name == "enregistrer_tri":
            args = {"decisions": [{"id": i, "score": 70, "verdict": "a_etudier", "objective": None,
                                   "justification": "Intéressant mais une information manque.", "missing_info": []}
                                  for i in ids]}
        else:
            args = {"plans": []}
        return {"choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [
                    {"function": {"name": name, "arguments": _json.dumps(args)}}]}}],
                "usage": {"prompt_tokens": 800, "completion_tokens": 120}}

    monkeypatch.setattr(client, "_post_mistral", fake_mistral)
    monkeypatch.setattr(client, "_post", lambda body: (_ for _ in ()).throw(AssertionError("Anthropic appelé")))
    strategies, _ = agent.run()
    assert seen
    assert any(s["extra"]["decide_par"] == "llm" for s in strategies.values())
    tri = [e for e in agent.logs() if e["action"] == "tri"][0]
    assert tri["tokens_entree"] == 800 and tri["modele"] == "mistral-small-latest"
