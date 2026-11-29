# Migrer depuis un Synology

L'**Assistant de migration** (Menu principal) transfère les dossiers partagés, les utilisateurs, les groupes et les dossiers personnels depuis un Synology
(ou un autre NAS). Il ne fait que lire l'ancien NAS - rien n'y est modifié - vous pouvez donc continuer à l'utiliser jusqu'à ce que
tout soit arrivé.

## Avant de commencer

Sur le Synology :

1. **Panneau de configuration > Terminal & SNMP > Activer le service SSH** (vous pourrez le désactiver ensuite).
2. Utilisez un compte du groupe **administrators**.
3. Si la copie signale plus tard des fichiers qu'elle n'a pas pu lire : **Panneau de configuration > Services de fichiers > rsync > Activer le service rsync**.

Sur Cynthology : créez d'abord le pool de stockage, et activez le **service des dossiers personnels** (Panneau de configuration > Utilisateurs et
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
