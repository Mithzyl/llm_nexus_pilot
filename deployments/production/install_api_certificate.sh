#!/usr/bin/env bash
# acme.sh --reloadcmd: rotate just the designated site's certificate. Preserve
# existing API invocations without a fourth argument and the original IP pair.
set -euo pipefail
umask 077
domain=${1:?pass the API hostname}
port=${2:?pass the published HTTPS port}
container=${3:-nexuspilot-nginx-1}
site=${4:-api}
[[ $domain =~ ^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$ ]]
[[ $port =~ ^[1-9][0-9]{0,4}$ ]] && (( port <= 65535 )) || exit 2
[[ $container =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]+$ ]]
tls=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/etc/nginx/tls"}}{{.Source}}{{end}}{{end}}' "$container")
[[ $tls == /* && -d $tls && $tls != / ]]
case "$site" in
    api)
        [[ $(docker exec "$container" printenv NEXUS_API_HOST) == "$domain" ]]
        ;;
    workspace)
        [[ $(<"$tls/workspace.hostname") == "$domain" ]]
        ;;
    *) echo "Unknown certificate site" >&2; exit 2 ;;
esac
source_dir=/etc/nexuspilot/$site-acme/$domain
dest=$tls/$domain
[[ ! -L $dest ]]
install -d -m 0700 "$dest"
# Both site hooks regenerate the same Nginx config, so serialize their reloads.
exec 9>"$tls/install.lock"
flock -w 90 9
chain=$source_dir/fullchain.pem
[[ -s $chain && -s $source_dir/privkey.pem ]]
openssl verify -purpose sslserver -verify_hostname "$domain" -untrusted "$chain" "$chain"
openssl x509 -checkend 86400 -noout -in "$chain"
expected=$(openssl x509 -in "$chain" -serial -noout)

# Rotate between two root-private directories on the same filesystem. Atomic
# symlink replacement keeps an interrupted copy from exposing a mixed key pair.
previous=
slot=a
if [[ -L $dest/current ]]; then
    previous=$(readlink "$dest/current")
    case "$previous" in
        a) slot=b ;;
        b) slot=a ;;
        *) echo "Unrecognized active certificate slot" >&2; exit 1 ;;
    esac
elif [[ -e $dest/current ]]; then
    echo "Refusing to replace a non-symlink certificate path" >&2
    exit 1
fi
[[ ! -L $dest/$slot ]]
install -d -m 0700 "$dest/$slot"
install -m 0600 "$chain" "$dest/$slot/fullchain.pem"
install -m 0600 "$source_dir/privkey.pem" "$dest/$slot/privkey.pem"

# Change only the active certificate pointer, never the workspace or other domains.
activate() {
    ln -s "$1" "$dest/next.$$"
    mv -Tf "$dest/next.$$" "$dest/current"
}

# On the first installation, revert to challenge-only HTTP if the TLS reload fails.
rollback() {
    trap - EXIT
    echo "Restoring the previous $site certificate configuration" >&2
    if [[ -n $previous ]]; then
        activate "$previous"
    else
        mv -T "$dest/current" "$dest/failed.$$"
    fi
    docker exec "$container" sh /etc/nexus/render.sh reload
    exit 1
}

activate "$slot"
trap rollback EXIT
docker exec "$container" sh /etc/nexus/render.sh reload
# Check actual host routing as well as certificate trust without any credentials.
site_responds() {
    local -a opts=(--noproxy '*' -sS --max-time 5 --resolve "$domain:$port:127.0.0.1" -o /dev/null -w '%{http_code}')
    if [[ $site == workspace ]]; then
        [[ $(curl "${opts[@]}" "https://$domain:$port/") == 200 ]] &&
            [[ $(curl "${opts[@]}" "https://$domain:$port/api/nexus/auth/me") == 401 ]] &&
            [[ $(curl "${opts[@]}" "https://$domain:$port/v1/models") == 404 ]]
    else
        [[ $(curl "${opts[@]}" "https://$domain:$port/v1/models") == 401 ]]
    fi
}

# Wait for new workers. Check both the exact leaf and normal trust, without a
# bearer credential, DNS override outside loopback, or a paid model request.
for attempt in {1..10}; do
    serial=$(timeout 4 openssl s_client -connect "127.0.0.1:$port" -servername "$domain" \
        </dev/null 2>/dev/null | openssl x509 -serial -noout 2>/dev/null) || serial=
    if [[ $serial == "$expected" ]] && site_responds; then
        trap - EXIT
        echo "$site certificate active; public trust and site routing verified"
        exit 0
    fi
    sleep 1
done
exit 1
