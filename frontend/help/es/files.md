# Sus archivos en todas partes

## En el navegador: File Station

Cargue archivos arrastrándolos a la ventana, descárguelos (varios elementos llegan como un único .zip), cópielos, muévalos, cámbieles el nombre,
comprímalos y extráigalos. Haga doble clic en una foto, un vídeo, un PDF o un archivo de texto para verlo. Haga clic con el botón derecho (o mantenga pulsado en un
teléfono) para todo lo demás, incluidos **Versiones anteriores** y **Compartir enlace**.

## Documentos de Office

Haga doble clic en un archivo de Word, Excel o PowerPoint (u OpenDocument) para editarlo en una nueva pestaña
del navegador, varias personas a la vez. Los cambios se guardan en la carpeta compartida cuando el último lo
cierra. Si alguien cambió el archivo de otra forma mientras tanto, su versión se guarda al lado como copia. Los
formatos antiguos (.doc, .xls, .ppt) y las carpetas de solo lectura se abren en solo lectura. Un administrador
lo activa una vez: File Station > Ajustes > **Documentos de Office…** (instala ONLYOFFICE Docs; el editor usa
el puerto 5002).

## En Windows

Explorador de archivos > barra de direcciones: `\\<your-nas>` (o `\\192.168.1.20`). Inicie sesión con su nombre de usuario y contraseña del NAS
y marque "Recordar mis credenciales". Para tener una carpeta como letra de unidad: clic derecho sobre ella > **Conectar a unidad de red**.

## En un Mac

Finder > Ir > Conectarse al servidor (⌘K): `smb://<your-nas>`. El NAS también aparece en **Red** en la barra lateral
del Finder. Para **Time Machine**, un administrador lo activa en Panel de control > Servicios de archivos; después el NAS aparece
en Ajustes del Sistema > General > Time Machine.

## En Linux

Gestor de archivos: `smb://<your-nas>/` - o NFS, SFTP y rsync (Panel de control > Servicios de archivos).

## En teléfonos y tabletas

Instale la app gratuita **Nextcloud** (iPhone, Android) y use `https://<your-nas>:5001` como dirección del servidor.
Inicia sesión en el navegador; luego la app recibe su propia **contraseña de aplicación** (puede revocarla en Personal > Seguridad).
La app puede **cargar automáticamente el carrete de la cámara**: elija su carpeta `home/Photos` y las imágenes aparecerán
en Fotos.

La app de escritorio de Nextcloud (Windows, Mac, Linux) funciona igual y mantiene una carpeta sincronizada.

Otras opciones: WebDAV (cualquier app WebDAV, puertos 5005/5006) y la propia interfaz web, que funciona en teléfonos.

## Desde fuera de casa

La forma más segura es el **VPN Server** (Panel de control): añada un dispositivo, escanee su código QR con la app WireGuard y
su teléfono o portátil estará "en casa" dondequiera que esté. Redirigir puertos del router al NAS también funciona, pero entonces
el NAS queda expuesto a todo Internet: consulte la [Lista de seguridad](security.md).

## Enlaces compartidos

File Station > clic derecho > **Compartir enlace**: un enlace para personas sin cuenta. Opcional: contraseña, fecha de caducidad,
número máximo de descargas. Todos sus enlaces: File Station > Enlaces compartidos.
Un administrador puede ver y revocar cualquier enlace.

## ¿Ha eliminado algo por error?

1. **Papelera**: la carpeta `#recycle` de la carpeta compartida (se muestra en File Station cuando la papelera está activada). Vuelva a mover el archivo.
2. **Versiones anteriores**: clic derecho en el archivo o la carpeta > Versiones anteriores - cada instantánea y copia de seguridad que lo contiene,
   con un botón Restaurar (se restaura junto al archivo actual, nunca encima).
3. Los usuarios de Windows también pueden usar **Propiedades > Versiones anteriores** en los archivos del NAS.

Las instantáneas solo existen si están activadas para esa carpeta: consulte [Mantener sus datos a salvo](backup.md).
