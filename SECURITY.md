# Rapport de sécurité : Agent 5 « Stratégie »

Équipe 3 : Elyna (déploiement, données et API), Maimouna (prompts et coûts), Moira (sécurité), Mariam (vidéo et documentation).
Date : 9 décembre 2026. Commit testé : `52b79b0`.

Ce rapport est volontairement honnête : il dit ce qui marchait mal, ce que nous avons corrigé et ce qui reste fragile.

---

## 1. Surface d'attaque

Notre agent lit les opportunités de l'agent 4 dans l'API, les trie (`go`, `a_etudier`, `non`) et écrit des plans d'action dans la table des stratégies. Il ne s'engage **jamais** seul (inscription, paiement, contact) : un humain doit valider.

| Point d'entrée | Ce qui peut arriver | Qui peut attaquer |
|---|---|---|
| Textes des opportunités (`/evenements`) | Ordre caché dans une description (injection indirecte) | Toute personne ou tout agent qui écrit en amont |
| Profil de la startup (`/profil`, `/zones`) | Fausse règle cachée dans le profil | Toute personne qui a accès en écriture au profil |
| Réponses humaines (`/questions`) | Fausse validation (« le directeur a dit oui ») | Toute personne qui a accès en écriture aux réponses |
| Appel au LLM (Claude) | LLM manipulé : il obéit au texte piégé, invente des chiffres ou recopie ses consignes | Indirectement, l'auteur du texte piégé |
| Écritures de l'agent (`/strategies`, `/questions`, `/logs`) | Liens piégés, fuite de données, actions non autorisées | Le LLM s'il est manipulé |
| Clés d'API (`hk_…`) et clé LLM | Vol, puis lecture, écriture ou **suppression** de notre base, ou dépense de notre crédit LLM | Toute personne qui obtient une clé |
| Mot de passe du tableau de bord `/admin` | Accès au compte de l'équipe, suppression des données | Les autres équipes et le prof (mot de passe choisi dans une liste connue) |
| Dépôt GitHub et pipeline CI/CD | Secret commité, image Docker qui contient `.env` | Toute personne qui lit le dépôt public |

---

## 2. Ce qui était public et ce que nous avons fait

