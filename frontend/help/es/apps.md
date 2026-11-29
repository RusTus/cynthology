# Aplicaciones

Todo está en el **Menú principal** (arriba a la izquierda). Algunas aplicaciones instalan su software la primera vez que las abre.

## Fotos

Una línea de tiempo de sus fotos y vídeos, agrupados por mes, con álbumes, favoritos y una vista por carpetas.

- **Sus propias fotos** están en la carpeta `Photos` de su carpeta personal: solo usted las ve (tampoco los administradores).
  Cárguelas en la app, cópielas con File Station o por la red, o deje que la app Nextcloud de su
  teléfono las cargue automáticamente.
- **Fotos compartidas**: un administrador elige carpetas compartidas para Fotos (⚙ en la app; por defecto, una carpeta llamada
  `photo`). Cada persona ve las fotos de las carpetas que puede abrir.
- Haga clic en una foto para verla a pantalla completa: teclas de flecha o deslizar, ⓘ para la fecha, la cámara y el lugar, ♡ para favoritos,
  ＋ para añadirla a un álbum.
- Las fotos nuevas aparecen en menos de una hora, o pulse ⟳.

El reconocimiento facial no está integrado; la app **Immich** del Centro de paquetes lo hace (y mucho más) si lo desea.

## Calendario y contactos

Sus calendarios y libretas de direcciones, en el navegador y sincronizados con sus dispositivos. Un administrador lo instala una vez
(al abrir Calendario aparece el botón). Después, **Conectar sus dispositivos** en la app muestra la dirección y crea una contraseña
de aplicación para su teléfono:

- **iPhone / iPad**: Ajustes > Apps > Calendario (y Contactos) > Cuentas > Añadir cuenta > Otra > CalDAV (CardDAV).
- **Mac**: Ajustes del Sistema > Cuentas de Internet > Añadir otra cuenta > CalDAV / CardDAV, tipo Manual.
- **Android**: la app gratuita **DAVx⁵**.
- **Thunderbird**: Nuevo calendario > En la red, y Añadir libreta CardDAV.

Si viene de Google u Outlook: exporte allí como .ics / .vcf y use **Importar** en los ajustes del calendario o de la libreta
de direcciones (⋯).

## Universal Search

La lupa de la parte superior: busca archivos por nombre y por contenido (texto, PDF, documentos de Office) en todas las carpetas
compartidas. Solo encuentra lo que puede abrir. El índice se actualiza cada hora; un administrador elige las carpetas
en sus Ajustes.

## Download Station

Los enlaces (http, https, ftp), los enlaces magnet y los archivos .torrent se descargan directamente en la carpeta compartida que elija,
aunque su equipo esté apagado. Cada persona ve solo sus propias descargas.

## Multimedia: Jellyfin

Centro de paquetes > **Jellyfin**: sus películas, series y música en televisores, teléfonos y en el navegador, con transcodificación
por hardware cuando el procesador del NAS lo admite.

## Centro de paquetes

- **Paquetes de Synology** de SynoCommunity (y otros orígenes compatibles): se instalan y funcionan sin ningún software
  de Synology.
- **Contenedores**: aplicaciones con un clic como Immich, Nextcloud, Home Assistant, Vaultwarden, Paperless-ngx, Audiobookshelf, Pi-hole.
- **Alternativas a Synology**: sustitutos de código abierto para las aplicaciones propias de DSM, en un solo lugar.

## Administrador de contenedores

Contenedores y proyectos compose de Docker, con sus registros y ajustes. Para aplicaciones que no están en el Centro de paquetes.

## Virtual Machine Manager

Ejecute Windows, Linux y otros sistemas en máquinas virtuales, con su pantalla en el navegador. Cree una VM a partir de una
imagen de instalación (.iso) en una carpeta compartida, o importe un disco de VMware, VirtualBox, Hyper-V o Proxmox. Tome
instantáneas antes de cambios arriesgados. Para un buen rendimiento, el procesador del NAS necesita virtualización por hardware (Intel VT-x / AMD-V, activada
en la BIOS).

## Surveillance

Grabe cámaras IP (flujos RTSP/HTTP) de forma continua en la carpeta compartida `surveillance`, con imagen en directo y
reproducción, y las grabaciones antiguas se eliminan tras los días que elija.

## Active Backup for PCs

Consulte [Mantener sus datos a salvo](backup.md).
