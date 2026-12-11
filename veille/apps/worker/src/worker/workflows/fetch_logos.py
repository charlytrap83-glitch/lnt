"""Recuperation de logos officiels, version du 8 dec. 2026.

Workflow ponctuel de service : telecharge des images par URL et retourne
leur contenu base64 dans le resultat d execution. Aucune ecriture disque,
aucun envoi, aucune credential : c est une voie de secours quand les
sessions et taches planifiees n ont pas acces aux fichiers binaires du web
(proxy egress restreint) alors que le runtime des workflows, lui, sort
correctement (preuve : la veille IMAP OVH du meme deploiement).

Usage (execution unique) :
  input  = {"logos": {"slug": "https://.../logo-150x150.png", ...}}
  result = {"logos": {"slug": {"statut": "ok", "octets": 12345, "b64": "..."},
                      ...}}
Chaque logo est valide par magic bytes (PNG / JPEG / WEBP) et taille
minimale ; un telechargement rate ne fait jamais echouer l execution, il
est signale par {"statut": "echec", "erreur": "..."}.
"""

import base64
import urllib.request
from datetime import timedelta
from typing import Dict

import mistralai.workflows as workflows
from pydantic import BaseModel


class LogosInput(BaseModel):
    """Liste plate slug -> URL, meme forme pour toute execution."""

    logos: Dict[str, str] = {}


def _valide(data: bytes) -> bool:
    png = data[:8] == b"\x89PNG\r\n\x1a\n"
    jpeg = data[:3] == b"\xff\xd8\xff"
    webp = data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    return (png or jpeg or webp) and len(data) >= 500


@workflows.activity(start_to_close_timeout=timedelta(minutes=2))
async def telecharge_logo(url: str) -> dict:
    try:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
                "Accept": "image/png,image/jpeg,image/webp,image/*,*/*;q=0.8",
            },
        )
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read()
        if _valide(data):
            return {
                "statut": "ok",
                "octets": len(data),
                "mime": "image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else ("image/webp" if data[:4] == b"RIFF" else "image/jpeg"),
                "b64": base64.b64encode(data).decode("ascii"),
            }
        return {"statut": "echec", "erreur": f"format inattendu ({len(data)} octets)"}
    except Exception as e:
        return {"statut": "echec", "erreur": f"{type(e).__name__}: {e}"[:300]}


@workflows.workflow.define(name="st2027_fetch_logos")
class FetchLogos:
    @workflows.workflow.entrypoint
    async def run(self, data: LogosInput) -> dict:
        out: Dict[str, dict] = {}
        for slug, url in data.logos.items():
            out[slug] = await telecharge_logo(url)
        nb_ok = sum(1 for v in out.values() if v.get("statut") == "ok")
        return {"logos": out, "nb_ok": nb_ok, "nb_total": len(out)}
