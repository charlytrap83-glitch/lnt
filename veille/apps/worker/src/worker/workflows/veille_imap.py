"""Veille IMAP SuperTouch2027, version 3 autonome (14 dec. 2026).

Refonte demandee par Charles le 14 dec. : la veille doit etre AUTONOME.
Versions precedentes : le mode once remettait last_uid a zero (silence) et
le daemon perdait ses resultats a chaque continue_as_new ; aucune candidature
n etait accusee et aucun compte rendu emis sans une relance manuelle.

VERSION 3.5 (14 dec. soir) : BUG CRITIQUE corrige : le decorateur d activite
  manquait sur deja_envoyes (perdu a la v3.2) : tout cycle daemon detectant un
  nouveau mail crashait dans le sandbox (os.environ interdit hors activite)
  AVANT l ecriture de l etat durable, le journal restait fige et le segment
  restait bloque en RUNNING. Le decorateur est restaure.

VERSION 3.4 (14 dec. soir) : plafond des pieces passe a 3 Mo et nombre
  max a 10 : les dossiers de candidature complets (diplomes compresses,
  formulaires) doivent etre transferables vers le Drive en une extraction.

VERSION 3.3 (14 dec. soir) : mode "dossiers" (diagnostic lecture seule) :
  {mode:"dossiers"} liste les dossiers IMAP avec leur nombre de mails ;
  {mode:"dossiers", dossier:"Junk"} liste les derniers mails d un dossier
  (uid, sujet, de, date, nb pieces) SANS telechargement. Sert a localiser un
  mail attendu (ex. candidature tombee en spam) ; le mode attache accepte
  desormais {dossier:"Junk"} pour extraire ses pieces.

VERSION 3.2 (14 dec. soir) : option "tous" du mode attache : extraire aussi les
  pieces non-image (formulaires, factures) pour les transferts vers le dossier
  Drive de depot du club ; le champ de sortie est "pieces" (logos ET documents).

VERSION 3.1 (14 dec. soir, demande de Charles : simplifier l extraction des logos) :
  le mode "attache" est devenu UNE SEULE commande d extraction : {mode:"attache", uid:X}
  renvoie directement les logos prets (pieces jointes/inline + images de signature
  hebergees telechargees), plus d apercu ni d URLs brutes ; le mode "scan" (enquete
  initiale) est supprime.

VERSION 3 :
  - ETAT DURABLE dans le dossier IMAP dedie ST2027-Veille (cree par le
    workflow) : un message d etat JSON {last_uid, evenements, calendrier}.
    Le daemon relit cet etat a chaque segment : plus aucune perte.
  - ACCUSE AUTOMATIQUE au moment meme de la detection (exception MAINTENUE
    par Charles le 17 nov. 2026) : grille C1-C5 du module veille_grille
    appliquee sur le corps complet, envoi depuis supertouch@touchfrance.fr
    (texte fixe, Cc lnt@touchfrance.fr, signature graphique L equipe Super
    Touch), archivage INBOX.Envoyes, idempotence par evenements passes ET
    par INBOX.Envoyes. Au moindre doute : AUCUN envoi, evenement a_traiter.
    Plafond de securite : 3 accuses par cycle.
  - VEILLE CALENDRIER integree (ordonnee par Charles le 3 dec.) : comparaison
    a l etat, mail automatique a supertouch@touchfrance.fr si creation ou
    modification par un TIERS ou suppression. Premiere fois : initialisation
    silencieuse. Toute erreur est consignee sans jamais bloquer le releve.
  - MODES :
      "once"   : LECTURE SEULE du journal durable (sessions de veille) :
                 renvoie les evenements d uid > depuis_uid, jamais d ecriture
                 d etat ni d accuse. Auto-initialise l etat au max UID si le
                 dossier est vide.
      "daemon" : releve + grille + accuses + calendrier + ecriture d etat,
                 boucle sleep + continue_as_new (schedule horaire BUFFER_ONE).
                 last_uid n est plus porte par l input : il est relu dans
                 l etat durable a chaque segment.
      "envoi"  : envoi SMTP explicite (inchange, sessions et accord Charles).
      "init"   : outil de migration unique : force l etat a last_uid donne
                 (force:true) pour rejouer les uid superieurs.

AUCUN autre envoi que l accuse de candidature et la notification calendrier
(regle de Charles du 17 nov. : plus aucune alerte [ST2027], aucun compte
rendu par mail ; le canal back office et le CRM restent la seule voix).

Secret requis : ST2027_OVH_PASSWORD (mot de passe OVH de
supertouch@touchfrance.fr), lie au deploiement. Aucune valeur en dur.
"""

import email
import email.policy
import imaplib
import json
import os
import smtplib
import re
import time
import urllib.request
from datetime import timedelta
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from email.utils import parsedate_to_datetime

