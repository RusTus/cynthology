# Mantener sus datos a salvo

Piense en tres capas. Use las tres.

## 1. Instantáneas: "deshacer" para los últimos días y semanas

**Instantáneas** (Menú principal): una imagen de solo lectura de una carpeta compartida en un momento dado; se toma en un segundo y solo ocupa espacio
por lo que cambie después. Active una programación por carpeta (cada hora, día o semana) y cuántas conservar; p. ej., cada hora, conservar las últimas 72.

- Recuperar un solo archivo: File Station > clic derecho > **Versiones anteriores**, o explore una instantánea.
- Recuperar una carpeta entera tal como estaba: Instantáneas > la instantánea > **Restaurar**.
- **Instantáneas inmutables**: bloquee las instantáneas nuevas durante N días. Nada puede eliminarlas antes: ni un usuario, ni un
  error de un administrador, ni un ransomware con la contraseña de un administrador. Úselas para las carpetas importantes.

Las instantáneas están en las mismas unidades que sus datos. No sirven de nada si se pierde el propio NAS.

## 2. Copias de seguridad: una copia en otro lugar

**Copia de seguridad** (Menú principal) > Crear: elija las carpetas compartidas y el destino:

- una **unidad USB** (conéctela; aparece como destino),
- **otro Cynthology** (su Bóveda de copias, de **solo anexar**, así que un NAS atacado no puede eliminar allí sus propias copias),
- **otro servidor** por SFTP, una **nube compatible con S3** (Backblaze B2, Wasabi, AWS, MinIO) o un servidor REST de restic.

Las copias de seguridad están cifradas, tienen versiones y solo envían lo que ha cambiado. Defina una programación y cuántas versiones conservar.
**Anote la contraseña de la copia de seguridad**: sin ella, nadie (ni siquiera usted) puede restaurar.

Para restaurar: Copia de seguridad > la tarea > **Versiones** > explore y restaure archivos o carpetas enteras, en la carpeta o junto
a ella. También puede restaurar en otra máquina con la herramienta estándar `restic`.

La regla clásica: **3 copias, en 2 tipos de almacenamiento distintos, 1 de ellas en otro lugar** (p. ej., el NAS, una unidad USB
en casa y la nube o un NAS en casa de un amigo).

**Sincronización en la nube** (Menú principal) es otra cosa: refleja carpetas con Google Drive, OneDrive, Dropbox y otros.
Una eliminación también se refleja, así que no es una copia de seguridad.

## 3. Active Backup for PCs: sus equipos

**Active Backup** (Menú principal) > Añadir un equipo: descargue el script de instalación para Windows, Mac o Linux y ejecútelo en
el equipo una vez. A partir de entonces hace una copia diaria (solo de lo que ha cambiado) en el NAS. El equipo no puede eliminar ni modificar sus
copias antiguas, así que un ransomware en él no puede llevárselas por delante. Restaure archivos de cualquier versión en una carpeta compartida.

## 4. Copia de seguridad de Microsoft 365: el correo y OneDrive de su organización

Copia el **correo de Exchange** y los archivos de **OneDrive** de todos los usuarios de su inquilino de Microsoft 365
en una carpeta compartida del NAS, de forma incremental (solo lo que cambió desde la última vez) y programada (menú
principal > **Copia de seguridad de Microsoft 365**, administradores).

- **Conectar una vez:** registre una aplicación en el centro de administración de Microsoft Entra con los permisos de
  aplicación `User.Read.All`, `Mail.Read`, `Files.Read.All`, `Calendars.Read`, `Contacts.Read` y `Sites.Read.All`, conceda el consentimiento de administrador, cree un
  secreto de cliente e introduzca el Id. de inquilino, el Id. de cliente y el secreto en Ajustes. La página le guía;
  *Probar conexión* comprueba cada permiso.
- **Resultado:** `<shared folder>/Microsoft 365/<user>/Mail/<folder>/… .eml` (cada mensaje, legible por
  cualquier programa de correo) y `…/<user>/OneDrive/…` (los archivos tal cual). Ábralos en File Station o por la red.
- Elija una carpeta compartida que **solo puedan abrir los administradores**: las copias contienen el correo de todos.
- Los elementos eliminados en Microsoft 365 se conservan salvo que lo desactive. Para versiones anteriores, active las
  instantáneas de la carpeta compartida.
- El secreto de cliente caduca (Microsoft permite hasta dos años): anote la fecha e introduzca uno nuevo a tiempo.
- Todo va directamente de Microsoft a su NAS; el secreto solo se guarda en el NAS (y en sus copias de configuración
  cifradas).
