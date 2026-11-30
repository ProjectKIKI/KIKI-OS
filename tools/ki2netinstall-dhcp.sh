#!/bin/sh
set -eu

case "$1" in
    bound|renew)
        prefix=0
        old_ifs=$IFS
        IFS=.
        for octet in ${subnet:-255.255.255.0}; do
            case "$octet" in
                255) bits=8;; 254) bits=7;; 252) bits=6;; 248) bits=5;;
                240) bits=4;; 224) bits=3;; 192) bits=2;; 128) bits=1;;
                0) bits=0;; *) exit 1;;
            esac
            prefix=$((prefix + bits))
        done
        IFS=$old_ifs
        /bin/busybox ip -4 addr replace "$ip/$prefix" dev "$interface"
        for gateway in ${router:-}; do
            /bin/busybox ip -4 route replace default via "$gateway" dev "$interface"
            break
        done
        : > /etc/resolv.conf
        for server in ${dns:-}; do
            case "$server" in *[!0-9.]*|'') continue;; esac
            printf 'nameserver %s\n' "$server" >> /etc/resolv.conf
        done
        ;;
esac