import mistralai.workflows as workflows
from pydantic import BaseModel

from worker.workflows.veille_grille import (
    adresse_emetteur,
    comparer_calendrier,
    est_reponse,
    grille,
    sans_accent,
    sujet_nettoye,
)

IMAP_HOST = "ssl0.ovh.net"
IMAP_PORT = 993
SMTP_HOST = "ssl0.ovh.net"
SMTP_PORT = 587
COMPTE = "supertouch@touchfrance.fr"
CC_DEFAUT = "lnt@touchfrance.fr"
EXPEDITEUR = "Charles Trapani <supertouch@touchfrance.fr>"
DOSSIER_ETAT = "ST2027-Veille"
MAX_EVENEMENTS = 80  # retention du journal durable
MAX_ACCUSES_CYCLE = 3  # plafond de securite anti-boucle
ETATS_GARDES = 5  # nombre de messages d etat conserves dans ST2027-Veille
URL_DEPOT = (
    "https://script.google.com/macros/s/AKfycbwOhgVucBPPs07klAInlFxW5ZEeU2dV3Hmj5yCoBONp2BsT_ovEAUrFOlSeAyC-mxx7/exec"
)
CORPS_ACCUSE = (
    "Bonjour,\n\n"
    "Merci pour votre message et votre candidature.\n\n"
    "La LNT va l'étudier avec attention et reviendra rapidement vers vous.\n\n"
    "A très vite.\n\n"
    "Sportivement"
)
SUJET_CALENDRIER = "Calendrier LNT : changement detecte"

# Signature graphique « L'équipe Super Touch » (V3 validée par Charles le 19 nov. 18h20),
# signature-tf-equipe.png (314x137, 12 782 octets), embarquée en base64 :
# push_files GitHub ne transporte pas de binaire.
import base64 as _base64

SIGNATURE_B64 = (
    (
    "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"
)
)
SIGNATURE_PNG_BYTES = _base64.b64decode(SIGNATURE_B64)


class VeilleInput(BaseModel):
    """Etat plat du workflow : memes champs pour le premier run et les continuations."""

    mode: str = "once"  # "once" | "daemon" | "envoi" | "init" | "attache" | "dossiers"
    last_uid: int = 0  # mode init : borne a forcer ; modes anciens : ignore
    interval_minutes: int = 12  # cadence du mode daemon
    # Mode "envoi" (champs ignores par once/daemon) :
    to: str = ""  # destinataire principal
    sujet: str = ""  # objet du mail
    corps: str = ""  # corps texte brut (paragraphes separes par une ligne vide)
    cc: str = CC_DEFAUT  # copie (lnt@touchfrance.fr par defaut)
    archiver: bool = True  # archiver une copie dans INBOX.Envoyes
    # Mode "init" :
    force: bool = False  # securite : init ne s execute que avec force=true
    # Mode "once" :
    depuis_uid: int = 0  # renvoyer les evenements d uid strictement superieur
    max_evenements: int = 60  # plafond de la reponse once
    # Mode "attache" (extraction des pieces d un mail, une seule commande) :
    uid: int = 0  # uid du mail dont on extrait les pieces
    tous: bool = False  # False = images seules (logos) ; True = toutes pieces (formulaires, factures...)
    # Modes "attache" et "dossiers" :
    dossier: str = ""  # dossier IMAP cible (vide = INBOX pour attache ; liste generale pour dossiers)
    # Mode "dossiers" :
    scan_max: int = 15  # nb max de derniers mails listes par dossier


def _mdp() -> str | None:
    return os.environ.get("ST2027_OVH_PASSWORD") or None


def _entete(msg: email.message.EmailMessage, nom: str) -> str:
    v = msg.get(nom, "")
    return " ".join(str(v).split()) if v else ""


def _apercu(msg: email.message.EmailMessage, limite: int = 220) -> str:
    try:
        corps = msg.get_body(preferencelist=("plain",))
        if corps is None:
            return ""
        texte = corps.get_content()
        texte = " ".join(texte.split())
        return texte[:limite] + ("…" if len(texte) > limite else "")
    except Exception:
        return ""


def _corps_texte(msg: email.message.EmailMessage, limite: int = 4000) -> str:
    """Corps complet (prefere plain, repli html) pour la grille C4-C5."""
    try:
        corps = msg.get_body(preferencelist=("plain",))
        if corps is not None:
            return corps.get_content()[:limite]
        html = msg.get_body(preferencelist=("html",))
        if html is not None:
            return html.get_content()[:limite]
        return ""
    except Exception:
        return ""


def _maint() -> str:
    return time.strftime("%d %b %Y %Hh%M")


