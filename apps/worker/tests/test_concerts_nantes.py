"""Tests de l'alerte concerts Nantes : fenêtre, envoi Gmail, exécution complète simulée."""

import base64
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import mistralai.workflows as workflows
import pytest
from mistralai.workflows.testing import create_test_worker
from worker.workflows.concerts_nantes import (
    AlerteConcertsNantes,
    Concert,
    envoyer_courriel,
    fenetre,
)

PARIS = ZoneInfo("Europe/Paris")


async def test_fenetre_couvre_la_semaine_demandee() -> None:
    resultat = await fenetre(7)
    debut = datetime.fromisoformat(resultat["debut"]).date()
    fin = datetime.fromisoformat(resultat["fin"]).date()
    assert (fin - debut).days == 6
    assert debut == datetime.now(PARIS).date()


async def test_envoi_sans_configuration_est_ignore(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for nom in (
        "GMAIL_CLIENT_ID",
        "GMAIL_CLIENT_SECRET",
        "GMAIL_REFRESH_TOKEN",
        "GMAIL_TO",
    ):
        monkeypatch.delenv(nom, raising=False)
    resultat = await envoyer_courriel("sujet", "corps")
    assert resultat["envoye"] is False
    assert "absentes" in str(resultat["detail"])


def _reponse(url: str, jeton: bool) -> httpx.Response:
    corps = (
        {"access_token": "jeton-de-test", "expires_in": 3600}
        if jeton
        else {"id": "msg-123", "threadId": "fil-1"}
    )
    return httpx.Response(200, json=corps, request=httpx.Request("POST", url))


async def test_envoi_construit_et_pousse_le_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GMAIL_CLIENT_ID", "client-id")
    monkeypatch.setenv("GMAIL_CLIENT_SECRET", "client-secret")
    monkeypatch.setenv("GMAIL_REFRESH_TOKEN", "refresh-token")
    monkeypatch.setenv("GMAIL_TO", "moi@example.com")

    captures: list[httpx.Request] = []

    async def faux_send(
        self: httpx.AsyncClient, request: httpx.Request, **_: object
    ) -> httpx.Response:
        captures.append(request)
        if "oauth2.googleapis.com/token" in str(request.url):
            return _reponse(str(request.url), jeton=True)
        return _reponse(str(request.url), jeton=False)

    monkeypatch.setattr(httpx.AsyncClient, "send", faux_send)

    resultat = await envoyer_courriel("Sujet de test", "Corps de test")

    assert resultat == {"envoye": True, "detail": "e-mail envoyé à moi@example.com"}
    assert len(captures) == 2
    envoi = captures[1]
    assert "gmail.googleapis.com" in str(envoi.url)
    charge = json.loads(envoi.content)
    message = base64.urlsafe_b64decode(charge["raw"]).decode()
    assert "Sujet de test" in message
    assert "moi@example.com" in message


async def test_envoi_echoue_si_l_api_refuse(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GMAIL_CLIENT_ID", "client-id")
    monkeypatch.setenv("GMAIL_CLIENT_SECRET", "client-secret")
    monkeypatch.setenv("GMAIL_REFRESH_TOKEN", "refresh-token")
    monkeypatch.setenv("GMAIL_TO", "moi@example.com")

    async def faux_send(
        self: httpx.AsyncClient, request: httpx.Request, **_: object
    ) -> httpx.Response:
        return httpx.Response(
            401,
            json={"error": "invalid_grant"},
            request=httpx.Request("POST", str(request.url)),
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", faux_send)

    with pytest.raises(httpx.HTTPStatusError):
        await envoyer_courriel("sujet", "corps")


@workflows.activity(name="fenetre")
async def fenetre_factice(jours: int) -> dict[str, str]:
    return {"debut": "2026-11-30", "fin": "2026-12-06"}


@workflows.activity(name="chercher_concerts")
async def chercher_factice(debut: str, fin: str) -> dict[str, list[dict[str, object]]]:
    return {
        "concerts": [
            {
                "date": "2026-12-03",
                "heure": "20:30",
                "lieu": "Le Steeple",
                "artiste": "Le Gang des P'tits Trous",
                "style": "chanson a cappella",
                "prix": "libre",
                "url": "https://exemple.fr/gang",
                "pourquoi": "Chansons coquines des annees 20, trois voix de comptoir.",
            }
        ]
    }


@workflows.activity(name="rediger_courriel")
async def rediger_factice(
    debut: str, fin: str, concerts: list[Concert]
) -> dict[str, str]:
    return {
        "sujet": f"Concerts a Nantes du {debut} au {fin}",
        "corps": "Le Gang des P'tits Trous jeudi !",
    }


@workflows.activity(name="envoyer_courriel")
async def envoyer_factice(sujet: str, corps: str) -> dict[str, object]:
    return {"envoye": True, "detail": "e-mail envoye (factice)"}


async def test_dry_run_simule_l_envoi_sans_partir(temporal_env) -> None:
    async with create_test_worker(
        temporal_env,
        workflows=[AlerteConcertsNantes],
        activities=[
            fenetre_factice,
            chercher_factice,
            rediger_factice,
            envoyer_factice,
        ],
    ):
        resultat = await temporal_env.client.execute_workflow(
            "alerte_concerts_nantes",
            {"dry_run": True},
            id="test-alerte-dry-run",
            task_queue="test-task-queue",
            execution_timeout=timedelta(seconds=10),
        )

    assert resultat["debut"] == "2026-11-30"
    assert resultat["concerts"][0]["artiste"] == "Le Gang des P'tits Trous"
    assert resultat["email_envoye"] is False
    assert "dry_run" in resultat["detail_envoi"]
