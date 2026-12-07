"""Point d'entrée unique de l'Agent 5 – Stratégie.

Usage :
    python main.py          lance le planificateur (cycle automatique)
    python main.py --once   lance un seul cycle puis s'arrête
"""

import logging
import os
import sys
import uuid

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # python-dotenv pas encore installé
    pass

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("agent5")


def run_cycle() -> None:
    """Un cycle : lire -> filtrer -> scorer -> décider -> contrôler -> écrire.

    Pour l'instant chaque étape est un bouchon : chaque membre remplacera la sienne.
    """
    run_id = uuid.uuid4().hex[:8]
    mode = os.getenv("API_MODE", "simulateur")
    log.info("cycle.start run_id=%s mode=%s", run_id, mode)
    # TODO Elyna    : adapter = get_adapter() ; opportunités et profil
    # TODO Mariam   : filter_opps() puis score()
    # TODO Maimouna : decide() avec le LLM
    # TODO Moira    : guard()
    # TODO Elyna    : write() via l'outbox
    log.info("cycle.end run_id=%s", run_id)


def main() -> None:
    if "--once" in sys.argv:
        run_cycle()
        return
    # TODO Maimouna : remplacer par APScheduler (CYCLE_CRON, POLL_MINUTES)
    log.info("agent.start : planificateur pas encore branché, un seul cycle lancé")
    run_cycle()


if __name__ == "__main__":
    main()