def _uids_depuis(m: imaplib.IMAP4_SSL, dossier: str) -> list:
    m.select(dossier, readonly=True)
    typ, data = m.uid("search", None, "ALL")
    if typ == "OK" and data and data[0]:
        return [int(u) for u in data[0].split()]
    return []


def _pieces_mail(msg: email.message.EmailMessage, tous: bool = False, plafond_octets: int = 3_000_000, max_pieces: int = 10) -> list:
    """Pieces du mail (jointes ou inline), b64 pret sous le plafond.

    Par defaut : images seules (un logo de club est soit une piece jointe,
    soit une image inline ; PDF et autres types ne sont pas des logos).
    tous=True : toutes les pieces (formulaires, factures...), pour le
    transfert des documents d un mail vers le dossier de depot du club.
    """
    pieces = []
    for part in msg.walk():
        if part.get_content_maintype() == "text":
            continue
        if part.get_content_maintype() != "image" and not tous:
            continue
        brut = part.get_payload(decode=True) or b""
        if not brut:
            continue
        nom = part.get_filename() or (part.get("Content-ID") or "").strip() or "sans-nom"
        pieces.append({
            "nom": nom[:80],
            "mime": part.get_content_type(),
            "taille": len(brut),
            "origine": "piece",
            "url": "",
            "b64": _base64.b64encode(brut).decode("ascii") if len(brut) <= plafond_octets else "",
        })
        if len(pieces) >= max_pieces:
            break
    return pieces


def _urls_images(msg: email.message.EmailMessage, max_urls: int = 6) -> list:
    """URLs http(s) des images hebergees a distance, referencees par le HTML.

    Les mails de clubs portent souvent le logo dans la signature graphique :
    l image est hebergee (ex. Gmail) et ne figure PAS dans les pieces jointes.
    """
    try:
        html = msg.get_body(preferencelist=("html",))
        texte = html.get_content() if html else ""
    except Exception:
        return []
    vues, urls = set(), []
    for m_ in re.finditer(r"""(?:src|href)\s*=\s*["']([^"']+)["']""", texte or ""):
        u = m_.group(1)
        if u.startswith(("http://", "https://")) and u not in vues:
            vues.add(u)
            urls.append(u[:400])
        if len(urls) >= max_urls:
            break
    return urls


def _images_signature(msg: email.message.EmailMessage, plafond_octets: int = 3_000_000, max_images: int = 6) -> list:
    """Telecharge les images de signature hebergees a distance (lecture seule).

    Chaque URL de _urls_images est telechargee (timeout 20 s) ; seules les
    reponses de type image sous le plafond sont gardee, b64 pret.
    """
    images = []
    for u in _urls_images(msg)[:max_images]:
        try:
            req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as rep:
                ctype = (rep.headers.get("Content-Type") or "").split(";")[0].strip()
                brut = rep.read(plafond_octets + 1)
        except Exception:
            continue
        if brut and ctype.startswith("image/") and 0 < len(brut) <= plafond_octets:
            images.append({
                "nom": (u.rsplit("/", 1)[-1][:80] or "logo-signature"),
                "mime": ctype,
                "taille": len(brut),
                "origine": "signature",
                "url": u[:250],
                "b64": _base64.b64encode(brut).decode("ascii"),
            })
    return images


@workflows.activity(start_to_close_timeout=timedelta(minutes=3))
async def lire_etat() -> dict:
    """Lit le dernier message d etat du dossier ST2027-Veille (EXAMINE + PEEK)."""
    mdp = _mdp()
    if not mdp:
        return {"erreur": "ST2027_OVH_PASSWORD absent", "etat": None}
    m = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT)
    try:
        m.login(COMPTE, mdp)
        try:
            m.create(DOSSIER_ETAT)
        except Exception:
            pass
        uids = _uids_depuis(m, DOSSIER_ETAT)
        if not uids:
            return {"erreur": None, "etat": None}
        typ, d = m.uid("fetch", str(uids[-1]), "(BODY.PEEK[])")
        brut = d[0][1] if typ == "OK" and d and isinstance(d[0], tuple) else b""
        try:
            etat = json.loads(brut.decode("utf-8", "replace"))
        except Exception:
            return {"erreur": None, "etat": None}
        if not isinstance(etat, dict) or etat.get("version") != 3:
            return {"erreur": None, "etat": None}
        return {"erreur": None, "etat": etat}
    except Exception as e:
        return {"erreur": f"IMAP : {type(e).__name__} : {e}"[:300], "etat": None}
    finally:
        try:
            m.logout()
        except Exception:
            pass


