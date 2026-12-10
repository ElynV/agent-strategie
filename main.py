"""Point d'entrée unique de l'Agent 5 – Stratégie.

Usage :
    python main.py          lance l'agent en continu (déclenchement automatique)
    python main.py --once   lance un seul cycle puis s'arrête
"""

import logging
import os
import re
import sys
import time
import uuid
from datetime import date, datetime

from dotenv import load_dotenv

load_dotenv()

from adapters import get_adapter  # noqa: E402
from adapters.mapping import decision_to_strategie  # noqa: E402
from common.config import env_int, env_int_list, env_str  # noqa: E402
from llm import client as llm  # noqa: E402
from models.schemas import Decision, Question, Verdict, decision_key  # noqa: E402
from pipeline import decide as decide_mod  # noqa: E402
from pipeline.filter import filter_opps  # noqa: E402
from pipeline.guard import guard, safe_title  # noqa: E402
from pipeline.sanitize import clean_opportunity, sanitize  # noqa: E402
from pipeline.score import find_conflicts, score  # noqa: E402
from pipeline.sentinel import guard_remote  # noqa: E402
from state import store  # noqa: E402


def setup_logging() -> None:
    """Logs à l'écran et, si LOG_FILE est défini, dans un fichier."""
    handlers = [logging.StreamHandler()]
    log_file = os.getenv("LOG_FILE", "")
    if log_file:
        os.makedirs(os.path.dirname(log_file) or ".", exist_ok=True)
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), handlers=handlers, force=True,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")


setup_logging()
log = logging.getLogger("agent5")
VERDICT_FR = {Verdict.GO: "go", Verdict.WATCH: "à étudier", Verdict.NO_GO: "non"}


def today() -> date:
    return date.fromisoformat(os.environ["TODAY"]) if os.getenv("TODAY") else date.today()


def _answers_by_event(adapter) -> dict[str, str]:
    """Réponses des cofondatrices aux questions sur un événement : {id événement: réponse}."""
    try:
        answers = adapter.get_answers()
    except Exception as e:                                # l'agent continue sans les réponses
        log.warning("answers.indisponibles erreur=%s", str(e)[:200])
        return {}
    out: dict[str, list[str]] = {}
    for q in answers:
        objet = str(q.get("objet") or "")
        if objet.startswith("evenements/"):
            out.setdefault(objet.split("/", 1)[1], []).append(str(q["reponse"]))
    return {event_id: " / ".join(texts) for event_id, texts in out.items()}


def load_opportunities(adapter, since=None) -> list:
    """Lecture + réponses humaines + nettoyage de TOUS les champs texte.

    Une réponse change la clé de l'événement : il est donc réanalysé automatiquement avec elle.
    """
    answers = _answers_by_event(adapter)
    opps = []
    for o in adapter.get_opportunities(since=since):
        if o.id in answers:
            o = o.model_copy(update={"human_answer": answers[o.id][:1000]})
        opps.append(clean_opportunity(o, today()))
    return opps


