# Premiers pas

## 1. Installer

Cynthology s'installe sur un Debian 13 de base : d'abord Debian, puis une seule commande. Les instructions détaillées,
écran par écran (aussi pour VMware, Proxmox et VirtualBox), se trouvent dans
[INSTALL.md](https://github.com/RusTus/cynthology/blob/main/INSTALL.md). En bref :

1. Installez Debian 13 (amd64, « netinst ») sur un petit disque système. Laissez le mot de passe root **vide** - votre propre utilisateur
   devient alors l'administrateur. Décochez tous les environnements de bureau ; cochez seulement **SSH server** et **standard system utilities**.
2. Connectez-vous à Debian et exécutez :
   ```
   wget -qO- https://raw.githubusercontent.com/RusTus/cynthology/main/get.sh | sudo bash
   ```
3. À la fin, l'adresse de l'interface web s'affiche, par exemple `https://192.168.1.20:5001`.

Vos **disques de données** restent intacts tant que vous n'y créez pas de pool de stockage.

## 2. Se connecter

Ouvrez l'adresse dans un navigateur. Le NAS démarre avec son propre certificat, le navigateur affiche donc un avertissement une fois - acceptez-le
(plus tard, vous pourrez obtenir un certificat de confiance gratuit : Panneau de configuration > Sécurité > Let's Encrypt). Connectez-vous avec l'utilisateur
Debian et le mot de passe créés pendant l'installation.

La première fois, un court **assistant de configuration** demande le nom du serveur, le fuseau horaire, HTTPS et le premier pool de stockage.

## 3. Créer un pool de stockage

**Gestionnaire de stockage > Créer** : choisissez les disques de données et la façon dont ils se protègent mutuellement :

| Choix | Disques | Peut perdre | Remarques |
|---|---|---|---|
| SHR (recommandé) | 1 ou plus | 1 disque (à partir de 2 disques) | Tire bien parti de disques de tailles différentes ; s'agrandit quand vous ajoutez ou remplacez des disques |
| SHR-2 | 4 ou plus | 2 disques | Pour de nombreux disques ou de gros disques |
| RAID 1 / 5 / 6 / 10 | 2 / 3 / 4 / 4 | 1 / 1 / 2 / 1 par miroir | Configurations classiques |
| Basic | 1 | 0 | Aucune protection - seulement pour des données temporaires |

Les disques choisis sont **effacés**. La création du pool prend un moment ; il est utilisable tout de suite pendant qu'il se termine
en arrière-plan (« optimizing »).

## 4. Dossiers partagés

**Panneau de configuration > Dossiers partagés > Créer**. Un dossier partagé est ce que vous voyez dans File Station et comme lecteur réseau
sur vos ordinateurs. Pour chaque dossier, vous choisissez :

- **Qui peut lire et qui peut écrire** (utilisateurs et groupes). Les administrateurs peuvent toujours tout faire.
- **Corbeille** : les fichiers supprimés vont d'abord dans `#recycle` dans le dossier.
- **Limite de taille**, **chiffrement** (demande un mot de passe ; **notez la clé de récupération**), NFS pour les ordinateurs Linux.

Les instantanés et les sauvegardes fonctionnent par dossier partagé - il est donc utile de ranger ce qui va ensemble (photos, documents,
la musique de la famille) dans un dossier à part.

## 5. Utilisateurs et groupes

**Panneau de configuration > Utilisateurs et groupes** : un compte par personne. Activez-y le **service des dossiers personnels** pour donner
à chacun un dossier `home` privé (c'est aussi là que se trouvent ses Photos).

- **Privilèges des applications** (Panneau de configuration) décide qui peut utiliser File Station, Download Station, Photos,
  Calendrier et contacts et les services de fichiers - éventuellement seulement depuis votre propre réseau.
- Chacun peut changer son mot de passe, activer la connexion en 2 étapes et les clés d'accès dans **Personnel** (son nom, en haut à droite).

## 6. Ensuite

- Connectez vos ordinateurs et vos téléphones : [Vos fichiers partout](files.md).
- Configurez une sauvegarde **aujourd'hui** : [Protéger vos données](backup.md).
- Activez les notifications : Panneau de configuration > Notifications (e-mail, push via ntfy, Telegram, webhook, SMS).
