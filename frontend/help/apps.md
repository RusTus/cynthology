# Apps

Everything is in the **Main menu** (top left). Some apps install their software the first time you open them.

## Photos

A timeline of your photos and videos, grouped by month, with albums, favorites and a folder view.

- **Your own photos** are in the `Photos` folder of your home folder - only you see them (administrators don't
  either). Upload in the app, copy them with File Station or over the network, or let the Nextcloud app on your
  phone upload them automatically.
- **Shared photos**: an administrator picks shared folders for Photos (⚙ in the app; by default a folder named
  `photo`). Everyone sees the photos in the folders they may open.
- Click a photo for the full-screen viewer: arrow keys or swiping, ⓘ for date, camera and place, ♡ for favorites,
  ＋ to add it to an album.
- New photos show up within the hour - or press ⟳.

**People**: once an administrator turns on *Recognize faces* (⚙ in Photos), the faces in your photos are grouped by
person. Name someone, merge two groups that are the same person, take out wrong faces, or hide a person. It all runs
on the NAS (the first time it installs about 150 MB) - no photo or face is sent anywhere. The people in your own Photos
folder are yours alone; people in shared folders are named by administrators. Turning it off deletes every face and
name it found.

**Places**: photos with a location (most phones add one) are grouped by town and country. The town is looked up on
the NAS from a built-in list (GeoNames), so your locations stay at home.

Want phone backup, shared albums and memories too? The **Immich** app in Package Center does all that.


## Git Server

Keep Git repositories on the NAS and push and pull them over SSH (an administrator opens **Git Server** from the
main menu).

- Tick the users who may use it. They can push and pull, and use SFTP while it's on - they can't open a terminal
  or run anything else. Administrators can always use git with their own accounts.
- **New repository** makes an empty repository in a shared folder; the folder's permissions decide who may read
  and write it.
- Clone it: `git clone ssh://alice@nas/volume1/projects/website.git`
- Server-side hooks don't run (anyone who can write to a repository could otherwise plant a program that runs as
  the next person who pushes).

## Calendar & Contacts

Your calendars and address books, in the browser and synced to your devices. An administrator installs it once
(opening Calendar shows the button). Then **Connect your devices** in the app shows the address and makes an app
password for your phone:

- **iPhone / iPad**: Settings > Apps > Calendar (and Contacts) > Accounts > Add Account > Other > CalDAV (CardDAV).
- **Mac**: System Settings > Internet Accounts > Add Other Account > CalDAV / CardDAV, type Manual.
- **Android**: the free **DAVx⁵** app.
- **Thunderbird**: New Calendar > On the Network, and Add CardDAV Address Book.

Moving from Google or Outlook: export there as .ics / .vcf and use **Import** in the calendar's or address book's
settings (⋯).

## Universal Search

The magnifier at the top: finds files by name and by what's inside (text, PDF, Office documents) across the shared
folders. You only find what you may open. The index is updated every hour; an administrator chooses the folders
in its Settings.

## Download Station

Links (http, https, ftp), magnet links and .torrent files are downloaded straight into a shared folder you choose,
while your computer is off. Everyone sees only their own downloads.

## Media: Jellyfin

Package Center > **Jellyfin**: your films, series and music on TVs, phones and in the browser, with hardware
transcoding when the NAS's processor supports it.

## Package Center

- **Synology packages** from SynoCommunity (and other compatible sources) - installed and run without any Synology
  software.
- **Containers**: one-click apps like Immich, Nextcloud, Home Assistant, Vaultwarden, Paperless-ngx, Audiobookshelf, Pi-hole.
- **Synology alternatives**: open-source replacements for DSM's own apps in one place.

## Container Manager

Docker containers and compose projects, with their logs and settings. For apps that aren't in Package Center.

## Virtual Machine Manager

Run Windows, Linux and other systems in virtual machines, with their screen in the browser. Create a VM from an
installer image (.iso) in a shared folder, or import a disk from VMware, VirtualBox, Hyper-V or Proxmox. Take
snapshots before risky changes. The NAS's processor needs hardware virtualization (Intel VT-x / AMD-V, switched on
in the BIOS) for good speed.

## Surveillance

Record IP cameras (RTSP/HTTP streams) continuously into the `surveillance` shared folder, with a live picture and
playback, and old recordings removed after the days you choose.

## Active Backup for PCs

See [Keeping your data safe](backup.md).
