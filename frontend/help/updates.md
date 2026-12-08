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

## Update channel: stable or a development branch

**Stable releases** are the default, and recommended: every release is signed with the Cairnstone release key, and
the signature is checked before anything is installed.

For testing, an administrator can follow a **development branch** of the RusTus/cynthology repository instead
(Control Panel > Update & Restore > *Update channel*). The list of branches comes live from GitHub.

- Development builds are **experimental and not signed**. They are downloaded over HTTPS straight from GitHub and
  checked to be the exact commit shown - nothing more vouches for them. The Update page marks them clearly.
- Updates on a branch are found by **commit**: a new commit on the branch is an update, even when the version number
  is the same. The installed build shows its branch and commit (e.g. `1.6.0-dev.6a2b93a`).
- The chosen channel is kept across updates, rollbacks and restarts. Nothing is installed until you press
  *Install development build* (or run `sudo cairnstone update`).
- Switching keeps your settings, packages, storage pools and data. A rollback point is saved before each update,
  and a build that doesn't start is undone by itself, as with releases.
- Back to stable: choose *Stable releases* and press Update.
- Automatic updates only ever install signed releases: while you follow a branch they pause, and you install
  development builds yourself.

On the command line:

```
cairnstone channel                      # what's installed, the channel, and whether there's an update
cairnstone channel branches             # the branches on GitHub
sudo cairnstone channel branch main     # follow a development branch
sudo cairnstone channel stable          # back to stable signed releases
sudo cairnstone update                  # install the newest build of the channel
```

A branch made before update channels existed doesn't show the channel choice in its Update page. The commands
above still work there (`sudo cynthology-channel stable` and `sudo cynthology-channel update` too), so the way back
to stable is always open.
