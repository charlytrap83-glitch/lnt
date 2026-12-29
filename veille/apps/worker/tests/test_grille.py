"""Tests de la grille C1-C5 et de la veille calendrier (module pur, local).

Executable en local : PYTHONPATH=apps/worker/src python3 -m pytest tests/test_grille.py
(ou directement : python3 tests/test_grille.py). N importe ni mistralai ni
pydantic : sert de validation pre-deploiement du module veille_grille.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))

from worker.workflows.veille_grille import (  # noqa: E402
    MOTIF_ARRET_ACCUSES,
    appliquer_arret_accuses,
    comparer_calendrier,
    est_charles,
    grille,
    sujet_nettoye,
)


def test_candidature_luby_accuse():
    action, flux, motif = grille(
        de="Emeric <touchluby@gmail.com>",
        sujet="Inscription au supertouch",
        corps="Bonjour, nous souhaitons inscrire une equipe Mixte Open et une equipe Hommes Open au championnat.",
    )
    assert action == "accuse", motif
    assert flux == "B"
    assert sujet_nettoye("Inscription au supertouch") == "Inscription au supertouch"


def test_arret_accuses_convertit_candidature_en_a_traiter():
    action, flux, motif = grille(
        de="Emeric <touchluby@gmail.com>",
        sujet="Inscription au supertouch",
        corps="Bonjour, nous souhaitons inscrire une equipe Mixte Open au championnat.",
    )
    assert action == "accuse"  # la grille historique detecte toujours la candidature
    action, flux, motif = appliquer_arret_accuses(action, flux, motif)
    assert action == "a_traiter"
    assert flux == "B"
    assert motif == MOTIF_ARRET_ACCUSES
    assert "cas par cas" in motif


def test_arret_accuses_conserve_les_autres_actions():
    assert appliquer_arret_accuses("a_traiter", "A", "organisation") == (
        "a_traiter",
        "A",
        "organisation",
    )
    assert appliquer_arret_accuses("ignorer", "S", "systeme") == (
        "ignorer",
        "S",
        "systeme",
    )


def test_reponse_fil_never_accuse():
    action, flux, motif = grille(
        de="Ludovic <contact@usar-rugby.fr>",
        sujet="Re: Inscription au supertouch",
        corps="Merci pour votre reponse, nous confirmons notre candidature.",
        in_reply_to="<abc@touchfrance.fr>",
    )
    assert action == "a_traiter", motif
    assert flux == "B"
    assert "C2" in motif


def test_c1_interne_ignore():
    action, flux, motif = grille(
        de="Titouan <titouan@touchfrance.fr>",
        sujet="Visio du 4 janvier",
        corps="On se cale sur la visio de lundi.",
    )
    assert action in ("a_traiter", "ignorer")
    assert flux in ("A", "?"), flux


def test_c1_systeme_ignore():
    action, flux, motif = grille(
        de="MAILER-DAEMON <mailer-daemon@ovh.net>",
        sujet="Delivery failure",
        corps="Message non remis.",
    )
    assert action == "ignorer", motif
    assert flux == "S"


def test_info_seule_a_traiter():
    action, flux, motif = grille(
        de="Jean <contact@club-x.fr>",
        sujet="Question sur le reglement",
        corps="Bonjour, pouvez-vous me dire ou en est la publication du reglement ?",
    )
    assert action == "a_traiter", motif
    assert flux in ("B", "?")


def test_candidature_plus_organisation_doute():
    action, flux, motif = grille(
        de="Marie <contact@club-y.fr>",
        sujet="Candidature et organisation",
        corps="Nous souhaitons presenter une candidature et discuter de l organisation d une etape.",
    )
    assert action == "a_traiter", motif
    assert "C5" in motif or "doute" in motif


def test_idempotence_par_adresse():
    a1, _, _ = grille(
        de="Emeric <touchluby@gmail.com>",
        sujet="Inscription au supertouch",
        corps="candidature equipe Mixte",
    )
    assert a1 == "accuse"
    a2, _, m2 = grille(
        de="Emeric <touchluby@gmail.com>",
        sujet="Autre demande",
        corps="candidature equipe supplementaire",
        deja_accuse_adresses=("touchluby@gmail.com",),
    )
    assert a2 == "a_traiter"
    assert "C3" in m2


def test_idempotence_par_envoyes():
    a, _, m = grille(
        de="Emeric <touchluby@gmail.com>",
        sujet="Inscription au supertouch",
        corps="candidature Mixte Open",
        deja_envoyevers=[("touchluby@gmail.com", "Re: Inscription au supertouch")],
    )
    assert a == "a_traiter"
    assert "C3" in m


def test_calendrier_init_silencieuse():
    r = comparer_calendrier(None, [{"id": 1, "maj": "2026-12-14", "auteur": "Quelqu un", "titre": "T"}])
    assert r["init"] is True
    assert r["nb"] == 0


def test_calendrier_creation_tiers_signalee():
    ancien = {}
    r = comparer_calendrier(ancien, [{"id": 9, "maj": "d", "auteur": "Bastien", "titre": "Etape Nantes", "date": "2027-05-01"}])
    assert r["init"] is False
    assert r["nb"] == 1
    assert "Etape Nantes" in r["lignes"][0]


def test_calendrier_charles_non_signale():
    r = comparer_calendrier(
        {"1": {"maj": "a", "auteur": "X", "titre": "T", "date": "2027-05-01"}},
        [{"id": 1, "maj": "b", "auteur": "Charles Trapani", "titre": "T", "date": "2027-05-01"}],
    )
    assert r["nb"] == 0


def test_calendrier_suppression_signalee():
    r = comparer_calendrier(
        {"1": {"maj": "a", "auteur": "X", "titre": "Etape Toulouse", "date": "2027-04-01"}},
        [],
    )
    assert r["nb"] == 1
    assert "supprime" in r["lignes"][0]


def test_est_charles_insensible_casse():
    assert est_charles("Charles TRAPANI")
    assert not est_charles("bastien")


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    ok = 0
    for fn in fns:
        fn()
        ok += 1
        print("OK", fn.__name__)
    print(f"{ok}/{len(fns)} tests OK")
