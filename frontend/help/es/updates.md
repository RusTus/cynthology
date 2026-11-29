# Actualizaciones y vuelta atrás

## Actualizar

**Panel de control > Actualizar y restaurar**: muestra la versión instalada y si hay una más reciente, con lo que ha cambiado.
**Actualizar ahora** la instala; la interfaz web se reinicia y vuelve a iniciar sesión al cabo de un minuto.

- Active las **actualizaciones automáticas**: diarias o semanales, a una hora en que nadie use el NAS (espera mientras se ejecuta una copia de seguridad,
  una reconstrucción o un análisis). Marque *Instalar también las actualizaciones de Debian* para mantener al día también el sistema operativo
  de debajo; es lo recomendado, y el Asesor de seguridad avisa cuando hay actualizaciones de seguridad de Debian pendientes.
- Cada actualización está **firmada**; el NAS rechaza las que no lo están.

Sus archivos y ajustes se conservan. Las aplicaciones del Centro de paquetes se actualizan por separado: Centro de paquetes > Instalado > **Actualizar todo**,
o cada noche por sí solas si activa la **Actualización automática** en Centro de paquetes > Ajustes.

## Si una actualización sale mal

Antes de cada actualización, el NAS guarda un **punto de reversión** del sistema (no de sus archivos).

- **Automáticamente**: si la interfaz web no vuelve después de una actualización, el NAS vuelve al punto de reversión
  por sí solo y se lo comunica.
- **A mano**: Panel de control > Actualizar y restaurar > **Volver a una versión anterior**. O, si no puede acceder a la interfaz
  web, en la consola del NAS: `sudo /usr/lib/cynthology/rollback list` y luego
  `sudo /usr/lib/cynthology/rollback restore <point>`.

Se conservan los dos puntos de reversión más recientes.
