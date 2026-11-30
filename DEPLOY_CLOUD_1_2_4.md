# EM Poissonnerie — serveur 1.2.4, préparation hors production

Ne pas fusionner cette branche avant sauvegarde et comparaison du Worker Cloudflare actif. Les comptes et les valeurs existantes ne sont pas remplacés.

## Configuration serveur

Sur le service Render existant `em-poissonnerie-commandes`, ajouter uniquement :

- `EM_CLOUD_SYNC_URL` : origine HTTPS du Worker existant.
- `EM_CLOUD_SITE_TOKEN` : nouveau jeton serveur, rôle `site`, au moins 32 caractères aléatoires ; enregistrer son SHA-256 dans `DEVICE_HASHES` du Worker en **ajout** des appareils actuels. Ne pas recopier un jeton PC ou Android.
- `EM_CONNECTOR_TOKEN` : jeton distinct pour le connecteur privé Render. Valeur identique au secret `CONNECTOR_TOKEN` du Worker.
- `EM_CRIEE_USERNAME`, `EM_CRIEE_PASSWORD` : secrets de l’espace acheteur La Rochelle, jamais dans GitHub.

Sur le Worker existant, préserver `SYNC`, `PHOTOS`, migrations et tous les secrets actuels. Ajouter :

- `CONNECTOR_URL` : origine HTTPS du service Render existant.
- `CONNECTOR_TOKEN` : secret décrit ci-dessus.
- `FCM_ANDROID_CONFIG` : JSON contenant `app_id`, `api_key`, `sender_id`, `project_id`, issus de l’application Android Firebase `fr.empoissonnerie.app`. Configuration d’identification Firebase, sans clé privée.
- `FCM_SERVICE_ACCOUNT` : JSON privé du compte de service autorisé à envoyer avec l’API Firebase Cloud Messaging v1. Stocker exclusivement comme secret Cloudflare, jamais dans l’APK ou les sources.

Le worker de relais démarre uniquement si `EM_CLOUD_SITE_TOKEN` existe. Une table additive `em_cloud_events` conserve les transferts après redémarrage. Les nouvelles commandes confirmées sont enfilées dans la même transaction que leur enregistrement ; un paiement Stripe refusé ne crée pas d’événement.

## Ordre

1. Sauvegarder le code et la configuration Cloudflare, l’état Durable Object/R2 et la base PostgreSQL Render, plus le dossier de données Windows. Tester une restauration hors production. Aucun export de production n’a été fait dans cette livraison.
2. Vérifier les différences entre le Worker actif et celui fourni. Les archives trouvées ne prouvent pas le contenu déployé actuellement.
3. Créer gratuitement le projet Firebase, sans Analytics/facturation ; déclarer le package Android et le certificat SHA-256 fourni dans le rapport. Activer FCM v1.
4. Configurer les secrets dans les consoles des fournisseurs. Ne jamais publier une clé de service.
5. Tester les nouveaux services en environnement isolé et avec un téléphone de validation.
6. Déployer le Worker compatible protocole 1, puis le serveur Render, puis le logiciel PC complet, puis l’APK candidat après validation. Un PC doit publier une fois son contexte tarifaire actuel avant le premier import autonome La Rochelle.
7. Valider avec une commande TEST confirmée et explicitement identifiée ; vérifier la notification, le mail et la commande PC avant ouverture aux clients.

## Vérifications

Tests locaux : `python -m pytest`, `npm ci` puis `npx wrangler deploy --dry-run --outdir bundled` et `node tests/v124.mjs`. Les appels FCM, Resend et fournisseur y sont simulés ; ils ne prouvent pas la livraison réelle.

Le connecteur réutilise le parseur fournisseur PC et des fonctions tarifaires copiées à l’identique (test AST). Les règles et les modifications manuelles viennent du contexte privé publié par le logiciel PC. Un conflit local/cloud conserve les copies et arrête la publication pour éviter un écrasement. Les achats n’ont pas d’endpoint public client.

## Limites à valider

- L’import fournisseur doit terminer dans le délai de requête (22 secondes côté Worker). Le portail réel n’a pas été testé avec des identifiants ; si ce délai est insuffisant, passer à une tâche fournisseur asynchrone avant activation.
- Les premiers transferts site→cloud sont persistants et idempotents. Les changements de statut effectués ensuite sur le site ne sont pas encore répliqués : les commandes déjà transférées ne sont jamais écrasées par le site. Les changements Android↔PC sont pris en charge par le protocole existant.
- Les promotions arrivent dans le détail des commandes, mais le catalogue de promotions n’est pas encore synchronisé vers Android.
- Les états mails indiquent l’acceptation Resend, pas la livraison finale. Pas de webhook de livraison ajouté.
- Une installation de remplacement peut conserver les données si la version 36 du téléphone possède bien le certificat de l’APK de référence. Aucun test sur le téléphone réel effectué.
- Un test préexistant du site (`test_saved_photos_are_in_the_initial_html_without_javascript`) échoue sur la branche d’origine et cette branche. L’apparence du site n’est pas modifiée par ce chantier.

## Retour arrière

Arrêter les nouveaux transferts en retirant seulement `EM_CLOUD_SITE_TOKEN` après sauvegarde. Restaurer les révisions de code antérieures Render et Cloudflare sans effacer leurs bases ni les tables ajoutées. Restaurer le logiciel Windows sauvegardé si nécessaire.

Android refuse normalement de rétrograder de versionCode 37 à 36. Pour revenir au code précédent sans désinstaller ni effacer les données, il faut reconstruire les sources précédentes avec le certificat d’origine et un versionCode supérieur à 37. Ne pas conseiller une désinstallation comme procédure de retour arrière.
