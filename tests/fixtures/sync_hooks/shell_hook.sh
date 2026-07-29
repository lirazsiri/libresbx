#!/bin/sh
# Standalone host hook: the generated wrapper is the only guest interface.
set -eu

test "${1-}" = sync
host_source="$LIBRESBX_SYNC_TMPDIR/shell-source"
host_result="$LIBRESBX_SYNC_HOST_PROJECT/.libresbx-shell-sync"
guest_result="$LIBRESBX_SYNC_GUEST_ROOT/.libresbx-shell-sync"

printf 'shell:%s\n' "$LIBRESBX_SYNC_REASON" >"$host_source"
"$LIBRESBX_GUEST_EXEC" sh -c '
    set -eu
    destination=$1
    temporary="${destination}.tmp.$$"
    cat >"$temporary"
    mv -f -- "$temporary" "$destination"
' hook "$guest_result" <"$host_source"

host_temporary="${host_result}.tmp.$$"
"$LIBRESBX_GUEST_EXEC" cat -- "$guest_result" >"$host_temporary"
mv -f -- "$host_temporary" "$host_result"
