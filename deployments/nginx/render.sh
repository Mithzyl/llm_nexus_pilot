#!/bin/sh
# Run inside Nginx at startup and after ACME installation. Never pass untrusted
# host values or expand Nginx variables as shell environment variables.
set -eu
umask 077
cd /etc/nexus
# Add the HTTP challenge before initial issuance. Only render a TLS site once
# its own current symlink exists. The input hostname is data, never shell code.
render_domain() {
    case "$1" in
        *[!a-z0-9.-]*|"$NEXUS_HOST") echo "Invalid or duplicate hostname" >&2; exit 1 ;;
    esac
    if [ "${#1}" -gt 253 ] || ! printf '%s\n' "$1" |
        grep -Eq '^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$'; then
        echo "Expected a lower-case DNS name" >&2
        exit 1
    fi
    CERTIFICATE_HOST="$1" envsubst '$CERTIFICATE_HOST' < domain-http.conf.template >> "$candidate"
    if [ -L "/etc/nginx/tls/$1/current" ]; then
        envsubst '$NEXUS_API_HOST $NEXUS_WORKSPACE_HOST' < "$2-https.conf.template" >> "$candidate"
    fi
}

candidate=$(mktemp /tmp/nexus-site.XXXXXXXX)
envsubst '$NEXUS_HOST $PUBLIC_ORIGIN' < site.conf.template > "$candidate"
if [ -n "${NEXUS_API_HOST:-}" ]; then
    render_domain "$NEXUS_API_HOST" api
fi
# A read-only mounted hostname survives restarts and allows a graceful first
# activation without replacing the public API's Nginx container.
if [ -f /etc/nginx/tls/workspace.hostname ]; then
    NEXUS_WORKSPACE_HOST=$(cat /etc/nginx/tls/workspace.hostname)
    export NEXUS_WORKSPACE_HOST
    if [ "$NEXUS_WORKSPACE_HOST" = "${NEXUS_API_HOST:-}" ]; then
        echo "API and workspace must have distinct names" >&2
        exit 1
    fi
    render_domain "$NEXUS_WORKSPACE_HOST" workspace
fi
mv "$candidate" /tmp/site.conf
nginx -t
case "${1:-start}" in
    start) exec nginx -g 'daemon off;' ;;
    reload) exec nginx -s reload ;;
    check) exit 0 ;;
    *) echo "Use start, reload or check" >&2; exit 1 ;;
esac
