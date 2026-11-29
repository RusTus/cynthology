# Your files everywhere

## In the browser: File Station

Upload by dragging files onto the window, download (several items come as one .zip), copy, move, rename,
compress and extract. Double-click a photo, video, PDF or text file to view it. Right-click (or long-press on a
phone) for everything else, including **Previous versions** and **Share**.

## Office documents

Double-click a Word, Excel or PowerPoint file (or OpenDocument) to edit it in a new browser tab - several people
can work on it at once, and the changes are saved into the shared folder when the last one closes it. If
someone changed the file in another way meanwhile, your version is saved next to it as a copy. Older formats
(.doc, .xls, .ppt) and folders you may only read open read-only. An administrator turns this on once: File
Station > Settings > **Office documents…** (it installs ONLYOFFICE Docs; the editor uses port 5002).

## On Windows

File Explorer > address bar: `\\<your-nas>` (or `\\192.168.1.20`). Sign in with your NAS user name and password,
tick "Remember my credentials". To keep a folder as a drive letter: right-click it > **Map network drive**.

## On a Mac

Finder > Go > Connect to Server (⌘K): `smb://<your-nas>`. The NAS also appears under **Network** in the Finder
sidebar. For **Time Machine**, an administrator turns it on in Control Panel > File Services; the NAS then shows up
in System Settings > General > Time Machine.

## On Linux

File manager: `smb://<your-nas>/` - or NFS, SFTP and rsync (Control Panel > File Services).

## On phones and tablets

Install the free **Nextcloud** app (iPhone, Android) and use `https://<your-nas>:5001` as the server address. You
sign in in the browser; the app then gets its own **app password** (you can revoke it in Personal > Security).
The app can **upload your camera roll automatically** - choose your `home/Photos` folder and the pictures appear
in Photos.

The Nextcloud desktop app (Windows, Mac, Linux) works the same way and keeps a folder in sync.

Other options: WebDAV (any WebDAV app, ports 5005/5006), and the web interface itself, which works on phones.

## From outside your home

The safest way is the **VPN Server** (Control Panel): add a device, scan its QR code with the WireGuard app, and
your phone or laptop is "at home" wherever it is. Forwarding ports on your router to the NAS also works, but then
the NAS is exposed to the whole internet - see the [Security checklist](security.md).

## Sharing links

File Station > right-click > **Share**: a link for people without an account. Optional: password, expiry date,
maximum number of downloads. All your links: File Station > Sharing links.
An administrator can see and revoke every link.

## Deleted something by mistake?

1. **Recycle bin**: the folder's `#recycle` (shown in File Station when the bin is on). Move the file back.
2. **Previous versions**: right-click the file or folder > Previous versions - every snapshot and backup that has it,
   with a Restore button (restored next to the current file, never over it).
3. Windows users can also use **Properties > Previous Versions** on files on the NAS.

Snapshots only exist if they're turned on for that folder: see [Keeping your data safe](backup.md).
