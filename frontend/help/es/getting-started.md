# Primeros pasos

## 1. Instalar

Cairnstone se instala sobre un Debian 13 normal: primero Debian, luego un comando. Las instrucciones detalladas, pantalla a pantalla
(también para VMware, Proxmox y VirtualBox), están en
[INSTALL.md](https://github.com/RusTus/cynthology/blob/main/INSTALL.md). En resumen:

1. Instale Debian 13 (amd64, "netinst") en un disco de sistema pequeño. Deje la contraseña de root **vacía**: así su propio usuario
   será el administrador. Desmarque todos los entornos de escritorio; marque solo **SSH server** y **standard system utilities**.
2. Inicie sesión en Debian y ejecute:
   ```
   wget -qO- https://raw.githubusercontent.com/RusTus/cynthology/main/get.sh | sudo bash
   ```
3. Al terminar, muestra la dirección de la interfaz web, p. ej. `https://192.168.1.20:5001`.

Sus **discos de datos** no se tocan hasta que cree un grupo de almacenamiento en ellos.

## 2. Iniciar sesión

Abra la dirección en un navegador. El NAS empieza con su propio certificado, así que el navegador avisa una vez: acéptelo
(más adelante puede obtener un certificado de confianza gratuito: Panel de control > Seguridad > Let's Encrypt). Inicie sesión con el usuario
y la contraseña de Debian que creó durante la instalación.

La primera vez, un breve **asistente de configuración** le pide el nombre del servidor, la zona horaria, HTTPS y el primer grupo de almacenamiento.

## 3. Crear un grupo de almacenamiento

**Administrador de almacenamiento > Crear**: elija las unidades de datos y cómo se protegen entre sí:

| Opción | Unidades | Puede perder | Notas |
|---|---|---|---|
| SHR (recomendado) | 1 o más | 1 unidad (a partir de 2 unidades) | Aprovecha bien unidades de distintos tamaños; crece al añadir o sustituir unidades |
| SHR-2 | 4 o más | 2 unidades | Para muchas unidades o unidades grandes |
| RAID 1 / 5 / 6 / 10 | 2 / 3 / 4 / 4 | 1 / 1 / 2 / 1 por espejo | Configuraciones clásicas |
| Básico | 1 | 0 | Sin protección: solo para datos temporales |

Las unidades que elija se **borran**. Crear el grupo tarda un momento; se puede usar enseguida mientras termina
en segundo plano ("optimizing").

## 4. Carpetas compartidas

**Panel de control > Carpetas compartidas > Crear**. Una carpeta compartida es lo que ve en File Station y como unidad de red
en sus equipos. Para cada carpeta elige:

- **Quién puede leer y quién puede escribir** (usuarios y grupos). Los administradores siempre pueden hacerlo todo.
- **Papelera**: los archivos eliminados van primero a `#recycle` dentro de la carpeta.
- **Límite de tamaño**, **cifrado** (necesita una contraseña; **anote la clave de recuperación**), NFS para equipos Linux.

Las instantáneas y las copias de seguridad funcionan por carpeta compartida, así que conviene guardar juntas las cosas que van juntas (fotos, documentos,
la música de la familia) en su propia carpeta.

## 5. Usuarios y grupos

**Panel de control > Usuarios y grupos**: una cuenta por persona. Active allí el servicio **Carpeta personal** para dar
a cada uno una carpeta `home` privada (donde también están sus Fotos).

- **Privilegios de aplicaciones** (Panel de control) decide quién puede usar File Station, Download Station, Fotos,
  Calendario y contactos y los servicios de archivos; si lo desea, también solo desde su propia red.
- Cada persona puede cambiar su contraseña y activar la verificación en dos pasos y las llaves de acceso en **Personal** (su nombre, arriba a la derecha).

## 6. Siguientes pasos

- Conecte sus equipos y teléfonos: [Sus archivos en todas partes](files.md).
- Configure una copia de seguridad **hoy**: [Mantener sus datos a salvo](backup.md).
- Active las notificaciones: Panel de control > Notificaciones (correo electrónico, push mediante ntfy, Telegram, webhook, SMS).
