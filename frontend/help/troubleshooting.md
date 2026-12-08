# Troubleshooting

## I can't find the NAS on the network

- The address is shown on the NAS's console (screen) after it starts, and in your router's list of devices.
- Windows: `\\<name>` needs network discovery on; use the IP address (`\\192.168.1.20`) instead.
- After changing network settings and losing the connection: the NAS goes back to the previous settings by itself
  if your browser can't reach it again within 180 seconds.

## The browser warns about the certificate

The NAS uses its own certificate until you get a trusted one: Control Panel > Security (Let's Encrypt needs a
name that points to your NAS from the internet). Within your home network, accepting the warning
once is fine.

## I forgot my password

- Another administrator can set a new one: Control Panel > Users & Groups.
- If you're the only administrator: at the NAS's console (screen and keyboard, or the VM's console), sign in as
  any user with sudo rights and run `sudo passwd <your-user>` and `sudo smbpasswd <your-user>`.
- If no one can sign in at the console: restart, at the boot menu press **e**, add `init=/bin/bash` to the end of
  the line starting with `linux`, press **Ctrl+X**, then:
  ```
  mount -o remount,rw /
  passwd <your-user>
  exec /sbin/reboot -f
  ```

## Lost 2-step device

Use one of the backup codes you saved when you turned it on. Otherwise another administrator can press
**Reset 2-step** for your account (Control Panel > Users & Groups). If you're the only administrator, at the NAS's
console:
```
sudo python3 -c "import json,sys; p='/var/lib/cynthology/2fa.json'; d=json.load(open(p)); d.pop(sys.argv[1], None); json.dump(d, open(p,'w'))" <your-user>
```

## A shared folder is "locked"

It's encrypted and wasn't unlocked after a restart: Control Panel > Shared Folders > Unlock, with its password or
recovery key. Choose *unlock at start-up* there if the NAS is in a safe place.

## "The system disk is full"

The boot disk holds Debian, the settings and logs - and, until you move them, Docker's images and containers.
When it runs full, databases, the antivirus and updates stop working. Cairnstone warns at 90% and clears what is
safe to clear by itself (downloaded update files, old logs). Most of the space is usually Docker: **Container
Manager > Settings > Move Docker data** copies images, containers and their data to a storage pool (containers
pause while it copies, then start again).

## Something else

- **Log Center** (Main menu): sign-ins, file changes, alerts and the system's own logs.
- **Resource Monitor**: what's using the processor, memory, network and disks.
- **Info Center** (Control Panel): version, hardware, addresses.
- Report problems at <https://github.com/RusTus/cynthology/issues> - include the version and what Log Center shows.
