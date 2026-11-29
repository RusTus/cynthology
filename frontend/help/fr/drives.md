# Quand un disque tombe en panne

Les disques s'usent - tous les quelques années, l'un d'eux lâchera. Avec SHR, RAID 1, 5, 6 ou 10, le NAS continue à fonctionner quand un disque
(SHR-2 / RAID 6 : deux disques) tombe en panne. L'important est de le remplacer rapidement.

## Ce que vous verrez

- Une **notification** (si elle est configurée dans Panneau de configuration > Notifications) et **État du système** qui passe au rouge sur le bureau.
- **Gestionnaire de stockage** : le pool affiche **degraded** ; le disque est marqué **Échec** ou est absent. Les disques qui signalent
  des problèmes (secteurs défectueux, trop chauds) sont signalés dans Disques avant de tomber en panne - remplacez-les aussi.

Ne redémarrez pas encore et encore, ne retirez pas d'autres disques. Si vous le pouvez, vérifiez que votre sauvegarde est à jour.

## Remplacer le disque

1. **Repérez le disque** : Gestionnaire de stockage > Disques affiche le numéro de série de chaque disque - il est imprimé sur son étiquette. Notez-le.
2. Éteignez le NAS (Menu principal > Arrêter) sauf si votre boîtier permet le remplacement à chaud, remplacez le disque par un disque au moins aussi
   grand, et redémarrez le NAS.
3. **Gestionnaire de stockage** > le pool > **Réparer** > choisissez le nouveau disque. Le pool se reconstruit en arrière-plan ; vous pouvez
   continuer à l'utiliser. Cela prend des heures pour les gros disques.

Si le pool affiche **not available** (plus de disques sont en panne qu'il ne peut en perdre) : arrêtez-vous, ne créez rien de nouveau sur ces
disques, et restaurez votre sauvegarde sur de nouveaux disques.

## Des disques plus grands

Remplacez les disques un par un par des disques plus grands : Gestionnaire de stockage > Disques > **Remplacer** (le nouveau disque est copié pendant que
le pool reste protégé). Avec SHR, l'espace supplémentaire devient utilisable dès que suffisamment de disques sont plus grands - par exemple avec deux
disques, une fois les deux remplacés. Ensuite, **Étendre** le pool.

Vous pouvez aussi ajouter un disque à un pool, ou passer de RAID 1 → RAID 5 → RAID 6, pendant qu'il est utilisé.

## Vérifier les disques

Gestionnaire de stockage > Disques affiche l'état de santé, la température et les heures d'utilisation. Le NAS effectue régulièrement un **nettoyage des données** : il
lit tout et le compare à ses sommes de contrôle, afin de détecter les erreurs silencieuses avant que vous ayez besoin des données. La
page du pool affiche le dernier résultat, et vous pouvez en lancer un à la main depuis cette page.
