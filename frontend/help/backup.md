# Keeping your data safe

Think of three layers. Use all of them.

## 1. Snapshots - "undo" for the last days and weeks

**Snapshots** (Main menu): a read-only picture of a shared folder at a moment - taken in a second, using space only
for what changes later. Turn on a schedule per folder (every hour, day or week) and how many to keep - e.g. every hour, keep the last 72.

- Get a single file back: File Station > right-click > **Previous versions**, or browse a snapshot.
- Get a whole folder back as it was: Snapshots > the snapshot > **Restore**.
- **Immutable snapshots**: lock new snapshots for N days. Nothing can delete them before then - not a user, not an
  administrator's mistake, not ransomware with an administrator's password. Use this for important folders.

Snapshots live on the same drives as your data. They don't help if the NAS itself is lost.

## 2. Backups - a copy somewhere else

**Backup** (Main menu) > Create: choose shared folders and where to:

- a **USB drive** (plug it in; it shows up as a target),
- **another Cairnstone** (its Backup Vault - **append-only**, so a hacked NAS can't delete its own backups there),
- **another server** over SFTP, an **S3-compatible cloud** (Backblaze B2, Wasabi, AWS, MinIO) or a restic REST server.

Backups are encrypted, versioned and only send what changed. Set a schedule and how many versions to keep.
**Write down the backup password** - without it, nobody (including you) can restore.

Restoring: Backup > the task > **Versions** > browse and restore files or whole folders - into the folder or next
to it. You can also restore on another machine with the standard `restic` tool.

The classic rule: **3 copies, on 2 different kinds of storage, 1 of them in another place** (e.g. the NAS, a USB
drive at home, and the cloud or a NAS at a friend's).

**Cloud Sync** (Main menu) is something else: it mirrors folders with Google Drive, OneDrive, Dropbox and others.
A deletion is mirrored too - so it's not a backup.

## 3. Active Backup for PCs - your computers

**Active Backup** (Main menu) > Add a computer: download the setup script for Windows, Mac or Linux and run it on
the computer once. It then backs up daily (only what changed) to the NAS. The computer can't delete or change its
old backups, so ransomware on it can't take them along. Restore files from any version into a shared folder.

## 4. Microsoft 365 Backup - your organisation's mail and OneDrive

Backs up every user's **Exchange mail** and **OneDrive** from your Microsoft 365 tenant to a shared folder on the
NAS, incrementally (only what changed since the last run), on a schedule (main menu > **Microsoft 365 Backup**,
administrators).

- **Connect once:** register an app in the Microsoft Entra admin center with the application permissions
  `User.Read.All`, `Mail.Read`, `Files.Read.All`, `Calendars.Read`, `Contacts.Read` and `Sites.Read.All`, grant admin consent, create a client secret, and enter the tenant
  ID, client ID and secret under Settings. The page walks through it; *Test connection* checks every permission.
- **What you get:** `<shared folder>/Microsoft 365/<user>/Mail/<folder>/… .eml` (each message, readable by any mail app)
  and `…/<user>/OneDrive/…` (the files as they are). Open them in File Station or over the network.
- Choose a shared folder **only administrators can open** - the backups hold everyone's mail.
- Items deleted in Microsoft 365 are kept unless you turn that off. For earlier versions, turn on snapshots for the
  shared folder.
- The client secret expires (Microsoft lets you choose up to two years): note the date and enter a new one in time.
- Everything goes straight from Microsoft to your NAS; the secret is stored only on the NAS (and in your encrypted
  configuration backups).
- **Calendars, contacts, SharePoint** (on by default except SharePoint): add the application permissions
  `Calendars.Read`, `Contacts.Read` and, for SharePoint, `Sites.Read.All`. Each calendar becomes
  `…/<user>/Calendar/<calendar>.ics` and each contact folder `…/<user>/Contacts/<folder>.vcf` - import them into any
  calendar or address book (a `.json` file next to each keeps every detail). Document libraries go to
  `<shared folder>/Microsoft 365/SharePoint/<site>/<library>/`; limit them to some sites if you like.
- **People's own backups:** under Settings > *People's own backups*, let each person open **My Microsoft 365 Backup**
  (main menu) to browse and download their own mail, files, calendars and contacts - nobody else's, even though the
  shared folder stays closed to them. You decide who is who: list `NAS user = Microsoft 365 address`, or match by user
  name (the part of the address before the @). The email address people enter in their own profile is never used.
- **Restoring into Microsoft 365:** under Settings > *Restoring into Microsoft 365*, connect a second app registration
  with write permissions (Mail.ReadWrite, Files.ReadWrite.All, Calendars.ReadWrite, Contacts.ReadWrite) - the backup's
  own app stays read-only. Then **Restore…** next to a user puts mail, OneDrive files, calendars and contacts back into
  new folders named *Restored from NAS <date>*; nothing is overwritten, and calendar attendees aren't invited again.
  If you allow it, people can also restore their own backup into their own account from **My Microsoft 365 Backup**.

## 5. VMware Backup - virtual machines on ESXi and vCenter

Backs up VMs from VMware ESXi or vCenter to a shared folder on the NAS (main menu > **VMware Backup**,
administrators). Nothing is installed in the VMs or on the hosts.

- **Connect:** enter the address of your vCenter (or a standalone ESXi host) and an account allowed to take snapshots,
  read datastore files and, for restores, create VMs. ESXi's own certificate is self-signed: compare the fingerprint
  shown with the one on the host and confirm it once - from then on only that certificate is accepted.
- **How it works:** each VM gets a snapshot (application-consistent through VMware Tools when they run), its disks are
  read over the network, and the snapshot is removed again. Every backup is a complete copy, but pieces already on the
  NAS aren't stored again (and empty space not at all), so only changes take up room. With *Read only what changed*
  (VMware's changed block tracking) only the changed parts of the disks are read from the second backup on; once a
  month everything is read. Choose how many versions to keep
  per VM; a daily schedule runs at the hour you pick.
- **Backup jobs:** each job has its VMs, its days and time, and its keep rules - the last N backups plus one per day,
  week and month for as long as you choose (e.g. last 7, weekly 4, monthly 12). A VM is in one job. Under Settings,
  choose how many VMs are backed up at the same time.
- **Checks:** every Sunday the NAS reads every backed-up piece again and compares its checksum (*Check backups* runs it
  now), and names the VMs' versions with damaged or missing pieces. *Boot test* starts the newest backup of each VM with
  Instant Recovery, network disconnected, waits until it's up (VMware Tools answer), keeps a screenshot as proof, and
  removes it again - after every run of a job too, if you tick that in the job.
- **Restore:** *Restore* puts a version back on a datastore as a **new** VM next to the original, with a new identity and
  new network card addresses. Under *Versions* you can also download each file - a disk's `-flat.vmdk` is the raw
  disk image.
  It can also go **over the original VM** (which is powered off and kept, renamed …-before-restore-<date>; the restored
  VM gets its name and identity), or just **one disk**, restored to a datastore and attached to a VM you choose.
- **Instant recovery:** *Versions > Instant recovery* starts the VM straight from the backup in seconds: the NAS
  shares that version with the chosen ESXi host over NFS as a temporary datastore (the backup itself isn't changed),
  and the VM is registered and started there - network disconnected unless you choose otherwise. Then *Move to
  datastore* moves it to your own storage while it keeps running (vMotion of its storage, needs vCenter), or *Stop*
  removes it. If the NAS's firewall is on, allow NFS for the host.
- **Single files:** *Versions > Browse files* opens one of the VM's disks read-only in the *Files* tab - partitions,
  LVM inside the VM, ext2/3/4, XFS, NTFS, FAT and btrfs - to download files or whole folders. It closes when you're done
  or after 30 minutes without use.
- A VM's own snapshots are backed up as they are; a restore merges them into one disk, and thin disks come back thin.
- **Not yet:** vSAN and vVols datastores.
- Choose a shared folder **only administrators can open**: the backups hold the VMs' disks.
- **Offsite copy:** *Overview > Offsite copy > Set up an offsite copy* makes a Backup task (section 2) whose source is
  the VMware backup folder: to a USB drive, another NAS, a Backup Vault or S3 storage - encrypted with its own
  password, and after the first copy only new pieces are sent. It can run right after each VMware backup. If this NAS
  is lost, set up the same task on the new one and use *Bring back…* to copy a VM's version back (only the pieces
  that are missing); it's then in Backups as usual and kept at least 14 days.
- **Encryption:** *Settings > Encryption* encrypts the VM backups with a password (AES-256-GCM, pieces and
  manifests; backups already there are encrypted in the background). This NAS keeps the key, so backups run on their
  own; on another NAS - after a disaster, from an offsite copy - the password opens them (*Unlock*). Without it they
  can't be opened anywhere else: keep it outside this NAS. The configuration backup carries the key too.

## 6. Proxmox Backup Server - for Proxmox VE hosts

Proxmox VE hosts back up their VMs and containers to the NAS (main menu > **Proxmox Backup Server**, administrators):
incremental and deduplicated, restored from Proxmox (whole VMs, single files, or live). It's Proxmox's own
open-source Proxmox Backup Server, running in a container on the NAS, built from Proxmox's repository (its signing key
is checked); the backups are kept in a shared folder.

- **Set up:** Settings - choose a shared folder only administrators can open, then *Set up* (a few minutes).
- **Connect Proxmox VE:** *Make a token for a Proxmox VE host* shows what to enter under Datacenter > Storage > Add >
  Proxmox Backup Server (server, username, password, datastore, fingerprint). Then back up from Proxmox as usual.
- **Clean-up:** the keep rules prune old backups every day; garbage collection frees their space; the backups are
  verified every week.
- Proxmox Backup Server's own web interface (port 8007) is there for everything else - set a password for admin@pbs
  under Settings. Allow port 8007 in the firewall if it's on.

## The configuration backup

**Control Panel > Update & Restore > Configuration backup**: a file with your settings - users, groups, shared
folders and their permissions, apps' settings (not your files). Download one after bigger changes and keep it off
the NAS. If the system disk ever dies: install Cairnstone again on a new disk, import the storage pool, restore this
file - and everything is as before.

## If the system disk dies

Your data is on the data drives, not on the system disk. Install Debian and Cairnstone on a new system disk, then
**Storage Manager > Import** the existing pool (nothing is erased), and restore the configuration backup.
