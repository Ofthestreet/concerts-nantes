# Concerts Nantes

Workflow Mistral qui prévient chaque semaine des concerts à suivre dans les bars de Nantes,
avec un faible pour le folk, le trad, la chanson française et l'a cappella de comptoir
 façon *Le Gang des P'tits Trous*.

## Ce que fait le workflow `alerte_concerts_nantes`

1. Calcule la fenêtre couverte : du jour de l'exécution sur 7 jours (heure de Paris).
2. Un agent durable avec recherche web (`WebSearchTool`) cherche les concerts de la période
   dans les bars, cafés-concerts et petites salles de Nantes et sa proche couronne
   (WIK Nantes, LiveTonight, Culture Bar-Bars, pages des lieux…).
3. Les résultats sont extraits en JSON structuré, filtrés sur la période.
4. L'e-mail hebdomadaire est rédigé en français, ton décontracté, concerts proches des
   goûts de l'audience mis en avant.
5. L'e-mail part via l'API Gmail (OAuth refresh token). En `dry_run`, l'envoi est simulé
   et le résultat reste consultable dans l'exécution.

## Configuration

L'envoi réel exige quatre variables d'environnement sur le déploiement, liées à des
secrets d'espace de travail (voir `.env.example`) :

| Variable | Rôle |
| --- | --- |
| `GMAIL_CLIENT_ID` | Client OAuth Google |
| `GMAIL_CLIENT_SECRET` | Secret du client OAuth |
| `GMAIL_REFRESH_TOKEN` | Refresh token, scope `https://www.googleapis.com/auth/gmail.send` |
| `GMAIL_TO` | Adresse de réception |

Sans ces variables, l'exécution réussit mais l'envoi est ignoré et signalé dans
`detail_envoi`.

## Développement

```bash
bash tools/uv.sh sync --all-packages
cd apps/worker
uv run --all-packages pytest tests -q
```

Déploiement : `mistral apps deploy` depuis la racine (déploie le module `worker`
comme déploiement managé), puis créer un planning `alerte_concerts_nantes`
(calendrier hebdomadaire, lundi 09:00 `Europe/Paris`).
