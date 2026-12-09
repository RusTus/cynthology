#!/bin/bash
# Cairnstone bootstrap installer.
#
# Start from a clean, minimal Debian 13 (trixie) x86-64 install, then run as root:
#
#   wget -qO- https://raw.githubusercontent.com/RusTus/cynthology/main/get.sh | sudo bash
#
# Options (environment variables):
#   CYN_VERSION=v0.2.0-alpha   install a specific release instead of the latest
#   CYN_BRANCH=main            install development code from a branch of RusTus/cynthology (NOT signed -
#                              experimental; pinned to the branch's newest commit, or CYN_COMMIT=<sha>)
#   CYN_CHANNEL=main           (older name for CYN_BRANCH=main)
# What was installed is recorded in /etc/cairnstone-build.json (channel, branch, commit, signed).
set -euo pipefail

REPO="RusTus/cynthology"
# Release signing key (minisign public key). When set, only releases signed with the matching
# secret key are installed - a tampered or unsigned download is refused. See SIGNING.md.
CYN_RELEASE_KEY="RWQHL7Rt9zntymIp3Nx7OIwucg8wXizgbOGZRXDiBW/c0pdLUgWRcCZA"
die() { echo "Error: $*" >&2; exit 1; }
# older A B: is version A older than B?  (1.0.0-beta.2 < 1.0.0-rc.1 < 1.0.0 - sort -V gets that wrong)
vkey() {
  local main=${1%%-*} pre= rank=3 n=0
  [ "$main" != "$1" ] && pre=${1#*-}
  case "$pre" in "") ;; alpha*) rank=0 ;; beta*) rank=1 ;; rc*) rank=2 ;; *) rank=0 ;; esac
  n=$(printf '%s' "$pre" | tr -cs '0-9' ' ' | awk '{print $1+0}')
  IFS=. read -r a b c <<<"$main"
  printf '%06d%06d%06d%d%06d' "${a:-0}" "${b:-0}" "${c:-0}" "$rank" "${n:-0}"
}
older() { [ "$(vkey "$1")" \< "$(vkey "$2")" ]; }

[ "$(id -u)" = 0 ] || die "run as root:  wget -qO- https://raw.githubusercontent.com/$REPO/main/get.sh | sudo bash"
# The matching rollback script reuses this descriptor for nested save/restore calls.
UPDATE_LOCK=/run/cairnstone-update.lock
if ! [[ /proc/$$/fd/9 -ef "$UPDATE_LOCK" ]]; then
  exec 9>>"$UPDATE_LOCK"
  flock -n 9 || die "another Cairnstone NAS install or rollback is running"
fi
[ "$(uname -m)" = x86_64 ] || die "Cairnstone NAS needs an x86-64 (amd64) machine."
. /etc/os-release
if [ "${ID:-}" != debian ] || [ "${VERSION_ID:-}" != 13 ]; then
  echo "Cairnstone NAS is built for a clean Debian 13 (trixie) install. This system is: ${PRETTY_NAME:-unknown}."
  [ "${CYN_FORCE:-0}" = 1 ] || die "set CYN_FORCE=1 to try anyway."
fi
if [ -e /etc/cairnstone-release ]; then
  echo "Cairnstone NAS $(cat /etc/cairnstone-release) is already installed - upgrading in place."
fi
# a desktop environment would fight over ports, networking and power management
if dpkg -l 2>/dev/null | grep -qE '^ii\s+(gnome-shell|plasma-desktop|xfce4-session|lxqt-session|cinnamon) '; then
  echo "Warning: a desktop environment is installed. A minimal Debian install (no desktop) is recommended."
fi

command -v curl >/dev/null || { apt-get update -q && apt-get install -y -q curl ca-certificates; }

[ "${CYN_CHANNEL:-}" = main ] && [ -z "${CYN_BRANCH:-}" ] && CYN_BRANCH=main
BRANCH="${CYN_BRANCH:-}"
if [ -n "$BRANCH" ]; then
  # a branch name as git allows it, without anything that could leave the URL path
  printf '%s' "$BRANCH" | grep -Eq '^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$' && case "$BRANCH" in *..*|*//*|*/|*.lock) false ;; esac \
    || die "not a valid branch name: $BRANCH"
fi
gh_api() { curl -fsS --proto =https --proto-redir =https --retry 3 -H "User-Agent: Cairnstone-updater" "$@"; }

TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
if [ -n "${CYN_FROM_FILE:-}" ]; then
  # (tests: install a local installer archive, NOT signature-checked - like running its install.sh by hand)
  echo "==> Installing from the local file $CYN_FROM_FILE (not signature-checked)"
  cp "$CYN_FROM_FILE" "$TMP/cyn.tar.gz"
  SIGNED=$(tar xzf "$TMP/cyn.tar.gz" -O --wildcards '*/VERSION' 2>/dev/null | head -1 || true)
