# Cuando falla una unidad

Las unidades se desgastan: cada pocos años, alguna fallará. Con SHR, RAID 1, 5, 6 o 10, el NAS sigue funcionando cuando falla una unidad
(SHR-2 / RAID 6: dos unidades). Lo importante es sustituirla pronto.

## Qué verá

- Una **notificación** (si está configurada en Panel de control > Notificaciones) y **Estado del sistema**, en el escritorio, pasa a rojo.
- **Administrador de almacenamiento**: el grupo aparece como **degraded**; la unidad se marca como **Falló** o falta. Las unidades que informan de
  problemas (sectores defectuosos, demasiada temperatura) se señalan en Unidades antes de fallar: sustitúyalas también.

No reinicie una y otra vez, no extraiga otras unidades. Si puede, asegúrese de que su copia de seguridad está al día.

## Sustituir la unidad

1. **Localice la unidad**: Administrador de almacenamiento > Unidades muestra el número de serie de cada unidad, que está impreso en su etiqueta. Anótelo.
2. Apague el NAS (Menú principal > Apagar), salvo que su caja admita intercambio en caliente, cambie la unidad por otra al menos igual de
   grande y vuelva a encender el NAS.
3. **Administrador de almacenamiento** > el grupo > **Reparar** > elija la unidad nueva. El grupo se reconstruye en segundo plano; puede
   seguir usándolo. Con unidades grandes tarda horas.

Si el grupo aparece como **not available** (han fallado más unidades de las que puede perder): deténgase, no cree nada nuevo en esas
unidades y restaure su copia de seguridad en unidades nuevas.

## Unidades más grandes

Sustituya las unidades una a una por otras más grandes: Administrador de almacenamiento > Unidades > **Sustituir** (la unidad nueva se copia mientras
el grupo sigue protegido). Con SHR, el espacio adicional se puede usar cuando hay suficientes unidades más grandes; p. ej., con dos
unidades, después de sustituir ambas. Luego use **Ampliar** en el grupo.

También puede añadir una unidad a un grupo, o cambiar de RAID 1 → RAID 5 → RAID 6, mientras está en uso.

## Comprobar las unidades

Administrador de almacenamiento > Unidades muestra el estado, la temperatura y las horas de uso. El NAS ejecuta con regularidad una **limpieza de datos**:
lee todo y lo comprueba con sus sumas de comprobación, de modo que los errores silenciosos se detectan antes de que necesite los datos. La
página del grupo muestra el último resultado, y allí puede iniciar una a mano.
