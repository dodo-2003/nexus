#!/usr/bin/env bash
# bootstrap.sh: one-time setup of a fresh Ubuntu server for the NEXUS demo. Runs ON the server.
# Serves: ADR 0009 (Oracle Cloud Always Free ARM, Ubuntu 24.04). Connects: `make
# oracle-bootstrap` pipes this file over SSH; afterwards `make oracle-deploy` can run.
# Safe to run twice: every step checks or overwrites rather than duplicating.
#
# Steps:
#   1. Docker with the compose and buildx plugins, from Ubuntu's own packages.
#   2. Tailscale from its official package repository, for the public HTTPS address.
#   3. A 4 GB swap file as a safety net while images build (skipped inside a container, where
#      the host owns swap).
#   4. The /opt/nexus folders: app/ for code, data/ for the database and models.
#   5. A test that Docker can really start a container here.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
CODENAME="$(. /etc/os-release && echo "$VERSION_CODENAME")"   # e.g. noble for Ubuntu 24.04

# "Hash Sum mismatch" comes from a caching proxy on the network serving a stale index, or a
# mirror caught mid-sync. Clearing the lists and asking every proxy to bypass its cache fixes it.
# sudo drops DEBIAN_FRONTEND, so pass it through, or apt asks questions nobody can answer.
apt_get() { sudo DEBIAN_FRONTEND=noninteractive apt-get "$@"; }
apt_update() {
  apt_get update -y && return 0
  echo "› package index was damaged in transit; clearing it and retrying without proxy caches"
  sudo rm -rf /var/lib/apt/lists/*
  apt_get update -y -o Acquire::http::No-Cache=true -o Acquire::http::Pipeline-Depth=0 && return 0
  # Still damaged: something on the network alters plain-http downloads. https can't be altered.
  echo "› still damaged; switching Ubuntu's package downloads from http to https"
  sudo sed -i -E 's#http://([a-z0-9.-]*(archive|security|ports)\.ubuntu\.com)#https://\1#g' \
    /etc/apt/sources.list.d/ubuntu.sources /etc/apt/sources.list 2>/dev/null || true
  sudo rm -rf /var/lib/apt/lists/*
  apt_get update -y
}
in_container() { systemd-detect-virt --container -q 2>/dev/null; }

echo "› 1/5 Docker"
apt_update
apt_get install -y ca-certificates curl openssl rsync docker.io docker-compose-v2 docker-buildx
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"            # takes effect on the next SSH login

echo "› 2/5 Tailscale"
curl -fsSL "https://pkgs.tailscale.com/stable/ubuntu/${CODENAME}.noarmor.gpg" \
  | sudo tee /usr/share/keyrings/tailscale-archive-keyring.gpg >/dev/null
curl -fsSL "https://pkgs.tailscale.com/stable/ubuntu/${CODENAME}.tailscale-keyring.list" \
  | sudo tee /etc/apt/sources.list.d/tailscale.list >/dev/null
apt_update
apt_get install -y tailscale
sudo systemctl enable --now tailscaled

echo "› 3/5 swap"
if in_container; then
  echo "  skipped: this server is a $(systemd-detect-virt --container) container, so its host manages swap"
  # An earlier run may have left an unused 4 GB swap file behind.
  if [ -f /swapfile ] && ! swapon --show | grep -q '^/swapfile'; then sudo rm -f /swapfile; fi
elif ! swapon --show | grep -q '^/swapfile'; then
  sudo fallocate -l 4G /swapfile
  sudo chmod 600 /swapfile
  sudo mkswap /swapfile >/dev/null
  sudo swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi

echo "› 4/5 folders"
sudo install -d -o "$USER" -g "$USER" /opt/nexus /opt/nexus/app
sudo install -d -o 1000 -g 1000 /opt/nexus/data   # the container runs as uid 1000

echo "› 5/5 testing that Docker can start a container"
if ! sudo docker run --rm --quiet hello-world >/dev/null; then
  echo "✗ Docker is installed but can't start containers on this server."
  if in_container; then
    echo "  This server is an LXC container, not a VM. Ask whoever runs it to turn on"
    echo "  'nesting' and 'keyctl' for it (Proxmox: the container's Options, then Features),"
    echo "  restart it, and run make oracle-bootstrap again. A full VM avoids this."
  fi
  exit 1
fi

echo "✓ server ready: $(docker --version), $(tailscale version | head -1)"