elif [ -n "$BRANCH" ]; then
  # pinned to one commit: what is checked, installed and shown is exactly that commit
  SHA="${CYN_COMMIT:-}"
  if [ -z "$SHA" ]; then      # (git's own branch list: no API rate limit)
    SHA=$(gh_api "https://github.com/$REPO.git/info/refs?service=git-upload-pack" | tr '\0' '\n' \
          | grep -aoE '[0-9a-f]{40} refs/heads/[^ ]+' | awk -v b="refs/heads/$BRANCH" '$2 == b { print $1; exit }') || true
    [ -n "$SHA" ] || die "branch '$BRANCH' not found in $REPO"
  fi
  printf '%s' "$SHA" | grep -Eq '^[0-9a-f]{40}$' || die "unexpected commit id for $BRANCH: $SHA"
  URL="https://github.com/$REPO/archive/$SHA.tar.gz"
  echo "==> Development branch $BRANCH at commit $SHA"
  echo "    WARNING: experimental code, NOT signed with the Cairnstone release key. It is fetched over HTTPS"
  echo "    straight from GitHub and checked to be that commit - nothing more. Settings and data are kept,"
  echo "    and a rollback point is saved first."
elif [ -n "${CYN_VERSION:-}" ]; then
  URL="https://github.com/$REPO/releases/download/$CYN_VERSION/cynthology-install.tar.gz"
else
  URL="https://github.com/$REPO/releases/latest/download/cynthology-install.tar.gz"
fi

if [ -z "${CYN_FROM_FILE:-}" ]; then
echo "==> Downloading $URL"
if [ -t 2 ]; then PROG=--progress-bar; else PROG=-sS; fi   # (a log, like the web page, gets no progress table)
curl -fL $PROG --proto =https --proto-redir =https --retry 3 -o "$TMP/cyn.tar.gz" "$URL"
if [ -z "$BRANCH" ]; then
  curl -fsL --proto =https --proto-redir =https --retry 3 -o "$TMP/cyn.tar.gz.sha256" "$URL.sha256" \
    && (cd "$TMP" && sed 's/cynthology-install.tar.gz/cyn.tar.gz/' cyn.tar.gz.sha256 | sha256sum -c --quiet -) \
    || die "checksum verification failed"
fi
if [ -n "$BRANCH" ]; then
  # GitHub's archive names its commit (git get-tar-commit-id); it must be the one asked for
  GOT=$(gzip -dc "$TMP/cyn.tar.gz" | head -c 4096 | grep -ao 'comment=[0-9a-f]\{40\}' | head -1 | cut -d= -f2 || true)
  [ "$GOT" = "$SHA" ] || die "the download is not commit $SHA (got: ${GOT:-none}) - nothing was installed"
fi
if [ -n "$CYN_RELEASE_KEY" ] && [ -z "$BRANCH" ]; then
  command -v minisign >/dev/null || { apt-get update -q >/dev/null; apt-get install -y -q minisign >/dev/null; } \
    || die "could not install minisign to check the release signature"
  curl -fsL --proto =https --proto-redir =https --retry 3 -o "$TMP/cyn.tar.gz.minisig" "$URL.minisig" \
    || die "this release is not signed - refusing to install it (see SIGNING.md)"
  OUT=$(minisign -V -P "$CYN_RELEASE_KEY" -m "$TMP/cyn.tar.gz" -x "$TMP/cyn.tar.gz.minisig" 2>&1) \
    || die "the release signature is NOT valid - the download may have been tampered with. Nothing was installed."
  # the signed comment names the version: never go back to an older signed release unasked
  SIGNED=$(printf '%s\n' "$OUT" | sed -n 's/^Trusted comment: cynthology \([^ ]*\).*/\1/p')
  [ -n "$SIGNED" ] || die "the release signature has no version in it"
  if [ -n "${CYN_VERSION:-}" ] && [ "${CYN_VERSION#v}" != "$SIGNED" ]; then
    die "asked for $CYN_VERSION but the signed file is version $SIGNED"
  fi
  CUR=$(cat /etc/cairnstone-release 2>/dev/null || true)
  case "$CUR" in [0-9]*) ;; *) CUR="" ;; esac           # (development installs have no version number)
  if [ -n "$CUR" ] && [ "$CUR" != "$SIGNED" ] && older "$SIGNED" "$CUR" \
     && [ "${CYN_ALLOW_DOWNGRADE:-0}" != 1 ]; then
    die "$SIGNED is older than the installed $CUR (set CYN_ALLOW_DOWNGRADE=1 to go back on purpose)"
  fi
  echo "==> Signature OK: Cairnstone NAS $SIGNED, signed with the Cairnstone release key"
