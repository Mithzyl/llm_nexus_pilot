#!/bin/sh
# Run inside Nginx at startup and after ACME installation. Never pass untrusted
# host values or expand Nginx variables as shell environment variables.
set -eu
umask 077
cd /etc/nexus
candidate=$(mktemp /tmp/nexus-site.XXXXXXXX)
envsubst '$NEXUS_HOST $PUBLIC_ORIGIN' < site.conf.template > "$candidate"
if [ -n "${NEXUS_API_HOST:-}" ]; then
    case "$NEXUS_API_HOST" in
        *[!a-z0-9.-]*|"$NEXUS_HOST") echo "Invalid or duplicate API hostname" >&2; exit 1 ;;
    esac
    if [ "${#NEXUS_API_HOST}" -gt 253 ] || ! printf '%s\n' "$NEXUS_API_HOST" |
        grep -Eq '^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$'; then
        echo "Expected a lower-case API DNS name" >&2
        exit 1
    fi
    envsubst '$NEXUS_API_HOST' < api-http.conf.template >> "$candidate"
    # The first HTTP challenge must work before a trusted certificate exists.
    if [ -L "/etc/nginx/tls/$NEXUS_API_HOST/current" ]; then
        envsubst '$NEXUS_API_HOST' < api-https.conf.template >> "$candidate"
    fi
fi
mv "$candidate" /tmp/site.conf
nginx -t
case "${1:-start}" in
    start) exec nginx -g 'daemon off;' ;;
    reload) exec nginx -s reload ;;
    check) exit 0 ;;
    *) echo "Use start, reload or check" >&2; exit 1 ;;
esac
