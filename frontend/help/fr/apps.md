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

## Serveur de messagerie

Des e-mails sur votre propre domaine pour les utilisateurs du NAS (menu principal > **Serveur de messagerie**,
administrateurs) : boîtes `<user>@<domain>`, webmail, calendriers et contacts partagés, et ActiveSync pour
les téléphones. Postfix, Dovecot et SOGo de Debian, configurés ici.

1. **Installer**, puis **Paramètres** : le domaine de messagerie (p. ex. `example.com`), le nom du serveur (p. ex.
   `mail.example.com` – le certificat du NAS doit le couvrir), le volume des boîtes et qui en reçoit une.
2. **Enregistrements DNS** : ajoutez les enregistrements A, MX, SPF, DKIM et DMARC affichés chez le fournisseur DNS
   de votre domaine, et demandez à votre fournisseur d'accès un DNS inverse (PTR) pour votre adresse publique.
   Redirigez le port 25 (réception) et 465/587/993 (applications) vers le NAS et autorisez *Serveur de messagerie*
   dans le pare-feu.
3. **Activer**, puis *Envoyer un message de test* à une adresse ailleurs : « DKIM: pass » et « SPF: pass » dans ses
   détails signifient que tout est correct.

- **Mots de passe :** chacun se connecte avec son nom d'utilisateur et son mot de passe du NAS – au webmail et dans
  les applications.
- **Mon courrier** (menu principal, pour chaque personne ayant une boîte) : son adresse et ses alias, un bouton
  webmail, les réglages des applications de messagerie et un fichier de configuration qui ajoute courrier,
  calendriers et contacts à un iPhone, iPad ou Mac. Absence, transfert et filtres : dans le webmail, *Préférences >
  Courrier*.
- **Webmail, calendriers, contacts :** `https://<NAS>/SOGo` (servi par Web Station). Téléphones : ajoutez un compte
  *Exchange* avec le nom du NAS. Applications calendrier/contacts : `https://<NAS>/SOGo/dav/<user>/`.
- **Applications de messagerie :** IMAP port 993 (SSL), envoi 587 (STARTTLS) ou 465 (SSL), avec le nom d'utilisateur
  et le mot de passe du NAS.
- **Impossible d'envoyer sur le port 25 ?** Beaucoup de connexions domestiques le bloquent : configurez un relais
  dans les Paramètres (serveur SMTP de votre fournisseur ou un service comme SMTP2GO, Mailgun ou Amazon SES).
- **Les alias** (p. ex. `info@`) distribuent à une ou plusieurs personnes. Personne ne peut envoyer avec l'adresse
  d'un autre.
- **Importer du courrier** récupère des boîtes depuis un autre serveur via IMAP (hébergeur, Gmail ou Microsoft 365
  avec un mot de passe d'application, un Synology avec MailPlus) : tous les dossiers, l'état lu/marqué et les dates.
  Une nouvelle exécution n'apporte que le nouveau courrier - importez une fois, puis juste avant de changer
  l'enregistrement MX. L'autre serveur doit avoir un certificat valide ; les mots de passe ne sont gardés que pendant
  l'import.
- Les boîtes sont dans `@mail` sur le volume choisi (pas un dossier partagé) ; ses instantanés les incluent.
- Les comptes de domaine (Active Directory) peuvent utiliser IMAP et les applications ; le webmail est pour l'instant
  réservé aux utilisateurs locaux du NAS.
- **Spam et virus :** Rspamd vérifie le courrier entrant. Le spam probable va dans le dossier *Junk* de la personne,
  le spam certain est refusé ; choisissez la sévérité dans **Spam et virus**, et éventuellement le greylisting.
  Déplacer un message vers *Junk* (ou l'en sortir) instruit le filtre. L'analyse antivirus des pièces jointes
  nécessite ClamAV (*Installer ClamAV*, environ 1 Go de RAM). Un Mail Server installé avant 1.21.3 affiche d'abord
  *Installer le filtre anti-spam*.
