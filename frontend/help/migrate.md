# Moving from a Synology

The **Migration Assistant** (Main menu) brings shared folders, users, groups and home folders over from a Synology
(or another NAS). It only reads from the old NAS - nothing there is changed - so you can keep using it until
everything has arrived.

## Before you start

On the Synology:

1. **Control Panel > Terminal & SNMP > Enable SSH service** (you can turn it off again afterwards).
2. Use an account in the **administrators** group.
3. If the copy later reports files it couldn't read: **Control Panel > File Services > rsync > Enable rsync service**.

On Cynthology: create the storage pool first, and turn on the **user home service** (Control Panel > Users &
Groups) if home folders should come along.

## Step by step

1. **Connect**: the Synology's address, SSH port (22), the administrator's user name and password.
2. **Check the fingerprint**: the assistant shows the Synology's SSH key fingerprint. To be sure you're talking to
   your own NAS (and nobody in between), sign in once with SSH from a computer you trust - `ssh admin@<synology>`
   shows the same fingerprint the first time. Continue only if it matches.
3. **Choose** the shared folders (you can rename them), the users and groups, and whether home folders come too.
   For each folder, choose who may use it here:
   - *Every user may read and write*,
   - *Administrators only* (set the permissions later), or
   - *As on the old NAS* - press **Read permissions from DSM** first; it signs in to DSM (port 5001) the same way,
     after you've confirmed DSM's certificate fingerprint (your browser shows it in the padlock when you open DSM).
4. **Start**. Users and folders are created right away; the copy runs in the background - you can close the window.
   **New passwords**: passwords can't be carried over (DSM only stores them scrambled), so every new user gets a
   new password, shown once. Download the list and hand them out; everyone can change theirs in Personal.

## Switching over

1. While everyone keeps working on the old NAS, let the first copy finish (it can take hours for many terabytes).
2. When you're ready to switch: ask everyone to stop using the old NAS, then press **Copy what changed**. Only new
   and changed files are copied, so this is quick. Tick *Also delete here what was deleted on the old NAS* if
   things were tidied up meanwhile.
3. Point computers, phones and backups at the new NAS. Keep the old one untouched for a few weeks, just in case.

## What comes over, and what doesn't

| Comes over | Doesn't |
|---|---|
| Files and folders, dates, owners (by user name) | Passwords (new ones are made) |
| Users with their full names, groups and members | Synology apps' own databases (Photos albums, Drive history, Calendar) - export those in DSM first |
| Home folders | Snapshots and the recycle bin's content |
| Permissions (optional, via DSM) | Synology metadata folders (`@eaDir`, `#recycle`) and setuid bits, on purpose |

Synology Calendar: export each calendar as .ics in DSM and import it in Calendar here. Synology Photos albums: the
photos come with their folders; albums have to be made again.

## Another way: moving the drives themselves

Instead of copying over the network, the Synology's drives can be put into the Cynthology box and their volume
used as it is (SHR, SHR-2, RAID or Basic). This works for **ext4** volumes. DSM's **Btrfs** volumes carry DSM's own
extensions that current Linux refuses to open (the NAS says so, and changes nothing) - bring those over with the
Migration Assistant instead.

1. **In DSM first:** remove any SSD cache (*Storage Manager > SSD Cache > Remove*). A read-write cache holds data
   that isn't on the hard drives yet - without it the volume can be damaged. Make sure you have a backup.
2. Shut the Synology down, move all of its drives, start Cynthology.
3. *Storage Manager > Overview* shows **Synology volume found**. *Look inside (read-only)* opens it without changing
   anything on the drives and lists its folders.
4. Tick the folders that should become shared folders and choose *Take over* (type TAKE OVER). The volume becomes
   /volumeN here. DSM's own folders (@eaDir, #recycle ...) stay as they are.

Afterwards: DSM's permissions don't come over - the shared folders start as admins-only (set in the background),
then give users access under *Control Panel > Shared Folders*. Users themselves come over with the Migration
Assistant or are created again. The drives won't work in the Synology as they were. Adding or replacing drives in
such a volume isn't supported yet; RAID repairs, scrubs and snapshots work. DSM's encrypted shared folders and
volume encryption can't be opened yet.
