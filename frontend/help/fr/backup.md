# Protéger vos données

Pensez en trois niveaux. Utilisez-les tous.

## 1. Instantanés - « annuler » pour les derniers jours et semaines

**Instantanés** (Menu principal) : une image en lecture seule d'un dossier partagé à un moment donné - prise en une seconde, qui n'utilise de l'espace que
pour ce qui change ensuite. Activez une planification par dossier (toutes les heures, tous les jours ou toutes les semaines) et le nombre à conserver - par exemple toutes les heures, en gardant les 72 derniers.

- Récupérer un seul fichier : File Station > clic droit > **Versions précédentes**, ou parcourez un instantané.
- Récupérer un dossier entier tel qu'il était : Instantanés > l'instantané > **Restaurer**.
- **Instantanés immuables** : verrouillez les nouveaux instantanés pendant N jours. Rien ne peut les supprimer avant - ni un utilisateur, ni une
  erreur d'administrateur, ni un rançongiciel muni d'un mot de passe d'administrateur. Utilisez-les pour les dossiers importants.

Les instantanés se trouvent sur les mêmes disques que vos données. Ils ne servent à rien si le NAS lui-même est perdu.

## 2. Sauvegardes - une copie ailleurs

**Sauvegarde** (Menu principal) > Créer : choisissez les dossiers partagés et la destination :

- un **disque USB** (branchez-le ; il apparaît comme destination),
- **un autre Cynthology** (son Coffre de sauvegarde - **ajout seul**, un NAS piraté ne peut donc pas y supprimer ses propres sauvegardes),
- **un autre serveur** via SFTP, un **cloud compatible S3** (Backblaze B2, Wasabi, AWS, MinIO) ou un serveur REST restic.

Les sauvegardes sont chiffrées, versionnées et n'envoient que ce qui a changé. Définissez une planification et le nombre de versions à conserver.
**Notez le mot de passe de la sauvegarde** - sans lui, personne (vous compris) ne peut restaurer.

Restauration : Sauvegarde > la tâche > **Versions** > parcourez et restaurez des fichiers ou des dossiers entiers - dans le dossier ou à côté
de lui. Vous pouvez aussi restaurer sur une autre machine avec l'outil standard `restic`.

La règle classique : **3 copies, sur 2 types de supports différents, dont 1 dans un autre lieu** (par exemple le NAS, un disque
USB à la maison, et le cloud ou un NAS chez un ami).

**Synchronisation cloud** (Menu principal) est autre chose : elle reflète des dossiers avec Google Drive, OneDrive, Dropbox et d'autres.
Une suppression est reflétée aussi - ce n'est donc pas une sauvegarde.

## 3. Active Backup pour les PC - vos ordinateurs

**Active Backup** (Menu principal) > Ajouter un ordinateur : téléchargez le script d'installation pour Windows, Mac ou Linux et exécutez-le une fois sur
l'ordinateur. Il sauvegarde ensuite chaque jour (seulement ce qui a changé) sur le NAS. L'ordinateur ne peut ni supprimer ni modifier ses
anciennes sauvegardes, un rançongiciel présent sur l'ordinateur ne peut donc pas les emporter avec lui. Restaurez des fichiers de n'importe quelle version dans un dossier partagé.

## La sauvegarde de la configuration

**Panneau de configuration > Mise à jour et restauration > Sauvegarde de la configuration** : un fichier avec vos réglages - utilisateurs, groupes, dossiers
partagés et leurs autorisations, réglages des applications (pas vos fichiers). Téléchargez-en une après des changements importants et conservez-la ailleurs que
sur le NAS. Si le disque système lâche un jour : réinstallez Cynthology sur un nouveau disque, importez le pool de stockage, restaurez ce
fichier - et tout est comme avant.

## Si le disque système lâche

Vos données sont sur les disques de données, pas sur le disque système. Installez Debian et Cynthology sur un nouveau disque système, puis
**Gestionnaire de stockage > Importer** le pool existant (rien n'est effacé), et restaurez la sauvegarde de la configuration.
