#!/bin/bash
# Install (or upgrade to) this checkout on the e2e VM - what an update does: unpack and run install.sh.
#   tests/e2e/install-checkout.sh <E2E_DIR> <SSH_PORT>
set -euo pipefail
REPO=$(cd "$(dirname "$0")/../.." && pwd)
W=$1; SSH_PORT=$2
SSH=(ssh -i "$W/key" -p "$SSH_PORT" -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=5 nasadmin@localhost)
echo "==> installing Cairnstone from $(git -C "$REPO" rev-parse --short HEAD)"
git -C "$REPO" archive --format=tar --prefix=src/ HEAD | "${SSH[@]}" 'rm -rf src && tar x'
if [ -n "${E2E_VIA_UPDATER:-}" ]; then
  # the way an update really arrives: the INSTALLED version's updater (get.sh, in its own unit like the Update
  # page starts it) unpacks this checkout and runs its install.sh, then checks that the new version answers.
  # (its log goes under /root: root may not write into the test user's /tmp/install.log - protected_regular)
  "${SSH[@]}" 'cd src && echo 9.9.9-e2e > VERSION && cd .. && tar czf new.tar.gz --transform "s,^src,cyn," src && sudo cp new.tar.gz /root/new.tar.gz'
  "${SSH[@]}" 'G=/usr/lib/cairnstone/get.sh; [ -x $G ] || G=/usr/lib/cynthology/get.sh
    sudo systemd-run --unit=cyn-e2e-update --wait --collect --setenv=CYN_FROM_FILE=/root/new.tar.gz \
      sh -c "exec $G > /root/e2e-update.log 2>&1"; rc=$?; sudo tail -40 /root/e2e-update.log; exit $rc'
  exit 0
fi
# (CYN_TEST_VERSION: install it as that release version - the rollback test needs a numbered version)
"${SSH[@]}" "cd src && ${CYN_TEST_VERSION:+echo $CYN_TEST_VERSION > VERSION &&} sudo ./install.sh > /tmp/install.log 2>&1; rc=\$?; tail -5 /tmp/install.log; exit \$rc"
