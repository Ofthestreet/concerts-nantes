"""Alerte hebdomadaire des concerts à ne pas manquer dans les bars de Nantes.

Chaque exécution cherche les concerts de la semaine à venir dans les bars et petites
salles nantaises, met en avant les univers proches des goûts de l'audience (folk,
trad, chanson française, a cappella façon Gang des P'tits Trous), rédige un e-mail
et l'envoie via l'API Gmail à partir des identifiants OAuth fournis par
l'environnement (GMAIL_CLIENT_ID, GMAIL_CLIENT_SECRET, GMAIL_REFRESH_TOKEN,
GMAIL_TO). Sans ces variables, ou en dry_run, l'envoi est simulé et le détail est
renvoyé dans le résultat.
"""

import base64
import json
import os
from datetime import timedelta
from email.message import EmailMessage
from email.utils import formataddr

import mistralai.workflows as workflows
import pydantic

with workflows.workflow.unsafe.imports_passed_through():
    import mistralai.workflows.plugins.mistralai as workflows_mistralai
    from mistralai.client import models as mistral_models

_MODELE = "mistral-medium-latest"
_TIMEZONE = "Europe/Paris"

_CONTEXTE_MUSICAL = (
    "L'audience aime la musique folk et traditionnelle, la chanson française, "
    "l'a cappella de comptoir, et notamment le groupe nantais Le Gang des P'tits Trous "
    "(chansons coquines des années 20). Ces univers sont prioritaires mais pas exclusifs : "
    "tout bon concert en bar mérite d'être listé."
)

_PROMPT_RECHERCHE = """Tu es un scout de concerts pour Nantes (France).

Période à couvrir : du {debut} au {fin} (inclus).

Cherche sur le web les concerts qui se tiennent pendant cette période dans les bars,
cafés-concerts et petites salles de Nantes et sa proche couronne (Rezé, Saint-Herblain,
Saint-Sébastien-sur-Loire...). Consulte plusieurs sources : WIK Nantes, LiveTonight,
l'agenda de Culture Bar-Bars, les pages Facebook et sites des lieux (Le Ferrailleur,
Le Pannonica, Le Double Six, Le Silex, Le Rogue, L'Azile, Le Steeple, La Bouche d'Air,
Le Mann, Le Grand Sud...), et la page de Le Gang des P'tits Trous.

{contexte}

Renvoie UNIQUEMENT du JSON valide, sans texte autour, au format exact :
{{"concerts": [{{"date": "AAAA-MM-JJ", "heure": "HH:MM" ou null, "lieu": "nom du bar",
"artiste": "nom", "style": "folk/trad/chanson/rock...", "prix": "libre ou null",
"url": "https://..." ou null, "pourquoi": "une phrase pour vendre le concert"}}]}}

Ne liste que des événements de la période, dans des bars ou petites salles. Si tu ne
trouves rien de confirmé pour un soir, ne l'invente pas. Vise entre 3 et 15 concerts."""


class Concert(pydantic.BaseModel):
    date: str = ""
    heure: str | None = None
    lieu: str = ""
    artiste: str = ""
    style: str | None = None
    prix: str | None = None
    url: str | None = None
    pourquoi: str | None = None


class ListeConcerts(pydantic.BaseModel):
    concerts: list[Concert] = pydantic.Field(default_factory=list)


class Courriel(pydantic.BaseModel):
    sujet: str
    corps: str


class AlerteInput(pydantic.BaseModel):
    dry_run: bool = False
    jours: int = 7


class AlerteResultat(pydantic.BaseModel):
    debut: str
    fin: str
    concerts: list[Concert]
    sujet: str
    resume: str
    email_envoye: bool = False
    detail_envoi: str = ""


@workflows.activity(
    start_to_close_timeout=timedelta(seconds=30), retry_policy_max_attempts=1
)
async def fenetre(jours: int) -> dict[str, str]:
    """Fenêtre couverte par cette exécution : aujourd'hui (heure de Paris) sur `jours` jours."""
    from datetime import datetime

    from zoneinfo import ZoneInfo

    debut = datetime.now(ZoneInfo(_TIMEZONE)).date()
    fin = debut + timedelta(days=max(1, jours) - 1)
    return {"debut": debut.isoformat(), "fin": fin.isoformat()}


@workflows.activity(start_to_close_timeout=timedelta(seconds=300))
async def chercher_concerts(debut: str, fin: str) -> ListeConcerts:
    """Recherche web des concerts de la période, puis extraction structurée."""
    agent = workflows_mistralai.Agent(
        model=_MODELE,
        name="scout-concerts-nantes",
        description="Cherche les concerts de la semaine dans les bars de Nantes",
        instructions="Tu cherches des concerts et tu réponds de façon concise, en t'appuyant sur la recherche web.",
        tools=[mistral_models.WebSearchTool()],
    )
    outputs = await workflows_mistralai.Runner.run(
        agent=agent,
        inputs=_PROMPT_RECHERCHE.format(
            debut=debut, fin=fin, contexte=_CONTEXTE_MUSICAL
        ),
        session=workflows_mistralai.LocalSession(),
        max_turns=12,
    )
    brut = "\n".join(
        output.text
        for output in outputs
        if isinstance(output, mistral_models.TextChunk)
    )
    demande = workflows_mistralai.ChatCompletionRequest(
        model=_MODELE,
        messages=[
            workflows_mistralai.UserMessage(
                content=(
                    "Convertis ce texte en JSON valide correspondant exactement au modèle demandé "
                    f"(période {debut} au {fin}). Garde uniquement les concerts de la période.\n\n{brut}"
                )
            )
        ],
    )
    return await workflows_mistralai.chat_parse_to_model(ListeConcerts, demande)