@workflows.activity(start_to_close_timeout=timedelta(minutes=3))
async def ecrire_etat(etat: dict) -> dict:
    """APPEND du nouvel etat dans ST2027-Veille, purge des anciens (garde 5)."""
    mdp = _mdp()
    if not mdp:
        return {"erreur": "ST2027_OVH_PASSWORD absent", "ok": False}
    m = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT)
    try:
        m.login(COMPTE, mdp)
        try:
            m.create(DOSSIER_ETAT)
        except Exception:
            pass
        typ, _ = m.select(DOSSIER_ETAT)
        if typ == "OK":
            typ2, data = m.uid("search", None, "ALL")
            uids = [int(u) for u in (data[0] or b"").split()] if typ2 == "OK" and data and data[0] else []
            for u in uids[:-ETATS_GARDES]:
                m.uid("store", str(u), "+FLAGS", "(\\Deleted)")
            if uids[:-ETATS_GARDES]:
                m.expunge()
        m.append(
            DOSSIER_ETAT,
            "\\Seen",
            imaplib.Time2Internaldate(time.time()),
            json.dumps(etat, ensure_ascii=False).encode("utf-8"),
        )
        return {"erreur": None, "ok": True}
    except Exception as e:
        return {"erreur": f"IMAP : {type(e).__name__} : {e}"[:300], "ok": False}
    finally:
        try:
            m.logout()
        except Exception:
            pass


@workflows.activity(start_to_close_timeout=timedelta(minutes=5))
async def lister_dossiers() -> dict:
    """Liste des dossiers IMAP avec leur nombre de mails (diagnostic, lecture seule).

    Aucun fetch de mail : rapide et sans effet de bord.
    """
    mdp = _mdp()
    if not mdp:
        return {"mode": "dossiers", "ok": False, "erreur": "ST2027_OVH_PASSWORD absent", "dossiers": []}
    m = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT)
    try:
        m.login(COMPTE, mdp)
        typ, data = m.list()
        dossiers = []
        for ligne in (data or []):
            texte = ligne.decode("utf-8", "replace") if isinstance(ligne, bytes) else str(ligne)
            # format LIST : (\\Flags) "delim" Nom  (nom eventuellement quotte)
            m_ = re.match(r'^\([^)]*\)\s+"[^"]*"\s+"?([^"]+?)"?\s*$', texte.strip())
            nom = m_.group(1).strip() if m_ else texte.strip()
            if not nom:
                continue
            styp, sdata = m.status(nom, "(MESSAGES)")
            nb = 0
            if styp == "OK" and sdata and sdata[0]:
                mm = re.search(rb"MESSAGES (\d+)", sdata[0])
                if mm:
                    nb = int(mm.group(1))
            dossiers.append({"nom": nom, "nb": nb})
        return {"mode": "dossiers", "ok": True, "dossiers": dossiers, "erreur": None}
    except Exception as e:
        return {"mode": "dossiers", "ok": False, "erreur": f"IMAP : {type(e).__name__} : {e}"[:400], "dossiers": []}
    finally:
        try:
            m.logout()
        except Exception:
            pass


@workflows.activity(start_to_close_timeout=timedelta(minutes=5))
async def scanner_dossier(dossier: str, scan_max: int = 15) -> dict:
    """Derniers mails d un dossier : uid, sujet, de, date, nb pieces (lecture seule).

    En-tetes et structure MIME seuls, AUCUN telechargement d image : diagnostic
    rapide pour localiser un mail attendu (ex. candidature en spam).
    """
    mdp = _mdp()
    if not mdp:
        return {"mode": "dossiers", "ok": False, "dossier": dossier, "erreur": "ST2027_OVH_PASSWORD absent", "mails": []}
    m = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT)
    try:
        m.login(COMPTE, mdp)
        m.select(dossier, readonly=True)
        typ, data = m.uid("search", None, "ALL")
        uids = [int(u) for u in (data[0] or b"").split()] if typ == "OK" and data and data[0] else []
        mails = []
        for uid in uids[-max(1, scan_max):]:
            typ, d = m.uid("fetch", str(uid), "(BODY.PEEK[])")
            brut = d[0][1] if typ == "OK" and d and isinstance(d[0], tuple) else b""
            msg = email.message_from_bytes(brut, policy=email.policy.default)
            date = _entete(msg, "Date")
            try:
                date = parsedate_to_datetime(date).strftime("%d %b %Y %Hh%M") if date else ""
            except Exception:
                pass
            mails.append({
                "uid": uid,
                "de": _entete(msg, "From"),
                "sujet": _entete(msg, "Subject"),
                "date": date,
                "nb_pieces": sum(
                    1 for p in msg.walk()
                    if p.get_content_maintype() not in ("text", "multipart") and (p.get_filename() or p.get("Content-ID"))
                ),
            })
        return {"mode": "dossiers", "ok": True, "dossier": dossier, "total": len(uids), "mails": mails, "erreur": None}
    except Exception as e:
        return {"mode": "dossiers", "ok": False, "dossier": dossier, "erreur": f"IMAP : {type(e).__name__} : {e}"[:400], "mails": []}
    finally:
        try:
            m.logout()
        except Exception:
            pass


