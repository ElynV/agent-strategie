"""Filtre sans LLM (rôle Mariam) : écarte ce qui ne mérite pas d'être analysé."""

import logging
from datetime import date

from models.schemas import BusinessOpportunity, StartupProfile
from state import store

log = logging.getLogger("agent5.filter")


def filter_opps(opps: list[BusinessOpportunity], profile: StartupProfile, today: date,
                keys: dict[str, str]) -> list[BusinessOpportunity]:
    kept = []
    for o in opps:
        last_day = o.end_date or o.start_date
        if last_day and last_day < today:
            log.info("filter.drop id=%s reason=événement passé", o.id)
        elif o.registration_deadline and o.registration_deadline < today:
            log.info("filter.drop id=%s reason=date limite dépassée", o.id)
        elif store.is_done(keys[o.id]):
            log.info("filter.drop id=%s reason=déjà décidée", o.id)
        else:
            kept.append(o)
    log.info("filter.done n_in=%d n_out=%d", len(opps), len(kept))
    return kept
