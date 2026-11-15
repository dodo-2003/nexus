#!/usr/bin/env bash
# oracle.sh: manage the free, always-on NEXUS demo on an Oracle Cloud server, from your Mac.
# Serves: ADR 0009. Connects: the `make oracle-*` targets call this. It talks to the server
# over SSH with ~/.ssh/nexus_oracle; the server's address lives in deploy/server/oracle-host.txt
# (git-ignored), e.g. `ubuntu@203.0.113.7`, or in the ORACLE_HOST environment variable.
#
# Commands:
#   check      read-only check that the server meets the requirements (safe to paste)
#   bootstrap  one-time server setup (runs deploy/server/bootstrap.sh there)
#   deploy     copy the code over, rebuild and restart, wait until healthy
#   funnel     join Tailscale and publish the demo at https://nexus.<tailnet>.ts.net
#   status     container state, health and public address
#   logs       follow the demo's logs (Ctrl+C to stop)
#   key        print the demo key (share it only with friends who may change things)
#   ssh        open a shell on the server
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
HOST_FILE="$ROOT/deploy/server/oracle-host.txt"
HOST="${ORACLE_HOST:-$(cat "$HOST_FILE" 2>/dev/null || true)}"
KEY="${ORACLE_KEY:-$HOME/.ssh/nexus_oracle}"
REMOTE=/opt/nexus
COMPOSE="docker compose --env-file $REMOTE/.env -f $REMOTE/app/deploy/server/compose.yml"
SSH_OPTS="-i $KEY -o StrictHostKeyChecking=accept-new -o ServerAliveInterval=30"

if [ -z "$HOST" ]; then
  echo "Tell me where the server is first, for example:"
  echo "  echo ubuntu@<public-ip> > deploy/server/oracle-host.txt"
  exit 1
fi

# Run a command on the server (a fresh SSH login each time, so group changes apply).
remote() { ssh $SSH_OPTS "$HOST" "$@"; }

case "${1:-}" in
  check)
    remote 'bash -s' < "$ROOT/deploy/server/check.sh"
    ;;
  bootstrap)
    remote 'bash -s' < "$ROOT/deploy/server/bootstrap.sh"
    ;;
  deploy)
    echo "› copying code to $HOST"
    rsync -az --delete --exclude-from="$ROOT/deploy/server/rsync-exclude.txt" \
      -e "ssh $SSH_OPTS" "$ROOT/" "$HOST:$REMOTE/app/"
    echo "› building and restarting (the first build takes about 10 minutes)"
    remote "set -e
      if [ ! -s $REMOTE/.env ]; then
        umask 077
        echo NEXUS_DEMO_API_KEY=\$(openssl rand -hex 16) > $REMOTE/.env
      fi
      # A flaky network can break a download mid-build (\"tls: bad record MAC\"). Finished
      # layers are kept, so each retry only repeats what failed.
      n=1
      until $COMPOSE up -d --build --remove-orphans; do
        [ \$n -ge 5 ] && { echo 'build failed 5 times in a row'; exit 1; }
        n=\$((n + 1)); echo \"› a download broke; trying again (attempt \$n of 5)\"; sleep 5
      done
      docker image prune -f >/dev/null"
    echo "› waiting for the health check"
    remote 'for i in $(seq 1 120); do
        curl -fsS http://127.0.0.1:8100/api/v1/health >/dev/null 2>&1 && { echo "✓ healthy"; exit 0; }
        sleep 3
      done
      echo "not healthy after 6 minutes; run make oracle-logs"; exit 1'
    ;;
  funnel)
    # First run prints a Tailscale login link: open it and approve the server. If Funnel or
    # HTTPS is not enabled for your tailnet yet, the second command prints a link for that too.
    # An LXC container often has no /dev/net/tun. Tailscale then runs in "userspace networking"
    # mode, which needs no device and is enough for Funnel.
    remote 'if [ ! -c /dev/net/tun ] && ! grep -q userspace-networking /etc/default/tailscaled 2>/dev/null; then
        echo "› no /dev/net/tun here: switching Tailscale to userspace networking"
        sudo sed -i "s|^FLAGS=.*|FLAGS=\"--tun=userspace-networking\"|" /etc/default/tailscaled
        grep -q "^FLAGS=" /etc/default/tailscaled || echo "FLAGS=\"--tun=userspace-networking\"" | sudo tee -a /etc/default/tailscaled >/dev/null
        sudo systemctl restart tailscaled
        sleep 3
      fi'
    remote -t 'sudo tailscale up --hostname=nexus && sudo tailscale funnel --bg 8100 && tailscale funnel status'
    ;;
  status)
    remote "$COMPOSE ps; echo; curl -s http://127.0.0.1:8100/api/v1/health; echo; echo; tailscale funnel status 2>/dev/null || echo 'Funnel not set up yet: make oracle-funnel'"
    ;;
  logs)
    remote -t "$COMPOSE logs -f --tail=100"
    ;;
  key)
    remote "sed -n 's/^NEXUS_DEMO_API_KEY=//p' $REMOTE/.env"
    ;;
  ssh)
    ssh $SSH_OPTS "$HOST"
    ;;
  *)
    sed -n '9,17p' "$0"
    exit 1
    ;;
esac