fi
fi
mkdir "$TMP/src"
tar xzf "$TMP/cyn.tar.gz" -C "$TMP/src" --strip-components=1
[ -f "$TMP/src/install.sh" ] || die "download does not contain install.sh"

# What this is (BUILD, kept with the installed source - a rollback puts it back too):
if [ -n "$BRANCH" ]; then
  # a development build is numbered after the newest release, e.g. 1.6.0-dev.6a2b93a (sorts below 1.6.0)
  BASE=$(curl -fsSLI --proto =https --proto-redir =https -o /dev/null -w '%{url_effective}' \
           "https://github.com/$REPO/releases/latest" 2>/dev/null | sed -n 's#.*/tag/v\([0-9][0-9A-Za-z.-]*\)$#\1#p')
  BASE=${BASE%%-*}
  LABEL="${BASE:-0.0.0}-dev.${SHA:0:7}"
  echo "$LABEL" > "$TMP/src/VERSION"
  SIGNED="$LABEL"
  BUILD_JSON=$(printf '{"channel": "branch", "branch": "%s", "commit": "%s", "version": "%s", "signed": false, "time": %s}' \
               "$BRANCH" "$SHA" "$LABEL" "$(date +%s)")
else
  COMMIT=$(tr -dc '0-9a-f' < "$TMP/src/COMMIT" 2>/dev/null | head -c 40 || true)
  V=$(cat "$TMP/src/VERSION" 2>/dev/null || echo "${SIGNED:-}")
  BUILD_JSON=$(printf '{"channel": "stable", "branch": null, "commit": %s, "version": "%s", "signed": %s, "time": %s}' \
               "$([ ${#COMMIT} = 40 ] && echo "\"$COMMIT\"" || echo null)" "$V" \
               "$([ -n "$CYN_RELEASE_KEY" ] && [ -z "${CYN_FROM_FILE:-}" ] && echo true || echo false)" "$(date +%s)")
fi
printf '%s\n' "$BUILD_JSON" > "$TMP/src/BUILD"

ADMIN="${SUDO_USER:-}"
# (tee -a: stderr is often the update log - without -a, tee would open it anew and empty it)
# Rollback point: the installed release and its settings are saved first (the newest 2 are kept). If the
# new version doesn't come up, the previous one is put back by itself; the Update page can also go back.
POINT=""
if [ -x /usr/lib/cairnstone/rollback ] && [ "${CYN_NO_ROLLBACK:-0}" != 1 ] && [ -e /etc/cairnstone-release ]; then
  POINT=$(/usr/lib/cairnstone/rollback save "${SIGNED:-new}" | tee -a /dev/stderr | sed -n 's/^POINT=//p') || POINT=""
fi
rc=0
# (a release from before the rename only knows the old names: move this system back to them first)
if grep -q '^DEST=/opt/cynthology' "$TMP/src/install.sh" && [ -d /opt/cairnstone ] && [ ! -L /opt/cairnstone ]; then
  python3 /usr/lib/cairnstone/rename-migrate back "$TMP/src"
fi
SUDO_USER="$ADMIN" bash "$TMP/src/install.sh" 9>&- || rc=$?
if [ -n "$POINT" ]; then
  up=0
  if [ $rc = 0 ]; then
    echo "==> Checking that the new version answers"
    for _ in $(seq 1 36); do
      code=$(curl -sk -o /dev/null -w '%{http_code}' --max-time 5 https://127.0.0.1:5001/api/portal 2>/dev/null || true)
      [ "$code" = 200 ] && { up=1; break; }
      sleep 5
    done
  fi
  if [ $up != 1 ]; then
    echo "==> The new version didn't start properly (install rc=$rc) - going back to the previous one"
    SD=/var/lib/cairnstone; [ -d $SD ] || SD=/var/lib/cynthology     # (went back to a release from before the rename)
    RB=/usr/lib/cairnstone/rollback; [ -x $RB ] || RB=/usr/lib/cynthology/rollback
    echo "rolled-back" > $SD/update-result      # (read when the web UI starts again)
    $RB restore "$(basename "$POINT")" \
      || { rm -f $SD/update-result; die "rolling back failed too - see this log"; }
    exit 1
  fi
fi
# (also when the branch's own install.sh doesn't know BUILD yet)
if [ -d /opt/cairnstone ]; then BUILDF=/etc/cairnstone-build.json; else BUILDF=/etc/cynthology-build.json; fi   # (went back to a release from before the rename)
printf '%s\n' "$BUILD_JSON" > "$BUILDF"
echo "==> Installed: $(cat /etc/cairnstone-release 2>/dev/null)${BRANCH:+ (branch $BRANCH, commit ${SHA:0:12}, not signed)}"
