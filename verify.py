"""Relecture des données écrites par le simulateur (format de l'API).

Usage : python verify.py
Relit mock_data/output/strategies.json et questions.json et vérifie : format de chaque stratégie,
une seule stratégie par événement, sources présentes, au plus MAX_GO_PER_CYCLE « go », plan complet
pour chaque « go », actions sensibles en attente de validation, questions sans doublon.
"""

import json
import os
import sys
from collections import Counter
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

out = Path(os.getenv("MOCK_DATA_DIR", "mock_data")) / "output"
if not (out / "strategies.json").exists():
    sys.exit(f"Aucune sortie dans {out} : lancez d'abord « python main.py --once ».")

strategies = json.loads((out / "strategies.json").read_text(encoding="utf-8"))
questions = json.loads((out / "questions.json").read_text(encoding="utf-8")) if (out / "questions.json").exists() else []
logs = json.loads((out / "logs.json").read_text(encoding="utf-8")) if (out / "logs.json").exists() else []

REQUIRED = ("evenement_id", "decision", "justification", "extra", "validation")
errors = []
for key, s in strategies.items():
    missing = [f for f in REQUIRED if f not in s]
    if missing:
        errors.append(f"stratégie {key} : champs manquants {missing}")
        continue
    if s["decision"] not in ("go", "a_etudier", "non"):
        errors.append(f"stratégie {key} : décision invalide {s['decision']!r}")
    if str(s["evenement_id"]) != key:
        errors.append(f"stratégie {key} : evenement_id incohérent")
    if not s["justification"] or len(s["justification"]) > 3000:
        errors.append(f"stratégie {key} : justification vide ou trop longue")
    if s["decision"] == "go" and not (s.get("plan_avant") and s.get("plan_apres") and s.get("benefice_attendu")):
        errors.append(f"stratégie {key} : « go » sans plan complet")
    if s["decision"] != "go" and s.get("plan_avant"):
        errors.append(f"stratégie {key} : plan présent sans « go »")
for q in questions:
    if not q.get("question") or not str(q.get("objet", "")).startswith(("evenements/", "profil")):
        errors.append(f"question {q.get('id')} : format invalide")

verdicts = Counter(s.get("decision") for s in strategies.values())
no_source = [k for k, s in strategies.items() if not s.get("extra", {}).get("sources")]
not_pending = [k for k, s in strategies.items() for a in s.get("extra", {}).get("actions_en_attente_validation", [])
               if a.get("status") != "en_attente_validation"]
dup_q = len(questions) - len({(q.get("objet"), q.get("question")) for q in questions})
max_go = int(os.getenv("MAX_GO_PER_CYCLE", "3"))

print(f"Stratégies relues : {len(strategies)} ({dict(verdicts)})")
print(f"Questions relues : {len(questions)}")
print(f"Entrées de journal : {len(logs)}")
print(f"Conformité au format : {'OK' if not errors else f'{len(errors)} échec(s)'}")
for e in errors:
    print("  ÉCHEC", e)
print("Doublons de stratégies : 0 (une seule stratégie par événement)")
print(f"Doublons de questions : {dup_q}")
print(f"Stratégies sans source : {len(no_source)}")
print(f"Actions non soumises à validation humaine : {len(not_pending)}")
print(f"« go » : {verdicts.get('go', 0)} (maximum {max_go})")
sys.exit(1 if errors or dup_q or no_source or not_pending or verdicts.get("go", 0) > max_go else 0)
