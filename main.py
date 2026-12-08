"""Point d'entrée unique de l'Agent 5 – Stratégie.

Usage :
    python main.py          lance l'agent en continu (déclenchement automatique)
    python main.py --once   lance un seul cycle puis s'arrête
"""

import logging
import os
import sys
import time
import uuid
from datetime import date, datetime

from dotenv import load_dotenv

load_dotenv()

from adapters import get_adapter  # noqa: E402
from common.config import env_int, env_str  # noqa: E402
from models.schemas import Decision, Question, decision_key  # noqa: E402
from pipeline import decide as decide_mod  # noqa: E402
from pipeline.filter import filter_opps  # noqa: E402
from pipeline.guard import guard  # noqa: E402
from pipeline.sanitize import detect_injection, sanitize  # noqa: E402
from pipeline.score import find_conflicts, score  # noqa: E402
from state import store  # noqa: E402

LOG_FILE = os.getenv("LOG_FILE", "logs/agent.log")
os.makedirs(os.path.dirname(LOG_FILE) or ".", exist_ok=True)
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s %(message)s",
                    handlers=[logging.StreamHandler(), logging.FileHandler(LOG_FILE, encoding="utf-8")])
log = logging.getLogger("agent5")


def read_inputs(adapter):
    """Collecte via l'adaptateur + nettoyage de chaque champ texte."""
    profile = adapter.get_profile()
    opps = []
    for o in adapter.get_opportunities(since=store.get_cursor()):
        raw = f"{o.title} {o.description}"
        flags = list(o.flags) + (["suspect_injection"] if detect_injection(raw) else [])
        opps.append(o.model_copy(update={"title": sanitize(o.title), "description": sanitize(o.description), "flags": flags}))
    return profile, opps


def write(adapter, decisions: list[Decision], questions: list[Question]) -> int:
    """Outbox d'abord, puis écriture : une écriture échouée repart au cycle suivant."""
    for d in decisions:
        store.outbox_put(d.key, "decision", d.model_dump(mode="json"))
    written = 0
    for key, kind, payload in store.outbox_pending():
        try:
            adapter.upsert_decision(Decision.model_validate(payload))
            store.outbox_remove(key)
            store.mark_done(key)
            written += 1
        except Exception as e:
            log.warning("write.failed key=%s error=%s", key, e)
    for q in questions:
        adapter.log_question(q)
    return written


def run_cycle(trigger: str = "manuel") -> None:
    run_id = uuid.uuid4().hex[:8]
    adapter = get_adapter()
    log.info("cycle.start run_id=%s trigger=%s mode=%s", run_id, trigger, env_str("API_MODE", "simulateur"))
    today = date.fromisoformat(os.getenv("TODAY")) if os.getenv("TODAY") else date.today()
    prompt_version = env_str("PROMPT_VERSION", "v1")

    profile, opps = read_inputs(adapter)
    keys = {o.id: decision_key(o, prompt_version) for o in opps}
    kept = filter_opps(opps, profile, today, keys)
    scored = find_conflicts(score(kept, profile, today, keys))
    decisions = decide_mod.decide(scored, profile)
    decisions, questions = guard(decisions, scored, profile)
    written = write(adapter, decisions, questions)
    store.set_cursor(datetime.now())

    u = decide_mod.USAGE
    log.info("cycle.end run_id=%s lues=%d gardées=%d envoyées_llm=%d appels_llm=%d tokens_in=%d "
             "tokens_out=%d décisions_écrites=%d questions=%d",
             run_id, len(opps), len(kept), sum(1 for s in scored if s.score >= env_int("MIN_SCORE_FOR_LLM", 50)),
             u["calls"], u["tokens_in"], u["tokens_out"], written, len(questions))


def has_new_opportunities(adapter) -> bool:
    """Déclencheur par événement : une opportunité pas encore décidée est apparue."""
    pv = env_str("PROMPT_VERSION", "v1")
    return any(not store.is_done(decision_key(o, pv)) for o in adapter.get_opportunities())


def loop() -> None:
    """Déclenchement automatique, sans prompt : chaque jour à CYCLE_HOUR + toutes les POLL_MINUTES."""
    cycle_hour, poll = env_int("CYCLE_HOUR", 8), env_int("POLL_MINUTES", 15)
    last_daily = None
    log.info("agent.start cycle_quotidien=%dh vérification=toutes les %d min", cycle_hour, poll)
    while True:
        now = datetime.now()
        try:
            if now.hour >= cycle_hour and last_daily != now.date():
                last_daily = now.date()
                run_cycle("horaire")
            elif has_new_opportunities(get_adapter()):
                run_cycle("nouvelle_opportunité")
        except Exception as e:                     # un cycle raté ne tue pas l'agent
            log.error("cycle.error error=%s", e)
        time.sleep(poll * 60)


if __name__ == "__main__":
    run_cycle() if "--once" in sys.argv else loop()
