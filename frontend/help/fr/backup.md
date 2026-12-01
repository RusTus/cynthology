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

## 4. Sauvegarde Microsoft 365 – e-mails et OneDrive de votre organisation

Sauvegarde les **e-mails Exchange** et les fichiers **OneDrive** de tous les utilisateurs de votre locataire
Microsoft 365 dans un dossier partagé du NAS, de façon incrémentielle (seulement ce qui a changé depuis la dernière
exécution) et selon un planning (menu principal > **Sauvegarde Microsoft 365**, administrateurs).

- **Connexion unique :** inscrivez une application dans le centre d'administration Microsoft Entra avec les
  autorisations d'application `User.Read.All`, `Mail.Read`, `Files.Read.All`, `Calendars.Read`, `Contacts.Read` et `Sites.Read.All`, accordez le consentement
  d'administrateur, créez un secret client, puis saisissez l'ID du locataire, l'ID client et le secret dans les
  Paramètres. La page vous guide ; *Tester la connexion* vérifie chaque autorisation.
- **Résultat :** `<shared folder>/Microsoft 365/<user>/Mail/<folder>/… .eml` (chaque message, lisible par
  toute application de messagerie) et `…/<user>/OneDrive/…` (les fichiers tels quels). Ouvrez-les dans File
  Station ou par le réseau.
- Choisissez un dossier partagé que **seuls les administrateurs peuvent ouvrir** – les sauvegardes contiennent les
  e-mails de tout le monde.
- Les éléments supprimés dans Microsoft 365 sont conservés, sauf si vous désactivez l'option. Pour les versions
  antérieures, activez les instantanés du dossier partagé.
- Le secret client expire (Microsoft permet jusqu'à deux ans) : notez la date et saisissez-en un nouveau à temps.
- Tout va directement de Microsoft à votre NAS ; le secret n'est stocké que sur le NAS (et dans vos sauvegardes de
  configuration chiffrées).
- **Calendriers, contacts, SharePoint** (activés par défaut, sauf SharePoint) : ajoutez les autorisations
  d'application `Calendars.Read`, `Contacts.Read` et, pour SharePoint, `Sites.Read.All`. Chaque calendrier devient
  `…/<user>/Calendar/<calendar>.ics` et chaque dossier de contacts `…/<user>/Contacts/<folder>.vcf` – importables
  dans tout agenda ou carnet d'adresses (un fichier `.json` à côté conserve tous les détails). Les bibliothèques de
  documents vont dans `<shared folder>/Microsoft 365/SharePoint/<site>/<library>/` ; vous pouvez les limiter à certains sites.
- **Sauvegardes personnelles :** dans Paramètres > *Sauvegardes personnelles*, permettez à chacun d'ouvrir
  **Ma sauvegarde Microsoft 365** (menu principal) pour parcourir et télécharger ses propres e-mails, fichiers,
  calendriers et contacts – rien d'autre, même si le dossier partagé leur reste fermé. C'est vous qui décidez qui est
  qui : une liste `NAS user = Microsoft 365 address`, ou par nom d'utilisateur (la partie de l'adresse avant le @).
  L'adresse e-mail que chacun saisit dans son profil n'est jamais utilisée.
- **Restaurer dans Microsoft 365 :** sous Paramètres > *Restaurer dans Microsoft 365*, connectez une deuxième
  inscription d'application avec droits d'écriture (Mail.ReadWrite, Files.ReadWrite.All, Calendars.ReadWrite,
  Contacts.ReadWrite) – l'application de sauvegarde reste en lecture seule. Ensuite, **Restaurer…** à côté d'un
  utilisateur remet courriels, fichiers OneDrive, calendriers et contacts dans de nouveaux dossiers nommés
  *Restored from NAS <date>* ; rien n'est écrasé et les participants aux événements ne sont pas réinvités. Si vous
  l'autorisez, chacun peut aussi restaurer sa propre sauvegarde dans son compte depuis **Ma sauvegarde Microsoft 365**.

## 5. Sauvegarde VMware – machines virtuelles sur ESXi et vCenter