@workflows.activity(start_to_close_timeout=timedelta(minutes=5))
async def releve_imap(last_uid: int, avec_corps: bool = False) -> dict:
    """Releve de l INBOX en lecture seule (EXAMINE, BODY.PEEK : rien n est marque lu).

    avec_corps=True : ajoute le corps complet + In-Reply-To/References (grille).
    last_uid <= 0 : initialisation silencieuse au plus haut UID existant.
    """
    mdp = _mdp()
    if not mdp:
        return {"erreur": "ST2027_OVH_PASSWORD absent", "new_last_uid": last_uid, "messages": [], "total": None, "initialise": False}
    m = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT)
    try:
        m.login(COMPTE, mdp)
        m.select("INBOX", readonly=True)  # EXAMINE : lecture seule stricte
        typ, data = m.uid("search", None, "ALL")
        uids = [int(u) for u in (data[0] or b"").split()] if typ == "OK" and data and data[0] else []
        total = len(uids)
        if last_uid <= 0:
            return {"erreur": None, "new_last_uid": (max(uids) if uids else 0), "messages": [], "total": total, "initialise": True}
        nouveaux = []
        for uid in (u for u in uids if u > last_uid):
            typ, d = m.uid("fetch", str(uid), "(BODY.PEEK[])")
            brut = d[0][1] if typ == "OK" and d and isinstance(d[0], tuple) else b""
            msg = email.message_from_bytes(brut, policy=email.policy.default)
            date = _entete(msg, "Date")
            try:
                date = parsedate_to_datetime(date).strftime("%d %b %Y %Hh%M") if date else ""
            except Exception:
                pass
            item = {
                "uid": uid,
                "de": _entete(msg, "From"),
                "sujet": _entete(msg, "Subject"),
                "date": date,
                "apercu": _apercu(msg),
                "in_reply_to": _entete(msg, "In-Reply-To"),
                "references": _entete(msg, "References")[:500],
            }
            if avec_corps:
                item["corps"] = _corps_texte(msg)
            nouveaux.append(item)
        return {
            "erreur": None,
            "new_last_uid": (max(uids) if uids else last_uid),
            "messages": nouveaux,
            "total": total,
            "initialise": False,
        }
    except Exception as e:  # resilience du daemon : l erreur remonte dans le resultat
        return {"erreur": f"IMAP : {type(e).__name__} : {e}"[:400], "new_last_uid": last_uid, "messages": [], "total": None, "initialise": False}
    finally:
        try:
            m.logout()
        except Exception:
            pass


@workflows.activity(start_to_close_timeout=timedelta(minutes=5))
async def lire_attache(uid: int, tous: bool = False, dossier: str = "INBOX") -> dict:
    """Extraction des pieces d un mail par UID, en une seule commande.

    Par defaut : les images pretes a integrer a la BIBLIOTHEQUE du CRM
    (pieces jointes/inline du mail, origine "piece", et logos de signature
    heberges a distance telecharges, origine "signature"). tous=True :
    toutes les pieces du mail (formulaires, factures...) pour transfert
    vers le dossier Drive de depot du club. Lecture seule stricte :
    BODY.PEEK, rien n est marque lu, aucun envoi. dossier : cible IMAP
    (INBOX par defaut, ex. "Junk" pour un mail tombe en spam).
    """
    mdp = _mdp()
    if not mdp:
        return {"mode": "attache", "ok": False, "uid": uid, "erreur": "ST2027_OVH_PASSWORD absent", "logos": []}
    m = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT)
    try:
        m.login(COMPTE, mdp)
        m.select(dossier or "INBOX", readonly=True)
        typ, data = m.uid("fetch", str(uid), "(BODY.PEEK[])")
        brut = data[0][1] if typ == "OK" and data and isinstance(data[0], tuple) else b""
        if not brut:
            return {"mode": "attache", "ok": False, "uid": uid, "erreur": f"uid {uid} introuvable en {dossier or 'INBOX'}", "logos": []}
        msg = email.message_from_bytes(brut, policy=email.policy.default)
        pieces = _pieces_mail(msg, tous) + _images_signature(msg)
        return {
            "mode": "attache",
            "ok": True,
            "uid": uid,
            "dossier": dossier or "INBOX",
            "de": _entete(msg, "From"),
            "sujet": _entete(msg, "Subject"),
            "date": _entete(msg, "Date"),
            "nb": len(pieces),
            "pieces": pieces,
            "erreur": None,
        }
    except Exception as e:
        return {"mode": "attache", "ok": False, "uid": uid, "erreur": f"IMAP : {type(e).__name__} : {e}"[:400], "logos": []}
    finally:
        try:
            m.logout()
        except Exception:
            pass


