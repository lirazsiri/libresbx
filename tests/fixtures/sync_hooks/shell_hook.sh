#!/bin/sh
# Standalone host hook: the generated wrapper is the only guest interface.
set -eu

test "$#" -eq 1 || exit 64
reason=$1
case "$reason" in
    explicit|post-run|post-exec|pre-stop|pre-remove) ;;
    *) exit 64 ;;
esac
host_result="$LIBRESBX_SYNC_HOST_PROJECT/.libresbx-shell-sync"
guest_result="$LIBRESBX_SYNC_GUEST_ROOT/.libresbx-shell-sync"
host_to_guest="$LIBRESBX_SYNC_TMPDIR/shell-host-to-guest"
guest_to_host="$LIBRESBX_SYNC_TMPDIR/shell-guest-to-host"

mkfifo "$host_to_guest" "$guest_to_host"
"$LIBRESBX_GUEST_EXEC" sh -c '
    set -eu
    destination=$1
    IFS= read -r first
    printf "guest-one:%s\n" "$first"
    IFS= read -r second
    printf "guest-two:%s\n" "$second"
    IFS= read -r third
    final="guest-three:$third"
    temporary="${destination}.tmp.$$"
    printf "%s\n" "$final" >"$temporary"
    mv -f -- "$temporary" "$destination"
    printf "%s\n" "$final"
' hook "$guest_result" <"$host_to_guest" >"$guest_to_host" &
helper_pid=$!
trap 'kill "$helper_pid" 2>/dev/null || :; rm -f "$host_to_guest" "$guest_to_host"' EXIT

exec 3>"$host_to_guest"
exec 4<"$guest_to_host"
printf 'host-one:shell:%s\n' "$reason" >&3
IFS= read -r first_reply <&4
printf 'host-two:%s\n' "$first_reply" >&3
IFS= read -r second_reply <&4
printf 'host-three:%s\n' "$second_reply" >&3
IFS= read -r final_reply <&4
exec 3>&-
exec 4<&-
wait "$helper_pid"

host_temporary="${host_result}.tmp.$$"
printf '%s\n' "$final_reply" >"$host_temporary"
mv -f -- "$host_temporary" "$host_result"
