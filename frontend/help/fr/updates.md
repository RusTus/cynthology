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
