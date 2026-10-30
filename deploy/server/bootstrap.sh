#!/usr/bin/env bash
# bootstrap.sh: one-time setup of a fresh Ubuntu server for the NEXUS demo. Runs ON the server.
# Serves: ADR 0009 (Oracle Cloud Always Free ARM, Ubuntu 24.04). Connects: `make
# oracle-bootstrap` pipes this file over SSH; afterwards `make oracle-deploy` can run.
# Safe to run twice: every step checks or overwrites rather than duplicating.
#
# Steps:
#   1. Docker with the compose and buildx plugins, from Ubuntu's own packages.
#   2. Tailscale from its official package repository, for the public HTTPS address.
#   3. A 4 GB swap file as a safety net while images build.
#   4. The /opt/nexus folders: app/ for code, data/ for the database and models.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
CODENAME="$(. /etc/os-release && echo "$VERSION_CODENAME")"   # e.g. noble for Ubuntu 24.04

echo "› 1/4 Docker"
sudo apt-get update -y
sudo apt-get install -y ca-certificates curl openssl rsync docker.io docker-compose-v2 docker-buildx
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"            # takes effect on the next SSH login

echo "› 2/4 Tailscale"
curl -fsSL "https://pkgs.tailscale.com/stable/ubuntu/${CODENAME}.noarmor.gpg" \
  | sudo tee /usr/share/keyrings/tailscale-archive-keyring.gpg >/dev/null
curl -fsSL "https://pkgs.tailscale.com/stable/ubuntu/${CODENAME}.tailscale-keyring.list" \
  | sudo tee /etc/apt/sources.list.d/tailscale.list >/dev/null
sudo apt-get update -y
sudo apt-get install -y tailscale
sudo systemctl enable --now tailscaled

echo "› 3/4 swap"
if ! swapon --show | grep -q '^/swapfile'; then
  sudo fallocate -l 4G /swapfile
  sudo chmod 600 /swapfile
  sudo mkswap /swapfile >/dev/null
  sudo swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi

echo "› 4/4 folders"
sudo install -d -o "$USER" -g "$USER" /opt/nexus /opt/nexus/app
sudo install -d -o 1000 -g 1000 /opt/nexus/data   # the container runs as uid 1000

echo "✓ server ready: $(docker --version), $(tailscale version | head -1)"
