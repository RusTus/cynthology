# Mises à jour et retour en arrière

## Mettre à jour

**Panneau de configuration > Mise à jour et restauration** : affiche la version installée et s'il en existe une plus récente, avec ce qui a changé.
**Mettre à jour maintenant** l'installe ; l'interface web redémarre et vous vous reconnectez au bout d'une minute.

- Activez les **mises à jour automatiques** : chaque jour ou chaque semaine, à une heure où personne n'utilise le NAS (il attend si une sauvegarde,
  une reconstruction ou une analyse est en cours). Cochez *Installer aussi les mises à jour système de Debian* pour garder aussi à jour le système d'exploitation
  sous-jacent - recommandé ; le Conseiller de sécurité vous avertit quand des mises à jour de sécurité Debian sont en attente.
- Chaque mise à jour est **signée** ; le NAS refuse une mise à jour qui ne l'est pas.

Vos fichiers et vos réglages sont conservés. Les applications du Centre de paquets sont mises à jour séparément : Centre de paquets > Installé > **Tout mettre à jour**,
ou chaque nuit d'elles-mêmes si vous activez la **Mise à jour automatique** dans Centre de paquets > Réglages.

## Si une mise à jour se passe mal

Avant chaque mise à jour, le NAS enregistre un **point de restauration** du système (pas de vos fichiers).

- **Automatiquement** : si l'interface web ne revient pas après une mise à jour, le NAS revient de lui-même au point de restauration
  et vous en informe.
- **À la main** : Panneau de configuration > Mise à jour et restauration > **Revenir à une version précédente**. Ou, si vous ne pouvez pas atteindre l'interface
  web, sur la console du NAS : `sudo /usr/lib/cynthology/rollback list`, puis
  `sudo /usr/lib/cynthology/rollback restore <point>`.

Les deux points de restauration les plus récents sont conservés.

## Canal de mise à jour : stable ou branche de développement

Les **versions stables** sont le choix par défaut et recommandé : chaque version est signée avec la clé de publication
de Cairnstone, et la signature est vérifiée avant toute installation.

Pour tester, un administrateur peut suivre à la place une **branche de développement** du dépôt RusTus/cynthology
(Panneau de configuration > Mise à jour et restauration > *Canal de mise à jour*). La liste des branches vient en
direct de GitHub.

- Les versions de développement sont **expérimentales et non signées**. Elles sont téléchargées en HTTPS directement
  depuis GitHub et on vérifie qu'il s'agit exactement du commit affiché – rien d'autre ne s'en porte garant. La page
  de mise à jour les signale clairement.
- Sur une branche, les mises à jour sont détectées par **commit** : un nouveau commit est une mise à jour, même avec le
  même numéro de version. La version installée affiche sa branche et son commit (par ex. `1.6.0-dev.6a2b93a`).
- Le canal choisi est conservé lors des mises à jour, restaurations et redémarrages. Rien n'est installé tant que vous
  n'appuyez pas sur *Installer la version de développement* (ou `sudo cairnstone update`).
- Changer de canal conserve paramètres, paquets, pools de stockage et données. Un point de restauration est enregistré
  avant chaque mise à jour, et une version qui ne démarre pas est annulée automatiquement, comme pour les versions.
- Retour au stable : choisissez *Versions stables* et appuyez sur Mettre à jour.
- Les mises à jour automatiques n'installent que des versions signées : tant que vous suivez une branche, elles sont
  suspendues et vous installez vous-même les versions de développement.

En ligne de commande :

```
cairnstone channel                      # what's installed, the channel, and whether there's an update
cairnstone channel branches             # the branches on GitHub
sudo cairnstone channel branch main     # follow a development branch
sudo cairnstone channel stable          # back to stable signed releases
sudo cairnstone update                  # install the newest build of the channel
```

Une branche créée avant l'existence des canaux n'affiche pas le choix du canal dans sa page de mise à jour. Les
commandes ci-dessus y fonctionnent quand même (ainsi que `sudo cynthology-channel stable` et
`sudo cynthology-channel update`) : le retour au stable reste toujours possible.
