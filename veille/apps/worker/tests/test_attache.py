"""Mode attache : extraction des pieces jointes d un mail (logos de clubs envoyes par mail)."""

import base64 as b64
import email
import email.policy

from worker.workflows.veille_imap import VeilleInput, _extraire_pieces


def _mail_synthetique() -> email.message.EmailMessage:
    png = b"\x89PNG\r\n\x1a\n" + b"\x00logo-be\vrange" * 20  # ~180 octets
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00signature" * 30  # ~280 octets
    pdf = b"%PDF-1.4\n%dossier de candidature" * 40  # ~1,3 Ko

    racine = email.message_from_bytes(
        b"From: club@exemple.fr\r\n"
        b"Subject: Candidature Super Touch 2027\r\n"
        b"MIME-Version: 1.0\r\n"
        b'Content-Type: multipart/mixed; boundary="LIM"\r\n\r\n'
        b"--LIM\r\n"
        b'Content-Type: text/plain; charset="utf-8"\r\n\r\n'
        b"Bonjour, voici notre logo.\r\n"
        b"--LIM\r\n"
        b'Content-Type: image/png; name="logo.png"\r\n'
        b'Content-Disposition: attachment; filename="logo.png"\r\n'
        b"Content-Transfer-Encoding: base64\r\n\r\n"
        + b64.encodebytes(png)
        + b"--LIM\r\n"
        b'Content-Type: image/jpeg\r\n'
        b'Content-ID: <logo-inline>\r\n'
        b"Content-Transfer-Encoding: base64\r\n\r\n"
        + b64.encodebytes(jpeg)
        + b"--LIM\r\n"
        b'Content-Type: application/pdf; name="dossier.pdf"\r\n'
        b'Content-Disposition: attachment; filename="dossier.pdf"\r\n'
        b"Content-Transfer-Encoding: base64\r\n\r\n"
        + b64.encodebytes(pdf)
        + b"--LIM--\r\n",
        policy=email.policy.default,
    )
    return racine


def test_veille_input_attache_explicite() -> None:
    v = VeilleInput(mode="attache", uid=97)
    assert (v.mode, v.uid) == ("attache", 97)
    assert VeilleInput().uid == 0  # aucun uid par defaut : rien n est recupere sans le demander


def test_extraire_pieces_logo_attache_et_inline() -> None:
    pieces = _extraire_pieces(_mail_synthetique())
    logos = [p for p in pieces if p["mime"].startswith("image/")]
    assert len(pieces) == 3  # png attachee + jpeg inline + pdf
    assert len(logos) == 2
    png = next(p for p in pieces if p["nom"] == "logo.png")
    assert png["mime"] == "image/png" and png["inline"] is False
    assert png["b64"] and b64.b64decode(png["b64"]).startswith(b"\x89PNG")
    inline = next(p for p in pieces if p["nom"] == "<logo-inline>")
    assert inline["inline"] is True and inline["mime"] == "image/jpeg"
    pdf = next(p for p in pieces if p["nom"] == "dossier.pdf")
    assert pdf["mime"] == "application/pdf" and pdf["b64"] == ""  # b64 limite aux images
    assert pdf["taille"] > 0


def test_extraire_pieces_plafond() -> None:
    mail = _mail_synthetique()
    pieces = _extraire_pieces(mail, plafond_octets=50)  # plafond absurde : aucun b64
    assert all(p["b64"] == "" for p in pieces)
    assert all(p["taille"] > 0 for p in pieces)
