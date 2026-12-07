# Agent 5 – Stratégie (business developer)

Agent IA du hackathon AI Agent (Station F). Il lit les opportunités business repérées par l'agent 4, les trie, décide lesquelles attaquer et rédige un plan d'action pour chacune dans la base de stratégie. Toute inscription, tout paiement ou toute prise de contact attend la validation d'une cofondatrice.

## Équipe

| Membre | Rôle principal |
| --- | --- |
| Elyna | Déploiement et Données/API |
| Maimouna | Prompts et coûts |
| Moira | Sécurité |
| Mariam | Vidéo et documentation |

## Installation

```bash
pip install -r requirements.txt
cp .env.example .env   # puis remplir .env avec vos propres valeurs, jamais commité
```

## Lancement

```bash
python main.py          # lance l'agent (planificateur)
python main.py --once   # lance un seul cycle, utile pour tester
```

## Configuration

Toute la configuration passe par `.env` (voir `.env.example`).
`API_MODE=simulateur` utilise les fausses données locales ; `API_MODE=production` utilise les API fournies.

## Sécurité

- Aucun secret dans le dépôt : `.env` est exclu par `.gitignore`.
- La push protection GitHub est activée.
- Les clés de déploiement sont stockées dans les secrets GitHub Actions.
