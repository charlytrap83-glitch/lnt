"""Lecture seule des dossiers IMAP OVH (boite supertouch@touchfrance.fr).

Workflow DEDIÉ ajouté le 13 déc. 2026 : permet de relire n'importe quel dossier
de la boîte (dossiers d'envoi du webmail OVH notamment, où partent les réponses
de Charles aux clubs) depuis une session sans accès direct au serveur IMAP.
LECTURE SEULE STRICTE : EXAMINE + BODY.PEEK, rien n'est marqué lu, aucun envoi,
aucune écriture, aucun drapeau modifié. Déployé sous un nom de déploiement
SÉPARÉ (st2027-lecture-ovh) : aucun impact sur le daemon st2027-veille-imap
en service, qui continue de tourner sur sa révision figée.

Input (LectureInput) :
  - dossier : dossier IMAP à lire ; vide ou "LISTE" = simple liste des dossiers
              de la boîte (utile pour trouver le nom exact du dossier d'envoi).
  - nombre  : nombre de messages les plus récents à retourner (0 = tous).

Secret d'espace de travail requis : ST2027_OVH_PASSWORD (mot de passe OVH de
supertouch@touchfrance.fr), lié à la variable d'environnement du même nom au
déploiement. Aucune valeur en dur dans le code.
"""

import email
import email.policy
import imaplib
import os
import re
from datetime import timedelta
from email.utils import parsedate_to_datetime

import mistralai.workflows as workflows
from pydantic import BaseModel

IMAP_HOST = "ssl0.ovh.net"
IMAP_PORT = 993
COMPTE = "supertouch@touchfrance.fr"

_re_html = re.compile(r"<[^>]+>")
_re_ent = re.compile(r"&[a-zA-Z#0-9]+;")


class LectureInput(BaseModel):
    """Champs plats du workflow de lecture."""

    dossier: str = ""  # dossier IMAP à lire (vide ou "LISTE" = liste des dossiers)
    nombre: int = 40  # nombre de messages les plus récents à retourner (0 = tous)


def _mdp() -> str | None:
    return os.environ.get("ST2027_OVH_PASSWORD") or None


def _entete(msg: email.message.EmailMessage, nom: str) -> str:
    v = msg.get(nom, "")
    return " ".join(str(v).split()) if v else ""


def _apercu(msg: email.message.EmailMessage, limite: int = 600) -> str:
    """Aperçu du corps : texte brut, sinon le HTML débarrassé de ses balises."""
    try:
        corps = msg.get_body(preferencelist=("plain",))
        if corps is None:
            corps = msg.get_body(preferencelist=("html",))
            if corps is None:
                return ""
            texte = _re_html.sub(" ", corps.get_content())
            texte = _re_ent.sub(" ", texte)
        else:
            texte = corps.get_content()
        texte = " ".join(texte.split())
        return texte[:limite] + ("…" if len(texte) > limite else "")
    except Exception:
        return ""


@workflows.activity(start_to_close_timeout=timedelta(minutes=3))
async def lecture_dossier(dossier: str, nombre: int) -> dict:
    """Lecture seule : liste des dossiers (dossier vide) ou messages du dossier demandé."""
    mdp = _mdp()
    if not mdp:
        return {"erreur": "ST2027_OVH_PASSWORD absent", "dossiers": [], "messages": [], "total": None}
    m = None
    try:
        m = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT)
        m.login(COMPTE, mdp)
        if not dossier or dossier.upper() in ("LISTE", "LIST", "*"):
            typ, data = m.list()
            dossiers = []
            brutes = []
            for ligne in data or []:
                t = ligne.decode("utf-8", "replace") if isinstance(ligne, bytes) else str(ligne)
                brutes.append(t)
                # une ligne LIST ressemble à : (\HasNoChildren) "." "INBOX.Envoyes"
                # mais OVH ne cite pas les noms simples : (\HasNoChildren) "." INBOX
                nom = ""
                if ") " in t:
                    tete = t.split(") ", 1)[1].strip()
                else:
                    tete = t.strip()
                # retirer le delimiteur cité en tête : " " ou " " ; le reste est le dossier
                if tete.startswith('"'):
                    morceaux = tete.split('"')
                    # ex "." INBOX.Envoyes -> ['', '.', ' INBOX.Envoyes']
                    # ou  "/" "INBOX.Envoyes" -> ['', '/', ' ', 'INBOX.Envoyes', '']
                    reste = ""
                    for morceau in morceaux[2:]:
                        if morceau.strip():
                            reste = morceau.strip()
                            break
                else:
                    reste = tete
                nom = reste.strip().strip('"').strip()
                dossiers.append(nom)
            return {"erreur": None, "dossiers": dossiers, "brutes": brutes, "messages": [], "total": None}
        typ, data = m.select(dossier, readonly=True)  # EXAMINE : lecture seule stricte
        if typ != "OK":
            return {"erreur": "dossier " + dossier + " inaccessible (" + str(data) + ")", "dossiers": [], "messages": [], "total": None}
        total = int(data[0] or 0) if data else 0
        typ, data = m.uid("search", None, "ALL")
        uids = [int(u) for u in (data[0] or b"").split()] if typ == "OK" and data and data[0] else []
        retenus = uids[-nombre:] if nombre and len(uids) > nombre else uids
        messages = []
        for uid in retenus:
            typ, d = m.uid("fetch", str(uid), "(BODY.PEEK[])")
            brut = d[0][1] if typ == "OK" and d and isinstance(d[0], tuple) else b""
            msg = email.message_from_bytes(brut, policy=email.policy.default)
            date = _entete(msg, "Date")
            try:
                date = parsedate_to_datetime(date).strftime("%d %b %Y %Hh%M") if date else ""
            except Exception:
                pass
            messages.append(
                {
                    "uid": uid,
                    "de": _entete(msg, "From"),
                    "a": _entete(msg, "To"),
                    "cc": _entete(msg, "Cc"),
                    "sujet": _entete(msg, "Subject"),
                    "date": date,
                    "apercu": _apercu(msg),
                }
            )
        return {"erreur": None, "dossiers": [], "messages": messages, "total": total}
    except Exception as e:
        return {"erreur": ("IMAP : " + type(e).__name__ + " : " + str(e))[:400], "dossiers": [], "messages": [], "total": None}
    finally:
        try:
            if m is not None:
                m.logout()
        except Exception:
            pass


@workflows.workflow.define(name="st2027_lecture_ovh")
class LectureOvh:
    @workflows.workflow.entrypoint
    async def run(self, data: LectureInput) -> dict:
        return await lecture_dossier(data.dossier, data.nombre)
