# Plan: Cynthology becomes Cairnstone

Status: **stages 1 and 2 done** (1.21.66: everything you see; 1.21.67: the system underneath). Stage 3 (the other two
projects) and stage 4 (repository, website, download file names) are next.

The family:

| Today | New name |
|---|---|
| Cynthology (this NAS project) | **Cairnstone NAS** |
| Cynthology Web Filter | **Cairnstone Web Filter** |
| Centura (web hosting) | **Cairnstone Web Hosting** |

Why Cairnstone: a cairn is a stack of stones that marks the way and stays put. That matches the logo and the
"Your data. Your hardware." line, and it moves the name away from "Synology". When we checked in December 2026,
no storage, NAS, web filter or hosting product used the name. cairnstone.org and cairnstone.io showed no website,
but cairnstone.com and .net are in use. Before stage 4, register a domain and check the trademark registers
(USPTO, EUIPO).

## Why it's done in stages

The old name is in 429 files (about 2,060 lines). Most of those are display text, but some are names that
installed systems and existing data rely on. Renaming those carelessly would lose data or break updates:

| Kind | Examples | What to do |
|---|---|---|
| Display text | window titles, sign-in page, help guide, translations, README, website | Rename (stage 1) |
| Command | `cynthology update`, `cynthology-…` helper scripts | New `cairnstone` command; old one stays as an alias (stage 1) |
| Network identity | User-Agent strings, `X-Cynthology-Signature` webhook header | Rename; also send the old header for one major version so receivers keep working (stage 1) |
| Program and system files | `/opt/cynthology`, `/usr/lib/cynthology`, `/etc/cynthology`, `/var/lib/cynthology`, 46 `cynthology-*.service`/`.timer` units, udev, sshd and journald drop-ins | Move with an automatic migration (stage 2) |
| Unix groups | `cynthology-admin` (used in Samba/NFS/WebDAV permissions and share settings) | `groupmod -n` keeps the same group ID; rewrite the share configs that name it (stage 2) |
| Markers on the data volumes | `/volumeN/@cynthology/config` (configuration backups), `.cynthology-work`, `.cynthology-app.json`, `Cynthology-Backup` folders on USB backup drives | **Leave as they are.** New code reads the old and the new name, and writes the new name only for new things. Existing backups, pools moved from another NAS, and drives in a drawer must keep working. |
| Log and Kibana fields | `cynthology.type` in forwarded logs and in the Kibana dashboards | Keep the field (or send both) so saved searches don't break; new dashboards use the new name |
| Repository and downloads | `RusTus/cynthology`, `get.sh` URL, release files `cynthology-install.tar.gz` / `cynthology-amd64.iso`, update channel | Stage 4. GitHub redirects the old repo URL; the updater accepts both file names for a while |
| Release signing key | its comment says "Cynthology" | The key stays the same (the comment isn't checked). No new key, so updates stay verified |

## Stage 1: what people see (one release)

- Interface, sign-in page, wallpaper text, wall display, emails and notifications, Assistant prompts: "Cairnstone".
- Help guide (all 5 languages) and translations. The translation keys are English text, so rename keys and values together; `tools/i18n/build.py` must still report 0 missing.
- README, INSTALL, TESTING, SIGNING docs.
- `cairnstone` command; `cynthology` stays as an alias.
- User-Agent strings; webhook header sent as both `X-Cairnstone-Signature` and `X-Cynthology-Signature`.
- Python package, file paths and the repository: **unchanged** in this stage.
- Check: full test suite, End-to-end, screenshots in all 5 languages.

## Stage 2: the system underneath (one release, with migration)

- Python package `cynthology` → `cairnstone`, at `/opt/cairnstone`.
- `/etc`, `/var/lib`, `/usr/lib`: move to the `cairnstone` names, and leave a symlink at each old path for a while.
- systemd units are renamed. The update stops and disables the old units, enables the new ones, and runs `daemon-reload` once.
- The update must not stop itself halfway. It runs from its own transient unit (`cyn-task-…`), not inside `cynthology-ui`.
- Group `cynthology-admin` → `cairnstone-admin` via `groupmod -n` (the group ID is unchanged), and every share config that names it is rewritten.
- Before migrating: the usual pre-update system snapshot. Rollback brings back both the old paths and the old units.
- Check: the CI **upgrade test** (previous release → this one) must pass on a system with shares, users, a backup task, an app, a VM and a schedule. Then FAGIN gets it through a normal update.

### What stage 2 did (1.21.67)

The update runs `rootfs/usr/lib/cairnstone/rename-migrate` on a system installed under the old name:

- old services are stopped (the storage-pool unit without its stop command, so pools are never released;
  jobs that are running finish), renamed together with their "enabled" links, and started under the new name
- `/var/lib/cynthology`, `-releases`, `-rollback`, `/etc/cynthology`, `/etc/cynthology-release`, `-build.json`
  are moved (same file system: nothing copied); a link stays at each old path, as it does for `/opt`, `/usr/lib`,
  `/usr/share` and the `cynthology` command
- files the NAS wrote under the old name (nginx sites, drop-ins, apt sources, udev rules, sudoers, scheduled tasks)
  are renamed and the old paths, unit names, module names and group name inside them rewritten
- `groupmod -n cynthology-admin cairnstone-admin` (same group ID); shares, config backups and pools from before
  name `@cynthology-admin` and are read as `@cairnstone-admin`
- going back to a release from before (rollback, or an older version by hand) runs it in reverse first

Kept on purpose (other systems or existing data know these names): the markers on the data volumes,
`iqn.2000-01.org.cynthology` (iSCSI initiators), `cynthology@pbs` (Proxmox), the Let's Encrypt certificate name,
the firewall/nftables table names, the encrypted-VMware-backup key labels, the VM metadata namespace,
the log fields `cynthology.*` and the Kibana index `cynthology-*`, the names on PCs set up by Active Backup,
the signature's trusted comment, and (until stage 4) the repository and release file names.

## Stage 3: the other two projects

- Web Filter: rename in its own session/repo, following the same pattern (display text first, then system files with a migration).
- Centura → Cairnstone Web Hosting: same.
- One shared logo and wordmark, used by all three.

## Stage 4: repository, website, downloads

- Rename the GitHub repo (`RusTus/cynthology` → `RusTus/cairnstone`); GitHub redirects the old URLs, so installed NASes keep updating.
- Website: `cynthology.github.io` → `cairnstone.github.io` (or a registered domain), with a redirect page left at the old address.
- Release files become `cairnstone-install.tar.gz` and `cairnstone-amd64.iso`. For a few releases, `get.sh` and the updater also accept the old file names.
- After a few releases: remove the old aliases, symlinks and the second webhook header (listed in the release notes).

## Done when

- A fresh install says Cairnstone everywhere and has no `cynthology` path, unit or group, except the on-volume markers kept on purpose.
- FAGIN, updated in place, kept every share, user, backup, app, VM, schedule, snapshot and setting, and its updates still verify.
