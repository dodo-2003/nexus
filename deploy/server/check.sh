#!/usr/bin/env bash
# check.sh: read-only check that a server can run the NEXUS demo. Runs ON the server.
# Connects: `make oracle-check` pipes this file over SSH; run it before `make oracle-bootstrap`.
# It changes nothing and prints no IP addresses, usernames or secrets, so its output is safe
# to paste or forward to whoever runs the server.
set -uo pipefail
BAD=0
WARN=0
ok()   { printf '  ✓ %s\n' "$*"; }
info() { printf '  · %s\n' "$*"; }
warn() { printf '  ! %s\n' "$*"; WARN=$((WARN + 1)); }
bad()  { printf '  ✗ %s\n' "$*"; BAD=$((BAD + 1)); }
have() { command -v "$1" >/dev/null 2>&1; }
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

echo "NEXUS server check (read-only)"
echo
echo "Machine"
. /etc/os-release
if [ "${ID:-}" = ubuntu ] && [ "${VERSION_ID:-}" = 24.04 ]; then
  ok "Ubuntu 24.04"
elif [ "${ID:-}" = ubuntu ]; then
  warn "Ubuntu ${VERSION_ID:-?}: the setup is tested on 24.04"
else
  bad "${PRETTY_NAME:-unknown system}: needs Ubuntu 24.04"
fi

ARCH="$(uname -m)"
case "$ARCH" in
  x86_64 | aarch64) ok "CPU type $ARCH" ;;
  *) bad "CPU type $ARCH: needs x86_64 or aarch64" ;;
esac

CPUS="$(nproc)"
if [ "$CPUS" -ge 8 ]; then
  ok "$CPUS CPU cores"
elif [ "$CPUS" -ge 4 ]; then
  warn "$CPUS CPU cores: works, but training is slower (asked for 8)"
else
  bad "$CPUS CPU cores: needs at least 4 (asked for 8)"
fi

if [ "$ARCH" = x86_64 ]; then
  if grep -qw avx2 /proc/cpuinfo; then
    ok "AVX2 is on"
  else
    warn "AVX2 is off: set the VM's CPU type to 'host', or PyTorch runs slowly or crashes"
  fi
fi

MEM_GB="$(awk '/^MemTotal:/ { printf "%d", $2 / 1048576 + 0.5 }' /proc/meminfo)"
if [ "$MEM_GB" -ge 15 ]; then
  ok "${MEM_GB} GB RAM"
elif [ "$MEM_GB" -ge 8 ]; then
  warn "${MEM_GB} GB RAM: works, but asked for 16"
else
  bad "${MEM_GB} GB RAM: needs at least 8 (asked for 16)"
fi

# Docker keeps its images under /var/lib/docker, on the root disk.
FREE_GB="$(df -BG --output=avail / | tail -1 | tr -dc 0-9)"
if [ "$FREE_GB" -ge 50 ]; then
  ok "${FREE_GB} GB free disk"
elif [ "$FREE_GB" -ge 25 ]; then
  warn "${FREE_GB} GB free disk: enough to start, but asked for 200"
else
  bad "${FREE_GB} GB free disk: needs at least 25 (asked for 200)"
fi

if have systemd-detect-virt; then
  VIRT="$(systemd-detect-virt 2>/dev/null || true)"
  case "$VIRT" in
    none) ok "runs directly on the hardware" ;;
    lxc | lxc-libvirt | openvz)
      warn "this is a $VIRT container, not a VM: Docker needs 'nesting' and 'keyctl' turned on for it, and swap is up to the host" ;;
    *) ok "virtual machine ($VIRT)" ;;
  esac
fi

if [ -c /dev/net/tun ]; then
  ok "tunnel device present (Tailscale needs it)"
else
  bad "no /dev/net/tun, so Tailscale can't run: it has to be passed into this container"
fi

if sudo -n true 2>/dev/null; then
  ok "sudo works without a password"
else
  bad "sudo asks for a password: the setup needs passwordless sudo for this user"
fi

if have timedatectl; then
  if [ "$(timedatectl show -p NTPSynchronized --value 2>/dev/null)" = yes ]; then
    ok "clock is synced"
  else
    warn "clock is not synced: downloads can fail; turn on NTP"
  fi
fi

if have ss && [ -n "$(ss -ltnH 'sport = :8100' 2>/dev/null)" ]; then
  warn "port 8100 is already taken on this server"
fi

if have docker; then info "Docker already installed: $(docker --version 2>/dev/null)"; fi
if have tailscale; then info "Tailscale already installed: $(tailscale version 2>/dev/null | head -1)"; fi

echo
echo "Internet"
if ! have curl; then
  bad "curl is missing, so the internet checks can't run (sudo apt-get install -y curl)"
