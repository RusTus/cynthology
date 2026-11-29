# Updates and going back

## Updating

**Control Panel > Update & Restore**: shows the installed version and whether a newer one exists, with what changed.
**Update now** installs it; the web interface restarts and you sign in again after a minute.

- Turn on **automatic updates**: daily or weekly, at a time when nobody uses the NAS (it waits while a backup,
  rebuild or scan is running). Tick *also Debian's package updates* to keep the operating system underneath current
  too - recommended; Security Advisor warns when Debian security updates are waiting.
- Every update is **signed**; the NAS refuses one that isn't.

Your files and settings are kept. Apps from Package Center are updated separately: Package Center > Installed > **Update all**,
or every night by themselves if you turn on **Auto-update** in Package Center > Settings.

## If an update goes wrong

Before every update, the NAS saves a **rollback point** of the system (not your files).

- **Automatically**: if the web interface doesn't come back after an update, the NAS goes back to the rollback point
  by itself and tells you.
- **By hand**: Control Panel > Update & Restore > **Go back to an earlier version**. Or, if you can't reach the web
  interface, at the NAS's console: `sudo /usr/lib/cynthology/rollback list`, then
  `sudo /usr/lib/cynthology/rollback restore <point>`.

The two most recent rollback points are kept.
