# Vos fichiers partout

## Dans le navigateur : File Station

Envoyez des fichiers en les faisant glisser sur la fenêtre, téléchargez (plusieurs éléments arrivent en un seul .zip), copiez, déplacez, renommez,
compressez et extrayez. Double-cliquez sur une photo, une vidéo, un PDF ou un fichier texte pour l'afficher. Faites un clic droit (ou un appui long sur un
téléphone) pour tout le reste, y compris **Versions précédentes** et **Partager un lien**.

## Documents Office

Double-cliquez sur un fichier Word, Excel ou PowerPoint (ou OpenDocument) pour le modifier dans un nouvel onglet
du navigateur - à plusieurs en même temps. Les modifications sont enregistrées dans le dossier partagé quand le
dernier le ferme. Si quelqu'un a modifié le fichier autrement entre-temps, votre version est enregistrée à côté,
en copie. Les anciens formats (.doc, .xls, .ppt) et les dossiers en lecture seule s'ouvrent en lecture seule. Un
administrateur l'active une fois : File Station > Réglages > **Documents Office…** (cela installe ONLYOFFICE
Docs ; l'éditeur utilise le port 5002).

## Sous Windows

Explorateur de fichiers > barre d'adresse : `\\<your-nas>` (ou `\\192.168.1.20`). Connectez-vous avec votre nom d'utilisateur et votre mot de passe du NAS,
cochez « Mémoriser mes informations d'identification ». Pour garder un dossier comme lettre de lecteur : clic droit dessus > **Connecter un lecteur réseau**.

## Sur un Mac

Finder > Aller > Se connecter au serveur (⌘K) : `smb://<your-nas>`. Le NAS apparaît aussi sous **Réseau** dans la barre latérale
du Finder. Pour **Time Machine**, un administrateur l'active dans Panneau de configuration > Services de fichiers ; le NAS apparaît alors
dans Réglages Système > Général > Time Machine.

## Sous Linux

Gestionnaire de fichiers : `smb://<your-nas>/` - ou NFS, SFTP et rsync (Panneau de configuration > Services de fichiers).

## Sur les téléphones et tablettes

Installez l'app gratuite **Nextcloud** (iPhone, Android) et indiquez `https://<your-nas>:5001` comme adresse du serveur. Vous
vous connectez dans le navigateur ; l'app reçoit ensuite son propre **mot de passe d'application** (vous pouvez le révoquer dans Personnel > Sécurité).
L'app peut **envoyer automatiquement les photos de votre pellicule** - choisissez votre dossier `home/Photos` et les photos apparaissent
dans Photos.

L'app de bureau Nextcloud (Windows, Mac, Linux) fonctionne de la même façon et garde un dossier synchronisé.

Autres possibilités : WebDAV (n'importe quelle app WebDAV, ports 5005/5006), et l'interface web elle-même, qui fonctionne sur les téléphones.

## Depuis l'extérieur de chez vous

Le moyen le plus sûr est le **VPN Server** (Panneau de configuration) : ajoutez un appareil, scannez son code QR avec l'app WireGuard, et
votre téléphone ou votre portable est « à la maison » où qu'il soit. Rediriger des ports de votre routeur vers le NAS fonctionne aussi, mais
le NAS est alors exposé à tout Internet - voir la [Liste de contrôle de sécurité](security.md).

## Liens de partage

File Station > clic droit > **Partager un lien** : un lien pour les personnes sans compte. En option : mot de passe, date d'expiration,
nombre maximal de téléchargements. Tous vos liens : File Station > Liens de partage.
Un administrateur peut voir et révoquer tous les liens.

## Vous avez supprimé quelque chose par erreur ?

1. **Corbeille** : le `#recycle` du dossier (affiché dans File Station quand la corbeille est activée). Remettez le fichier à sa place.
2. **Versions précédentes** : clic droit sur le fichier ou le dossier > Versions précédentes - chaque instantané et chaque sauvegarde qui le contient,
   avec un bouton Restaurer (restauré à côté du fichier actuel, jamais par-dessus).
3. Sous Windows, vous pouvez aussi utiliser **Propriétés > Versions précédentes** sur les fichiers du NAS.

Les instantanés n'existent que s'ils sont activés pour ce dossier : voir [Protéger vos données](backup.md).
