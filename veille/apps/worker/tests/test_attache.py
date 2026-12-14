"""Mode attache : extraction des logos d un mail en une seule commande."""

import base64 as b64
import email
import email.policy

from worker.workflows.veille_imap import VeilleInput, _pieces_mail, _urls_images


def _mail_synthetique() -> email.message.EmailMessage:
    png = b"\x89PNG\r\n\x1a\n" + b"\x00logo-club" * 20  # ~210 octets
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00signature" * 30  # ~280 octets
    pdf = b"%PDF-1.4\n%dossier de candidature" * 40  # ~1,3 Ko
    html = (b"<html><body>Nous candidatons."
            b'<img src="https://exemple.fr/logo-signature.png">'
            b'<a href="https://www.touchfrance.fr/">site</a></body></html>')
    return email.message_from_bytes(
        b"From: club@exemple.fr\r\n"
        b"Subject: Candidature Super Touch 2027\r\n"
        b"MIME-Version: 1.0\r\n"
        b'Content-Type: multipart/mixed; boundary="LIM"\r\n\r\n'
        b"--LIM\r\n"
        b'Content-Type: text/html; charset="utf-8"\r\n\r\n'
        + html + b"\r\n"
        b"--LIM\r\n"
        b'Content-Type: image/png; name="logo.png"\r\n'
        b'Content-Disposition: attachment; filename="logo.png"\r\n'
        b"Content-Transfer-Encoding: base64\r\n\r\n"
        + b64.encodebytes(png)
        + b"--LIM\r\n"
        b"Content-Type: image/jpeg\r\n"
        b"Content-ID: <logo-inline>\r\n"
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


def test_veille_input_attache_explicite() -> None:
    v = VeilleInput(mode="attache", uid=97)
    assert (v.mode, v.uid) == ("attache", 97)
    assert VeilleInput().uid == 0  # aucun uid par defaut : rien n est extrait sans le demander


def test_pieces_mail_logos_seuls_par_defaut() -> None:
    logos = _pieces_mail(_mail_synthetique())
    assert len(logos) == 2  # png attachee + jpeg inline ; le pdf n est pas un logo
    png = next(p for p in logos if p["nom"] == "logo.png")
    assert png["mime"] == "image/png" and png["origine"] == "piece"
    assert b64.b64decode(png["b64"]).startswith(b"\x89PNG")
    inline = next(p for p in logos if p["nom"] == "<logo-inline>")
    assert inline["origine"] == "piece" and inline["mime"] == "image/jpeg"


def test_pieces_mail_plafond() -> None:
    logos = _pieces_mail(_mail_synthetique(), plafond_octets=50)  # plafond absurde
    assert len(logos) == 2 and all(p["b64"] == "" for p in logos)
    assert all(p["taille"] > 0 for p in logos)


def test_urls_images_signature_distante() -> None:
    urls = _urls_images(_mail_synthetique())
    assert "https://exemple.fr/logo-signature.png" in urls  # logo heberge dans la signature
    assert all(u.startswith(("http://", "https://")) for u in urls)
    assert len(_urls_images(_mail_synthetique(), max_urls=1)) == 1  # plafond respecte


def test_pieces_mail_tous_inclut_le_pdf() -> None:
    pieces = _pieces_mail(_mail_synthetique(), tous=True)
    noms = [p["nom"] for p in pieces]
    assert noms == ["logo.png", "<logo-inline>", "dossier.pdf"]  # formulaire/facture inclus
    pdf = next(p for p in pieces if p["mime"] == "application/pdf")
    assert pdf["origine"] == "piece" and pdf["taille"] > 0 and pdf["b64"]

