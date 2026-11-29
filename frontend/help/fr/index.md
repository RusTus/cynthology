# Guide de l'utilisateur Cynthology

Cynthology transforme un PC ou une machine virtuelle sous Debian 13 en un NAS qui ressemble beaucoup à un Synology et fonctionne de la même façon :
dossiers partagés, utilisateurs, sauvegardes, photos, calendriers, applications - dans votre navigateur à l'adresse `https://<your-nas>:5001`.

Ce guide s'adresse aux personnes qui installent et utilisent le NAS. Il se trouve aussi dans Cynthology : **Menu principal > Aide**.

1. [Premiers pas](getting-started.md) - installation, connexion, le premier pool de stockage, les dossiers partagés et les utilisateurs
2. [Vos fichiers partout](files.md) - File Station, Windows et Mac, téléphones, liens de partage, la corbeille et les versions précédentes
3. [Applications](apps.md) - Photos, Calendrier et contacts, Universal Search, Download Station, multimédia, Centre de paquets, conteneurs, machines virtuelles, caméras
4. [Migrer depuis un Synology](migrate.md) - l'Assistant de migration, étape par étape
5. [Protéger vos données](backup.md) - instantanés, sauvegardes, Active Backup pour les PC, la sauvegarde de la configuration, la restauration
6. [Quand un disque tombe en panne](drives.md) - ce que vous verrez, remplacer un disque, des disques plus grands
7. [Mises à jour et retour en arrière](updates.md) - mises à jour, retour en arrière automatique, retour en arrière à la main
8. [Liste de contrôle de sécurité](security.md) - connexion en 2 étapes, clés d'accès, Conseiller de sécurité, accès depuis l'extérieur
9. [Dépannage](troubleshooting.md) - NAS introuvable, mot de passe oublié et autres problèmes courants

**Les trois règles les plus importantes**

- **Le RAID n'est pas une sauvegarde.** Il permet au NAS de continuer à fonctionner quand un disque tombe en panne ; il n'aide pas quand des fichiers sont supprimés,
  chiffrés par un rançongiciel, ou quand le NAS est volé ou brûle. Gardez au moins une sauvegarde ailleurs (chapitre 5).
- **Configurez les notifications** (Panneau de configuration > Notifications) pour être prévenu d'un disque défaillant le jour même.
- **Notez** les clés de récupération des dossiers partagés chiffrés et les mots de passe de vos sauvegardes - ailleurs que sur le NAS.
