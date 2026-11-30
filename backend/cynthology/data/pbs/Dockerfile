# Proxmox Backup Server (AGPL-3.0, from Proxmox's own repository), in a container so its packages (mail server,
# network tools) don't change the NAS. Built on the NAS by Cynthology (pbs.py); nothing of Synology's.
FROM debian:trixie-slim
ARG PBS_KEY_SHA256=136673be77aba35dcce385b28737689ad64fd785a797e57897589aed08db6e45
RUN set -e; export DEBIAN_FRONTEND=noninteractive; \
    apt-get update -q; apt-get install -y -q --no-install-recommends ca-certificates curl; \
    curl -fsSL -o /usr/share/keyrings/proxmox-archive-keyring.gpg https://enterprise.proxmox.com/debian/proxmox-archive-keyring-trixie.gpg; \
    echo "$PBS_KEY_SHA256  /usr/share/keyrings/proxmox-archive-keyring.gpg" | sha256sum -c -; \
    printf 'Types: deb\nURIs: http://download.proxmox.com/debian/pbs\nSuites: trixie\nComponents: pbs-no-subscription\nSigned-By: /usr/share/keyrings/proxmox-archive-keyring.gpg\n' > /etc/apt/sources.list.d/proxmox.sources; \
    echo "postfix postfix/main_mailer_type select Local only" | debconf-set-selections; \
    echo "postfix postfix/mailname string pbs.localdomain" | debconf-set-selections; \
    apt-get update -q; apt-get install -y -q --no-install-recommends proxmox-backup-server proxmox-backup-client; \
    apt-get purge -y -q curl; apt-get autoremove -y -q; rm -rf /var/lib/apt/lists/*; \
    cp -a /etc/proxmox-backup /etc/proxmox-backup.dist
COPY entrypoint.sh /entrypoint.sh
EXPOSE 8007
ENTRYPOINT ["/bin/sh", "/entrypoint.sh"]
