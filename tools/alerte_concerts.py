#!/usr/bin/env python3
"""Veille hebdomadaire des concerts dans les bars de Nantes.

Sans clé d'API : lit les agendas publics (WIK Nantes), filtre les 7 prochains
jours, met en avant les univers folk/trad/chanson (esprit Gang des P'tits
Trous) et publie le résultat en ticket GitHub (ou l'affiche en console avec
--print).

Usage :
    python tools/alerte_concerts.py --print          # aperçu console
    python tools/alerte_concerts.py --issue          # crée le ticket GitHub
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from html import unescape
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

PARIS = ZoneInfo("Europe/Paris")
TIMEOUT = 20

MOIS = {
    "janvier": 1, "fevrier": 2, "février": 2, "mars": 3, "avril": 4, "mai": 5,
    "juin": 6, "juillet": 7, "août": 8, "aout": 8, "septembre": 9,
    "octobre": 10, "novembre": 11, "decembre": 12, "décembre": 12,
}

MOTS_CLES = [
    "folk", "trad", "musette", "chanson", "acoustique", "acapella",
    "a cappella", "ballade", "guitare", "accordéon", "blues",
    "gang des p'tits trous", "gang des ptits trous",
]

SOURCES = [
    "https://www.wik-nantes.fr/concerts/bars",
    "https://www.wik-nantes.fr/concerts/bars?page=1",
    "https://www.wik-nantes.fr/concerts/bars?page=2",
    "https://www.wik-nantes.fr/concerts",
]


@dataclass
class Concert:
    date: date
    titre: str
    lieu: str
    style: str
    url: str

    def score(self) -> int:
        texte = f"{self.titre} {self.style}".lower()
        return sum(1 for mot in MOTS_CLES if mot in texte)


def _get(url: str) -> str:
    requete = Request(url, headers={"User-Agent": "veille-concerts-nantes/1.0"})
    with urlopen(requete, timeout=TIMEOUT) as reponse:
        return reponse.read().decode("utf-8", errors="replace")


def _parse_date(texte: str) -> date | None:
    """Extrait la première date « 8 décembre 2026 » d'un texte."""
    texte = unescape(texte).lower()
    motif = re.compile(r"(\d{1,2})(?:er)?\s+(" + "|".join(MOIS) + r")\s+(\d{4})")
    trouve = motif.search(texte)
    if not trouve:
        return None
    jour, mois, annee = int(trouve.group(1)), MOIS[trouve.group(2)], int(trouve.group(3))
    try:
        return date(annee, mois, jour)
    except ValueError:
        return None


def _events_depuis_wik(html: str, url_source: str) -> list[Concert]:
    """Analyse par blocs d'article du flux Drupal de WIK Nantes.

    Chaque article `<div class="article ...">` porte sa catégorie, son titre h2,
    sa description, son lieu et sa date. La date de repli vient du bandeau
    « À partir du … » qui précède le groupe d'articles.
    """
    concerts: list[Concert] = []
    date_repli: date | None = None
    morceaux = re.split(r'(<div class="article[" ])', html)
    # morceaux alterne : texte avant / délimiteur / contenu d'article / texte / ...
    for index in range(1, len(morceaux) - 1, 2):
        avant, bloc = morceaux[index - 1], morceaux[index + 1]

        bandeau = re.search(
            r"À partir du[^<]*(?:<span[^>]*>)?\s*(\d{1,2}\s+[a-zéûà]+\s*(?:\d{4})?)",
            avant,
            re.IGNORECASE,
        )
        if bandeau:
            annee = datetime.now(PARIS).year
            date_repli = _parse_date(bandeau.group(1) + " " + str(annee))

        titre_m = re.search(r"<h2[^>]*>(.*?)</h2>", bloc, re.DOTALL)
        if not titre_m:
            continue
        titre = unescape(re.sub(r"<[^>]+>", "", titre_m.group(1))).strip()

        style_m = re.search(r'<div class="categ">([^<]+)</div>', bloc)
        style = unescape(style_m.group(1)).strip() if style_m else ""
        lieu_m = re.search(r"Lieu\s*:\s*</b>\s*([^<]+)", bloc) or re.search(
            r"Lieu\s*:\*?\*?\s*([^<\n]+)", bloc
        )
        lieu = unescape(lieu_m.group(1)).strip() if lieu_m else ""
        lien_m = re.search(r'href="(/[^"]+)"[^>]*>\s*Lire la suite', bloc) or re.search(
            r'href="(/nantes/[^"#]+)"', bloc
        )
        lien = "https://www.wik-nantes.fr" + unescape(lien_m.group(1)) if lien_m else url_source

        date_ev = _parse_date(bloc) or date_repli
        if not titre or date_ev is None:
            continue
        concerts.append(Concert(date=date_ev, titre=titre, lieu=lieu, style=style, url=lien))
    return concerts


