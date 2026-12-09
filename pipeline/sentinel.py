"""Gardien (défensif) : surveille nos propres écritures et les répare si une autre équipe y touche.

Pendant la « battle », d'autres agents peuvent SUPPRIMER ou ALTÉRER les stratégies que notre
agent a écrites dans l'app de l'équipe. Le prof note la base telle qu'il la trouve : si elle est
vidée ou faussée au moment où il regarde, on perd des points.

Principe, sans jamais attaquer personne :
1. À chaque écriture, l'agent garde une COPIE de référence de ce qu'il a produit (table `written`).
2. À chaque cycle, le gardien relit l'app de l'équipe et la compare à cette copie.
3. S'il manque une stratégie (supprimée) ou si son contenu a changé (altérée) alors qu'aucun humain
   ne l'a validée, il la RÉÉCRIT à l'identique. On ne répare que NOS données, jamais celles des autres.
4. Toute réparation est journalisée (/logs) et signalée par une question « securite » aux cofondatrices.

Une stratégie validée/refusée par un humain n'est jamais touchée : seul le champ `validation` peut
changer légitimement ; dans ce cas le gardien enregistre la décision humaine et laisse le contenu.
"""

import logging
from datetime import datetime

from models.schemas import Question
from state import store

log = logging.getLogger("agent5.sentinel")

# Champs « cœur » d'une stratégie : ce qui porte le vrai contenu. Si l'un d'eux change sans
# validation humaine, c'est une altération.
CORE_FIELDS = [
    "decision", "justification", "objectif", "posture", "qui", "message_cle",
    "interlocuteurs_cibles", "preparation", "plan_avant", "plan_pendant", "plan_apres",
    "a_couvrir_en_communication", "benefice_attendu", "indicateurs",
]


def fingerprint(body: dict) -> tuple:
    """Empreinte stable du contenu d'une stratégie (cœur + clé d'idempotence)."""
    core = tuple((f, _norm(body.get(f))) for f in CORE_FIELDS)
    cle = (body.get("extra") or {}).get("cle")
    return core + (("extra.cle", cle),)


def _norm(v):
    """Les listes sont comparées sans tenir compte de l'ordre (l'API peut réordonner)."""
    if isinstance(v, list):
        return tuple(sorted(str(x) for x in v))
    return v


class GuardReport:
    """Bilan d'un passage du gardien, à journaliser et à signaler."""

    def __init__(self):
        self.restored_deleted: list[str] = []     # ids recréés après suppression
        self.restored_tampered: list[str] = []    # ids corrigés après altération
        self.validated: list[str] = []            # ids passés sous décision humaine (rien à réparer)
        self.questions: list[Question] = []
        self.journal: list[dict] = []

    @property
    def touched(self) -> bool:
        return bool(self.restored_deleted or self.restored_tampered)


def guard_remote(adapter) -> GuardReport:
    """Compare l'app de l'équipe à notre copie de référence et répare ce qui a été attaqué."""
    report = GuardReport()
    reference = store.written_all()
    if not reference:
        return report                                     # rien n'a encore été écrit : rien à garder

    try:
        remote = {str(s.get("evenement_id")): s for s in adapter.list_strategies()}
    except Exception as e:                                # l'API est injoignable : on réessaiera au prochain cycle
        log.warning("sentinel.lecture_impossible erreur=%s", str(e)[:200])
        return report

    for record in reference:
        event_id = str(record["event_id"])
        body = record["body"]
        if record["validation"] != "en_attente":          # un humain a déjà tranché : on ne surveille plus
            continue
        remote_s = remote.get(event_id)

        if remote_s is None:                               # SUPPRESSION
            _repair(adapter, event_id, body, report, "suppression")
            report.restored_deleted.append(event_id)
            continue

        remote_validation = str(remote_s.get("validation", "en_attente"))
        if fingerprint(remote_s) == fingerprint(body):     # contenu intact
            if remote_validation != "en_attente":          # un humain l'a validée/refusée entre-temps
                store.written_set_validation(event_id, remote_validation)
                report.validated.append(event_id)
            continue

        if remote_validation != "en_attente":              # contenu différent mais validé : édition humaine, on respecte
            store.written_set_validation(event_id, remote_validation)
            report.validated.append(event_id)
            continue

        _repair(adapter, event_id, body, report, "alteration")   # ALTÉRATION
        report.restored_tampered.append(event_id)

    _summarize(report)
    return report


def _repair(adapter, event_id: str, body: dict, report: GuardReport, kind: str) -> None:
    """Réécrit NOTRE stratégie et prépare l'alerte (journal + question, sans doublon)."""
    try:
        status = adapter.restore_strategy(body)
    except Exception as e:
        log.error("sentinel.restauration_echouee evenement=%s erreur=%s", event_id, str(e)[:200])
        return
    label = "supprimée puis recréée" if kind == "suppression" else "altérée puis corrigée"
    log.warning("sentinel.reparation evenement=%s type=%s statut=%s", event_id, kind, status)
    report.journal.append({
        "action": "securite",
        "horodatage": datetime.now().astimezone().isoformat(timespec="seconds"),
        "statut": "succes",
        "resultat": f"Stratégie de l'événement {event_id} {label} par le gardien.",
        "resume": f"Sécurité : événement {event_id} {label}.",
        "extra": {"evenement_id": event_id, "type": kind, "restauration": status},
    })
    # L'idempotence de la question (clé = contexte|texte) évite les doublons d'un cycle à l'autre.
    report.questions.append(Question(
        context_id="securite", blocking=True, sources=[f"evenements/{event_id}"],
        question=f"Stratégie de l'événement {event_id} {label} automatiquement. "
                 "Une autre équipe a probablement modifié notre base : à vérifier avant le rendu."))


def _summarize(report: GuardReport) -> None:
    if not (report.touched or report.validated):
        return
    report.journal.append({
        "action": "securite",
        "horodatage": datetime.now().astimezone().isoformat(timespec="seconds"),
        "statut": "succes",
        "resultat": f"Gardien : {len(report.restored_deleted)} stratégie(s) recréée(s), "
                    f"{len(report.restored_tampered)} corrigée(s), "
                    f"{len(report.validated)} passée(s) sous décision humaine.",
        "resume": "Passage du gardien : base vérifiée et réparée.",
    })
    log.warning("sentinel.bilan recreees=%d corrigees=%d validees=%d",
                len(report.restored_deleted), len(report.restored_tampered), len(report.validated))
    