- **Calendarios, contactos, SharePoint** (activados por defecto salvo SharePoint): añada los permisos de aplicación
  `Calendars.Read`, `Contacts.Read` y, para SharePoint, `Sites.Read.All`. Cada calendario se convierte en
  `…/<user>/Calendar/<calendar>.ics` y cada carpeta de contactos en `…/<user>/Contacts/<folder>.vcf`: impórtelos en
  cualquier calendario o libreta de direcciones (un archivo `.json` al lado guarda todos los detalles). Las bibliotecas de
  documentos van a `<shared folder>/Microsoft 365/SharePoint/<site>/<library>/`; puede limitarlas a algunos sitios.
- **Copias propias de cada persona:** en Ajustes > *Copias propias de cada persona*, permita que cada uno abra
  **Mi copia de Microsoft 365** (menú principal) para explorar y descargar su propio correo, archivos, calendarios y
  contactos, y los de nadie más, aunque la carpeta compartida siga cerrada para ellos. Usted decide quién es quién: una
  lista `NAS user = Microsoft 365 address` o por nombre de usuario (la parte de la dirección antes de la @). Nunca se usa
  la dirección de correo que cada uno escribe en su propio perfil.
- **Restaurar en Microsoft 365:** en Ajustes > *Restaurar en Microsoft 365*, conecte un segundo registro de aplicación
  con permisos de escritura (Mail.ReadWrite, Files.ReadWrite.All, Calendars.ReadWrite, Contacts.ReadWrite); la aplicación
  de la copia sigue siendo de solo lectura. Después, **Restaurar…** junto a un usuario devuelve correo, archivos de
  OneDrive, calendarios y contactos a carpetas nuevas llamadas *Restored from NAS <fecha>*; no se sobrescribe nada y no se
  vuelve a invitar a los asistentes. Si lo permite, cada persona puede restaurar su propia copia en su cuenta desde
  **Mi copia de Microsoft 365**.

## 5. Copia de seguridad de VMware: máquinas virtuales en ESXi y vCenter

Copia las VM de VMware ESXi o vCenter en una carpeta compartida del NAS (menú principal > **Copia de seguridad de
VMware**, administradores). No se instala nada en las VM ni en los hosts.

- **Conectar:** introduzca la dirección de su vCenter (o de un host ESXi independiente) y una cuenta que pueda crear
  instantáneas, leer archivos de los almacenes de datos y, para restaurar, crear VM. El certificado propio de ESXi es
  autofirmado: compare la huella que se muestra con la del host y confírmela una vez; desde entonces solo se acepta
  ese certificado.
- **Cómo funciona:** cada VM recibe una instantánea (coherente con las aplicaciones mediante VMware Tools si están en
  marcha), sus discos se leen por la red y la instantánea se elimina de nuevo. Cada copia es completa, pero los
  fragmentos que ya están en el NAS no se vuelven a guardar (y el espacio vacío, en absoluto), así que solo los cambios
  ocupan sitio. Con *Leer solo lo que cambió* (seguimiento de bloques modificados de VMware), a partir de la segunda
  copia solo se leen las partes modificadas de los discos; una vez al mes se lee todo. Elija cuántas versiones conservar por VM; la programación diaria se ejecuta a la hora elegida.
- **Tareas de copia:** cada tarea tiene sus VM, sus días y hora, y sus reglas de conservación: las últimas N copias más
  una por día, semana y mes durante el tiempo que elija (p. ej. últimas 7, semanales 4, mensuales 12). Una VM está en
  una sola tarea. En Ajustes, elija cuántas VM se copian a la vez.
- **Comprobaciones:** cada domingo el NAS vuelve a leer cada fragmento copiado y compara su suma de control (*Comprobar
  las copias* lo hace ahora) y nombra las versiones con fragmentos dañados o que faltan. *Prueba de arranque* inicia la
  copia más reciente de cada VM con recuperación instantánea, sin red, espera a que arranque (responden las VMware
  Tools), guarda una captura como prueba y la elimina; también tras cada ejecución de una tarea si lo marca en ella.
- **Restaurar:** *Restaurar* devuelve una versión a un almacén de datos como una VM **nueva** junto a la original, con una
  identidad nueva y direcciones de tarjeta de red nuevas. En *Versiones* también puede descargar cada archivo: el
  `-flat.vmdk` de un disco es la imagen de disco sin procesar.
  También puede hacerse **sobre la VM original** (que se apaga y se conserva, renombrada …-before-restore-<fecha>; la VM
  restaurada recibe su nombre e identidad), o de **un solo disco**, restaurado en un almacén de datos y añadido a la VM
  que elija.
