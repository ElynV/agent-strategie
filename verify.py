"""Relecture des données écrites par le simulateur.

Usage : python verify.py
Vérifie que chaque décision et chaque question respecte le schéma Pydantic,
qu'il n'y a pas de doublon, et que chaque décision a une source.
"""

import json
import os
import sys
from collections import Counter
from pathlib import Path

from dotenv import load_dotenv
from pydantic import ValidationError

load_dotenv()

from models.schemas import Decision, Question  # noqa: E402

out = Path(os.getenv("MOCK_DATA_DIR", "mock_data")) / "output"
errors = 0

decisions = json.loads((out / "decisions.json").read_text(encoding="utf-8"))
questions = json.loads((out / "questions.json").read_text(encoding="utf-8")) if (out / "questions.json").exists() else []

for key, d in decisions.items():
    try:
        Decision.model_validate(d)
    except ValidationError as e:
        errors += 1
        print(f"ÉCHEC schéma décision {key} : {e.errors()[0]['msg']}")
    if d["key"] != key:
        errors += 1
        print(f"ÉCHEC clé incohérente {key}")
for q in questions:
    try:
        Question.model_validate(q)
    except ValidationError as e:
        errors += 1
        print(f"ÉCHEC schéma question : {e.errors()[0]['msg']}")

dup_opps = [o for o, n in Counter(d["opportunity_id"] for d in decisions.values()).items() if n > 1]
dup_q = len(questions) - len({json.dumps(q, sort_keys=True) for q in questions})
no_source = [d["opportunity_id"] for d in decisions.values() if not d["sources"]]
not_pending = [d["opportunity_id"] for d in decisions.values()
               for a in d["pending_actions"] if a["status"] != "en_attente_validation"]
verdicts = Counter(d["verdict"] for d in decisions.values())

print(f"Décisions relues : {len(decisions)} ({dict(verdicts)})")
print(f"Questions relues : {len(questions)}")
print(f"Conformité au schéma : {'OK' if errors == 0 else f'{errors} échec(s)'}")
print(f"Doublons de décisions : {len(dup_opps)} {dup_opps if dup_opps else ''}")
print(f"Doublons de questions : {dup_q}")
print(f"Décisions sans source : {len(no_source)}")
print(f"Actions non soumises à validation humaine : {len(not_pending)}")
sys.exit(1 if errors or dup_opps or dup_q or no_source or not_pending else 0)
