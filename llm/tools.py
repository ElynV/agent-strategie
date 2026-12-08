"""Formats JSON imposés au LLM (rôle Maimouna).

Le modèle est obligé de remplir un de ces « outils » : sa réponse a donc toujours la bonne forme
(valeurs permises, longueurs maximales). Le contenu est ensuite revérifié par Pydantic
(models/schemas.py : LlmTriItem, LlmPlanItem), puis par les garde-fous.
"""

VERDICTS = ["go", "a_etudier", "non"]
OBJECTIVES = ["clients", "financement", "notoriete"]
POSTURES = ["participation", "pitch", "prise_de_parole", "stand", "sponsoring", "autre"]


def _text(max_len: int) -> dict:
    return {"type": "string", "maxLength": max_len}


def _list(max_items: int, max_len: int = 300) -> dict:
    return {"type": "array", "maxItems": max_items, "items": _text(max_len)}


TRI_TOOL = "enregistrer_tri"
TRI_SCHEMA = {
    "type": "object",
    "properties": {
        "decisions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": _text(50),
                    "score": {"type": "integer", "minimum": 0, "maximum": 100},
                    "verdict": {"type": "string", "enum": VERDICTS},
                    "justification": _text(600),
                    "objective": {"type": ["string", "null"], "enum": OBJECTIVES + [None]},
                    "missing_info": _list(5),
                },
                "required": ["id", "score", "verdict", "justification", "objective", "missing_info"],
            },
        }
    },
    "required": ["decisions"],
}

PLAN_TOOL = "enregistrer_plans"
PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "plans": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": _text(50),
                    "posture": {"type": "string", "enum": POSTURES},
                    "who": _text(200),
                    "angle": _text(500),
                    "preparation": _list(6),
                    "plan": {
                        "type": "object",
                        "properties": {"before": _list(6), "during": _list(6), "after": _list(6)},
                        "required": ["before", "during", "after"],
                    },
                    "expected_benefit": _text(600),
                    "indicators": _list(5, 150),
                    "cover_in_communication": {"type": "boolean"},
                    "targets": {
                        "type": "array", "maxItems": 5,
                        "items": {
                            "type": "object",
                            "properties": {"function": _text(150), "organization": _text(150)},
                            "required": ["function", "organization"],
                        },
                    },
                    "estimates": {
                        "type": "array", "maxItems": 5,
                        "items": {
                            "type": "object",
                            "properties": {"label": _text(200), "value": {"type": "number", "minimum": 0},
                                           "unit": _text(50), "assumptions": _list(5)},
                            "required": ["label", "value", "unit", "assumptions"],
                        },
                    },
                },
                "required": ["id", "posture", "who", "angle", "preparation", "plan", "expected_benefit",
                             "indicators", "cover_in_communication", "targets"],
            },
        }
    },
    "required": ["plans"],
}