def write(adapter, decisions: list[Decision], questions: list[Question], opps_by_id: dict,
          prior_questioned: frozenset[str] = frozenset()) -> tuple[int, int]:
    """Outbox d'abord, puis écriture validée : une écriture échouée repart au cycle suivant.

    prior_questioned : événements déjà questionnés lors d'un cycle PRÉCÉDENT. On ne repose
    pas de question (même reformulée par le LLM) sur un tel événement, pour ne pas noyer les
    cofondatrices. Les questions distinctes d'un même cycle, et les alertes "profil"/"securite",
    restent toutes écrites.
    """
    for d in decisions:
        store.outbox_put(d.key, "decision", d.model_dump(mode="json"))
    for q in questions:
        if store.is_done(q.key()):                         # une question déjà posée ne l'est pas deux fois
            continue
        is_event = q.context_id not in ("profil", "securite")
        if is_event and q.context_id in prior_questioned:  # déjà questionné un cycle avant : on ne relance pas
            continue
        store.outbox_put(q.key(), "question", q.model_dump(mode="json"))
        if is_event:
            store.questioned_mark(q.context_id)
    written = asked = 0
    for key, kind, payload in store.outbox_pending():
        try:
            if kind == "decision":
                d = Decision.model_validate(payload)              # format vérifié avant chaque écriture
                result = adapter.upsert_decision(d)
                body = decision_to_strategie(d)                   # copie de référence pour le gardien
                store.written_put(body["evenement_id"], body,
                                  "humaine" if result == "deja_validee" else "en_attente")
                if result != "deja_validee":
                    written += 1
                o = opps_by_id.get(d.opportunity_id)
                deadline = o.registration_deadline if o and d.verdict != Verdict.NO_GO else None
                store.watch_put(d.key, d.opportunity_id, safe_title(o) if o else d.opportunity_id, d.verdict.value, deadline)
            elif kind == "question":
                adapter.log_question(Question.model_validate(payload))
                asked += 1
            elif kind == "logs":
                adapter.write_logs(payload["entries"])
            store.outbox_remove(key)
            store.mark_done(key)
        except Exception as e:
            msg = str(e)
            refused = re.search(r"HTTP 4(0[0-9]|1[0-9]|2[0-8]|[3-9][0-9])\b", msg)   # refus définitif (pas 429)
            count = store.record_failure(key, msg)
            if refused and count >= env_int("WRITE_MAX_REFUSALS", 3):
                store.outbox_remove(key)                   # on accepte le refus : plus de nouvelle tentative
                store.mark_done(key)                       # ni au prochain cycle (sauf si l'événement change)
                log.error("write.abandon kind=%s key=%s refus=%d erreur=%s (écriture abandonnée, à vérifier)",
                          kind, key, count, msg[:300])
            else:
                log.warning("write.failed kind=%s key=%s erreur=%s (réessai au prochain cycle)", kind, key, msg[:300])
    return written, asked


def run_sentinel(adapter, run_id: str) -> None:
    """Passage du gardien : répare nos stratégies supprimées/altérées, journalise et alerte.

    Les alertes passent par l'outbox (comme le reste) : une alerte non envoyée repart au cycle suivant.
    """
    report = guard_remote(adapter)
    if report.journal:
        store.outbox_put("secu_logs_" + run_id, "logs", {"entries": report.journal})
    for q in report.questions:
        if not store.is_done(q.key()):
            store.outbox_put(q.key(), "question", q.model_dump(mode="json"))
    if report.journal or report.questions:
        write(adapter, [], [], {})                         # draine l'outbox (journaux + questions sécurité)
    if report.touched:
        log.warning("sentinel.alerte recreees=%d corrigees=%d (une attaque a été réparée)",
                    len(report.restored_deleted), len(report.restored_tampered))


# ---------------- journal Night Shift (route /logs) ----------------

def _entry(run_id: str, action: str, **fields) -> dict:
    limits = {"raison": 3000, "resultat": 3000, "doutes": 3000, "resume": 2000}
    e = {"action": action, "cycle": run_id, "horodatage": datetime.now().astimezone().isoformat(timespec="seconds")}
    for k, v in fields.items():
        if v is None or v == "" or v == []:
            continue
        e[k] = sanitize(v, max_len=limits[k]) if k in limits else v
    return e


