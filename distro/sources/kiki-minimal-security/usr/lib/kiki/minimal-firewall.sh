#!/bin/sh
set -eu
config=/etc/kiki/minimal-firewall.nft
# Only bypass the exact broken CRLF default from release 1.
case "$(sha256sum "$config")" in
    d53da0c1bd9bfa7e9a143f15e21600df11abf9121240b59e44f3bc8c92cbb4c0\ *) config=/usr/lib/kiki/minimal-firewall.nft ;;
esac
exec /usr/sbin/nft -f "$config"
