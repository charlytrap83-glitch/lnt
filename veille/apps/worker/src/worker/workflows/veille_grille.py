"""Grille de détection des candidatures (C1-C5) et logique pure de la veille v3.

La grille C1-C5 historique servait à conditionner l'accusé automatique.
Depuis la décision de Charles du 29 déc. 2026, AUCUN accusé automatique
n'est envoyé : appliquer_arret_accuses convertit tout action "accuse" en
"a_traiter", avec un motif explicite. La détection et le classement des
flux restent inchangés. Toute réactivation exige une demande explicite.

Module PUR : aucun import réseau ni workflow, testable hors ligne.
"""

import unicodedata

# --- C1 : émetteurs exclus (interne LNT, système, organisation, mairies) ---

DOMAINES_EXCLUS = {"touchfrance.fr"}
MOTIFS_SYSTEME = (
    "mailer-daemon",
    "no-reply",
    "noreply",
    "postmaster",
    "notifications",
    "brevo",
    "ovh",
    "donotreply",
    "auto-reply",
    "autoreply",
)
# Noms des interlocuteurs internes et organisateurs (insensible à la casse).
MOTIFS_NOMS_EXCLUS = (
    "trapani",
    "titouan",
    "marsan",
    "bastien",
    "vaisse",
    "vaïsse",
    "faignot",
    "charles",
    "super touch",
    "lnt",
)
# Domaines administratifs / mairies (flux A jamais concerné par un accusé).
MOTIFS_DOMAINE_EXCLUS = ("mairie", "ville", "gouv.fr", ".gd.fr")

# --- C4 : contenu ---

MOTS_CANDIDATURE = (
    "candidature",
    "candidater",
    "inscription",
    "inscrire",
    "inscris",
    "s'inscrit",
    "s inscrit",
    "engagement",
    "s'engager",
    "s engager",
    "engager",
    "participation",
    "participer",
    "participe",
    "envisageons",
    "souhaite participer",
    "souhaitons participer",
    "souhaite s'inscrire",
    "souhaitons nous inscrire",
)
MOTS_ORGANISATION = (
    "organisation",
    "organiser",
    "organise",
    "accueillir",
    "accueil de",
    "hebergement",
    "stade",
    "terrain",
    "week-end",
    "weekend",
    "buvette",
    "benevole",
    "bénévoles",
    "benevoles",
    "logistique",
    "heberger",
)
MOTS_INFO_SEULE = (
    "renseignement",
    "information",
    "informations",
    "question",
    "peux-tu me dire",
    "pourrais-tu",
    "est-il possible de savoir",
)