else
  if getent hosts pypi.org >/dev/null; then
    ok "DNS works"
  else
    bad "DNS doesn't work: the server can't look up names like pypi.org"
  fi

  PROXY=""
  if apt-config dump 2>/dev/null | grep -qiE '^Acquire::https?::Proxy "[^"D][^"]*"'; then
    PROXY="apt"
  fi
  if [ -n "${http_proxy:-}${https_proxy:-}${HTTP_PROXY:-}${HTTPS_PROXY:-}" ] \
    || grep -qiE '^(http|https)_proxy=' /etc/environment 2>/dev/null; then
    PROXY="${PROXY:+$PROXY and }system"
  fi
  if [ -n "$PROXY" ]; then
    warn "a web proxy is set ($PROXY settings): Docker won't use it unless it's set up for Docker too"
  fi

  # The Ubuntu mirror apt uses, and whether it hands out package lists that match its own
  # signed index. A mismatch is exactly apt's "Hash Sum mismatch".
  MIRROR="$(awk '/^URIs:/ { print $2; exit }' /etc/apt/sources.list.d/ubuntu.sources 2>/dev/null)"
  if [ -z "$MIRROR" ]; then
    MIRROR="$(grep -hE '^deb ' /etc/apt/sources.list 2>/dev/null | head -1 \
      | sed -E 's/^deb +(\[[^]]*\] +)?([^ ]+).*/\2/')"
  fi
  MIRROR="${MIRROR:-http://archive.ubuntu.com/ubuntu}"
  MIRROR="${MIRROR%/}"
  MHOST="${MIRROR#*://}"
  MHOST="${MHOST#*@}"
  MHOST="${MHOST%%/*}"
  DARCH="$(dpkg --print-architecture)"
  DIST="$MIRROR/dists/${VERSION_CODENAME:-noble}-updates"
  if curl -fsS --connect-timeout 5 --max-time 30 -D "$TMP/headers" -o "$TMP/InRelease" \
    "$DIST/InRelease" 2>/dev/null; then
    ok "Ubuntu mirror reachable ($MHOST)"
    if grep -qiE '^(via|x-cache|x-cache-lookup|x-squid[a-z-]*):' "$TMP/headers"; then
      warn "a caching proxy sits between this server and the Ubuntu mirror (the usual cause of 'Hash Sum mismatch')"
    fi
    WANT="$(awk -v f="main/binary-$DARCH/Packages.gz" \
      '/^SHA256:/ { s = 1; next } /^[^ ]/ { s = 0 } s && $3 == f { print $1; exit }' "$TMP/InRelease")"
    if [ -n "$WANT" ] && curl -fsS --connect-timeout 5 --max-time 120 -o "$TMP/Packages.gz" \
      "$DIST/main/binary-$DARCH/Packages.gz" 2>/dev/null; then
      if [ "$(sha256sum "$TMP/Packages.gz" | cut -d' ' -f1)" = "$WANT" ]; then
        ok "Ubuntu package lists arrive intact"
      else
        bad "Ubuntu package lists arrive damaged ('Hash Sum mismatch'): something on the network is changing or caching them"
      fi
    else
      warn "couldn't test whether Ubuntu package lists arrive intact"
    fi
  else
    bad "can't reach the Ubuntu mirror ($MHOST)"
  fi

  # Everything the setup and the Docker build download from. Checked directly, the way Docker
  # connects. Any HTTP answer counts as reachable.
  SITES=(
    "Tailscale downloads|https://pkgs.tailscale.com/"
    "Tailscale login|https://controlplane.tailscale.com/"
    "Docker Hub|https://registry-1.docker.io/v2/"
    "Docker Hub login|https://auth.docker.io/"
    "Docker Hub files|https://production.cloudflare.docker.com/"
    "GitHub images|https://ghcr.io/"
    "npm|https://registry.npmjs.org/"
    "PyPI|https://pypi.org/simple/"
    "PyPI files|https://files.pythonhosted.org/"
    "PyTorch|https://download.pytorch.org/whl/cpu/"
    "Hugging Face|https://huggingface.co/"
  )
  for i in "${!SITES[@]}"; do
    (curl -s -o /dev/null --noproxy '*' --connect-timeout 5 --max-time 15 -w '%{http_code}' \
      "${SITES[$i]#*|}" >"$TMP/site.$i" 2>/dev/null) &
  done
  wait
  for i in "${!SITES[@]}"; do
    NAME="${SITES[$i]%%|*}"
    URL="${SITES[$i]#*|}"
    HOSTNAME_ONLY="${URL#https://}"
    HOSTNAME_ONLY="${HOSTNAME_ONLY%%/*}"
    CODE="$(cat "$TMP/site.$i" 2>/dev/null)"
    if [ -n "$CODE" ] && [ "$CODE" != 000 ]; then
      ok "$NAME ($HOSTNAME_ONLY)"
    else
      bad "can't reach $NAME ($HOSTNAME_ONLY)"
    fi
  done
fi

echo
if [ "$BAD" -eq 0 ] && [ "$WARN" -eq 0 ]; then
  echo "✓ all good: next run make oracle-bootstrap"
elif [ "$BAD" -eq 0 ]; then
  echo "! $WARN warning(s), nothing blocking: next run make oracle-bootstrap"
else
  echo "✗ $BAD problem(s) to fix first, $WARN warning(s). Send the ✗ lines to whoever runs the server."
fi
