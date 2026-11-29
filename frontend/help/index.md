# Cynthology user guide

Cynthology turns a PC or virtual machine with Debian 13 into a NAS that looks and works much like a Synology:
shared folders, users, backups, photos, calendars, apps - in your browser at `https://<your-nas>:5001`.

This guide is for the people who set up and use the NAS. It's also inside Cynthology itself: **Main menu > Help**.

1. [Getting started](getting-started.md) - installing, signing in, the first storage pool, shared folders and users
2. [Your files everywhere](files.md) - File Station, Windows and Mac, phones, sharing links, the recycle bin and earlier versions
3. [Apps](apps.md) - Photos, Calendar & Contacts, Universal Search, Download Station, media, Package Center, containers, virtual machines, cameras
4. [Moving from a Synology](migrate.md) - the Migration Assistant, step by step
5. [Keeping your data safe](backup.md) - snapshots, backups, Active Backup for PCs, the configuration backup, restoring
6. [When a drive fails](drives.md) - what you'll see, replacing a drive, bigger drives
7. [Updates and going back](updates.md) - updates, automatic rollback, going back by hand
8. [Security checklist](security.md) - 2-step sign-in, passkeys, Security Advisor, access from outside
9. [Troubleshooting](troubleshooting.md) - can't find the NAS, forgotten password, and other common problems

**The three rules that matter most**

- **RAID is not a backup.** It keeps the NAS running when a drive fails; it doesn't help when files are deleted,
  encrypted by ransomware, or the NAS is stolen or burns. Keep at least one backup somewhere else (chapter 5).
- **Set up notifications** (Control Panel > Notifications) so you hear about a failing drive the day it happens.
- **Write down** the recovery keys of encrypted shared folders and your backups' passwords - somewhere other than the NAS.
