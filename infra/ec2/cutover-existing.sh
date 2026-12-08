#!/usr/bin/env bash
set -euo pipefail
umask 077

cd -- "$(dirname -- "$0")/../.."
if [[ $(git branch --show-current) != infra/ec2-production-bootstrap-20261208 ]]; then
    printf 'Use the existing-EC2 deployment branch.\n' >&2
    exit 1
fi

env_dir=.dora/existing-ec2
proxy_config=infra/ec2/nginx-dora.conf
live_proxy_config=/etc/nginx/conf.d/dora.conf
backup_dir=$(<.dora/recovery-path)
release_dir=$(<.dora/release-path)
release_dump=$(<"$release_dir/dump-path")
sha256sum -c "$release_dump.sha256"

public_ip=$(awk '$1 == "server_name" { sub(/;$/, "", $2); print $2 }' "$proxy_config")
if [[ ! $public_ip =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] ||
    ! grep -Fxq "PUBLIC_URL=https://$public_ip" "$env_dir/runtime.env"; then
    printf 'The staged Nginx hostname must match the configured HTTPS origin.\n' >&2
    exit 1
fi

probe_https() {
    curl --noproxy '*' --silent --show-error --max-time 10 \
        --connect-to "$public_ip:443:127.0.0.1:443" "https://$public_ip$1" "${@:2}"
}
# Confirm the existing certificate matches the origin before making any changes.
probe_https /health --output /dev/null

export DORA_SOCKET_DIR=/run/dora
dc() { docker compose --env-file "$env_dir/compose.env" -f compose.existing-ec2.yml "$@"; }
dc config --quiet
sudo -v
sudo install -m 0644 infra/ec2/dora-tmpfiles.conf /etc/tmpfiles.d/dora.conf
sudo systemd-tmpfiles --create /etc/tmpfiles.d/dora.conf
dc up -d --no-build --pull never --wait --wait-timeout 100 api

for endpoint in /health /ready; do
    sudo -u nginx curl --fail --silent --show-error --max-time 10 \
        --unix-socket "$DORA_SOCKET_DIR/api.sock" "http://localhost$endpoint"
    printf '\n'
done

saved_proxy=$(mktemp "$backup_dir/nginx-dora.pre-cutover.XXXXXXXX")
sudo install -m 0600 "$live_proxy_config" "$saved_proxy"
rollback_nginx() {
    printf 'Cutover check failed. Restoring the previous Nginx configuration.\n' >&2
    sudo install -m 0644 "$saved_proxy" "$live_proxy_config"
    sudo nginx -t
    sudo nginx -s reload
}
cutover() {
    sudo install -m 0644 "$proxy_config" "$live_proxy_config" &&
        sudo nginx -t && sudo nginx -s reload &&
        # Reload signals the master asynchronously. Old workers can still answer with 502.
        [[ $(probe_https /health --fail --retry 8 --retry-delay 1 --retry-max-time 15 \
            --write-out $'\n%{http_code}') == $'{"ok":true}\n200' ]] &&
        [[ $(probe_https /api/auth/providers --fail --output /dev/null --write-out '%{http_code}') == 200 ]]
}
if ! cutover; then
    rollback_nginx
    exit 1
fi
printf 'Existing Nginx HTTPS endpoint reached Dora health and authentication routes.\n'
printf 'Previous Nginx configuration saved at %s\n' "$saved_proxy"