def build_journal(run_id: str, trigger: str, opps, kept, decisions, questions) -> list[dict]:
    """Pour chaque action : ce qui a été fait, pourquoi, sources, ce qui n'était pas clair, tokens."""
    model = llm.model_name() if llm.provider() else "regles"
    j = [_entry(run_id, "collecte", raison=f"Déclencheur : {trigger}.",
                resultat=f"{len(opps)} événements lus, {len(kept)} gardés après le filtre (passés, annulés, expirés, "
                         "déjà décidés et doublons écartés).",
                sources=[f"evenements/{o.id}" for o in opps][:100], statut="succes",
                resume=f"{len(opps)} événements lus, {len(kept)} à analyser.")]
    for c in llm.CALLS:
        j.append(_entry(run_id, "tri" if c["outil"] == "enregistrer_tri" else "plan", modele=c["modele"],
                        tokens_entree=c.get("tokens_in", 0) + c.get("cache_read", 0) + c.get("cache_write", 0),
                        tokens_sortie=c.get("tokens_out", 0), statut=c["statut"],
                        raison="Tri des événements retenus par les règles." if c["outil"] == "enregistrer_tri"
                        else "Plan d'action des événements « go ».",
                        resultat=c.get("raison") or f"Appel au LLM réussi, coût estimé {c.get('cout_usd', 0):.5f} $.",
                        resume=f"Appel {c['outil']} : {c['statut']}."))
    for d in decisions:
        doubts = d.open_questions + d.warnings
        j.append(_entry(run_id, "ecriture", modele=model if d.decided_by == "llm" else "regles", raison=d.justification,
                        resultat=f"Décision « {VERDICT_FR[d.verdict]} » (score règles {d.score}"
                                 + (f", score LLM {d.llm_score}" if d.llm_score is not None else "") + ").",
                        doutes=" ; ".join(doubts), sources=d.sources, statut="succes",
                        resume=f"Événement {d.opportunity_id} : {VERDICT_FR[d.verdict]}.",
                        extra={"cle": d.key, "priorite": d.priority}))
    for q in questions:
        j.append(_entry(run_id, "question", raison="Information manquante, contradictoire ou suspecte.",
                        resultat=q.question, sources=q.sources or [q.context_id], statut="succes",
                        resume="Question posée aux cofondatrices."))
    u = llm.USAGE
    go = sum(d.verdict == Verdict.GO for d in decisions)
    j.append(_entry(run_id, "resume", modele=model, tokens_entree=u["tokens_in"] + u["cache_read"] + u["cache_write"],
                    tokens_sortie=u["tokens_out"], statut="succes",
                    resultat=f"{len(decisions)} décisions ({go} go), {len(questions)} questions, {u['calls']} appels LLM, "
                             f"{u['cache_hits']} réponses en cache, coût estimé {u['cost_usd']:.5f} $.",
                    resume=f"Cycle terminé : {len(decisions)} décisions dont {go} go, {len(questions)} questions."))
    return j


# ---------------- cycle ----------------

def log_decision(d: Decision) -> None:
    """Une ligne par décision : quoi, pourquoi, à partir de quoi, ce qui n'était pas clair."""
    log.info("decision id=%s verdict=%s priorité=%d score_regles=%d score_llm=%s par=%s sources=%s "
             "actions_en_attente=%d questions=%d corrections=%d | %s",
             d.opportunity_id, d.verdict.value, d.priority, d.score, d.llm_score, d.decided_by,
             ",".join(d.sources), len(d.pending_actions), len(d.open_questions), len(d.warnings),
             d.justification.replace("\n", " ")[:300])


def run_cycle(trigger: str = "manuel") -> None:
    run_id, started = uuid.uuid4().hex[:8], time.time()
    adapter = get_adapter()
    llm.reset_usage()                                      # tokens comptés PAR cycle
    day = today()
    log.info("cycle.start run_id=%s déclencheur=%s mode_api=%s mode_llm=%s", run_id, trigger,
             env_str("API_MODE", "simulateur"), env_str("LLM_MODE", "offline"))
    prompt_version = env_str("PROMPT_VERSION", "v1")

    try:                                                   # une API illisible ou saturée : cycle abandonné proprement
        profile = adapter.get_profile()
        opps = load_opportunities(adapter)                 # tout est relu : rien n'est perdu
    except Exception as e:
        log.error("cycle.abandon run_id=%s raison=lecture impossible (%s) : nouvel essai au prochain cycle",
                  run_id, str(e)[:200])
        return
    if profile.flags:
        log.warning("profil.alerte drapeaux=%s (rubrique suspecte ignorée)", ",".join(profile.flags))
    for o in opps:
        if o.flags:
            log.warning("sanitize.alerte id=%s drapeaux=%s", o.id, ",".join(o.flags))
    keys = {o.id: decision_key(o, prompt_version) for o in opps}
    kept = filter_opps(opps, profile, day, keys)
    scored = find_conflicts(score(kept, profile, day, keys))
    decisions = decide_mod.decide(scored, profile, day)
    decisions, questions = guard(decisions, scored, profile)
    for d in decisions:
        log_decision(d)
    journal = build_journal(run_id, trigger, opps, kept, decisions, questions)
    store.outbox_put("logs_" + run_id, "logs", {"entries": journal})
    for o in opps:                                          # une réponse humaine rouvre la question de l'événement
        if o.human_answer:
            store.questioned_clear(o.id)
    prior_questioned = store.questioned_all()               # instantané : événements questionnés aux cycles PRÉCÉDENTS
    written, asked = write(adapter, decisions, questions, {o.id: o for o in opps}, prior_questioned)
    run_sentinel(adapter, run_id)                          # le gardien vérifie et répare la base
    store.set_cursor(datetime.now())

    u = llm.USAGE
    log.info("cycle.end run_id=%s lues=%d gardées=%d envoyées_llm=%d appels_llm=%d cache_hits=%d tokens_in=%d "
             "tokens_out=%d cache_read=%d coût=$%.5f go=%d a_etudier=%d décisions_écrites=%d "
             "questions=%d durée=%.1fs",
             run_id, len(opps), len(kept), sum(1 for s in scored if s.score >= env_int("MIN_SCORE_FOR_LLM", 50)),
             u["calls"], u["cache_hits"], u["tokens_in"], u["tokens_out"], u["cache_read"], u["cost_usd"],
             sum(d.verdict == Verdict.GO for d in decisions), sum(d.verdict == Verdict.WATCH for d in decisions),
             written, asked, time.time() - started)


