# supertouch2027-veille

Workflow Mistral de relais de veille pour le Championnat Super Touch 2027 (projet de Charles Trapani, commission SuperTouch / LNT, Touch France).

## Pourquoi

Les sessions de veille planifiées Vibe ne peuvent pas faire de relevé IMAP direct (verdict établi le 12 nov. 2026 : ni node, ni python3, ni curl/openssl dans leur environnement). Ce workflow relève la boîte `supertouch@touchfrance.fr` (OVH) en lecture seule.

**Version 3.6 (29 déc. 2026) : accusés automatiques arrêtés.** Charles traite les réponses aux clubs au cas par cas. Le daemon conserve la détection IMAP, la grille, le journal durable et la veille calendrier, mais toute candidature qui aurait précédemment déclenché un accusé est maintenant journalisée `a_traiter`, sans appel SMTP. La branche d'envoi automatique aux clubs est supprimée. Le mode `envoi` reste uniquement manuel, sur accord explicite de Charles pour un mail précis. La notification calendrier interne à `supertouch@touchfrance.fr` est inchangée. Les relevés se lisent dans le journal durable et les événements d'exécution du déploiement.

## Fonctionnement

- **Workflow** : `st2027_veille_imap` (module `apps/worker/src/worker/workflows/veille_imap.py`).
- **Mode `once`** (lecture du journal) : `{"mode":"once","depuis_uid":145}` renvoie les événements du journal durable dont l'UID est strictement supérieur. Il ne détecte pas les nouveaux mails et ne les accuse jamais.
- **Mode `daemon`** : `{"mode":"daemon"}` boucle durable : relevé IMAP, grille sans accusé, veille calendrier, écriture de l'état, `workflow.sleep(12 min)`, puis `continue_as_new`. Les candidatures détectées sont journalisées `a_traiter` pour Charles.
- **Mode `envoi`** (11 déc. 2026) : `{"mode":"envoi","to":"...","sujet":"...","corps":"..."}` envoie UN mail par SMTP `ssl0.ovh.net:587` (STARTTLS), From `Charles Trapani <supertouch@touchfrance.fr>`, Cc `lnt@touchfrance.fr` (défaut, champ `cc`), corps texte + HTML miroir, signature inline, puis archive une copie dans `INBOX.Envoyes` (sauf `"archiver": false`). Retour : `{"ok":true/false,"erreur":...,"archive":true/false}`. Les modes `once` et `daemon` ignorent ces champs.
- **Lecture seule stricte côté IMAP** : `EXAMINE` (`select` readonly) + `BODY.PEEK` : aucun mail marqué lu, rien déplacé ni supprimé. Aucun envoi SMTP aux clubs depuis la détection.
- **Traçabilité** : chaque exécution retourne `nouveaux`, le détail des nouveaux mails (`de`, `sujet`, `date`, `apercu`), `last_uid`, `total_inbox` et `erreur` : c'est la seule sortie de la veille.

## Secret requis

`ST2027_OVH_PASSWORD` (secret d'espace de travail Mistral, console.mistral.ai/secrets) : mot de passe OVH de `supertouch@touchfrance.fr`. Il est lié au déploiement via le binding `secrets` (même nom de variable d'environnement). Aucune valeur en dur dans le code, les tests ou les images.

## Déploiement (déjà lu : get_workflow_builder_instructions)

1. Dépôt GitHub `supertouch2027-veille` (compte charlytrap83-glitch), code poussé sur `main` (flux appareil GitHub depuis l'assistant, le connecteur github_app étant en lecture seule).
2. `deploy_workflow_deployment` : nom stable `st2027-veille-imap`, `github_url` = URL du dépôt, `revision` = SHA poussé, `build_directory` = `.`, `dockerfile_path` = `deploy/docker/Dockerfile.worker`, `secrets` = `[{secret_name: "st2027_ovh_password", env_var_name: "ST2027_OVH_PASSWORD"}]` (le nom du secret Studio est en minuscules).
3. `wait_workflow_deployment_ready` jusqu'à `ready=true` sur le SHA.
4. Validation : exécution `{"mode":"once"}` (doit renvoyer `initialise: true`, `nouveaux: 0`), puis démarrage `{"mode":"daemon"}`.

## Règles du projet

- **Règle prioritaire du 29 déc. 2026** : les accusés et réponses automatiques aux clubs sont arrêtés. Charles traite les réponses au cas par cas. Ne pas réactiver cette fonctionnalité sans une nouvelle demande explicite de Charles.
- La boîte `supertouch@touchfrance.fr` reste en lecture seule pour la veille. Tout envoi manuel aux clubs exige l'accord explicite de Charles sur le mail précis, avec destinataires et contenu relus.
