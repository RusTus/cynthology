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

**Personas**: cuando un administrador activa *Reconocer caras* (⚙ en Fotos), las caras de sus fotos se agrupan por
persona. Ponga nombres, combine dos grupos de la misma persona, quite caras incorrectas u oculte a una persona. Todo
ocurre en el NAS (la primera vez se instalan unos 150 MB): no se envía ninguna foto ni cara a ninguna parte. Las
personas de su propia carpeta Fotos son solo suyas; las de las carpetas compartidas las nombran los administradores.
Al desactivarlo se borran todas las caras y nombres encontrados.

**Lugares**: las fotos con ubicación (la mayoría de los móviles la añaden) se agrupan por ciudad y país. La ciudad se
calcula en el NAS con una lista integrada (GeoNames), así que sus ubicaciones se quedan en casa.

¿Quiere también copia del móvil, álbumes compartidos y recuerdos? La app **Immich** del Centro de paquetes hace todo eso.


## Git Server

Guarde repositorios Git en el NAS y haga push y pull por SSH (un administrador abre **Git Server** desde el menú
principal).

- Marque los usuarios que pueden usarlo. Pueden hacer push y pull, y usar SFTP mientras esté activado; no pueden
  abrir un terminal ni ejecutar nada más. Los administradores siempre pueden usar git con sus propias cuentas.
- **Nuevo repositorio** crea un repositorio vacío en una carpeta compartida; los permisos de la carpeta deciden
  quién puede leerlo y escribirlo.
- Clónelo: `git clone ssh://alice@nas/volume1/projects/website.git`
- Los hooks del servidor no se ejecutan (si no, cualquiera que pueda escribir en un repositorio podría dejar un
  programa que se ejecute como la siguiente persona que haga push).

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

## Servidor de correo

Correo en su propio dominio para los usuarios del NAS (menú principal > **Servidor de correo**, administradores):
buzones `<user>@<domain>`, webmail, calendarios y contactos compartidos y ActiveSync para teléfonos. Postfix,
Dovecot y SOGo de Debian, configurados aquí.

1. **Instalar** y luego **Ajustes**: el dominio de correo (p. ej. `example.com`), el nombre del servidor (p. ej.
   `mail.example.com`; el certificado del NAS debe cubrirlo), el volumen de los buzones y quién recibe uno.
2. **Registros DNS**: añada los registros A, MX, SPF, DKIM y DMARC que se muestran en el proveedor DNS de su dominio
   y pida a su proveedor de internet DNS inverso (PTR) para su dirección pública. Redirija el puerto 25 (recepción) y
   465/587/993 (aplicaciones) al NAS y permita *Servidor de correo* en el cortafuegos.
3. **Activar** y luego *Enviar un mensaje de prueba* a una dirección externa: «DKIM: pass» y «SPF: pass» en sus
   detalles indican que todo está bien.

- **Contraseñas:** todos inician sesión con su usuario y contraseña del NAS, en el webmail y en las aplicaciones.
- **Mi correo** (menú principal, para quien tenga buzón): su dirección y alias, un botón de webmail, los ajustes
  para aplicaciones de correo y un archivo de configuración que añade correo, calendarios y contactos a un iPhone,
  iPad o Mac. Fuera de la oficina, reenvío y filtros: en el webmail, *Preferencias > Correo*.
- **Webmail, calendarios, contactos:** `https://<NAS>/SOGo` (lo sirve Web Station). Teléfonos: añada una cuenta de
  *Exchange* con el nombre del NAS. Aplicaciones de calendario/contactos: `https://<NAS>/SOGo/dav/<user>/`.
- **Aplicaciones de correo:** IMAP puerto 993 (SSL), envío 587 (STARTTLS) o 465 (SSL), con el usuario y la
  contraseña del NAS.
- **¿No puede enviar por el puerto 25?** Muchas conexiones domésticas lo bloquean: configure un relé en Ajustes (el
  servidor SMTP de su proveedor o un servicio como SMTP2GO, Mailgun o Amazon SES).
- **Los alias** (p. ej. `info@`) entregan a una o más personas. Nadie puede enviar con la dirección de otro.
- **Importar correo** trae buzones de otro servidor por IMAP (proveedor de hosting, Gmail o Microsoft 365 con una
  contraseña de aplicación, un Synology con MailPlus): todas las carpetas, estado leído/marcado y fechas. Volver a
  ejecutarlo solo trae el correo nuevo: importe una vez y otra justo antes de cambiar el registro MX. El otro servidor
  necesita un certificado válido; las contraseñas solo se guardan mientras dura la importación.
- Los buzones se guardan en `@mail` en el volumen elegido (no es una carpeta compartida); sus instantáneas los
  incluyen.
- Las cuentas de dominio (Active Directory) pueden usar IMAP y las aplicaciones; el webmail es por ahora para usuarios
  locales del NAS.
- **Spam y virus:** Rspamd revisa el correo entrante. El spam probable va a la carpeta *Junk* de la persona, el spam
  seguro se rechaza; elija el rigor en **Spam y virus**, y opcionalmente greylisting. Mover un mensaje a *Junk* (o
  sacarlo) enseña al filtro. El análisis de virus de los adjuntos necesita ClamAV (*Instalar ClamAV*, alrededor de
  1 GB de RAM). Un Mail Server instalado antes de 1.21.3 muestra primero *Instalar filtro de spam*.