# ---------------- déclencheurs automatiques ----------------

def has_new_opportunities(adapter) -> bool:
    """Déclencheur par événement : un événement ni traité, ni expiré, ni annulé est apparu."""
    pv, day = env_str("PROMPT_VERSION", "v1"), today()
    for o in load_opportunities(adapter):
        last_day = o.end_date or o.start_date
        expired = (last_day and last_day < day) or (o.registration_deadline and o.registration_deadline < day)
        if not expired and o.status in ("a_venir", "deplace") and not store.is_done(decision_key(o, pv)):
            return True
    return False


def check_deadlines(adapter) -> bool:
    """Déclencheur « échéance » : à DEADLINE_DAYS jours de la date limite d'inscription.

    - « à étudier » : l'événement est réanalysé (la date proche peut changer la décision) ;
    - « go » : une question rappelle aux cofondatrices de valider l'inscription.
    Renvoie True si un cycle doit être lancé.
    """
    day, rerun = today(), False
    thresholds = sorted(env_int_list("DEADLINE_DAYS", "15,3"))
    for w in store.watch_all():
        days_left = (w["deadline"] - day).days
        if days_left < 0:
            store.watch_remove(w["key"])
            continue
        due = [t for t in thresholds if days_left <= t and not store.reminder_done(w["key"], t)]
        if not due:
            continue
        for t in due:
            store.mark_reminder(w["key"], t)
        log.info("trigger.échéance id=%s verdict=%s jours_restants=%d", w["opportunity_id"], w["verdict"], days_left)
        if w["verdict"] == Verdict.WATCH.value:
            store.unmark_done(w["key"])
            rerun = True
        elif w["verdict"] == Verdict.GO.value:
            adapter.log_question(Question(
                context_id=w["opportunity_id"], blocking=True, sources=[w["opportunity_id"]],
                question=f"{w['title']} : la date limite d'inscription est dans {days_left} jour(s). "
                         "Valider l'inscription ?"))
    return rerun


def loop() -> None:
    """Déclenchement automatique, sans prompt.

    Toutes les POLL_MINUTES minutes :
    1. cycle « horaire » si CYCLE_HOUR est passée et qu'aucun cycle quotidien n'a tourné aujourd'hui ;
    2. sinon cycle « échéance » si une date limite approche ;
    3. sinon cycle « nouvelle_opportunité » si un événement non traité est apparu (ou une réponse humaine).
    """
    cycle_hour, poll = env_int("CYCLE_HOUR", 8), max(env_int("POLL_MINUTES", 15), 1)
    log.info("agent.start cycle_quotidien=%dh vérification=toutes les %d min", cycle_hour, poll)
    while True:
        try:
            adapter = get_adapter()
            now = datetime.now()
            if now.hour >= cycle_hour and store.get_meta("last_daily") != str(today()):
                store.set_meta("last_daily", str(today()))     # retenu en base : survit à un redémarrage
                run_cycle("horaire")
            elif check_deadlines(adapter):
                run_cycle("échéance")
            elif has_new_opportunities(adapter):
                run_cycle("nouvelle_opportunité")
            else:
                run_sentinel(adapter, "veille_" + uuid.uuid4().hex[:8])   # surveillance seule à chaque poll
        except Exception as e:                                 # un cycle raté ne tue pas l'agent
            log.error("cycle.error erreur=%s", str(e)[:500])
        time.sleep(poll * 60)


if __name__ == "__main__":
    run_cycle() if "--once" in sys.argv else loop()
