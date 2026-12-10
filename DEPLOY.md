# DEPLOY.md — Remettre l'Agent 5 Stratégie en route

Ce guide permet à une personne qui ne connaît pas le projet de **réinstaller, lancer et maintenir**
l'agent de zéro. L'agent lit les événements business dans l'app de référence, les trie, rédige des
stratégies et les écrit dans la base de l'équipe. Il tourne **avec ou sans IA** (mode `offline`), ne
fait jamais rien deux fois, et se répare tout seul.

---

## 1. Prérequis

- **Python 3.11 ou plus récent** (3.12 recommandé).
- **Git** (pour récupérer le code).
- **Accès** (à demander à l'organisateur du hackathon) :
  - une **clé de LECTURE** de l'app de référence (événements, profil, zones) ;
  - une **clé d'ÉCRITURE** de l'app de l'équipe (stratégies, questions, logs) ;
  - *(facultatif)* une **clé LLM** (Anthropic *ou* Mistral). Sans clé, l'agent décide avec ses règles.
- *(facultatif, selon le mode de déploiement)* **Docker** (conteneur) ou un **compte GitHub** (planificateur cloud).

Aucun service de base de données externe n'est nécessaire : la mémoire de l'agent est un simple fichier
SQLite (`state.db`) créé automatiquement.

---

## 2. Variables d'environnement

Toute la configuration vit dans un fichier **`.env`** à la racine. **Aucune clé n'est jamais écrite dans
le code ni commitée** (`.env` est dans `.gitignore`). Un modèle **`.env.example`** avec des **valeurs
factices** est fourni à la racine : on le copie en `.env` puis on remplit.

Variables principales (la liste complète et commentée est dans `.env.example`) :

- `API_MODE` : `simulateur` (données locales de test) ou `production` (vraies API).
- `REFERENCE_API_URL` et `REFERENCE_API_KEY` : URL et clé de **lecture** de l'app de référence.
- `TEAM_API_URL` et `TEAM_API_KEY` : URL et clé d'**écriture** de l'app de l'équipe.
- `API_TIMEOUT_S`, `API_MAX_RETRIES`, `API_MAX_PAGES` : robustesse réseau (délai, essais, pagination).
- `STATE_DB` : chemin du fichier mémoire SQLite (défaut `state.db`).
- `LLM_MODE` : `offline` (règles, sans clé), `anthropic` ou `mistral`.
- `LLM_API_KEY` et `LLM_MODEL` : clé et modèle du LLM (ex. `claude-haiku-4-5`).
- `TOKEN_BUDGET_PER_CYCLE` et `TOKEN_BUDGET_PER_DAY` : plafonds de coût (tokens) par cycle et par jour.
- `GO_SCORE`, `WATCH_SCORE`, `MAX_GO_PER_CYCLE`, `SCORE_POINTS`, `TYPE_OBJECTIVES` : règles de tri et de décision.
- `CYCLE_HOUR`, `POLL_MINUTES`, `DEADLINE_DAYS` : rythme (heure du cycle quotidien, fréquence de vérification, rappels d'échéance).
- `LOG_LEVEL` et `LOG_FILE` : niveau et fichier de logs.

> ⚠️ Les vraies clés vont **uniquement** dans `.env` (en local) ou dans les **secrets GitHub** (en cloud).
> Jamais dans Git, une capture d'écran ou un message.

---

## 3. Installation, commande par commande

**Windows (PowerShell)** :

```powershell
git clone https://github.com/ElynV/agent-strategie.git
cd agent-strategie
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env      # puis ouvrir .env et mettre les vraies clés
```

**macOS / Linux** :

```bash
git clone https://github.com/ElynV/agent-strategie.git
cd agent-strategie
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env             # puis éditer .env
```

Vérifier que tout est en place (sans toucher aux API) :

```bash
python main.py --once            # un seul cycle en mode simulateur
pytest -q                        # la suite de tests doit passer
```

---

## 4. Lancement et démarrage automatique

**En local :**

```bash
python main.py --once   # un seul cycle (test, démo)
python main.py          # tourne en continu : se déclenche tout seul
```

En continu, l'agent vérifie toutes les `POLL_MINUTES` minutes s'il y a un cycle quotidien à faire, une
date limite qui approche, ou un nouvel événement — **sans aucune intervention humaine**.

**Démarrage automatique — 3 options :**

- **A. Planificateur cloud (GitHub Actions)** — *utilisé en production ici.*
  Le workflow `.github/workflows/agent-production.yml` relance `python main.py --once` **toutes les 15 min**
  (cron `*/15`) et peut aussi être déclenché à la main (bouton *Run workflow*).

  **Mise en place, pas à pas :**
  1. Dans le dépôt GitHub : **Settings → Secrets and variables → Actions → New repository secret**.
  2. Créer les **trois secrets** (nom exact ci-dessous, valeur = la clé correspondante de votre `.env`) :
     `REFERENCE_API_KEY`, `TEAM_API_KEY`, `LLM_API_KEY`.
  3. Onglet **Actions → agent-production → Run workflow** pour un lancement immédiat (sinon il part tout
     seul toutes les 15 min).
  4. Vérifier : le run passe au **vert**, l'étape *Lancer l'agent (un cycle)* montre les décisions, et les
     stratégies apparaissent dans le dashboard de l'équipe.

  Les clés ne sont **jamais** dans le code : elles vivent uniquement dans ces secrets (chiffrés).

- **B. Docker (redémarrage automatique).** Le `Dockerfile` lance `python main.py` (boucle continue), en
  utilisateur non-administrateur, avec un volume pour garder la mémoire `state.db` :

  ```bash
  docker build -t agent5 .
  docker run -d --name agent5 --restart unless-stopped \
    --env-file .env -v agent5_data:/app/data agent5
  ```

  `--restart unless-stopped` relance automatiquement le conteneur après un crash ou un reboot.

- **C. VPS avec systemd / cron.** Créer un service qui lance `python main.py` avec `Restart=always`, ou une
  tâche cron qui appelle `python main.py --once` à intervalle régulier.

---

## 5. Ce qui se passe après un crash (reprise sans doublon)

L'agent est conçu pour qu'**un arrêt brutal ne perde rien et ne crée pas de doublon** :

1. **Mémoire persistante.** Tout l'état est dans `state.db` (événements déjà traités, file d'écriture,
   surveillances, repère de lecture). Il survit à un redémarrage ou à la recréation du conteneur (volume Docker).
2. **File d'attente d'écriture (outbox).** Chaque décision est d'abord mise en file **avant** d'être envoyée.
   Si l'agent plante ou perd le réseau en plein envoi, l'écriture **repart automatiquement au cycle suivant**.
3. **Idempotence.** Chaque décision a une **clé unique** basée sur son contenu. Au redémarrage, une décision
   déjà écrite est marquée « faite » et **n'est pas renvoyée**.
4. **Dé-duplication côté serveur.** Avant d'écrire, l'agent regarde si la stratégie existe déjà pour cet
   événement (lecture puis création/mise à jour) : **une seule stratégie par événement**.
5. **Refus définitifs.** Une écriture refusée par le serveur (HTTP 4xx, hors 429) est réessayée jusqu'à
   `WRITE_MAX_REFUSALS` fois, puis abandonnée proprement et journalisée — sans boucle infinie.

Concrètement : on peut couper l'agent à n'importe quel moment et le relancer ; il reprend exactement où il
en était, sans rien écrire deux fois.

---

## 6. Où lire les logs

- **Console** : toutes les lignes s'affichent à l'écran (`cycle.start`, `decision …`, `cycle.end`).
- **Fichier** : si `LOG_FILE` est défini (défaut `logs/agent.log`), les logs y sont aussi écrits.
- **GitHub Actions** : onglet *Actions* → run `agent-production` → job `run-agent` → étape *Lancer l'agent*.
- **Docker** : `docker logs -f agent5`, et fichier dans le volume (`/app/data/logs/agent.log`).
- **Dashboard de l'équipe** : l'agent envoie aussi un **journal détaillé** (route `/logs`) visible dans le
  dashboard (horodatage, action, raison, sources, résultat, doutes, tokens).

---

## 7. Ajouter une thématique ou une source sans modifier le code

Tout se règle dans **`.env`** (le code lit sa configuration depuis les variables d'environnement) :

- **Changer de source d'événements** : modifier `REFERENCE_API_URL` (et sa clé). Restreindre les domaines de
  liens acceptés avec `SOURCE_DOMAINS_ALLOWED`.
- **Ajouter une thématique / un objectif** : enrichir `TYPE_OBJECTIVES` (type d'événement → objectif) et
  `OBJECTIVE_KEYWORDS` (mots-clés → objectif).
- **Ajuster le tri** : `SCORE_POINTS` (barème), `GO_SCORE`, `WATCH_SCORE`, `MIN_SCORE_FOR_LLM`, `MAX_GO_PER_CYCLE`.
- **Statuts d'événements pris en compte** : `ACCEPTED_STATUSES`.
- **Rythme** : `CYCLE_HOUR`, `POLL_MINUTES`, `DEADLINE_DAYS`.
- **Sécurité** : ajouter des motifs d'attaque avec `INJECTION_PATTERNS_EXTRA`, des marqueurs de personne
  privée avec `PRIVATE_PERSON_MARKERS`.

Après modification de `.env`, il suffit de relancer l'agent (ou le prochain cycle le prend en compte).

---

## 8. Comment arrêter l'agent

- **En local** : `Ctrl + C` dans le terminal.
- **Docker** : `docker stop agent5` (et `docker rm agent5` pour le supprimer).
- **GitHub Actions** : onglet *Actions* → `agent-production` → menu `…` → **Disable workflow** (plus aucun
  déclenchement automatique).
- **systemd** : `sudo systemctl stop agent5`.

Arrêter l'agent ne perd rien : au redémarrage, il reprend grâce à `state.db`.

---

## 9. Interfaçage avec les systèmes de production

L'agent dialogue avec **deux API distinctes** via `adapters/production.py`.

**a. App de référence (lecture seule).** `REFERENCE_API_URL`, clé de **lecture**. L'agent y lit les
événements, le profil et les zones. Il n'y écrit jamais.

**b. App de l'équipe (écriture).** `TEAM_API_URL`, clé d'**écriture**. L'agent y écrit les stratégies, les
questions aux cofondatrices et les logs.

**Authentification.** En-tête `Authorization: Bearer <clé>` sur chaque appel, plus un `User-Agent` identifiant
l'agent (certaines passerelles refusent une requête sans lui).

**Écritures idempotentes.** Pour chaque stratégie : **lecture d'abord** (l'événement a-t-il déjà une
stratégie ?), puis **création** (POST) ou **mise à jour** (PATCH). Résultat : une seule stratégie par
événement, et les **validations humaines** (statut autre qu'« en attente ») ne sont jamais écrasées.

**Gestion des erreurs réseau.**
- `429 Too Many Requests` : l'agent respecte le délai `Retry-After`.
- `5xx` : nouvelles tentatives avec attente croissante (1 s, 2 s, 4 s).
- `401 / 403` (clé invalide/révoquée) : l'erreur est journalisée **sans boucler**, l'écriture reste en file.
- Chaque élément est traité séparément : l'échec de l'un n'empêche pas les autres.
- Garde-fous : `API_TIMEOUT_S`, `API_MAX_RETRIES`, `API_MAX_PAGES`.

**Gardien (sentinelle).** À chaque cycle, l'agent compare la base de l'équipe à sa copie de référence et
**recrée ou répare uniquement SES propres stratégies** supprimées ou altérées (jamais celles des autres
équipes), en respectant les validations humaines. Toute réparation est journalisée et signalée par une question.

---

## 10. CI/CD (intégration et déploiement continus)

Deux workflows GitHub Actions :

- **`.github/workflows/ci.yml`** — à chaque *push* / *pull request* :
  1. **tests** : style du code (`ruff`) + toute la suite `pytest` (sans clé ni API) ;
  2. **pieges** : banc d'essai de sécurité (`tests/banc_pieges.py`) — un piège qui repasse fait échouer le pipeline ;
  3. **deploy** : seulement sur `main` et si 1 et 2 sont verts — construit l'image Docker et la publie sur
     le registre GitHub (`ghcr.io`). Une étape vérifie qu'**aucun `.env` n'est dans l'image**.

- **`.github/workflows/agent-production.yml`** — fait **tourner** l'agent en production (cron toutes les 15 min
  + déclenchement manuel), avec les clés rangées dans les **secrets GitHub**.

Pour re-déployer : il suffit de pousser sur `main`. Les tests et le banc de sécurité protègent chaque
déploiement ; les secrets ne sont jamais dans le code ni dans l'image.
