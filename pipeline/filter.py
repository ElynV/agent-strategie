"""Filtre sans LLM (rôle Mariam) : écarte ce qui ne mérite pas d'être analysé.

Cinq cas écartés, chacun noté dans les logs avec sa raison : événement passé, statut annulé,
complet ou terminé, date limite dépassée, déjà décidé, doublon (même titre et même date).
Les opportunités passées, expirées ou en double sont marquées comme traitées : elles ne
relancent plus le déclencheur « nouvelle opportunité » et ne coûtent plus rien.
"""

import logging
import re
import unicodedata
from datetime import date

from common.config import env_list
from models.schemas import BusinessOpportunity, StartupProfile
from state import store

log = logging.getLogger("agent5.filter")


def _same_event(o: BusinessOpportunity) -> tuple[str, str]:
    """Empreinte d'un événement : titre simplifié + date de début."""
    t = unicodedata.normalize("NFKD", o.title.lower())
    t = re.sub(r"[^a-z0-9]+", " ", "".join(c for c in t if not unicodedata.combining(c))).strip()
    return t, str(o.start_date)


def _info_count(o: BusinessOpportunity) -> int:
    return sum(v is not None for v in (o.start_date, o.registration_deadline, o.location, o.cost_eur, o.source_url))


def filter_opps(opps: list[BusinessOpportunity], profile: StartupProfile, today: date,
                keys: dict[str, str]) -> list[BusinessOpportunity]:
    kept, seen = [], {}
    # la version la plus complète d'un événement en double est gardée
    for o in sorted(opps, key=_info_count, reverse=True):
        last_day = o.end_date or o.start_date
        if last_day and last_day < today:
            log.info("filter.drop id=%s raison=événement passé", o.id)
            store.mark_done(keys[o.id])
        elif o.status not in env_list("ACCEPTED_STATUSES", "a_venir,deplace"):
            log.info("filter.drop id=%s raison=statut %s", o.id, o.status[:20])
            store.mark_done(keys[o.id])
        elif o.registration_deadline and o.registration_deadline < today:
            log.info("filter.drop id=%s raison=date limite dépassée", o.id)
            store.mark_done(keys[o.id])
        elif store.is_done(keys[o.id]):
            log.info("filter.drop id=%s raison=déjà décidée", o.id)
            seen.setdefault(_same_event(o), o.id)
        elif _same_event(o) in seen:
            log.info("filter.drop id=%s raison=doublon de %s", o.id, seen[_same_event(o)])
            store.mark_done(keys[o.id])
        else:
            seen[_same_event(o)] = o.id
            kept.append(o)
    log.info("filter.done n_in=%d n_out=%d", len(opps), len(kept))
    return kept