Sauvegarde les VM de VMware ESXi ou vCenter dans un dossier partagé du NAS (menu principal > **Sauvegarde VMware**,
administrateurs). Rien n'est installé dans les VM ni sur les hôtes.

- **Connexion :** saisissez l'adresse de votre vCenter (ou d'un hôte ESXi autonome) et un compte autorisé à créer des
  instantanés, lire les fichiers des banques de données et, pour les restaurations, créer des VM. Le certificat propre
  à ESXi est auto-signé : comparez l'empreinte affichée avec celle de l'hôte et confirmez-la une fois – ensuite, seul
  ce certificat est accepté.
- **Fonctionnement :** chaque VM reçoit un instantané (cohérent au niveau applicatif grâce à VMware Tools s'ils
  tournent), ses disques sont lus par le réseau, puis l'instantané est supprimé. Chaque sauvegarde est une copie
  complète, mais les morceaux déjà présents sur le NAS ne sont pas stockés à nouveau (et l'espace vide pas du tout) :
  seules les modifications prennent de la place. Avec *Ne lire que ce qui a changé* (suivi des blocs modifiés de
  VMware), seules les parties modifiées des disques sont lues à partir de la deuxième sauvegarde ; une fois par mois,
  tout est lu. Choisissez combien de versions garder par VM ; le planning quotidien
  s'exécute à l'heure choisie.
- **Tâches de sauvegarde :** chaque tâche a ses VM, ses jours et son heure, et ses règles de conservation – les N
  dernières sauvegardes plus une par jour, semaine et mois aussi longtemps que vous le voulez (p. ex. dernières 7,
  hebdomadaires 4, mensuelles 12). Une VM appartient à une seule tâche. Dans les Paramètres, choisissez combien de VM
  sont sauvegardées en même temps.
- **Vérifications :** chaque dimanche, le NAS relit chaque morceau sauvegardé et compare sa somme de contrôle (*Vérifier
  les sauvegardes* le lance tout de suite), et nomme les versions aux morceaux endommagés ou manquants. *Test de
  démarrage* démarre la sauvegarde la plus récente de chaque VM par restauration instantanée, réseau déconnecté, attend
  qu'elle tourne (VMware Tools répondent), garde une capture d'écran comme preuve et la supprime – aussi après chaque
  exécution d'une tâche si vous le cochez dans la tâche.
- **Restauration :** *Restaurer* remet une version sur une banque de données comme **nouvelle** VM à côté de
  l'originale, avec une nouvelle identité et de nouvelles adresses de carte réseau. Sous *Versions*, vous pouvez aussi
  télécharger chaque fichier – le `-flat.vmdk` d'un disque est l'image disque brute.
  Elle peut aussi se faire **à la place de la VM d'origine** (éteinte et conservée, renommée …-before-restore-<date> ; la
  VM restaurée reprend son nom et son identité), ou ne porter que sur **un disque**, restauré sur une banque de données
  et ajouté à la VM de votre choix.
