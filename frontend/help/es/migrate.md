# Cambiar desde un Synology

El **Asistente de migración** (Menú principal) trae carpetas compartidas, usuarios, grupos y carpetas personales desde un Synology
(u otro NAS). Solo lee del NAS antiguo - allí no se cambia nada -, así que puede seguir usándolo hasta
que todo haya llegado.

## Antes de empezar

En el Synology:

1. **Panel de control > Terminal y SNMP > Habilitar servicio SSH** (después puede volver a desactivarlo).
2. Use una cuenta del grupo **administrators**.
3. Si más tarde la copia informa de archivos que no pudo leer: **Panel de control > Servicios de archivos > rsync > Enable rsync service**.

En Cynthology: cree primero el grupo de almacenamiento y active el servicio **Carpeta personal** (Panel de control > Usuarios y
grupos) si también deben venir las carpetas personales.

## Paso a paso

1. **Conectar**: la dirección del Synology, el puerto SSH (22), el nombre de usuario y la contraseña del administrador.
2. **Comprobar la huella digital**: el asistente muestra la huella digital de la clave SSH del Synology. Para asegurarse de que habla con
   su propio NAS (y de que nadie se interpone), inicie sesión una vez por SSH desde un equipo de confianza: `ssh admin@<synology>`
   muestra la misma huella digital la primera vez. Continúe solo si coincide.
3. **Elegir** las carpetas compartidas (puede cambiarles el nombre), los usuarios y grupos, y si también vienen las carpetas personales.
   Para cada carpeta, elija quién puede usarla aquí:
   - *Todos los usuarios pueden leer y escribir*,
   - *Solo administradores* (ajustar los permisos después), o
   - *Como en el NAS antiguo*: pulse antes **Leer permisos de DSM**; inicia sesión en DSM (puerto 5001) de la misma manera,
     después de que haya confirmado la huella digital del certificado de DSM (su navegador la muestra en el candado al abrir DSM).
4. **Iniciar**. Los usuarios y las carpetas se crean enseguida; la copia se ejecuta en segundo plano: puede cerrar la ventana.
   **Contraseñas nuevas**: las contraseñas no se pueden traspasar (DSM solo las guarda cifradas), así que cada usuario nuevo recibe una
   contraseña nueva, que se muestra una sola vez. Descargue la lista y repártalas; cada persona puede cambiar la suya en Personal.

## El cambio

1. Mientras todos siguen trabajando en el NAS antiguo, deje que termine la primera copia (puede tardar horas con muchos terabytes).
2. Cuando esté listo para cambiar: pida a todos que dejen de usar el NAS antiguo y pulse **Copiar lo que cambió**. Solo se copian los archivos nuevos
   y modificados, así que es rápido. Marque *Eliminar también aquí lo que se eliminó en el NAS antiguo* si
   se ha hecho limpieza mientras tanto.
3. Apunte los equipos, teléfonos y copias de seguridad al NAS nuevo. Deje el antiguo intacto unas semanas, por si acaso.

## Qué se traspasa y qué no

| Se traspasa | No se traspasa |
|---|---|
| Archivos y carpetas, fechas, propietarios (por nombre de usuario) | Contraseñas (se crean nuevas) |
| Usuarios con su nombre completo, grupos y miembros | Las bases de datos propias de las apps de Synology (álbumes de Photos, historial de Drive, Calendar): expórtelas antes en DSM |
| Carpetas personales | Las instantáneas y el contenido de la papelera |
| Permisos (opcional, mediante DSM) | Las carpetas de metadatos de Synology (`@eaDir`, `#recycle`) y los bits setuid, a propósito |

Synology Calendar: exporte cada calendario como .ics en DSM e impórtelo aquí en Calendario. Álbumes de Synology Photos: las
fotos llegan con sus carpetas; los álbumes hay que volver a crearlos.
