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
  web, en la consola del NAS: `sudo /usr/lib/cairnstone/rollback list` y luego
  `sudo /usr/lib/cairnstone/rollback restore <point>`.

Se conservan los dos puntos de reversión más recientes.

## Canal de actualización: estable o una rama de desarrollo

Las **versiones estables** son la opción predeterminada y recomendada: cada versión está firmada con la clave de
publicación de Cairnstone, y la firma se comprueba antes de instalar nada.

Para pruebas, un administrador puede seguir en su lugar una **rama de desarrollo** del repositorio RusTus/cynthology
(Panel de control > Actualización y restauración > *Canal de actualización*). La lista de ramas viene en directo de GitHub.

- Las compilaciones de desarrollo son **experimentales y no están firmadas**. Se descargan por HTTPS directamente de
  GitHub y se comprueba que son exactamente el commit mostrado; nada más las respalda. La página de actualización las
  marca claramente.
- En una rama, las actualizaciones se detectan por **commit**: un commit nuevo es una actualización, aunque el número de
  versión sea el mismo. La compilación instalada muestra su rama y su commit (p. ej. `1.6.0-dev.6a2b93a`).
- El canal elegido se conserva en actualizaciones, restauraciones y reinicios. No se instala nada hasta que pulse
  *Instalar compilación de desarrollo* (o ejecute `sudo cairnstone update`).
- Cambiar conserva ajustes, paquetes, grupos de almacenamiento y datos. Antes de cada actualización se guarda un punto de
  restauración, y una compilación que no arranca se deshace sola, como con las versiones.
- Volver a estable: elija *Versiones estables* y pulse Actualizar.
- Las actualizaciones automáticas solo instalan versiones firmadas: mientras sigue una rama quedan en pausa, y las
  compilaciones de desarrollo las instala usted.

En la línea de comandos:

```
cairnstone channel                      # what's installed, the channel, and whether there's an update
cairnstone channel branches             # the branches on GitHub
sudo cairnstone channel branch main     # follow a development branch
sudo cairnstone channel stable          # back to stable signed releases
sudo cairnstone update                  # install the newest build of the channel
```

Una rama creada antes de que existieran los canales no muestra la elección de canal en su página de actualización. Los
comandos de arriba funcionan igualmente (también `sudo cairnstone-channel stable` y `sudo cairnstone-channel update`),
así que la vuelta a estable siempre es posible.