- **Restauration instantanée :** *Versions > Restauration instantanée* démarre la VM en quelques secondes directement
  depuis la sauvegarde : le NAS partage cette version avec l'hôte ESXi choisi en NFS comme banque de données temporaire
  (la sauvegarde n'est pas modifiée), et la VM y est enregistrée et démarrée – réseau déconnecté sauf si vous choisissez
  autrement. Ensuite, *Déplacer vers une banque de données* la déplace vers votre propre stockage pendant qu'elle tourne
  (Storage vMotion, nécessite vCenter), ou *Arrêter* la supprime. Si le pare-feu du NAS est activé, autorisez NFS pour
  l'hôte.
- **Fichiers isolés :** *Versions > Parcourir les fichiers* ouvre l'un des disques de la VM en lecture seule dans
  l'onglet *Fichiers* – partitions, LVM dans la VM, ext2/3/4, XFS, NTFS, FAT et btrfs – pour télécharger des fichiers ou
  des dossiers entiers. Il se ferme quand vous avez fini ou après 30 minutes sans utilisation.
- Les instantanés propres d'une VM sont sauvegardés tels quels ; une restauration les fusionne en un seul disque, et
  les disques fins reviennent fins.
- **Pas encore :** les banques de données vSAN et vVols.
- Choisissez un dossier partagé que **seuls les administrateurs peuvent ouvrir** : les sauvegardes contiennent les
  disques des VM.
- **Copie externe :** *Vue d'ensemble > Copie externe > Configurer une copie externe* crée une tâche de sauvegarde
  (section 2) dont la source est le dossier des sauvegardes VMware : vers un disque USB, un autre NAS, un Backup Vault ou
  un stockage S3 – chiffrée avec son propre mot de passe, et après la première copie seuls les nouveaux morceaux sont
  envoyés. Elle peut se lancer juste après chaque sauvegarde VMware. Si ce NAS est perdu, créez la même tâche sur le
  nouveau et utilisez *Rapatrier…* pour ramener la version d'une VM (seulement les morceaux manquants) ; elle est ensuite
  dans Sauvegardes comme d'habitude et gardée au moins 14 jours.
- **Chiffrement :** *Paramètres > Chiffrement* chiffre les sauvegardes de VM avec un mot de passe (AES-256-GCM,
  morceaux et manifestes ; les sauvegardes existantes sont chiffrées en arrière-plan). Ce NAS garde la clé, pour que
  les sauvegardes tournent seules ; sur un autre NAS – après un sinistre, depuis une copie externe – le mot de passe
  les ouvre (*Déverrouiller*). Sans lui, elles ne s'ouvrent nulle part ailleurs : gardez-le hors de ce NAS. La
  sauvegarde de configuration contient aussi la clé.

## 6. Proxmox Backup Server – pour les hôtes Proxmox VE

Les hôtes Proxmox VE sauvegardent leurs VM et conteneurs sur le NAS (menu principal > **Proxmox Backup Server**,
administrateurs) : de façon incrémentielle et dédupliquée, avec restauration depuis Proxmox (VM entières, fichiers
isolés ou à chaud). C'est le logiciel libre Proxmox Backup Server de Proxmox, qui tourne dans un conteneur sur le NAS,
construit depuis le dépôt de Proxmox (sa clé de signature est vérifiée) ; les sauvegardes sont dans un dossier partagé.

- **Configuration :** Paramètres – choisissez un dossier partagé que seuls les administrateurs peuvent ouvrir, puis
  *Configurer* (quelques minutes).
- **Connecter Proxmox VE :** *Créer un jeton pour un hôte Proxmox VE* indique quoi saisir dans Centre de données >
  Stockage > Ajouter > Proxmox Backup Server (serveur, nom d'utilisateur, mot de passe, banque de données, empreinte).
  Ensuite, sauvegardez depuis Proxmox comme d'habitude.
- **Nettoyage :** les règles de conservation élaguent les anciennes sauvegardes chaque jour ; le ramasse-miettes libère
  leur espace ; les sauvegardes sont vérifiées chaque semaine.
- L'interface web de Proxmox Backup Server (port 8007) sert pour tout le reste – définissez un mot de passe pour
  admin@pbs dans les Paramètres. Autorisez le port 8007 dans le pare-feu s'il est activé.

## La sauvegarde de la configuration

**Panneau de configuration > Mise à jour et restauration > Sauvegarde de la configuration** : un fichier avec vos réglages - utilisateurs, groupes, dossiers
partagés et leurs autorisations, réglages des applications (pas vos fichiers). Téléchargez-en une après des changements importants et conservez-la ailleurs que
sur le NAS. Si le disque système lâche un jour : réinstallez Cynthology sur un nouveau disque, importez le pool de stockage, restaurez ce
fichier - et tout est comme avant.

## Si le disque système lâche

Vos données sont sur les disques de données, pas sur le disque système. Installez Debian et Cynthology sur un nouveau disque système, puis
**Gestionnaire de stockage > Importer** le pool existant (rien n'est effacé), et restaurez la sauvegarde de la configuration.
