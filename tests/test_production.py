"""Tests de l'adaptateur de production (rôle Elyna), sans réseau : les API sont simulées."""

import io
import json
import urllib.request

import pytest

from adapters.production import ProductionAdapter
from models.schemas import Decision


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("REFERENCE_API_URL", "https://reference.test/api/v1")
    monkeypatch.setenv("REFERENCE_API_KEY", "hk_lecture_test")
    monkeypatch.setenv("TEAM_API_URL", "https://equipe.test/api/v1")
    monkeypatch.setenv("TEAM_API_KEY", "hk_ecriture_test")
    sent, existing = [], {"strategies": []}

    def fake_urlopen(req, timeout=0):
        sent.append((req.get_method(), req.full_url, req.data, dict(req.header_items())))
        if req.get_method() == "GET" and "/evenements" in req.full_url:
            rows = [{"id": 1, "nom": "Salon", "type": "salon", "prix_euros": 10},
                    {"id": 2, "nom": "X", "type": "salon", "prix_euros": -5}]      # invalide : écartée
            return FakeResponse(json.dumps({"data": rows}).encode())
        if req.get_method() == "GET" and "/strategies" in req.full_url:
            return FakeResponse(json.dumps({"data": existing["strategies"]}).encode())
        return FakeResponse(b"{}")
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    return ProductionAdapter(), sent, existing


def decision():
    return Decision(key="k42", opportunity_id="1", verdict="go", priority=1, score=80, justification="Test",
                    sources=["1"])


def test_reads_with_read_key_and_validates(api):
    adapter, sent, _ = api
    assert [o.id for o in adapter.get_opportunities()] == ["1"]
    method, url, _, headers = sent[0]
    assert url.startswith("https://reference.test/api/v1/evenements")
    assert headers["Authorization"] == "Bearer hk_lecture_test"


def test_creates_then_updates_never_duplicates(api):
    adapter, sent, existing = api
    assert adapter.upsert_decision(decision()) == "cree"
    method, url, body, headers = sent[-1]
    assert method == "POST" and url == "https://equipe.test/api/v1/strategies"
    assert headers["Authorization"] == "Bearer hk_ecriture_test"
    assert json.loads(body)["decision"] == "go" and "validation" not in json.loads(body)
    existing["strategies"] = [{"id": 5, "evenement_id": 1, "validation": "en_attente"}]
    assert adapter.upsert_decision(decision()) == "mis_a_jour"
    assert sent[-1][0] == "PATCH" and sent[-1][1].endswith("/strategies/5")


def test_never_touches_human_validation(api):
    adapter, sent, existing = api
    existing["strategies"] = [{"id": 5, "evenement_id": 1, "validation": "validee"}]
    assert adapter.upsert_decision(decision()) == "deja_validee"
    assert sent[-1][0] == "GET"                         # aucune écriture


def test_refuses_missing_key_or_http(monkeypatch):
    monkeypatch.setenv("REFERENCE_API_URL", "http://non-chiffre.test")
    monkeypatch.setenv("REFERENCE_API_KEY", "x")
    with pytest.raises(ValueError):
        ProductionAdapter()


def test_never_patches_another_event_strategy(api):
    """Si l'API ignorait le filtre evenement_id, on ne modifie pas la stratégie d'un autre événement."""
    adapter, sent, existing = api
    existing["strategies"] = [{"id": 9, "evenement_id": 77, "validation": "en_attente"}]
    assert adapter.upsert_decision(decision()) == "cree"
    assert sent[-1][0] == "POST"
