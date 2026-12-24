#!/usr/bin/env bash
set -euo pipefail

NET_NAME="study_sandbox_net"
BRIDGE_NAME="br-study-sbx"
SUBNET="172.30.0.0/24"

if ! docker network inspect "$NET_NAME" >/dev/null 2>&1; then
  docker network create \
    --driver bridge \
    --opt "com.docker.network.bridge.name=$BRIDGE_NAME" \
    --opt "com.docker.network.bridge.enable_icc=false" \
    --subnet "$SUBNET" \
    "$NET_NAME"
fi

ensure_rule() {
  local chain="$1"; shift
  if ! iptables -C "$chain" "$@" 2>/dev/null; then
    iptables -I "$chain" 1 "$@"
  fi
}

# Block GCE metadata (169.254.169.254), link-local, and RFC1918/CGNAT ranges from sandbox containers
for cidr in 169.254.0.0/16 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 100.64.0.0/10; do
  ensure_rule DOCKER-USER -i "$BRIDGE_NAME" -d "$cidr" -j DROP
done

# Block sandbox containers from reaching services bound on the host bridge IP
ensure_rule INPUT -i "$BRIDGE_NAME" -j DROP
ensure_rule INPUT -i "$BRIDGE_NAME" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT

echo "Sandbox network $NET_NAME ($BRIDGE_NAME) and metadata firewall active."