def sans_accent(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def normalise(s: str) -> str:
    return sans_accent(s or "").lower()


def adresse_emetteur(de: str) -> str:
    """Extrait l'adresse d'un champ From (« Nom <a@b.fr> » -> a@b.fr)."""
    de = de or ""
    if "<" in de and ">" in de:
        return de[de.rindex("<") + 1 : de.rindex(">")].strip().lower()
    return de.strip().lower()


def sujet_nettoye(sujet: str) -> str:
    """Retire Re:/Fw:/Fwd:/Tr: pour comparer les sujets de fil."""
    s = (sujet or "").strip()
    modifie = True
    while modifie:
        modifie = False
        bas = s.lower()
        for p in ("re:", "fw:", "fwd:", "tr:", "res:"):
            if bas.startswith(p):
                s = s[len(p) :].strip()
                modifie = True
    return s


def est_reponse(sujet: str, in_reply_to: str, references: str) -> bool:
    if (in_reply_to or "").strip() or (references or "").strip():
        return True
    bas = normalise((sujet or "").strip())
    for p in ("re:", "res:"):
        if bas.startswith(p):
            return True
    return False


# --- Grille C1-C5 ---

MOTIF_ARRET_ACCUSES = (
    "Accuses automatiques arretes le 29 dec. 2026 : "
    "reponse au cas par cas par Charles"
)


def appliquer_arret_accuses(action: str, flux: str, motif: str) -> tuple[str, str, str]:
    """Applique la decision du 29 dec. 2026 : aucun accuse automatique.

    La detection et le classement sont conserves. Une candidature qui aurait
    precedent declenche un accuse est desormais journalisee comme a_traiter,
    sans appel SMTP. Toute reactivation exige une demande explicite de Charles.
    """
    if action == "accuse":
        return "a_traiter", flux, MOTIF_ARRET_ACCUSES
    return action, flux, motif


def c1_emetteur_club(de: str) -> tuple[bool, str]:
    """C1 : émetteur club, hors LNT/organisateurs/mairies/systèmes."""
    addr = adresse_emetteur(de)
    if not addr or "@" not in addr:
        return False, "C1 adresse illisible"
    domaine = addr.split("@")[-1]
    bas_de = normalise(de)
    bas_addr = normalise(addr)
    if domaine in DOMAINES_EXCLUS:
        return False, "C1 interne touchfrance"
    for m in MOTIFS_SYSTEME:
        if m in bas_addr:
            return False, "C1 systeme"
    for m in MOTIFS_NOMS_EXCLUS:
        if m in bas_de:
            return False, "C1 interne ou organisateur"
    for m in MOTIFS_DOMAINE_EXCLUS:
        if m in bas_addr:
            return False, "C1 administratif"
    return True, ""


def c4_engagement(sujet: str, corps: str) -> tuple[str, str]:
    """C4 : verdict parmi candidature / organisation / info / doute."""
    texte = normalise((sujet or "") + " \n " + (corps or ""))
    a_cand = any(m in texte for m in (normalise(x) for x in MOTS_CANDIDATURE))
    a_orga = any(m in texte for m in (normalise(x) for x in MOTS_ORGANISATION))
    a_info = any(m in texte for m in (normalise(x) for x in MOTS_INFO_SEULE))
    if a_cand and not a_orga:
        return "candidature", ""
    if a_cand and a_orga:
        return "doute", "C5 candidature ET organisation dans le meme mail"
    if a_orga:
        return "organisation", "C4 sujet organisation"
    if a_info:
        return "info", "C4 demande d informations sans engagement"
    return "doute", "C5 aucun mot cle repere"


def grille(
    de: str,
    sujet: str,
    corps: str,
    in_reply_to: str = "",
    references: str = "",
    deja_accuse_adresses: tuple = (),
    deja_accuse_sujets: tuple = (),
    deja_envoyevers: tuple = (),
) -> tuple[str, str, str]:
    """Applique la grille complète.

    Renvoie (action, flux, motif) :
      action : "accuse" | "a_traiter" | "ignorer"
      flux   : "B" (candidature) | "A" (organisation) | "S" (système/spam) | "W" (workflow) | "?"
    deja_accuse_adresses : adresses déjà accusées (événements passés)
    deja_accuse_sujets   : sujets (Re:) déjà envoyés, pour idempotence
    deja_envoyevers      : (adresse, sujet) déjà présents dans INBOX.Envoyes
    """
    addr = adresse_emetteur(de)
    bas_de = normalise(de)
    if addr == "supertouch@touchfrance.fr":
        return "ignorer", "W", "mail du workflow (notification ou archivage)"
    ok1, m1 = c1_emetteur_club(de)
    if not ok1:
        flux = "S" if "systeme" in m1 else ("A" if ("interne" in m1 or "administratif" in m1) else "?")
        return "ignorer" if flux == "S" else "a_traiter", flux, m1
    if est_reponse(sujet, in_reply_to, references):
        return "a_traiter", "B", "C2 suite de fil, aucun accuse"
    if addr in {a.lower() for a in deja_accuse_adresses}:
        return "a_traiter", "B", "C3 deja accuse a cet emetteur"
    sujet_re = "Re: " + sujet_nettoye(sujet)
    if sujet_re in {s for s in deja_accuse_sujets}:
        return "a_traiter", "B", "C3 accuse identique deja envoye"
    for (a, s) in deja_envoyevers:
        if a.lower() == addr and (normalise(s) == normalise(sujet_re) or normalise(sujet_re) in normalise(s)):
            return "a_traiter", "B", "C3 accuse deja dans INBOX.Envoyes"
    verdict, m4 = c4_engagement(sujet, corps)
    if verdict == "candidature":
        return "accuse", "B", ""
    if verdict == "organisation":
        return "a_traiter", "A", m4
    if verdict == "info":
        return "a_traiter", "B", m4
    return "a_traiter", "?", m4 or "C5 doute, aucun envoi"


# --- Calendrier de l'espace LNT (portage de veille_calendrier.js) ---


def dernier_acteur(e: dict) -> str:
    hist = e.get("hist") or []
    if hist:
        return hist[-1].get("auteur") or e.get("auteur") or ""
    return e.get("auteur") or ""


def est_charles(auteur: str) -> bool:
    return "charles" in normalise(auteur or "")


def comparer_calendrier(ancien: dict | None, evenements: list) -> dict:
    """Compare les événements du calendrier à l'état précédent.

    Renvoie {init, lignes, nb, nouvel_etat} : seuls les changements par un
    TIERS (autre que Charles) ou les suppressions (auteur inconnu) sont
    signalés. Première exécution (ancien None) : initialisation silencieuse.
    """
    if ancien is None:
        return {"init": True, "lignes": [], "nb": 0, "nouvel_etat": etat_calendrier(evenements)}
    evt = evenements or []
    creations, modifications, suppressions = [], [], []
    for e in evt:
        a = ancien.get(str(e.get("id")))
        if a is None:
            creations.append(e)
        elif (a.get("maj") or "") != (e.get("maj") or ""):
            modifications.append(e)
    for k, a in ancien.items():
        if not any(str(e.get("id")) == k for e in evt):
            suppressions.append(a)
    creations_t = [e for e in creations if not est_charles(dernier_acteur(e))]
    modif_t = [e for e in modifications if not est_charles(dernier_acteur(e))]

    def fmt(d):
        p = str(d or "").split("-")
        return "/".join(reversed(p))

    lignes = []
    for e in creations_t:
        ligne = "Nouvel evenement ajoute par " + (e.get("auteur") or "?") + " : " + (e.get("titre") or "") + ", le " + fmt(e.get("date"))
        if e.get("heureD"):
            ligne += " a " + str(e.get("heureD"))
        if e.get("heureF"):
            ligne += " (fin a " + str(e.get("heureF")) + ")"
        if e.get("lieu"):
            ligne += ", lieu : " + str(e.get("lieu"))
        lignes.append(ligne + ".")
    for e in modif_t:
        lignes.append(
            "Evenement modifie par " + (e.get("auteur") or "?") + " : " + (e.get("titre") or "") + ", le " + fmt(e.get("date")) + "."
        )
    for a in suppressions:
        lignes.append(
            "Evenement supprime du calendrier (auteur inconnu) : " + (a.get("titre") or "") + ", prevu le " + fmt(a.get("date")) + "."
        )
    nb = len(creations_t) + len(modif_t) + len(suppressions)
    return {"init": False, "lignes": lignes, "nb": nb, "nouvel_etat": etat_calendrier(evt)}


def etat_calendrier(evenements) -> dict:
    etat: dict = {}
    for e in evenements or []:
        etat[str(e.get("id"))] = {
            "maj": e.get("maj") or "",
            "auteur": e.get("auteur") or "",
            "titre": e.get("titre") or "",
            "date": e.get("date") or "",
        }
    return etat
