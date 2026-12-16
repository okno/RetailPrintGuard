#!/bin/sh
set -eu

fail() { printf '%s\n' "$1" >&2; exit 64; }
export LC_ALL=C

case ${CORE_API_ALLOW_HTTP:-false} in
    true|false) ;;
    *) fail "CORE_API_ALLOW_HTTP must be true or false" ;;
esac
case ${CORE_API_ORIGIN:-} in
    https://*) ;;
    http://*) [ "${CORE_API_ALLOW_HTTP:-false}" = true ] || fail "HTTP upstream requires CORE_API_ALLOW_HTTP=true on a private connection" ;;
    *) fail "Configure CORE_API_ORIGIN with the http or https scheme" ;;
esac
authority=${CORE_API_ORIGIN#*://}
# Only an authority may follow the scheme. Check all bytes (including line breaks)
# before substituting site configuration into the nginx template.
case $authority in
    ''|*[!a-zA-Z0-9.:[\]-]*) fail "CORE_API_ORIGIN must contain only a host and optional port" ;;
esac
case $authority in
    \[*\]*)
        host=${authority#\[}; host=${host%%\]*}
        suffix=${authority#*\]}
        case $host in ''|*[!a-fA-F0-9:.]* ) fail "Invalid IPv6 host in CORE_API_ORIGIN" ;; esac
        case $host in *:*) ;; *) fail "Invalid bracketed IPv6 host in CORE_API_ORIGIN" ;; esac
        ;;
    *)
        host=${authority%%:*}
        suffix=${authority#"$host"}
        printf '%s\n' "$host" | grep -Eq '^[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)*$' || fail "Invalid hostname in CORE_API_ORIGIN"
        ;;
esac
case $suffix in
    '') ;;
    :*)
        port=${suffix#:}
        case $port in ''|*[!0-9]*|??????*) fail "Invalid port in CORE_API_ORIGIN" ;; esac
        [ "$port" -gt 0 ] && [ "$port" -le 65535 ] || fail "Invalid port in CORE_API_ORIGIN"
        ;;
    *) fail "Invalid authority in CORE_API_ORIGIN" ;;
esac

# A private IP endpoint can present a certificate for its DNS name.
RPG_CORE_HOST='$proxy_host'
if [ -n "${CORE_API_TLS_NAME:-}" ]; then
    case "$CORE_API_ORIGIN" in https://*) ;; *) fail "CORE_API_TLS_NAME requires HTTPS" ;; esac
    case "$CORE_API_TLS_NAME" in *[!A-Za-z0-9.-]*) fail "Invalid CORE_API_TLS_NAME" ;; esac
    printf '%s\n' "$CORE_API_TLS_NAME" | grep -Eq '^[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)*$' || fail "Invalid CORE_API_TLS_NAME"
    RPG_CORE_HOST="$CORE_API_TLS_NAME"
fi

[ -r /run/tls/fullchain.pem ] && [ -r /run/tls/privkey.pem ] || fail "The web user must be able to read fullchain.pem and privkey.pem in WEB_TLS_DIR"
RPG_CA_FILE=/etc/ssl/certs/ca-certificates.crt
if [ -e /run/tls/core-ca.pem ]; then RPG_CA_FILE=/run/tls/core-ca.pem; fi
export RPG_CA_FILE RPG_CORE_HOST
umask 077
envsubst '${CORE_API_ORIGIN} ${RPG_CA_FILE} ${RPG_CORE_HOST}' < /etc/nginx/rpg.conf.template > /tmp/rpg-nginx.conf
nginx -t -c /tmp/rpg-nginx.conf
exec nginx -c /tmp/rpg-nginx.conf -g 'daemon off;'
