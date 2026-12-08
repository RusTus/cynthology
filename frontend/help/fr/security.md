# Liste de contrôle de sécurité

Commencez par **Panneau de configuration > Conseiller de sécurité** : il vérifie une vingtaine de points et propose un bouton **Corriger** pour la plupart.
Il s'exécute chaque jour et vous signale les nouveaux problèmes.

## Comptes

- **Connexion en 2 étapes** pour chaque administrateur : Personnel > Sécurité > Validation en deux étapes (n'importe quelle app d'authentification).
- Encore mieux : les **clés d'accès / clés de sécurité** (Face ID, Windows Hello, une YubiKey) - Personnel > Sécurité.
- Un compte par personne ; ne partagez pas le compte administrateur. Ne donnez les droits d'administrateur qu'à ceux qui en ont besoin.
- Les applications et les appareils (téléphones, app Nextcloud, calendriers) utilisent des **mots de passe d'application** - révoquez-en un quand un appareil est perdu.

## Accès depuis l'extérieur

- Préférez le **VPN Server** (Panneau de configuration) à l'ouverture de ports sur votre routeur. Un VPN expose un seul petit service, bien
  éprouvé ; la redirection de ports expose l'interface web à tous les scanners d'Internet.
- Pas d'adresse publique chez votre fournisseur, ou vous préférez ne pas toucher au routeur : **Tailscale** (Panneau
  de configuration > Accès externe). Installez l'application Tailscale sur votre téléphone et votre ordinateur
  portable ; ils atteignent le NAS de partout, rien n'est ouvert sur le routeur.
- Si vous redirigez quand même des ports : seulement 5001 (HTTPS), jamais 5000, 22 (SSH) ou 445 (SMB). Utilisez un certificat de confiance
  (Panneau de configuration > Sécurité > Let's Encrypt) et un nom DDNS (Panneau de configuration > Accès externe).
- **Pare-feu** (Panneau de configuration) : limitez les services à votre réseau domestique ; son **Blocage automatique** bloque les adresses après
  des échecs de connexion répétés.
- **Privilèges des applications** : limitez les applications à certains utilisateurs, ou à votre réseau domestique.

## Rançongiciels

- **Instantanés immuables** pour les dossiers importants : rien ne peut les supprimer avant leur expiration.
- Une sauvegarde vers le **Coffre de sauvegarde** d'un autre Cairnstone (ajout seul) ou vers un disque USB que vous débranchez ensuite.
- **Antivirus** (Menu principal) analyse les dossiers partagés selon une planification.

## Dossiers partagés chiffrés

Panneau de configuration > Dossiers partagés : créez un dossier chiffré, ou choisissez **Chiffrer…** pour un
dossier existant (les fichiers sont copiés dans un stockage chiffré ; le dossier est hors ligne pendant ce temps,
et ses instantanés sont supprimés car ils contiennent les fichiers en clair). Gardez la clé de récupération en lieu
sûr - sans elle ni le mot de passe, personne ne peut lire les fichiers. Si vous choisissez le déverrouillage au
démarrage, la clé est enregistrée sur le NAS : cela protège contre le vol d'un disque, pas contre le vol du NAS.

Pour garder un dossier discret : Autorisations > **Masquer ce dossier partagé dans « Favoris réseau »** (il
s'ouvre toujours à `\\NAS\name` pour les personnes autorisées) et **Masquer les sous-dossiers et fichiers aux
utilisateurs sans autorisation**.

## Restez à jour

Activez les mises à jour automatiques, y compris celles de Debian (Panneau de configuration > Mise à jour et restauration). Supprimez les applications et les conteneurs que vous n'utilisez plus.