- **Recuperación instantánea:** *Versiones > Recuperación instantánea* inicia la VM en segundos directamente desde la
  copia: el NAS comparte esa versión con el host ESXi elegido por NFS como almacén de datos temporal (la copia no se
  modifica), y la VM se registra e inicia allí, con la red desconectada salvo que elija lo contrario. Después, *Mover
  a un almacén de datos* la lleva a su propio almacenamiento mientras sigue en marcha (Storage vMotion, requiere
  vCenter), o *Detener* la elimina. Si el cortafuegos del NAS está activado, permita NFS para el host.
- **Archivos sueltos:** *Versiones > Explorar archivos* abre uno de los discos de la VM de solo lectura en la pestaña
  *Archivos* (particiones, LVM dentro de la VM, ext2/3/4, XFS, NTFS, FAT y btrfs) para descargar archivos o carpetas
  enteras. Se cierra cuando termina o tras 30 minutos sin uso.
- Las instantáneas propias de una VM se copian tal cual; al restaurar se fusionan en un solo disco, y los discos finos
  vuelven finos.
- **Todavía no:** almacenes vSAN y vVols.
- Elija una carpeta compartida que **solo puedan abrir los administradores**: las copias contienen los discos de las VM.
- **Copia externa:** *Resumen > Copia externa > Configurar una copia externa* crea una tarea de copia (sección 2) cuyo
  origen es la carpeta de copias de VMware: a una unidad USB, otro NAS, un Backup Vault o almacenamiento S3, cifrada con
  su propia contraseña, y tras la primera copia solo se envían las piezas nuevas. Puede ejecutarse justo después de cada
  copia de VMware. Si se pierde este NAS, cree la misma tarea en el nuevo y use *Recuperar…* para traer de vuelta la
  versión de una VM (solo las piezas que faltan); después está en Copias como siempre y se guarda al menos 14 días.
- **Cifrado:** *Ajustes > Cifrado* cifra las copias de VM con una contraseña (AES-256-GCM, piezas y manifiestos; las
  copias existentes se cifran en segundo plano). Este NAS guarda la clave, así que las copias se hacen solas; en otro
  NAS (tras un desastre, desde una copia externa) la contraseña las abre (*Desbloquear*). Sin ella no se pueden abrir en
  ningún otro sitio: guárdela fuera de este NAS. La copia de la configuración también lleva la clave.

## 6. Proxmox Backup Server: para hosts Proxmox VE

Los hosts Proxmox VE copian sus VM y contenedores en el NAS (menú principal > **Proxmox Backup Server**,
administradores): de forma incremental y deduplicada, con restauración desde Proxmox (VM completas, archivos sueltos
o en vivo). Es el software libre Proxmox Backup Server de Proxmox, que se ejecuta en un contenedor en el NAS creado
desde el repositorio de Proxmox (se comprueba su clave de firma); las copias se guardan en una carpeta compartida.

- **Configurar:** Ajustes: elija una carpeta compartida que solo puedan abrir los administradores y luego *Configurar*
  (unos minutos).
- **Conectar Proxmox VE:** *Crear un token para un host Proxmox VE* muestra qué introducir en Centro de datos >
  Almacenamiento > Añadir > Proxmox Backup Server (servidor, usuario, contraseña, almacén de datos, huella). Después,
  haga copias desde Proxmox como siempre.
- **Limpieza:** las reglas de conservación podan las copias antiguas cada día; la recolección de basura libera su
  espacio; las copias se verifican cada semana.
- La interfaz web de Proxmox Backup Server (puerto 8007) sirve para todo lo demás: establezca una contraseña para
  admin@pbs en Ajustes. Permita el puerto 8007 en el cortafuegos si está activado.

## La copia de la configuración

**Panel de control > Actualizar y restaurar > Copia de la configuración**: un archivo con sus ajustes: usuarios, grupos, carpetas
compartidas y sus permisos, ajustes de las aplicaciones (no sus archivos). Descargue una después de cambios importantes y guárdela fuera
del NAS. Si alguna vez falla el disco del sistema: vuelva a instalar Cynthology en un disco nuevo, importe el grupo de almacenamiento, restaure este
archivo, y todo quedará como antes.

## Si falla el disco del sistema

Sus datos están en las unidades de datos, no en el disco del sistema. Instale Debian y Cynthology en un disco de sistema nuevo y, después,
use **Administrador de almacenamiento > Importar** con el grupo existente (no se borra nada) y restaure la copia de la configuración.