@workflows.activity(start_to_close_timeout=timedelta(minutes=3))
async def deja_envoyes() -> dict:
    """C3 : couples (adresse, sujet) presents dans INBOX.Envoyes (idempotence).

    Couvre aussi les envois manuels effectues depuis les sessions passees.
    """
    mdp = _mdp()
    if not mdp:
        return {"erreur": "ST2027_OVH_PASSWORD absent", "couples": []}
    m = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT)
    try:
        m.login(COMPTE, mdp)
        m.select("INBOX.Envoyes", readonly=True)
        typ, data = m.uid("search", None, "ALL")
        uids = [int(u) for u in (data[0] or b"").split()] if typ == "OK" and data and data[0] else []
        couples = []
        for uid in uids[-300:]:
            typ, d = m.uid("fetch", str(uid), "(BODY.PEEK[HEADER.FIELDS (TO SUBJECT)])")
            brut = d[0][1] if typ == "OK" and d and isinstance(d[0], tuple) else b""
            msg = email.message_from_bytes(brut, policy=email.policy.default)
            couples.append((adresse_emetteur(_entete(msg, "To")), _entete(msg, "Subject")))
        return {"erreur": None, "couples": couples}
    except Exception as e:
        return {"erreur": f"IMAP : {type(e).__name__} : {e}"[:300], "couples": []}
    finally:
        try:
            m.logout()
        except Exception:
            pass


@workflows.activity(start_to_close_timeout=timedelta(minutes=2))
async def cal_lister() -> dict:
    """Veille calendrier : POST calLister au depot Apps Script (ne bloque jamais)."""
    try:
        req = urllib.request.Request(
            URL_DEPOT,
            data=json.dumps({"action": "calLister"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        evts = None
        if isinstance(data, dict):
            evts = data.get("evenements")
            if not isinstance(evts, list):
                evts = data.get("cal")
        if not isinstance(evts, list):
            evts = []
        return {"erreur": None, "evenements": evts}
    except Exception as e:
        return {"erreur": f"Calendrier : {type(e).__name__} : {e}"[:300], "evenements": None}


def _corps_html(corps: str) -> str:
    """Corps texte brut -> HTML simple, comme smtp_envoi.js (paragraphes + <br>)."""
    import html

    paragraphes = [par for par in corps.replace("\r\n", "\n").split("\n\n+") if par.strip()]
    if not paragraphes:
        paragraphes = [corps]
    blocs = "".join("<p>" + html.escape(par).replace("\n", "<br>") + "</p>" for par in paragraphes)
    return (
        '<html><body style="font-family:Arial,sans-serif;font-size:14px;color:#222">'
        + blocs
        + '<br><img src="cid:signature-tf" width="231" height="101" alt="L\'équipe Super Touch"></body></html>'
    )


def _mime_envoi(to: str, sujet: str, corps: str, cc: str) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = EXPEDITEUR
    msg["To"] = to
    if cc:
        msg["Cc"] = cc
    msg["Subject"] = sujet
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain="touchfrance.fr")
    msg.set_content(corps)
    msg.add_alternative(_corps_html(corps), subtype="html")
    if SIGNATURE_PNG_BYTES:
        msg.get_payload()[1].add_related(
            SIGNATURE_PNG_BYTES, maintype="image", subtype="png", cid="signature-tf"
        )
        image = msg.get_payload()[1].get_payload()[-1]
        # le client mail exige Content-ID: <signature-tf> pour matcher cid:signature-tf
        del image["Content-ID"]
        image["Content-ID"] = "<signature-tf>"
    return msg


@workflows.activity(start_to_close_timeout=timedelta(minutes=3))
async def envoi_smtp(to: str, sujet: str, corps: str, cc: str, archiver: bool) -> dict:
    """Envoi SMTP explicite + archivage INBOX.Envoyes."""
    mdp = _mdp()
    if not mdp:
        return {"ok": False, "erreur": "ST2027_OVH_PASSWORD absent"}
    if not to or not sujet or not corps:
        return {"ok": False, "erreur": "champs to/sujet/corps incomplets"}
    try:
        msg = _mime_envoi(to, sujet, corps, cc)
        destinataires = [to] + ([cc] if cc else [])
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=60) as s:
            s.ehlo()
            s.starttls()
            s.ehlo()
            s.login(COMPTE, mdp)
            s.send_message(msg, from_addr=COMPTE, to_addrs=destinataires)
    except Exception as e:
        return {"ok": False, "erreur": f"SMTP : {type(e).__name__} : {e}"[:400]}
    archive_ok = None
    if archiver:
        try:
            m = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT)
            try:
                m.login(COMPTE, mdp)
                m.append(
                    "INBOX.Envoyes",
                    "\\Seen",
                    imaplib.Time2Internaldate(time.time()),
                    msg.as_bytes(),
                )
                archive_ok = True
            finally:
                try:
                    m.logout()
                except Exception:
                    pass
        except Exception as e:
            archive_ok = False
            return {"ok": True, "erreur_archive": f"IMAP : {type(e).__name__} : {e}"[:200], "archive": False}
    return {"ok": True, "erreur": None, "archive": archive_ok}


