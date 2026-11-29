# Lista de seguridad

Empiece por **Panel de control > Asesor de seguridad**: comprueba una veintena de cosas y ofrece un botón **Corregir** para la mayoría.
Se ejecuta a diario y le informa de los hallazgos nuevos.

## Cuentas

- **Verificación en dos pasos** para cada administrador: Personal > Seguridad > Verificación en dos pasos (cualquier aplicación de autenticación).
- Aún mejor: **llaves de acceso / llaves de seguridad** (Face ID, Windows Hello, una YubiKey) - Personal > Seguridad.
- Una cuenta por persona; no comparta la cuenta de administrador. Dé derechos de administrador solo a quien los necesite.
- Las aplicaciones y los dispositivos (teléfonos, app Nextcloud, calendarios) usan **contraseñas de aplicación**: revoque la de un dispositivo perdido.

## Acceso desde fuera

- Prefiera el **VPN Server** (Panel de control) a abrir puertos en su router. Una VPN expone un servicio pequeño y bien probado;
  la redirección de puertos expone la interfaz web a todos los escáneres de Internet.
- Sin dirección pública de su proveedor, o prefiere no tocar el router: **Tailscale** (Panel de control > Acceso
  externo). Instale la app de Tailscale en su teléfono y su portátil; llegan al NAS desde cualquier lugar y no se
  abre nada en el router.
- Si redirige puertos: solo el 5001 (HTTPS), nunca el 5000, el 22 (SSH) ni el 445 (SMB). Use un certificado de confianza
  (Panel de control > Seguridad > Let's Encrypt) y un nombre DDNS (Panel de control > Acceso externo).
- **Firewall** (Panel de control): limite los servicios a su red doméstica; su **Bloqueo automático** bloquea direcciones tras
  varios inicios de sesión fallidos.
- **Privilegios de aplicaciones**: limite las aplicaciones a determinados usuarios, o a su red doméstica.

## Ransomware

- **Instantáneas inmutables** para las carpetas importantes: nada puede eliminarlas antes de que caduquen.
- Una copia de seguridad en la **Bóveda de copias** de otro Cynthology (de solo anexar) o en una unidad USB que desconecte después.
- **Antivirus** (Menú principal) analiza las carpetas compartidas de forma programada.

## Carpetas compartidas cifradas

Panel de control > Carpetas compartidas: cree una carpeta cifrada, o elija **Cifrar…** en una existente (los
archivos se copian a un almacenamiento cifrado; mientras tanto la carpeta no está disponible, y sus instantáneas se
eliminan porque contienen los archivos sin cifrar). Guarde la clave de recuperación en un lugar seguro: sin ella ni
la contraseña nadie puede leer los archivos. Si elige desbloquear al iniciar, la clave se guarda en el NAS: eso
protege frente al robo de un disco, no del NAS entero.

Para mantener una carpeta fuera de la vista: Permisos > **Ocultar esta carpeta compartida en «Mis sitios de red»**
(sigue abriéndose en `\\NAS\name` para quien tenga permiso) y **Ocultar subcarpetas y archivos a los usuarios
sin permiso**.

## Manténgalo al día

Active las actualizaciones automáticas, también las de Debian (Panel de control > Actualizar y restaurar). Quite las aplicaciones y los contenedores que ya no use.
