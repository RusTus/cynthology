# Guía del usuario de Cairnstone

Cairnstone convierte un PC o una máquina virtual con Debian 13 en un NAS que se ve y funciona de forma muy parecida a un Synology:
carpetas compartidas, usuarios, copias de seguridad, fotos, calendarios, aplicaciones - en su navegador, en `https://<your-nas>:5001`.

Esta guía es para quienes configuran y usan el NAS. También está dentro del propio Cairnstone: **Menú principal > Ayuda**.

1. [Primeros pasos](getting-started.md) - instalación, inicio de sesión, el primer grupo de almacenamiento, carpetas compartidas y usuarios
2. [Sus archivos en todas partes](files.md) - File Station, Windows y Mac, teléfonos, enlaces compartidos, la papelera y las versiones anteriores
3. [Aplicaciones](apps.md) - Fotos, Calendario y contactos, Universal Search, Download Station, multimedia, Centro de paquetes, contenedores, máquinas virtuales, cámaras
4. [Cambiar desde un Synology](migrate.md) - el Asistente de migración, paso a paso
5. [Mantener sus datos a salvo](backup.md) - instantáneas, copias de seguridad, Active Backup for PCs, la copia de la configuración, restauración
6. [Cuando falla una unidad](drives.md) - qué verá, cómo sustituir una unidad, unidades más grandes
7. [Actualizaciones y vuelta atrás](updates.md) - actualizaciones, reversión automática, volver atrás a mano
8. [Lista de seguridad](security.md) - verificación en dos pasos, llaves de acceso, Asesor de seguridad, acceso desde fuera
9. [Solución de problemas](troubleshooting.md) - no encuentra el NAS, contraseña olvidada y otros problemas habituales

**Las tres reglas más importantes**

- **RAID no es una copia de seguridad.** Mantiene el NAS en marcha cuando falla una unidad; no sirve de nada si se eliminan archivos,
  si un ransomware los cifra o si roban o se quema el NAS. Guarde al menos una copia de seguridad en otro lugar (capítulo 5).
- **Configure las notificaciones** (Panel de control > Notificaciones) para enterarse de una unidad que falla el mismo día.
- **Anote** las claves de recuperación de las carpetas compartidas cifradas y las contraseñas de sus copias de seguridad, en un lugar que no sea el NAS.
