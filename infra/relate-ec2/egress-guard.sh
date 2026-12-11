#!/usr/bin/env bash
set -euo pipefail

# Apply before Docker starts the release. The API also requires the boot-local marker.
bridge=br-dora-relate
chain=DORA_RELATE_EGRESS
resolver=169.254.169.253

# Populate the dedicated chain in one transaction so existing protection survives updates.
{
    printf '*raw\n:%s - [0:0]\n-F %s\n' "$chain" "$chain"
    for protocol in udp tcp; do
        printf -- '-A %s -p %s -d %s --dport 53 -j RETURN\n' "$chain" "$protocol" "$resolver"
    done
    for cidr in 0.0.0.0/8 10.0.0.0/8 100.64.0.0/10 127.0.0.0/8 169.254.0.0/16 172.16.0.0/12 192.168.0.0/16 198.18.0.0/15 224.0.0.0/4 240.0.0.0/4; do
        printf -- '-A %s -d %s -j DROP\n' "$chain" "$cidr"
    done
    printf -- '-A %s -p tcp -m multiport --dports 443,587 -j RETURN\n-A %s -j DROP\nCOMMIT\n' "$chain" "$chain"
} | iptables-restore --wait --noflush
if ! iptables --wait -t raw -C PREROUTING -i "$bridge" -j "$chain" 2>/dev/null; then
    iptables --wait -t raw -I PREROUTING -i "$bridge" -j "$chain"
fi
if ! ip6tables --wait -t raw -C PREROUTING -i "$bridge" -j DROP 2>/dev/null; then
    ip6tables --wait -t raw -I PREROUTING -i "$bridge" -j DROP
fi
install -d -m 0755 /run/dora-relate-egress
touch /run/dora-relate-egress/ready
