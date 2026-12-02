# Solución de problemas

## No encuentro el NAS en la red

- La dirección aparece en la consola (pantalla) del NAS después de arrancar, y en la lista de dispositivos de su router.
- Windows: `\\<name>` necesita tener activada la detección de redes; use en su lugar la dirección IP (`\\192.168.1.20`).
- Si cambia los ajustes de red y pierde la conexión: el NAS vuelve por sí solo a los ajustes anteriores
  si su navegador no puede volver a acceder a él en 180 segundos.

## El navegador avisa del certificado

El NAS usa su propio certificado hasta que obtenga uno de confianza: Panel de control > Seguridad (Let's Encrypt necesita un
nombre que apunte a su NAS desde Internet). Dentro de su red doméstica, aceptar el aviso
una vez no es ningún problema.

## He olvidado mi contraseña

- Otro administrador puede establecer una nueva: Panel de control > Usuarios y grupos.
- Si es el único administrador: en la consola del NAS (pantalla y teclado, o la consola de la VM), inicie sesión como
  cualquier usuario con derechos de sudo y ejecute `sudo passwd <your-user>` y `sudo smbpasswd <your-user>`.
- Si nadie puede iniciar sesión en la consola: reinicie, en el menú de arranque pulse **e**, añada `init=/bin/bash` al final de
  la línea que empieza por `linux`, pulse **Ctrl+X** y luego:
  ```
  mount -o remount,rw /
  passwd <your-user>
  exec /sbin/reboot -f
  ```

## He perdido el dispositivo de la verificación en dos pasos

Use uno de los códigos de respaldo que guardó al activarla. Si no, otro administrador puede pulsar
**Restablecer dos pasos** para su cuenta (Panel de control > Usuarios y grupos). Si es el único administrador, en la consola
del NAS:
```
sudo python3 -c "import json,sys; p='/var/lib/cynthology/2fa.json'; d=json.load(open(p)); d.pop(sys.argv[1], None); json.dump(d, open(p,'w'))" <your-user>
```

## Una carpeta compartida está "bloqueada"

Está cifrada y no se desbloqueó después de un reinicio: Panel de control > Carpetas compartidas > Desbloquear, con su contraseña o
su clave de recuperación. Elija allí *Desbloquear automáticamente al iniciar el NAS* si el NAS está en un lugar seguro.

## "El disco del sistema está lleno"

El disco de arranque contiene Debian, los ajustes y los registros y, hasta que los mueva, las imágenes y los contenedores de Docker.
Cuando se llena, dejan de funcionar las bases de datos, el antivirus y las actualizaciones. Cynthology avisa al 90 % y libera por sí solo lo que se puede
liberar sin riesgo (archivos de actualización descargados, registros antiguos). Casi siempre, la mayor parte del espacio es de Docker: **Administrador
de contenedores > Ajustes > Mover datos de Docker** copia las imágenes, los contenedores y sus datos a un grupo de almacenamiento (los contenedores
se pausan mientras se copian y luego vuelven a arrancar).

## Otra cosa

- **Log Center** (Menú principal): inicios de sesión, cambios en archivos, alertas y los registros propios del sistema.
- **Monitor de recursos**: qué está usando el procesador, la memoria, la red y los discos.
- **Centro de información** (Panel de control): versión, hardware, direcciones.
- Informe de problemas en <https://github.com/RusTus/cynthology/issues>: incluya la versión y lo que muestra Log Center.
