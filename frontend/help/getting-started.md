# Getting started

## 1. Install

Cynthology is installed on top of a plain Debian 13: first Debian, then one command. The detailed, screen-by-screen
instructions (also for VMware, Proxmox and VirtualBox) are in
[INSTALL.md](https://github.com/RusTus/cynthology/blob/main/INSTALL.md). In short:

1. Install Debian 13 (amd64, "netinst") on a small system disk. Leave the root password **empty** - your own user
   then becomes the administrator. Untick every desktop environment; tick only **SSH server** and **standard system utilities**.
2. Sign in to Debian and run:
   ```
   wget -qO- https://raw.githubusercontent.com/RusTus/cynthology/main/get.sh | sudo bash
   ```
3. When it's done it shows the address of the web interface, e.g. `https://192.168.1.20:5001`.

Your **data disks** stay untouched until you create a storage pool on them.

## 2. Sign in

Open the address in a browser. The NAS starts with its own certificate, so the browser warns once - accept it
(later you can get a free trusted certificate: Control Panel > Security > Let's Encrypt). Sign in with the Debian
user and password you created while installing.

The first time, a short **setup wizard** asks for the server name, time zone, HTTPS and the first storage pool.

## 3. Create a storage pool

**Storage Manager > Create**: choose the data drives and how they protect each other:

| Choice | Drives | Can lose | Notes |
|---|---|---|---|
| SHR (recommended) | 1 or more | 1 drive (from 2 drives) | Uses mixed drive sizes well; grows when you add or replace drives |
| SHR-2 | 4 or more | 2 drives | For many or large drives |
| RAID 1 / 5 / 6 / 10 | 2 / 3 / 4 / 4 | 1 / 1 / 2 / 1 per mirror | Classic layouts |
| Basic | 1 | 0 | No protection - only for scratch data |

The drives you choose are **erased**. Building the pool takes a moment; it's usable right away while it finishes
in the background ("optimizing").

## 4. Shared folders

**Control Panel > Shared Folders > Create**. A shared folder is what you see in File Station and as a network drive
on your computers. For each folder you choose:

- **Who may read and who may write** (users and groups). Administrators may always do everything.
- **Recycle bin**: deleted files go to `#recycle` in the folder first.
- **Size limit**, **encryption** (needs a password; **write down the recovery key**), NFS for Linux computers.

Snapshots and backups work per shared folder - so it helps to keep things that belong together (photos, documents,
the family's music) in their own folder.

## 5. Users and groups

**Control Panel > Users & Groups**: one account per person. Turn on the **user home service** there to give
everyone a private `home` folder (also where their Photos live).

- **Application Privileges** (Control Panel) decides who may use File Station, Download Station, Photos,
  Calendar & Contacts and the file services - also only from your own network if you like.
- Each person can change their password, turn on 2-step sign-in and passkeys in **Personal** (their name, top right).

## 6. Next

- Connect your computers and phones: [Your files everywhere](files.md).
- Set up a backup **today**: [Keeping your data safe](backup.md).
- Turn on notifications: Control Panel > Notifications (email, push via ntfy, Telegram, webhook, SMS).