@workflows.workflow.define(name="st2027_veille_imap")
class VeilleImap:
    @workflows.workflow.entrypoint
    async def run(self, data: VeilleInput) -> dict:
        # --- mode envoi : inchange (accuse manuel des sessions, accord Charles) ---
        if data.mode == "envoi":
            return await envoi_smtp(data.to, data.sujet, data.corps, data.cc, data.archiver)

        # --- mode dossiers : diagnostic lecture seule (localiser un mail) ---
        if data.mode == "dossiers":
            if (data.dossier or "").strip():
                return await scanner_dossier(data.dossier.strip(), data.scan_max)
            return await lister_dossiers()

        # --- mode attache : pieces jointes d un mail, lecture seule (logos de clubs) ---
        if data.mode == "attache":
            if data.uid <= 0:
                return {"mode": "attache", "ok": False, "erreur": "attache requiert uid>0", "pieces": []}
            return await lire_attache(data.uid, data.tous, data.dossier or "INBOX")

        # --- mode init : outil de migration unique, force:true obligatoire ---
        if data.mode == "init":
            if not data.force:
                return {"mode": "init", "ok": False, "erreur": "init requiert force=true"}
            etat = {
                "version": 3,
                "last_uid": max(0, data.last_uid),
                "evenements": [],
                "calendrier": None,  # None => prochaine passe daemon : init calendrier silencieuse
            }
            w = await ecrire_etat(etat)
            return {
                "mode": "init",
                "ok": not w.get("erreur"),
                "erreur": w.get("erreur"),
                "last_uid": etat["last_uid"],
            }

        r = await lire_etat()
        if r.get("erreur"):
            return {"mode": data.mode, "erreur": r["erreur"], "evenements": [], "nb": 0, "last_uid": None}
        etat = r.get("etat")

        # --- mode once : LECTURE SEULE du journal durable ---
        if data.mode == "once":
            if etat is None:
                # dossier absent ou version anterieure : auto-init silencieux au max UID
                rel = await releve_imap(0, avec_corps=False)
                etat = {
                    "version": 3,
                    "last_uid": rel.get("new_last_uid") or 0,
                    "evenements": [],
                    "calendrier": None,
                }
                await ecrire_etat(etat)
                return {
                    "mode": "once",
                    "initialise": True,
                    "last_uid": etat["last_uid"],
                    "total_inbox": rel.get("total"),
                    "evenements": [],
                    "nb": 0,
                    "erreur": rel.get("erreur"),
                }
            evts = [e for e in (etat.get("evenements") or []) if (e.get("uid") or 0) > data.depuis_uid]
            evts = sorted(evts, key=lambda e: (e.get("uid") or 0))[: max(1, data.max_evenements)]
            rel = await releve_imap(0, avec_corps=False)  # total_inbox seul (search)
            return {
                "mode": "once",
                "initialise": False,
                "last_uid": etat.get("last_uid"),
                "total_inbox": rel.get("total"),
                "evenements": evts,
                "nb": len(evts),
                "erreur": rel.get("erreur"),
            }

        # --- mode daemon : releve + grille + accuses + calendrier + etat durable ---
        init = etat is None
        if init:
            rel0 = await releve_imap(0, avec_corps=False)
            etat = {"version": 3, "last_uid": rel0.get("new_last_uid") or 0, "evenements": [], "calendrier": None}
        last_uid = etat.get("last_uid") or 0
        evenements = list(etat.get("evenements") or [])
        resume = {
            "nouveaux": 0,
            "accuses": 0,
            "a_traiter": 0,
            "ignores": 0,
            "calendrier": 0,
            "initialise": init,
            "erreur": None,
        }

        res = await releve_imap(last_uid, avec_corps=True)
        if res.get("erreur"):
            evenements.insert(
                0,
                {
                    "uid": last_uid,
                    "type": "erreur",
                    "action": "a_traiter",
                    "flux": "W",
                    "motif": res["erreur"][:200],
                    "date": _maint(),
                },
            )
            resume["erreur"] = res["erreur"]
        else:
            messages = res.get("messages") or []
            resume["nouveaux"] = len(messages)
            if messages:
                # idempotence : evenements passes + INBOX.Envoyes
                deja_adr = tuple(e.get("adresse") for e in evenements if e.get("action") == "accuse")
                deja_suj = tuple(e.get("sujet_re") for e in evenements if e.get("action") == "accuse")
                r_env = await deja_envoyes()
                couples = tuple(r_env.get("couples") or [])
                if r_env.get("erreur"):
                    evenements.insert(
                        0,
                        {
                            "uid": last_uid,
                            "type": "erreur",
                            "action": "a_traiter",
                            "flux": "W",
                            "motif": ("INBOX.Envoyes illisible : " + r_env["erreur"])[:200],
                            "date": _maint(),
                        },
                    )
                nb_accuses = 0
                for msg in messages:
                    action, flux, motif = grille(
                        de=msg["de"],
                        sujet=msg["sujet"],
                        corps=msg.get("corps") or "",
                        in_reply_to=msg.get("in_reply_to") or "",
                        references=msg.get("references") or "",
                        deja_accuse_adresses=deja_adr,
                        deja_accuse_sujets=deja_suj,
                        deja_envoyevers=couples,
                    )
                    ev = {
                        "uid": msg["uid"],
                        "type": "mail",
                        "date": msg.get("date"),
                        "de": msg["de"],
                        "adresse": adresse_emetteur(msg["de"]),
                        "sujet": msg["sujet"],
                        "flux": flux,
                        "action": action,
                        "motif": motif,
                        "apercu": (msg.get("apercu") or "")[:200],
                    }
                    if action == "accuse":
                        if nb_accuses >= MAX_ACCUSES_CYCLE:
                            ev["action"] = "a_traiter"
                            ev["motif"] = "plafond d accuses par cycle atteint, a traiter a la main"
                        else:
                            sujet_re = "Re: " + sujet_nettoye(msg["sujet"])
                            w = await envoi_smtp(ev["adresse"], sujet_re, CORPS_ACCUSE, CC_DEFAUT, True)
                            if w.get("ok"):
                                nb_accuses += 1
                                ev["sujet_re"] = sujet_re
                                ev["accuse"] = {"to": ev["adresse"], "archive": w.get("archive")}
                                deja_adr = deja_adr + (ev["adresse"],)
                                deja_suj = deja_suj + (sujet_re,)
                            else:
                                ev["action"] = "a_traiter"
                                ev["motif"] = ("echec envoi accuse : " + str(w.get("erreur")))[:200]
                    if ev["action"] == "accuse":
                        resume["accuses"] += 1
                    elif ev["action"] == "ignorer":
                        resume["ignores"] += 1
                    else:
                        resume["a_traiter"] += 1
                    evenements.insert(0, ev)
            last_uid = res.get("new_last_uid") or last_uid

        # veille calendrier : ne bloque JAMAIS le releve
        r_cal = await cal_lister()
        if r_cal.get("erreur"):
            evenements.insert(
                0,
                {
                    "uid": last_uid,
                    "type": "calendrier",
                    "action": "a_traiter",
                    "flux": "W",
                    "motif": r_cal["erreur"][:200],
                    "date": _maint(),
                },
            )
        else:
            comp = comparer_calendrier(etat.get("calendrier"), r_cal.get("evenements") or [])
            if not comp.get("init") and comp.get("nb"):
                lignes = comp.get("lignes") or []
                corps_cal = (
                    "Changement detecte sur le calendrier de l'espace LNT :\n\n"
                    + "\n\n".join(lignes)
                )
                w = await envoi_smtp(COMPTE, SUJET_CALENDRIER, corps_cal, "", True)
                evenements.insert(
                    0,
                    {
                        "uid": last_uid,
                        "type": "calendrier",
                        "action": "accuse" if w.get("ok") else "a_traiter",
                        "flux": "W",
                        "motif": "" if w.get("ok") else str(w.get("erreur"))[:150],
                        "lignes": lignes,
                        "date": _maint(),
                    },
                )
                resume["calendrier"] = comp.get("nb")
            etat["calendrier"] = comp.get("nouvel_etat")

        # retention + ecriture de l etat durable (le daemon est le seul ecrivain)
        etat = {
            "version": 3,
            "last_uid": last_uid,
            "evenements": evenements[:MAX_EVENEMENTS],
            "calendrier": etat.get("calendrier"),
        }
        w = await ecrire_etat(etat)
        resume["etat_ecrit"] = bool(w.get("ok") and not w.get("erreur"))
        resume["erreur_etat"] = w.get("erreur")
        resume["last_uid"] = last_uid

        await workflows.workflow.sleep(timedelta(minutes=data.interval_minutes))
        workflows.workflow.continue_as_new(VeilleInput(mode="daemon", interval_minutes=data.interval_minutes))
        return resume
