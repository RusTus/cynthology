# Security checklist

Start with **Control Panel > Security Advisor**: it checks about twenty things and offers a **Fix** button for most.
It runs every day and tells you about new findings.

## Accounts

- **2-step sign-in** for every administrator: Personal > Security > 2-step verification (any authenticator app).
- Even better: **passkeys / security keys** (Face ID, Windows Hello, a YubiKey) - Personal > Security.
- One account per person; don't share the administrator account. Give administrator rights only to who needs them.
- Apps and devices (phones, Nextcloud app, calendars) use **app passwords** - revoke one when a device is lost.

## Access from outside

- Prefer the **VPN Server** (Control Panel) to opening ports on your router. A VPN exposes one small, well-tested
  service; port forwarding exposes the web interface to every scanner on the internet.
- No public address from your provider, or you'd rather not touch the router: **Tailscale** (Control Panel >
  External Access). Install the Tailscale app on your phone and laptop; they reach the NAS from anywhere, nothing
  is opened on the router.
- If you do forward ports: only 5001 (HTTPS), never 5000, 22 (SSH) or 445 (SMB). Use a trusted certificate
  (Control Panel > Security > Let's Encrypt) and a DDNS name (Control Panel > External Access).
- **Firewall** (Control Panel): limit services to your home network; its **Auto-block** blocks addresses after
  repeated failed sign-ins.
- **Application Privileges**: limit apps to certain users, or to your home network.

## Ransomware

- **Immutable snapshots** for important folders: nothing can delete them before they expire.
- A backup to another Cynthology's **Backup Vault** (append-only) or a USB drive you unplug afterwards.
- **Antivirus** (Main menu) scans shared folders on a schedule.

## Keep it current

Turn on automatic updates, including Debian's (Control Panel > Update & Restore). Remove apps and containers you no longer use.