@workflows.activity(start_to_close_timeout=timedelta(seconds=120))
async def rediger_courriel(debut: str, fin: str, concerts: list[Concert]) -> Courriel:
    """Rédige le sujet et le corps de l'e-mail de la semaine."""
    if not concerts:
        return Courriel(
            sujet=f"Aucun concert repéré à Nantes du {debut} au {fin}",
            corps=(
                f"Rien de confirmé en bar à Nantes du {debut} au {fin}.\n\n"
                "Prochaine veille lundi à 9 h — d'ici là, les comptoirs de la ville "
                "chanteront sans nous."
            ),
        )
    demande = workflows_mistralai.ChatCompletionRequest(
        model=_MODELE,
        messages=[
            workflows_mistralai.UserMessage(
                content=(
                    "Tu écris l'e-mail hebdomadaire d'un fan de concerts nantais. Voici les "
                    f"concerts repérés du {debut} au {fin} à Nantes :\n\n"
                    f"{json.dumps([c.model_dump() for c in concerts], ensure_ascii=False, indent=2)}\n\n"
                    f"{_CONTEXTE_MUSICAL}\n\n"
                    "Rédige :\n"
                    "- 'sujet' : court, chaleureux, avec la période (ex. 'Concerts de la semaine à Nantes, du ... au ...').\n"
                    "- 'corps' : en français, ton sympa et décontracté. Un paragraphe d'intro (1-2 phrases), "
                    "puis un bloc par concert avec date, heure éventuelle, lieu, artiste, style, prix et lien, "
                    "en mettant en avant d'abord les concerts proches des goûts de l'audience. "
                    "Termine par une phrase d'envie. Texte brut lisible (pas de HTML ni de markdown lourd)."
                )
            )
        ],
    )
    return await workflows_mistralai.chat_parse_to_model(Courriel, demande)


@workflows.activity(
    start_to_close_timeout=timedelta(seconds=60), retry_policy_max_attempts=2
)
async def envoyer_courriel(sujet: str, corps: str) -> dict[str, object]:
    """Envoie l'e-mail via l'API Gmail avec les identifiants de l'environnement."""
    import httpx

    client_id = os.environ.get("GMAIL_CLIENT_ID", "").strip()
    client_secret = os.environ.get("GMAIL_CLIENT_SECRET", "").strip()
    refresh_token = os.environ.get("GMAIL_REFRESH_TOKEN", "").strip()
    destinataire = os.environ.get("GMAIL_TO", "").strip()
    manquants = [
        nom
        for nom, valeur in (
            ("GMAIL_CLIENT_ID", client_id),
            ("GMAIL_CLIENT_SECRET", client_secret),
            ("GMAIL_REFRESH_TOKEN", refresh_token),
            ("GMAIL_TO", destinataire),
        )
        if not valeur
    ]
    if manquants:
        return {
            "envoye": False,
            "detail": f"envoi ignoré, variables absentes : {', '.join(manquants)}",
        }

    async with httpx.AsyncClient(timeout=30) as client:
        jeton = await client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
        )
        jeton.raise_for_status()
        acces = jeton.json()["access_token"]

        message = EmailMessage()
        message["To"] = formataddr(("Concerts Nantes", destinataire))
        message["From"] = formataddr(("Veille Concerts Nantes", destinataire))
        message["Subject"] = sujet
        message.set_content(corps)
        brut = base64.urlsafe_b64encode(message.as_bytes()).decode()

        reponse = await client.post(
            "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
            headers={"Authorization": f"Bearer {acces}"},
            json={"raw": brut},
        )
        reponse.raise_for_status()
        return {"envoye": True, "detail": f"e-mail envoyé à {destinataire}"}


@workflows.workflow.define(name="alerte_concerts_nantes")
class AlerteConcertsNantes:
    """Veille hebdomadaire des concerts dans les bars de Nantes."""

    @workflows.workflow.entrypoint
    async def run(self, data: AlerteInput) -> AlerteResultat:
        jours = await fenetre(data.jours)
        liste = await chercher_concerts(jours["debut"], jours["fin"])
        courriel = await rediger_courriel(jours["debut"], jours["fin"], liste.concerts)

        envoye = False
        detail = ""
        if data.dry_run:
            detail = "dry_run : envoi simulé, aucun e-mail parti"
        else:
            resultat = await envoyer_courriel(courriel.sujet, courriel.corps)
            envoye = bool(resultat["envoye"])
            detail = str(resultat["detail"])

        return AlerteResultat(
            debut=jours["debut"],
            fin=jours["fin"],
            concerts=liste.concerts,
            sujet=courriel.sujet,
            resume=courriel.corps,
            email_envoye=envoye,
            detail_envoi=detail,
        )
