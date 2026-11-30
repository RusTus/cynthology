# Applications

Tout se trouve dans le **Menu principal** (en haut à gauche). Certaines applications installent leur logiciel la première fois que vous les ouvrez.

## Photos

Une chronologie de vos photos et vidéos, regroupées par mois, avec des albums, des favoris et une vue par dossiers.

- **Vos propres photos** sont dans le dossier `Photos` de votre dossier personnel - vous seul les voyez (les administrateurs non
  plus). Envoyez-les dans l'app, copiez-les avec File Station ou par le réseau, ou laissez l'app Nextcloud de votre
  téléphone les envoyer automatiquement.
- **Photos partagées** : un administrateur choisit des dossiers partagés pour Photos (⚙ dans l'app ; par défaut un dossier nommé
  `photo`). Chacun voit les photos des dossiers qu'il peut ouvrir.
- Cliquez sur une photo pour l'afficher en plein écran : touches fléchées ou balayage, ⓘ pour la date, l'appareil et le lieu, ♡ pour les favoris,
  ＋ pour l'ajouter à un album.
- Les nouvelles photos apparaissent dans l'heure - ou appuyez sur ⟳.

**Personnes** : dès qu'un administrateur active *Reconnaître les visages* (⚙ dans Photos), les visages de vos photos sont
regroupés par personne. Donnez un nom, fusionnez deux groupes de la même personne, retirez les visages erronés ou
masquez une personne. Tout se passe sur le NAS (la première fois, environ 150 Mo sont installés) : aucune photo ni aucun
visage n'est envoyé nulle part. Les personnes de votre propre dossier Photos n'appartiennent qu'à vous ; celles des
dossiers partagés sont nommées par les administrateurs. La désactivation supprime tous les visages et noms trouvés.

**Lieux** : les photos avec une localisation (la plupart des téléphones en ajoutent une) sont regroupées par ville et
pays. La ville est déterminée sur le NAS à partir d'une liste intégrée (GeoNames) : vos positions restent chez vous.

Vous voulez aussi la sauvegarde du téléphone, les albums partagés et les souvenirs ? L'app **Immich** du Centre de
paquets fait tout cela.


## Git Server

Conservez des dépôts Git sur le NAS et faites push et pull via SSH (un administrateur ouvre **Git Server** depuis
le menu principal).

- Cochez les utilisateurs autorisés. Ils peuvent faire push et pull, et utiliser SFTP tant qu'il est activé – ils
  ne peuvent pas ouvrir de terminal ni exécuter autre chose. Les administrateurs peuvent toujours utiliser git avec
  leurs propres comptes.
- **Nouveau dépôt** crée un dépôt vide dans un dossier partagé ; les permissions du dossier décident qui peut le
  lire et l'écrire.
- Clonez-le : `git clone ssh://alice@nas/volume1/projects/website.git`
- Les hooks côté serveur ne s'exécutent pas (sinon toute personne pouvant écrire dans un dépôt pourrait y placer un
  programme exécuté sous l'identité de la personne suivante qui fait un push).

## Calendrier et contacts

Vos calendriers et carnets d'adresses, dans le navigateur et synchronisés avec vos appareils. Un administrateur l'installe une fois
(le bouton apparaît en ouvrant Calendrier). Ensuite, **Connecter vos appareils** dans l'app affiche l'adresse et crée un mot de passe
d'application pour votre téléphone :

- **iPhone / iPad** : Réglages > Apps > Calendrier (et Contacts) > Comptes > Ajouter un compte > Autre > Ajouter un compte CalDAV (CardDAV).
- **Mac** : Réglages Système > Comptes Internet > Ajouter un autre compte > CalDAV / CardDAV, type Manuel.
- **Android** : l'app gratuite **DAVx⁵**.
- **Thunderbird** : Nouvel agenda > Sur le réseau, et Ajouter un carnet d'adresses CardDAV.

Pour passer de Google ou d'Outlook : exportez-y en .ics / .vcf et utilisez **Importer** dans les réglages du calendrier ou du carnet d'adresses
(⋯).

## Universal Search

La loupe en haut : trouve les fichiers par leur nom et par leur contenu (texte, PDF, documents Office) dans les dossiers
partagés. Vous ne trouvez que ce que vous pouvez ouvrir. L'index est mis à jour toutes les heures ; un administrateur choisit les dossiers
dans ses Réglages.

## Download Station

Les liens (http, https, ftp), les liens magnet et les fichiers .torrent sont téléchargés directement dans un dossier partagé de votre choix,
pendant que votre ordinateur est éteint. Chacun ne voit que ses propres téléchargements.

## Multimédia : Jellyfin

Centre de paquets > **Jellyfin** : vos films, séries et musique sur les téléviseurs, les téléphones et dans le navigateur, avec le transcodage
matériel quand le processeur du NAS le permet.

## Centre de paquets

- **Paquets Synology** de SynoCommunity (et d'autres sources compatibles) - installés et exécutés sans aucun logiciel
  Synology.
- **Conteneurs** : des applications en un clic comme Immich, Nextcloud, Home Assistant, Vaultwarden, Paperless-ngx, Audiobookshelf, Pi-hole.
- **Alternatives Synology** : des remplaçants open source des applications de DSM, réunis au même endroit.

## Gestionnaire de conteneurs

Conteneurs Docker et projets compose, avec leurs journaux et leurs réglages. Pour les applications qui ne sont pas dans le Centre de paquets.

## Virtual Machine Manager

Exécutez Windows, Linux et d'autres systèmes dans des machines virtuelles, avec leur écran dans le navigateur. Créez une VM à partir d'une
image d'installation (.iso) placée dans un dossier partagé, ou importez un disque de VMware, VirtualBox, Hyper-V ou Proxmox. Prenez
des instantanés avant les modifications risquées. Le processeur du NAS doit offrir la virtualisation matérielle (Intel VT-x / AMD-V, activée
dans le BIOS) pour de bonnes performances.

## Surveillance

Enregistrez des caméras IP (flux RTSP/HTTP) en continu dans le dossier partagé `surveillance`, avec une image en direct et
la relecture ; les anciens enregistrements sont supprimés après le nombre de jours que vous choisissez.

## Active Backup pour les PC

Voir [Protéger vos données](backup.md).
