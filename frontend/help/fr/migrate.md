# Migrer depuis un Synology

L'**Assistant de migration** (Menu principal) transfère les dossiers partagés, les utilisateurs, les groupes et les dossiers personnels depuis un Synology
(ou un autre NAS). Il ne fait que lire l'ancien NAS - rien n'y est modifié - vous pouvez donc continuer à l'utiliser jusqu'à ce que
tout soit arrivé.

## Avant de commencer

Sur le Synology :

1. **Panneau de configuration > Terminal & SNMP > Activer le service SSH** (vous pourrez le désactiver ensuite).
2. Utilisez un compte du groupe **administrators**.
3. Si la copie signale plus tard des fichiers qu'elle n'a pas pu lire : **Panneau de configuration > Services de fichiers > rsync > Activer le service rsync**.

Sur Cairnstone : créez d'abord le pool de stockage, et activez le **service des dossiers personnels** (Panneau de configuration > Utilisateurs et
groupes) si les dossiers personnels doivent être transférés.

## Étape par étape

1. **Connecter** : l'adresse du Synology, le port SSH (22), le nom d'utilisateur et le mot de passe de l'administrateur.
2. **Vérifiez l'empreinte** : l'assistant affiche l'empreinte de la clé SSH du Synology. Pour être sûr de communiquer avec
   votre propre NAS (et que personne ne s'intercale), connectez-vous une fois en SSH depuis un ordinateur de confiance - `ssh admin@<synology>`
   affiche la même empreinte la première fois. Ne continuez que si elle correspond.
3. **Choisissez** les dossiers partagés (vous pouvez les renommer), les utilisateurs et les groupes, et si les dossiers personnels sont transférés aussi.
   Pour chaque dossier, choisissez qui peut l'utiliser ici :
   - *Chaque utilisateur peut lire et écrire*,
   - *Administrateurs seulement (à régler plus tard)*, ou
   - *Comme sur l'ancien NAS* - appuyez d'abord sur **Lire les autorisations depuis DSM** ; l'assistant se connecte à DSM (port 5001) de la même façon,
     après que vous avez confirmé l'empreinte du certificat de DSM (votre navigateur l'affiche dans le cadenas quand vous ouvrez DSM).
4. **Démarrer**. Les utilisateurs et les dossiers sont créés tout de suite ; la copie se fait en arrière-plan - vous pouvez fermer la fenêtre.
   **Nouveaux mots de passe** : les mots de passe ne peuvent pas être transférés (DSM ne les stocke que sous forme brouillée), chaque nouvel utilisateur reçoit donc un
   nouveau mot de passe, affiché une seule fois. Téléchargez la liste et distribuez-les ; chacun peut changer le sien dans Personnel.

## Le basculement

1. Pendant que tout le monde continue à travailler sur l'ancien NAS, laissez la première copie se terminer (cela peut prendre des heures pour de nombreux téraoctets).
2. Quand vous êtes prêt à basculer : demandez à tout le monde d'arrêter d'utiliser l'ancien NAS, puis appuyez sur **Copier ce qui a changé**. Seuls les fichiers nouveaux
   et modifiés sont copiés, c'est donc rapide. Cochez *Supprimer aussi ici ce qui a été supprimé sur l'ancien NAS* si
   du rangement a été fait entre-temps.
3. Faites pointer les ordinateurs, les téléphones et les sauvegardes vers le nouveau NAS. Ne touchez pas à l'ancien pendant quelques semaines, au cas où.

## Ce qui est transféré, et ce qui ne l'est pas

| Transféré | Non transféré |
|---|---|
| Fichiers et dossiers, dates, propriétaires (par nom d'utilisateur) | Mots de passe (de nouveaux sont créés) |
| Utilisateurs avec leur nom complet, groupes et membres | Bases de données propres aux applications Synology (albums Photos, historique Drive, Calendar) - exportez-les d'abord dans DSM |
| Dossiers personnels | Les instantanés et le contenu de la corbeille |
| Autorisations (en option, via DSM) | Les dossiers de métadonnées Synology (`@eaDir`, `#recycle`) et les bits setuid, volontairement |

Synology Calendar : exportez chaque calendrier en .ics dans DSM et importez-le dans Calendrier ici. Albums Synology Photos : les
photos arrivent avec leurs dossiers ; les albums doivent être recréés.

## Une autre voie : déplacer les disques eux-mêmes

Au lieu de copier par le réseau, les disques du Synology peuvent être mis dans la machine Cairnstone et leur volume
utilisé tel quel (SHR, SHR-2, RAID ou Basic). Cela fonctionne pour les volumes **ext4**. Les volumes **Btrfs** de DSM
portent des extensions propres à DSM que Linux actuel refuse d'ouvrir (le NAS l'indique et ne change rien) – reprenez
ceux-là avec l'assistant de migration.

1. **D'abord dans DSM :** supprimez tout cache SSD (*Gestionnaire de stockage > Cache SSD > Supprimer*). Un cache en
   lecture-écriture contient des données qui ne sont pas encore sur les disques durs – sans lui, le volume peut être
   endommagé. Assurez-vous d'avoir une sauvegarde.
2. Éteignez le Synology, déplacez tous ses disques, démarrez Cairnstone.
3. *Gestionnaire de stockage > Vue d'ensemble* affiche **Volume Synology trouvé**. *Regarder à l'intérieur (lecture
   seule)* l'ouvre sans rien changer sur les disques et liste ses dossiers.
4. Cochez les dossiers qui deviennent des dossiers partagés et choisissez *Reprendre* (saisissez TAKE OVER). Le volume
   devient /volumeN ici. Les dossiers propres à DSM (@eaDir, #recycle …) restent tels quels.

Ensuite : les permissions de DSM ne sont pas reprises – les dossiers partagés commencent réservés aux administrateurs
(définies en arrière-plan) ; donnez l'accès aux utilisateurs sous *Panneau de configuration > Dossiers partagés*. Les
utilisateurs eux-mêmes viennent avec l'assistant de migration ou sont recréés. Les disques ne fonctionneront plus dans
le Synology comme avant. Ajouter ou remplacer des disques dans un tel volume n'est pas encore pris en charge ;
réparations RAID, nettoyages et instantanés fonctionnent. Les dossiers partagés chiffrés et le chiffrement de volume de
DSM ne peuvent pas encore être ouverts.