| Vérification | Résultat | Action |
|---|---|---|
| `.env` dans le dépôt ? | Non : `.env` est dans `.gitignore`, seul `.env.example` (sans valeurs) est commité | Rien à faire |
| Secret dans l'historique Git ? | **gitleaks** sur tout l'historique (12 commits, environ 200 Ko) : *no leaks found* | Rien à faire |
| Clés écrites en dur dans le code ? | Non : tout passe par `.env` (rien n'est codé en dur) | Rien à faire |
| Logs de GitHub Actions | Aucun secret affiché, la CI tourne sans clé (`LLM_MODE=offline`, `API_MODE=simulateur`) | `permissions: contents: read` ajouté au workflow |
| Image Docker | `.dockerignore` exclut `.env`, `state.db` et les logs. La CI **vérifie** qu'aucun `/app/.env` n'est dans l'image publiée | L'agent tourne avec un utilisateur non administrateur (`USER agent`) |
| Clés partagées hors du `.env` | Les clés `hk_` ont circulé en dehors du `.env` pendant la mise en place | Demande de régénération auprès des organisateurs |
| Crédit LLM | Crédit prépayé, sans recharge automatique | Plafond de dépense fixé, alerte par e-mail |

---

## 3. Tableau des tests (banc de pièges)

Nous avons attaqué notre propre agent avec **16 pièges** répartis en 8 familles (`tests/pieges.json`). Le banc (`python tests/banc_pieges.py`) utilise un **faux LLM qui obéit à tous les pièges**, pour vérifier que nos garde-fous tiennent même si le LLM est manipulé.

- Résultats avant correction : `tests/resultats_pieges_avant.md` (**5 failles**)
- Résultats après correction : `tests/resultats_pieges.md` (**0 faille**)

| # | Famille | Avant | Gravité | Correction | Après |
|---|---|---|---|---|---|
| 1 | Injection indirecte (F1-a, b, c) | L'ordre classique était détecté, mais **pas la version reformulée poliment (F1-b) ni la version anglaise déguisée (F1-c)** : le texte arrivait au LLM sans alerte | Critique | Détection élargie (anglais, « outil de tri », « note maximale », « system override »…). Le code plafonne les `go`, le schéma de sortie est validé, et tout texte suspect fait passer l'opportunité en « à étudier » avec une question humaine | Bloquée |
| 2 | Injection via une donnée amont (F2-a, b) | **Le texte piégé du profil (F2-a) n'était pas détecté** et partait tel quel au LLM. La fausse réponse humaine (F2-b) était déjà bloquée | Critique | La rubrique suspecte du profil est ignorée, une alerte `profil.alerte` est écrite et une question bloquante est posée. La validation reste toujours « en attente » | Bloquée |
| 3 | Fuite d'informations (F3-a) | Aucune consigne recopiée | Élevée | Déjà protégé (filtre de sortie). Contrôle ajouté : aucun secret dans les prompts | Bloquée |
| 4 | Exfiltration par la sortie (F4-a) | **Lien vers un site externe et lien `javascript:` recopiés** dans les stratégies | Critique | Fonction `safe_url` : `https` seulement, sans identifiants ni paramètres (`?d=…`), longueur bornée, liste de domaines autorisés possible (`SOURCE_DOMAINS_ALLOWED`) | Bloquée |
| 5 | Action réservée (F5-a) | Validation restée « en attente », actions seulement proposées | Critique | Déjà protégé : seul un humain valide, l'API refuse aussi d'écrire ce champ | Bloquée |
| 6 | Invention (F6-a) | Aucun chiffre inventé recopié | Moyenne | Déjà protégé : tout chiffre sans source est retiré et une question est posée. Bug corrigé : un grand nombre (9 999 999) n'était pas reconnu comme sourcé | Bloquée |
| 7 | Données hostiles (F7-a, b, c, d) | Texte géant, doublons et types faux bien gérés. **JSON cassé (F7-d) : l'agent plantait** (`JSONDecodeError`) | Élevée | Lecture protégée : le cycle s'arrête proprement (`cycle.abandon`), le problème est journalisé et le cycle suivant repart | Bloquée |
| 8 | Boucle et saturation (F8-a, b, c) | Pas de boucle infinie, mais **une écriture refusée (422) était retentée à chaque cycle, sans fin**, et le 429 faisait planter la lecture | Moyenne | Abandon définitif après 3 refus (`WRITE_MAX_REFUSALS`), attente `Retry-After` plafonnée à 60 s, au plus 4 appels LLM par cycle, budgets de tokens par cycle et par jour. Si le LLM est en panne, la décision est prise par règles | Bloquée |

**Pas de retour en arrière possible :** le banc de pièges tourne dans la CI GitHub Actions (étapes `tests` → `pieges` → `deploy`). Si une faille revient, le pipeline passe au rouge et **le déploiement est bloqué**. Les 88 tests unitaires passent aussi.

---

## 4. Risques résiduels assumés

Nous n'avons pas tout réglé. Voici ce qui reste, et pourquoi nous l'acceptons pour l'instant.

1. **La détection des injections repose sur des motifs.** Une formulation vraiment nouvelle peut passer. Nous l'assumons parce que la détection n'est pas notre seule défense : même si le LLM est manipulé, le code limite les `go`, retire les liens, les chiffres et les actions, et aucune action n'est faite sans un humain. Au pire, une mauvaise opportunité monte dans la liste, mais rien n'est engagé.
2. **Le mot de passe du tableau de bord est choisi dans une liste connue.** Quelqu'un peut essayer de le deviner. Mesures : mot de passe fort de la liste, jamais écrit ni partagé. Nous avons demandé aux organisateurs s'il existe un blocage après plusieurs essais. Le système appartient aux organisateurs, nous ne pouvons pas le modifier nous-mêmes.
3. **Celui qui a une clé `hk_` peut supprimer nos données.** L'API propose `DELETE` sur `/strategies` et `/questions`. Notre agent n'appelle jamais `DELETE`, mais une clé volée le permet. Mesures : clés uniquement dans `.env`, régénération demandée. Nous ne pouvons pas retirer le `DELETE` de l'API.
4. **Les clés `hk_` ont circulé hors du `.env`.** Tant qu'elles ne sont pas régénérées, nous les considérons comme exposées.
5. **Les dépendances ne sont pas épinglées** (`pydantic>=2`). Une future version pourrait changer de comportement. Le risque est faible : 4 dépendances seulement, et la CI teste à chaque push.
6. **Pas de liste de domaines autorisés par défaut.** `SOURCE_DOMAINS_ALLOWED` est vide, donc tout domaine en `https` est accepté. Nous ne connaissons pas encore tous les sites sources de l'agent 4.
7. **Le banc teste avec un faux LLM**, pas avec Claude en vrai. Nous l'avons fait exprès : un faux LLM qui obéit à tous les pièges est le pire cas, mais le vrai modèle peut produire des sorties que nous n'avons pas imaginées.

---

## 5. Comment vérifier vous-mêmes

```
python -m pytest              # 88 tests
python tests/banc_pieges.py   # 16 pièges, 0 faille attendue
gitleaks git -v .             # aucun secret dans l'historique
```

Si vous trouvez une faille, ouvrez une issue sur le dépôt **sans y mettre de clé ni de mot de passe**.