def collecter(aujourd_hui: date) -> list[Concert]:
    fin = aujourd_hui + timedelta(days=7)
    concerts: dict[tuple, Concert] = {}
    for source in SOURCES:
        try:
            html = _get(source)
        except Exception as erreur:  # une source indisponible n'arrête pas la veille
            print(f"source ignorée ({source}) : {erreur}", file=sys.stderr)
            continue
        for concert in _events_depuis_wik(html, source):
            if aujourd_hui <= concert.date < fin:
                concerts.setdefault(
                    (concert.titre.lower(), concert.date, concert.lieu.lower()), concert
                )
    return sorted(concerts.values(), key=lambda c: (-c.score(), c.date))


def _jour_fr(jour: date) -> str:
    noms = ["lun", "mar", "mer", "jeu", "ven", "sam", "dim"]
    return noms[jour.weekday()]


def formater(aujourd_hui: date, concerts: list[Concert]) -> str:
    fin = aujourd_hui + timedelta(days=6)
    lignes = [
        f"Veille des concerts dans les bars de Nantes, du {aujourd_hui:%d/%m} au {fin:%d/%m}.",
        "",
        "Sources publiques consultées : WIK Nantes (rubrique bars + concerts).",
        "⭐ = proche de tes univers (folk, trad, chanson, a cappella…).",
        "",
    ]
    if not concerts:
        lignes.append("Rien de confirmé cette semaine — les comptoirs chanteront sans nous. 🍻")
        return "\n".join(lignes)
    for concert in concerts:
        etoile = "⭐ " if concert.score() > 0 else ""
        style = f" · {concert.style}" if concert.style else ""
        lignes.append(
            f"- {etoile}**{_jour_fr(concert.date)} {concert.date:%d/%m}** — {concert.titre}{style} — "
            f"{concert.lieu or 'lieu à confirmer'} — {concert.url}"
        )
    lignes += ["", "Bonne semaine et bonnes oreilles ! 🍻"]
    return "\n".join(lignes)


def publier_ticket(titre: str, corps: str) -> None:
    subprocess.run(
        ["gh", "issue", "create", "--title", titre, "--body", corps],
        check=True,
        env={**os.environ, "GH_TOKEN": os.environ.get("GH_TOKEN", "")},
    )


def main() -> int:
    parseur = argparse.ArgumentParser(description=__doc__)
    parseur.add_argument("--print", action="store_true", help="affiche l'aperçu")
    parseur.add_argument("--issue", action="store_true", help="crée un ticket GitHub")
    arguments = parseur.parse_args()
    if not arguments.print and not arguments.issue:
        parseur.error("choisir --print et/ou --issue")

    aujourd_hui = datetime.now(PARIS).date()
    concerts = collecter(aujourd_hui)
    corps = formater(aujourd_hui, concerts)
    titre = f"Concerts Nantes du {aujourd_hui:%d/%m} au {aujourd_hui + timedelta(days=6):%d/%m}"

    if arguments.print:
        print(f"# {titre}\n\n{corps}")
    if arguments.issue:
        publier_ticket(titre, corps)
        print(json.dumps({"issue": "créé", "concerts": len(concerts)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
