# Dépannage

## Je ne trouve pas le NAS sur le réseau

- L'adresse s'affiche sur la console (l'écran) du NAS après son démarrage, et dans la liste des appareils de votre routeur.
- Windows : `\\<name>` nécessite que la découverte du réseau soit activée ; utilisez plutôt l'adresse IP (`\\192.168.1.20`).
- Après une modification des réglages réseau qui a coupé la connexion : le NAS revient de lui-même aux réglages précédents
  si votre navigateur ne parvient pas à le joindre de nouveau dans les 180 secondes.

## Le navigateur affiche un avertissement sur le certificat

Le NAS utilise son propre certificat tant que vous n'en avez pas obtenu un de confiance : Panneau de configuration > Sécurité (Let's Encrypt nécessite un
nom qui pointe vers votre NAS depuis Internet). Sur votre réseau domestique, accepter l'avertissement
une fois ne pose pas de problème.

## J'ai oublié mon mot de passe

- Un autre administrateur peut en définir un nouveau : Panneau de configuration > Utilisateurs et groupes.
- Si vous êtes le seul administrateur : sur la console du NAS (écran et clavier, ou la console de la VM), connectez-vous avec
  n'importe quel utilisateur ayant les droits sudo et exécutez `sudo passwd <your-user>` et `sudo smbpasswd <your-user>`.
- Si personne ne peut se connecter sur la console : redémarrez, appuyez sur **e** dans le menu de démarrage, ajoutez `init=/bin/bash` à la fin de
  la ligne qui commence par `linux`, appuyez sur **Ctrl+X**, puis :
  ```
  mount -o remount,rw /
  passwd <your-user>
  exec /sbin/reboot -f
  ```

## Appareil de la validation en 2 étapes perdu

Utilisez l'un des codes de secours que vous avez enregistrés en l'activant. Sinon, un autre administrateur peut appuyer sur
**Réinitialiser la validation en 2 étapes** pour votre compte (Panneau de configuration > Utilisateurs et groupes). Si vous êtes le seul administrateur, sur la console
du NAS :
```
sudo python3 -c "import json,sys; p='/var/lib/cairnstone/2fa.json'; d=json.load(open(p)); d.pop(sys.argv[1], None); json.dump(d, open(p,'w'))" <your-user>
```

## Un dossier partagé est « verrouillé »

Il est chiffré et n'a pas été déverrouillé après un redémarrage : Panneau de configuration > Dossiers partagés > Déverrouiller, avec son mot de passe ou
sa clé de récupération. Choisissez-y *Déverrouiller automatiquement au démarrage du NAS* si le NAS se trouve dans un endroit sûr.

## « Le disque système est plein »

Le disque de démarrage contient Debian, les réglages et les journaux - et, tant que vous ne les déplacez pas, les images et les conteneurs de Docker.
Quand il est plein, les bases de données, l'antivirus et les mises à jour cessent de fonctionner. Cairnstone vous avertit à 90 % et libère de lui-même ce qui peut l'être
sans risque (fichiers de mise à jour téléchargés, anciens journaux). La plus grande partie de l'espace est généralement occupée par Docker : **Gestionnaire
de conteneurs > Réglages > Déplacer les données Docker** copie les images, les conteneurs et leurs données vers un pool de stockage (les conteneurs
sont mis en pause pendant la copie, puis redémarrent).

## Autre chose

- **Log Center** (Menu principal) : connexions, modifications de fichiers, alertes et les journaux du système lui-même.
- **Moniteur de ressources** : ce qui utilise le processeur, la mémoire, le réseau et les disques.
- **Centre d'infos** (Panneau de configuration) : version, matériel, adresses.
- Signalez les problèmes sur <https://github.com/RusTus/cynthology/issues> - indiquez la version et ce qu'affiche Log Center.
