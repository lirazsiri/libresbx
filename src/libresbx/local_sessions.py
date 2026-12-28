"""Private dtach-backed terminal sessions for local Microsandbox sandboxes.

The adapter has three deliberately narrow boundaries:

* only provider-generated :class:`SessionId` values address guest artifacts;
* the fixed guest directory is the only dtach namespace LibreSBX inspects;
* all bytes returned by the guest are bounded and parsed as untrusted evidence.

No guest field is ever used to construct a host path, executable, sandbox
selector, or provider argv.  The guest is already allowed to alter its own
filesystem and processes, so malformed state is reported as uncertainty rather
than defended with a second in-guest policy system.
"""

from __future__ import annotations

import errno
import json
import os
import posixpath
import re
import secrets
import selectors
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol

if os.name != "nt":
    import fcntl
    import termios
    import tty

from .dtach_payload import DtachPayloadError, resolve_dtach_payload
from .host_paste import _bounded_run
from .models import CommandOutcome
from .sessions import (
    MAX_RECONCILIATION_WORK_ITEMS,
    MAX_SESSION_FIELD_BYTES,
    MAX_SESSION_RECORDS,
    MAX_SESSION_RESPONSE_BYTES,
    ReconciliationItem,
    ReconciliationResult,
    ReconciliationState,
    SESSION_DISPLAY_COMMAND_METADATA,
    SessionAttachConflict,
    SessionAttachResult,
    SessionAttachment,
    SessionContractError,
    SessionExit,
    SessionId,
    SessionInventory,
    SessionLiveness,
    SessionMetadata,
    SessionRecord,
    SessionUncertainty,
    SessionUncertaintyReason,
    TerminalConnectionOutcome,
    TerminalSpec,
    format_session_command,
    normalize_session_field,
)


GUEST_SESSION_DIRECTORY = "/tmp/.libresbx-dtach-v1"
GUEST_DTACH_DIRECTORY = "/tmp/.libresbx-dtach-payload-v1"
GUEST_DTACH_EXECUTABLE = f"{GUEST_DTACH_DIRECTORY}/dtach"
DTACH_AVAILABILITY_TIMEOUT = 2.0
DTACH_COPY_TIMEOUT = 30.0
SESSION_CONTROL_TIMEOUT = 10.0
SESSION_ATTACH_WAIT_TIMEOUT = 2.0
SESSION_ARTIFACT_LIMIT = 64 * 1024
MAX_SESSION_ATTEMPT_ARTIFACTS = 256
DETACH_SEQUENCE = b"\x10\x11"
DETACH_PREFIX_TIMEOUT = 1.0
_SESSION_ID_RE = re.compile(r"[1-9][0-9]{0,2}\Z")
_EXIT_STATUS_RE = re.compile(rb"(?:0|[1-9][0-9]{0,2})\n?\Z")
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _is_local_session_id(value: str) -> bool:
    return (
        _SESSION_ID_RE.fullmatch(value) is not None
        and int(value) <= MAX_SESSION_RECORDS
    )

_DTACH_AVAILABILITY_LOOKUP = r"""
payload_directory=$1
fallback=$2
system_dtach=$(command -v dtach 2>/dev/null)
case "$system_dtach" in
    /*)
        printf '%s\n' "$system_dtach"
        exit 0
        ;;
    '') ;;
    *) exit 66 ;;
esac
if test -L "$payload_directory"; then
    exit 66
elif test -e "$payload_directory"; then
    test -d "$payload_directory" \
        && test -r "$payload_directory" \
        && test -x "$payload_directory" || exit 66
else
    exit 69
fi
if test -L "$fallback"; then
    exit 66
elif test -e "$fallback"; then
    test -f "$fallback" && test -x "$fallback" || exit 66
    printf '%s\n' "$fallback"
    exit 0
fi
exit 69
""".strip()

_PREPARE_DTACH_STAGE = r"""
payload_directory=$1
stage=$2
umask 077
if test -L "$payload_directory"; then
    exit 66
elif test -e "$payload_directory"; then
    test -d "$payload_directory" \
        && test -r "$payload_directory" \
        && test -w "$payload_directory" \
        && test -x "$payload_directory" || exit 66
else
    if ! mkdir "$payload_directory"; then
        test -e "$payload_directory" \
            || test -L "$payload_directory" \
            || exit 67
    fi
fi
test ! -L "$payload_directory" \
    && test -d "$payload_directory" \
    && test -r "$payload_directory" \
    && test -w "$payload_directory" \
    && test -x "$payload_directory" || exit 66
chmod 700 "$payload_directory" || exit 67
test ! -e "$stage" && test ! -L "$stage" || exit 68
""".strip()

# A Windows copy can arrive root-owned without an executable bit.
# Give the guest user an executable stage before normal publication.
_MAKE_DTACH_EXECUTABLE = r"""
payload_directory=$1
stage=$2
test -d "$payload_directory" && test ! -L "$payload_directory" || exit 66
test -f "$stage" && test ! -L "$stage" || exit 67
test ! -x "$stage" || exit 0
temporary=$(mktemp "$payload_directory/.executable.XXXXXXXX") || exit 69
trap 'rm -f "$temporary"' EXIT
cat "$stage" > "$temporary" && chmod 700 "$temporary" || exit 70
mv -f "$temporary" "$stage" || exit 69
""".strip()

_PUBLISH_DTACH_STAGE = r"""
payload_directory=$1
stage=$2
fallback=$3
test -d "$payload_directory" && test ! -L "$payload_directory" || exit 66
test -f "$stage" && test ! -L "$stage" || exit 67
if test -L "$fallback"; then
    exit 66
elif test -e "$fallback"; then
    test -f "$fallback" && test -x "$fallback" || exit 66
    printf '%s\n' "$fallback"
    exit 0
fi
mv -f "$stage" "$fallback" || exit 69
test -f "$fallback" && test ! -L "$fallback" && test -x "$fallback" || exit 70
printf '%s\n' "$fallback"
""".strip()

_CLEAN_DTACH_STAGE = r"""
payload_directory=$1
stage=$2
test -d "$payload_directory" && test ! -L "$payload_directory" || exit 66
if test -e "$stage" || test -L "$stage"; then
    test -f "$stage" && test ! -L "$stage" || exit 67
    rm -f "$stage" || exit 68
fi
""".strip()

_INITIALIZE_SESSION = r"""
state=$1
session=$2
document=$3
umask 077
if ! mkdir "$state" 2>/dev/null; then
    test -d "$state" && test ! -L "$state" || exit 76
fi
chmod 700 "$state" || exit 76
admission="$state/.admission"
mkdir "$admission" 2>/dev/null || exit 78
trap 'rmdir "$admission" 2>/dev/null || :' EXIT HUP INT TERM
count=0
for existing in "$state"/[A-Za-z0-9]*.json; do
    test -e "$existing" || test -L "$existing" || continue
    count=$((count + 1))
    test "$count" -lt 256 || exit 77
done
metadata="$state/$session.json"
temporary="$state/$session.json.new"
claim="$state/$session.claim"
socket="$state/$session.socket"
status="$state/$session.exit"
status_temporary="$state/$session.exit.new"
group="$state/$session.pgid"
group_temporary="$state/$session.pgid.new"
test ! -e "$metadata" && test ! -L "$metadata" \
    && test ! -e "$temporary" && test ! -L "$temporary" \
    && test ! -e "$claim" && test ! -L "$claim" \
    && test ! -e "$socket" && test ! -L "$socket" \
    && test ! -e "$status" && test ! -L "$status" \
    && test ! -e "$status_temporary" && test ! -L "$status_temporary" \
    && test ! -e "$group" && test ! -L "$group" \
    && test ! -e "$group_temporary" && test ! -L "$group_temporary" \
    || exit 75
for attempt in "$state/$session".attach-*.ready \
    "$state/$session".attach-*.ready.new; do
    test ! -e "$attempt" && test ! -L "$attempt" || exit 75
done
set -C
printf '%s' "$document" >"$temporary" || exit 75
set +C
chmod 600 "$temporary" || exit 76
mv "$temporary" "$metadata" || exit 76
""".strip()

_WORKLOAD_WRAPPER = r"""
state=$1
session=$2
shift 2
socket="$state/$session.socket"
status="$state/$session.exit"
temporary="$state/$session.exit.new"
group="$state/$session.pgid"
group_temporary="$state/$session.pgid.new"
umask 077
parse_proc_stat() {
    set -- $1
    test "$#" -ge 22 || return 1
    parsed_pid=$1
    parsed_parent=$4
    parsed_group=$5
    parsed_session=$6
    parsed_start=${22}
}
workload_stat=$(cat "/proc/$$/stat" 2>/dev/null) || exit 72
parse_proc_stat "$workload_stat" || exit 72
test "$parsed_pid" = "$$" && test "$parsed_group" = "$$" \
    && test "$parsed_session" = "$$" || exit 72
workload_start=$parsed_start
master=$parsed_parent
master_stat=$(cat "/proc/$master/stat" 2>/dev/null) || exit 72
parse_proc_stat "$master_stat" || exit 72
test "$parsed_pid" = "$master" && test "$parsed_group" = "$master" \
    && test "$parsed_session" = "$master" || exit 72
master_start=$parsed_start
test -S "$socket" && test ! -L "$socket" || exit 72
socket_identity=$(stat -Lc '%d %i' "$socket" 2>/dev/null) || exit 72
socket_device=${socket_identity%% *}
socket_inode=${socket_identity#* }
test "$socket_device $socket_inode" = "$socket_identity" \
    && test -n "$socket_device" && test -n "$socket_inode" || exit 72
printf '%s %s %s %s %s %s\n' \
    "$$" "$workload_start" "$master" "$master_start" \
    "$socket_device" "$socket_inode" \
    >"$group_temporary" || exit 72
chmod 600 "$group_temporary" 2>/dev/null || :
mv -f "$group_temporary" "$group" || exit 72
trap ':' INT
"$@"
code=$?
umask 077
rm -f "$group" "$group_temporary"
printf '%s\n' "$code" >"$temporary"
chmod 600 "$temporary" 2>/dev/null || :
mv -f "$temporary" "$status"
rm -f "$socket"
exit "$code"
""".strip()

_WORKLOAD_CWD_WRAPPER = r"""
directory=$1
shift
cd -- "$directory" || exit 72
exec "$@"
""".strip()

_ATTACHMENT_CLAIM_FUNCTIONS = r"""
acquire_claim() {
    mkdir "$claim" 2>/dev/null || return 73
    chmod 700 "$claim" || return 72
    set -C
    printf '%s\n' "$owner" >"$claim/owner" || return 72
    set +C
    chmod 600 "$claim/owner" || return 72
}
release_claim() {
    test -d "$claim" && test ! -L "$claim" || return
    test -f "$claim/owner" && test ! -L "$claim/owner" || return
    test "$(cat "$claim/owner" 2>/dev/null)" = "$owner" || return
    rm -f "$claim/owner"
    rmdir "$claim" 2>/dev/null || :
}
""".strip()

_ATTACHMENT_IDENTITY_FUNCTIONS = r"""
parse_proc_stat() {
    set -- $1
    test "$#" -ge 22 || return 1
    parsed_pid=$1
    parsed_parent=$4
    parsed_group=$5
    parsed_session=$6
    parsed_start=${22}
}
publish_attachment_ready() {
    wrapper_stat=$(cat "/proc/$$/stat" 2>/dev/null) || return 1
    parse_proc_stat "$wrapper_stat" || return 1
    test "$parsed_pid" = "$$" || return 1
    wrapper_start=$parsed_start
    client_stat=$(cat "/proc/$client/stat" 2>/dev/null) || return 1
    parse_proc_stat "$client_stat" || return 1
    test "$parsed_pid" = "$client" && test "$parsed_parent" = "$$" || return 1
    client_start=$parsed_start
    umask 077
    set -C
    printf '%s %s %s %s\n' \
        "$$" "$wrapper_start" "$client" "$client_start" \
        >"$ready_temporary" || return 1
    set +C
    chmod 600 "$ready_temporary" 2>/dev/null || :
    mv "$ready_temporary" "$ready" || return 1
}
""".strip()

_VERIFY_RUNTIME_IDENTITY_FUNCTIONS = r"""
parse_proc_stat() {
    set -- $1
    test "$#" -ge 22 || return 1
    parsed_pid=$1
    parsed_parent=$4
    parsed_group=$5
    parsed_session=$6
    parsed_start=${22}
}
is_decimal() {
    case "$1" in
        ''|*[!0-9]*) return 1 ;;
        *) return 0 ;;
    esac
}
is_positive_decimal() {
    is_decimal "$1" && test "$1" != 0
}
verify_runtime_identity() {
    test -f "$group" && test ! -L "$group" || return 1
    IFS=' ' read -r pgrp workload_start master master_start \
        socket_device socket_inode extra <"$group" || return 1
    test ! -L "$group" && test -z "$extra" || return 1
    is_positive_decimal "$pgrp" \
        && is_positive_decimal "$workload_start" \
        && is_positive_decimal "$master" \
        && is_positive_decimal "$master_start" \
        && is_decimal "$socket_device" \
        && is_positive_decimal "$socket_inode" || return 1
    test "$pgrp" -gt 1 || return 1
    workload_stat=$(cat "/proc/$pgrp/stat" 2>/dev/null) || return 1
    parse_proc_stat "$workload_stat" || return 1
    test "$parsed_pid" = "$pgrp" && test "$parsed_parent" = "$master" \
        && test "$parsed_group" = "$pgrp" \
        && test "$parsed_session" = "$pgrp" \
        && test "$parsed_start" = "$workload_start" || return 1
    master_stat=$(cat "/proc/$master/stat" 2>/dev/null) || return 1
    parse_proc_stat "$master_stat" || return 1
    test "$parsed_pid" = "$master" && test "$parsed_group" = "$master" \
        && test "$parsed_session" = "$master" \
        && test "$parsed_start" = "$master_start" || return 1
    test "/proc/$master/exe" -ef "$dtach" || return 1
    master_mode=$(tr '\012\000' '\036\012' \
        <"/proc/$master/cmdline" 2>/dev/null \
        | sed -n '2p') || return 1
    master_socket=$(tr '\012\000' '\036\012' \
        <"/proc/$master/cmdline" 2>/dev/null \
        | sed -n '3p') || return 1
    test "$master_mode" = -c && test "$master_socket" = "$socket" || return 1
    test -S "$socket" && test ! -L "$socket" || return 1
    current_socket_identity=$(stat -Lc '%d %i' "$socket" 2>/dev/null) \
        || return 1
    test "$current_socket_identity" = "$socket_device $socket_inode" \
        || return 1
}
verify_attachment_identity() {
    test -f "$ready" && test ! -L "$ready" || return 1
    IFS=' ' read -r wrapper wrapper_start client client_start extra \
        <"$ready" || return 1
    test -z "$extra" || return 1
    is_positive_decimal "$wrapper" \
        && is_positive_decimal "$wrapper_start" \
        && is_positive_decimal "$client" \
        && is_positive_decimal "$client_start" || return 1
    wrapper_stat=$(cat "/proc/$wrapper/stat" 2>/dev/null) || return 1
    parse_proc_stat "$wrapper_stat" || return 1
    test "$parsed_pid" = "$wrapper" \
        && test "$parsed_start" = "$wrapper_start" || return 1
    test "/proc/$wrapper/exe" -ef /bin/sh || return 1
    wrapper_label=$(tr '\012\000' '\036\012' \
        <"/proc/$wrapper/cmdline" 2>/dev/null \
        | sed -n '4p') || return 1
    wrapper_state=$(tr '\012\000' '\036\012' \
        <"/proc/$wrapper/cmdline" 2>/dev/null \
        | sed -n '5p') || return 1
    wrapper_session=$(tr '\012\000' '\036\012' \
        <"/proc/$wrapper/cmdline" 2>/dev/null \
        | sed -n '6p') || return 1
    wrapper_owner=$(tr '\012\000' '\036\012' \
        <"/proc/$wrapper/cmdline" 2>/dev/null \
        | sed -n '7p') || return 1
    wrapper_dtach=$(tr '\012\000' '\036\012' \
        <"/proc/$wrapper/cmdline" 2>/dev/null \
        | sed -n "${wrapper_dtach_argument}p") || return 1
    test "$wrapper_label" = "$expected_wrapper_label" \
        && test "$wrapper_state" = "$state" \
        && test "$wrapper_session" = "$session" \
        && test "$wrapper_owner" = "$owner" \
        && test "$wrapper_dtach" = "$dtach" || return 1
    client_stat=$(cat "/proc/$client/stat" 2>/dev/null) || return 1
    parse_proc_stat "$client_stat" || return 1
    test "$parsed_pid" = "$client" && test "$parsed_parent" = "$wrapper" \
        && test "$parsed_start" = "$client_start" || return 1
    test "/proc/$client/exe" -ef "$dtach" || return 1
    client_mode=$(tr '\012\000' '\036\012' \
        <"/proc/$client/cmdline" 2>/dev/null \
        | sed -n '2p') || return 1
    client_socket=$(tr '\012\000' '\036\012' \
        <"/proc/$client/cmdline" 2>/dev/null \
        | sed -n '3p') || return 1
    test "$client_mode" = "$expected_client_mode" \
        && test "$client_socket" = "$socket" || return 1
}
""".strip()

_START_ATTACHMENT = rf"""
state=$1
session=$2
owner=$3
workload_wrapper=$4
dtach=$5
shift 5
metadata="$state/$session.json"
claim="$state/$session.claim"
socket="$state/$session.socket"
status="$state/$session.exit"
group="$state/$session.pgid"
{_ATTACHMENT_CLAIM_FUNCTIONS}
trap release_claim EXIT
trap 'exit 74' HUP INT TERM
test -f "$metadata" || exit 70
test ! -e "$socket" && test ! -f "$status" || exit 72
acquire_claim || exit $?
"$dtach" -c "$socket" -E -z -r winch \
    /bin/sh -c "$workload_wrapper" libresbx-workload "$state" "$session" "$@"
""".strip()

_ATTACH_EXISTING = rf"""
state=$1
session=$2
owner=$3
dtach=$4
metadata="$state/$session.json"
socket="$state/$session.socket"
status="$state/$session.exit"
ready="$state/$session.attach-$owner.ready"
ready_temporary="$ready.new"
client=
{_ATTACHMENT_IDENTITY_FUNCTIONS}
cleanup_attach() {{
    rm -f "$ready" "$ready_temporary"
    if test -n "$client"; then
        kill "$client" 2>/dev/null || :
    fi
}}
trap cleanup_attach EXIT
trap 'cleanup_attach; exit 74' HUP INT TERM
test -f "$metadata" || exit 70
test ! -f "$status" || exit 71
test -S "$socket" && test ! -L "$socket" || exit 72
test ! -e "$ready" && test ! -L "$ready" \
    && test ! -e "$ready_temporary" && test ! -L "$ready_temporary" \
    || exit 72
exec 3<&0 4>&1 5>&2
"$dtach" -a "$socket" -E -z -r winch <&3 >&4 2>&5 &
client=$!
exec 3<&- 4>&- 5>&-
case "$(uname -m)" in
    x86_64) select_syscall=23; pselect_syscall=270 ;;
    aarch64|arm64) select_syscall=; pselect_syscall=72 ;;
    *) exit 72 ;;
esac
count=0
while test "$count" -lt 200; do
    client_stat=$(cat "/proc/$client/stat" 2>/dev/null) || break
    set -- $client_stat
    test "$#" -ge 22 && test "$1" = "$client" || break
    client_start=${{22}}
    syscall_number=
    IFS=' ' read -r syscall_number _syscall_arguments \
        <"/proc/$client/syscall" 2>/dev/null || :
    if test "$syscall_number" = "$pselect_syscall" \
        || {{ test -n "$select_syscall" && test "$syscall_number" = "$select_syscall"; }}; then
        test "/proc/$client/exe" -ef "$dtach" || exit 72
        client_mode=$(tr '\000' '\n' <"/proc/$client/cmdline" 2>/dev/null \
            | sed -n '2p') || exit 72
        client_socket=$(tr '\000' '\n' <"/proc/$client/cmdline" 2>/dev/null \
            | sed -n '3p') || exit 72
        if test "$client_mode" = -a && test "$client_socket" = "$socket"; then
            publish_attachment_ready || exit 72
            wait "$client"
            code=$?
            client=
            exit "$code"
        fi
    fi
    sleep 0.01
    count=$((count + 1))
done
wait "$client" 2>/dev/null
code=$?
client=
test "$code" -ne 0 && exit "$code"
exit 72
""".strip()

_RELEASE_ATTACHMENT = r"""
state=$1
session=$2
owner=$3
claim="$state/$session.claim"
test -d "$claim" && test ! -L "$claim" || exit 0
test -f "$claim/owner" && test ! -L "$claim/owner" || exit 0
test "$(cat "$claim/owner" 2>/dev/null)" = "$owner" || exit 0
rm -f "$claim/owner"
rmdir "$claim" 2>/dev/null || :
""".strip()

_CLEAN_FAILED_START = r"""
state=$1
session=$2
owner=$3
claim="$state/$session.claim"
socket="$state/$session.socket"
status="$state/$session.exit"
status_temporary="$state/$session.exit.new"
group="$state/$session.pgid"
group_temporary="$state/$session.pgid.new"
ready="$state/$session.attach-$owner.ready"
ready_temporary="$ready.new"
test ! -S "$socket" && test ! -f "$status" || exit 73
if test -e "$claim" || test -L "$claim"; then
    test -d "$claim" && test ! -L "$claim" || exit 73
    test -f "$claim/owner" && test ! -L "$claim/owner" || exit 73
    test "$(cat "$claim/owner" 2>/dev/null)" = "$owner" || exit 73
    rm -f "$claim/owner"
    rmdir "$claim" 2>/dev/null || exit 73
fi
rm -f "$ready" "$ready_temporary" "$group" "$group_temporary" \
    "$status_temporary" "$state/$session.json.new" "$state/$session.json"
""".strip()

_LIST_SESSIONS = rf"""
state=$1
if test -L "$state"; then
    exit 74
elif test ! -e "$state"; then
    exit 0
elif ! test -d "$state" || ! test -r "$state" || ! test -x "$state"; then
    exit 74
fi
# Reserve space for IDs, flags, delimiters and status even if metadata
# exhausts the remaining budget. An empty document is an uncertain record.
remaining={MAX_SESSION_RESPONSE_BYTES - 20 * MAX_SESSION_RECORDS}
for metadata in "$state"/[A-Za-z0-9]*.json; do
    test -f "$metadata" || continue
    name=${{metadata##*/}}
    session=${{name%.json}}
    case "$session" in
        [1-9]|[1-9][0-9]|[1-9][0-9][0-9]) ;;
        *) continue ;;
    esac
    printf '%s\0' "$session"
    if test ! -L "$metadata"; then
        size=$(wc -c < "$metadata" 2>/dev/null) || size=0
        if test "$size" -le {SESSION_ARTIFACT_LIMIT} && test "$size" -le "$remaining"; then
            remaining=$((remaining - size))
            head -c "$((size))" "$metadata" 2>/dev/null | tr '\000' '\001'
        fi
    fi
    printf '\0'
    test -S "$state/$session.socket" && printf '1' || printf '0'
    printf '\0'
    test -x "$state/$session.socket" && printf '1' || printf '0'
    printf '\0'
    if test -f "$state/$session.exit"; then
        printf '1\0'
        if test ! -L "$state/$session.exit"; then
            head -c 5 "$state/$session.exit" 2>/dev/null | tr '\000' '\001'
        fi
    else
        printf '0\0'
    fi
    printf '\0'
done
""".strip()

_WAIT_ATTACHMENT_READY = r"""
state=$1
session=$2
owner=$3
metadata="$state/$session.json"
claim="$state/$session.claim"
socket="$state/$session.socket"
status="$state/$session.exit"
group="$state/$session.pgid"
dtach=$4
{_VERIFY_RUNTIME_IDENTITY_FUNCTIONS}
count=0
while test "$count" -lt 200; do
    test -f "$metadata" || exit 70
    test ! -f "$status" || exit 71
    if test -L "$claim"; then
        exit 72
    elif test -d "$claim"; then
        if test -e "$claim/owner" || test -L "$claim/owner"; then
            test -f "$claim/owner" && test ! -L "$claim/owner" || exit 72
            observed=$(cat "$claim/owner" 2>/dev/null) || exit 72
        else
            observed=
        fi
        if test -n "$observed" && test "$observed" != "$owner"; then
            exit 73
        fi
        if test "$observed" = "$owner" \
            && test -S "$socket" && test -x "$socket"; then
            if test -f "$group" && test ! -L "$group"; then
                verify_runtime_identity || exit 72
                exit 0
            fi
        fi
    fi
    sleep 0.01
    count=$((count + 1))
done
exit 72
""".replace(
    "{_VERIFY_RUNTIME_IDENTITY_FUNCTIONS}",
    _VERIFY_RUNTIME_IDENTITY_FUNCTIONS,
).strip()

_WAIT_SHARED_ATTACHMENT_READY = r"""
state=$1
session=$2
owner=$3
dtach=$4
metadata="$state/$session.json"
socket="$state/$session.socket"
status="$state/$session.exit"
ready="$state/$session.attach-$owner.ready"
ready_temporary="$ready.new"
group="$state/$session.pgid"
expected_wrapper_label=libresbx-session-attach
expected_client_mode=-a
wrapper_dtach_argument=8
{_VERIFY_RUNTIME_IDENTITY_FUNCTIONS}
count=0
while test "$count" -lt 200; do
    test -f "$metadata" || exit 70
    test ! -f "$status" || exit 71
    test -S "$socket" && test ! -L "$socket" || exit 72
    if test -e "$ready" || test -L "$ready"; then
        verify_attachment_identity || exit 72
        rm -f "$ready" "$ready_temporary" || exit 72
        exit 0
    fi
    sleep 0.01
    count=$((count + 1))
done
exit 72
""".replace(
    "{_VERIFY_RUNTIME_IDENTITY_FUNCTIONS}",
    _VERIFY_RUNTIME_IDENTITY_FUNCTIONS,
).strip()

_TERMINATE_SESSION = r"""
state=$1
session=$2
dtach=$3
socket="$state/$session.socket"
status="$state/$session.exit"
group="$state/$session.pgid"
{_VERIFY_RUNTIME_IDENTITY_FUNCTIONS}
test ! -f "$status" || exit 0
test -S "$socket" && test ! -L "$socket" || exit 72
verify_runtime_identity || exit 72
# Recheck immutable process identity immediately before the bounded effect.
workload_stat=$(cat "/proc/$pgrp/stat" 2>/dev/null) || exit 72
set -- $workload_stat
test "$#" -ge 22 && test "$1" = "$pgrp" \
    && test "$4" = "$master" && test "$5" = "$pgrp" \
    && test "$6" = "$pgrp" && test "${22}" = "$workload_start" \
    || exit 72
kill -INT "-$pgrp" 2>/dev/null || exit 72
count=0
while test "$count" -lt 200; do
    test -f "$status" && exit 0
    sleep 0.01
    count=$((count + 1))
done
exit 79
""".replace(
    "{_VERIFY_RUNTIME_IDENTITY_FUNCTIONS}",
    _VERIFY_RUNTIME_IDENTITY_FUNCTIONS,
).strip()

_ACKNOWLEDGE_SESSION = r"""
state=$1
session=$2
metadata="$state/$session.json"
temporary="$state/$session.json.new"
claim="$state/$session.claim"
socket="$state/$session.socket"
status="$state/$session.exit"
status_temporary="$state/$session.exit.new"
group="$state/$session.pgid"
group_temporary="$state/$session.pgid.new"
test -d "$state" && test ! -L "$state" || exit 72
admission="$state/.admission"
mkdir "$admission" 2>/dev/null || exit 73
trap 'rmdir "$admission" 2>/dev/null || :' EXIT HUP INT TERM
if test ! -e "$metadata" && test ! -L "$metadata" \
    && test ! -e "$status" && test ! -L "$status" \
    && test ! -e "$temporary" && test ! -L "$temporary" \
    && test ! -e "$claim" && test ! -L "$claim" \
    && test ! -e "$socket" && test ! -L "$socket" \
    && test ! -e "$status_temporary" && test ! -L "$status_temporary" \
    && test ! -e "$group" && test ! -L "$group" \
    && test ! -e "$group_temporary" && test ! -L "$group_temporary"; then
    found_attempt=
    for attempt in "$state/$session".attach-*.ready \
        "$state/$session".attach-*.ready.new; do
        if test -e "$attempt" || test -L "$attempt"; then
            found_attempt=1
            break
        fi
    done
    test -n "$found_attempt" || exit 0
fi
test ! -e "$status_temporary" && test ! -L "$status_temporary" || exit 72
test ! -e "$group" && test ! -L "$group" || exit 72
test ! -e "$group_temporary" && test ! -L "$group_temporary" || exit 72
attempt_count=0
for attempt in "$state/$session".attach-*.ready \
    "$state/$session".attach-*.ready.new; do
    test -e "$attempt" || test -L "$attempt" || continue
    attempt_count=$((attempt_count + 1))
    test "$attempt_count" -le {MAX_SESSION_ATTEMPT_ARTIFACTS} || exit 72
    test -f "$attempt" && test ! -L "$attempt" || exit 72
done
for attempt in "$state/$session".attach-*.ready \
    "$state/$session".attach-*.ready.new; do
    test -e "$attempt" || test -L "$attempt" || continue
    rm -f "$attempt" || exit 74
done
if test ! -e "$metadata" && test ! -L "$metadata" \
    && test ! -e "$status" && test ! -L "$status" \
    && test ! -e "$temporary" && test ! -L "$temporary" \
    && test ! -e "$claim" && test ! -L "$claim" \
    && test ! -e "$socket" && test ! -L "$socket"; then
    exit 0
fi
test -f "$metadata" && test ! -L "$metadata" || exit 72
test -f "$status" && test ! -L "$status" || exit 72
test ! -e "$temporary" && test ! -L "$temporary" || exit 72
test ! -e "$claim" && test ! -L "$claim" || exit 72
test ! -e "$socket" && test ! -L "$socket" || exit 72
rm -f "$status" || exit 74
rm -f "$metadata" || exit 74
""".replace(
    "{MAX_SESSION_ATTEMPT_ARTIFACTS}",
    str(MAX_SESSION_ATTEMPT_ARTIFACTS),
).strip()


class LocalSessionError(SessionContractError):
    """A safe host-authored local session adapter failure."""


class BoundedRunner(Protocol):
    def __call__(
        self,
        argv: Sequence[str],
        *,
        timeout: float | None,
        output_limit: int,
        environment: Mapping[str, str] | None = None,
    ) -> subprocess.CompletedProcess[bytes]: ...


class GuestSessionTransport(Protocol):
    """Exact guest-command transport, implemented by Microsandbox and fakes."""

    def capture(
        self,
        sandbox: str,
        command: Sequence[str],
        *,
        timeout: float,
        output_limit: int,
    ) -> subprocess.CompletedProcess[bytes]: ...

    def open_terminal(
        self,
        sandbox: str,
        command: Sequence[str],
        terminal: TerminalSpec,
    ) -> RawPtyProcess: ...

    def copy_to_guest(
        self,
        sandbox: str,
        host_path: str,
        guest_path: str,
        *,
        timeout: float,
        output_limit: int,
    ) -> subprocess.CompletedProcess[bytes]: ...


@dataclass(frozen=True)
class MicrosandboxSessionTransport:
    """Run fixed guest argv through one trusted local ``msb`` executable."""

    executable: str
    environment: Mapping[str, str]
    run_bounded: BoundedRunner = _bounded_run
    popen: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen

    def __post_init__(self) -> None:
        if not os.path.isabs(self.executable):
            raise ValueError("Microsandbox executable must be an absolute path")
        object.__setattr__(self, "environment", dict(self.environment))

    def capture(
        self,
        sandbox: str,
        command: Sequence[str],
        *,
        timeout: float,
        output_limit: int,
    ) -> subprocess.CompletedProcess[bytes]:
        return self.run_bounded(
            (
                self.executable,
                "exec",
                "--no-tty",
                "--quiet",
                "--stream",
                sandbox,
                "--",
                *command,
            ),
            timeout=timeout,
            output_limit=output_limit,
            environment=self.environment,
        )

    def open_terminal(
        self,
        sandbox: str,
        command: Sequence[str],
        terminal: TerminalSpec,
    ) -> RawPtyProcess:
        return RawPtyProcess.start(
            (
                self.executable,
                "exec",
                "--quiet",
                "--tty",
                "--env",
                f"TERM={terminal.term}",
                sandbox,
                "--",
                *command,
            ),
            environment=self.environment,
            terminal=terminal,
            popen=self.popen,
        )

    def copy_to_guest(
        self,
        sandbox: str,
        host_path: str,
        guest_path: str,
        *,
        timeout: float,
        output_limit: int,
    ) -> subprocess.CompletedProcess[bytes]:
        return self.run_bounded(
            (
                self.executable,
                "copy",
                host_path,
                f"{sandbox}:{guest_path}",
            ),
            timeout=timeout,
            output_limit=output_limit,
            environment=self.environment,
        )


def _make_controlling_terminal() -> None:
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)
    os.tcsetpgrp(0, os.getpgrp())


def _terminal_size_payload(terminal: TerminalSpec) -> bytes:
    return (
        terminal.rows.to_bytes(2, sys.byteorder)
        + terminal.columns.to_bytes(2, sys.byteorder)
        + b"\0" * 4
    )


class RawPtyProcess:
    """One host PTY connected only to an ``msb exec --tty`` attachment."""

    def __init__(
        self,
        process: subprocess.Popen[bytes],
        master_fd: int,
    ) -> None:
        self._process = process
        self._master_fd = master_fd
        self._closed = False

    @classmethod
    def start(
        cls,
        argv: Sequence[str],
        *,
        environment: Mapping[str, str],
        terminal: TerminalSpec,
        popen: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen,
    ) -> RawPtyProcess:
        if os.name == "nt":
            from .windows_terminal import WindowsTerminal

            return WindowsTerminal(argv, environment, (terminal.columns, terminal.rows))
        master_fd, slave_fd = os.openpty()
        try:
            fcntl.ioctl(
                slave_fd,
                termios.TIOCSWINSZ,
                _terminal_size_payload(terminal),
            )
            process = popen(
                tuple(argv),
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                env=dict(environment),
                close_fds=True,
                start_new_session=True,
                preexec_fn=_make_controlling_terminal,
            )
        except BaseException:
            os.close(master_fd)
            os.close(slave_fd)
            raise
        os.close(slave_fd)
        return cls(process, master_fd)

    def fileno(self) -> int:
        if self._closed:
            return -1
        return self._master_fd

    def poll(self) -> int | None:
        return self._process.poll()

    def wait(self, timeout: float | None = None) -> int:
        return self._process.wait(timeout=timeout)

    def read(self, maximum_bytes: int) -> bytes:
        if self._closed:
            return b""
        try:
            return os.read(self._master_fd, maximum_bytes)
        except OSError as error:
            if error.errno in {errno.EBADF, errno.EIO}:
                return b""
            raise

    def write(self, data: bytes) -> None:
        if self._closed:
            raise BrokenPipeError("terminal attachment is closed")
        view = memoryview(data)
        while view:
            try:
                written = os.write(self._master_fd, view)
            except OSError as error:
                if error.errno in {errno.EBADF, errno.EIO, errno.EPIPE}:
                    raise BrokenPipeError(
                        "terminal attachment is closed"
                    ) from error
                raise
            view = view[written:]

    def resize(self, terminal: TerminalSpec) -> None:
        if self._closed:
            raise BrokenPipeError("terminal attachment is closed")
        fcntl.ioctl(
            self._master_fd,
            termios.TIOCSWINSZ,
            _terminal_size_payload(terminal),
        )

    def signal_client(self, received: int) -> None:
        """Signal only the host-side transport process, never the dtach master."""

        if self._process.poll() is None:
            try:
                if sys.platform == "darwin":
                    from .darwin_processes import signal_group

                    signal_group(self._process.pid, received)
                else:
                    os.killpg(self._process.pid, received)
            except ProcessLookupError:
                pass

    def detach(self) -> None:
        """Hang up only the host-side attachment, never the dtach master."""

        if self._closed:
            return
        os.close(self._master_fd)
        self._closed = True
        self.signal_client(signal.SIGHUP)
        try:
            self._process.wait(timeout=SESSION_ATTACH_WAIT_TIMEOUT)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(self._process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            self._process.wait()

    def close_after_exit(self) -> None:
        if not self._closed:
            os.close(self._master_fd)
            self._closed = True


@dataclass(frozen=True)
class DetachInputResult:
    """Bytes to forward and whether one complete client detach was consumed."""

    data: bytes
    detached: bool


class DetachInput:
    """Streaming recognizer for the sole LibreSBX client sequence."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._clock = clock
        self._pending_prefix = False
        self._deadline: float | None = None
        self._detached = False

    def feed(self, data: bytes) -> DetachInputResult:
        if self._detached:
            return DetachInputResult(b"", True)
        forwarded = bytearray(self.flush_expired())
        for byte in data:
            if self._pending_prefix:
                if byte == DETACH_SEQUENCE[1]:
                    self._pending_prefix = False
                    self._deadline = None
                    self._detached = True
                    return DetachInputResult(bytes(forwarded), True)
                forwarded.append(DETACH_SEQUENCE[0])
                self._pending_prefix = False
                self._deadline = None
            if byte == DETACH_SEQUENCE[0]:
                self._pending_prefix = True
                self._deadline = self._clock() + DETACH_PREFIX_TIMEOUT
            else:
                forwarded.append(byte)
        return DetachInputResult(bytes(forwarded), False)

    def wait_timeout(self) -> float | None:
        if self._deadline is None:
            return None
        return max(0.0, self._deadline - self._clock())

    def flush_expired(self) -> bytes:
        if (
            not self._pending_prefix
            or self._deadline is None
            or self._clock() < self._deadline
        ):
            return b""
        self._pending_prefix = False
        self._deadline = None
        return DETACH_SEQUENCE[:1]

    def finish(self) -> bytes:
        if self._detached or not self._pending_prefix:
            return b""
        self._pending_prefix = False
        self._deadline = None
        return DETACH_SEQUENCE[:1]


def _current_terminal(input_fd: int, environment: Mapping[str, str]) -> TerminalSpec:
    size = os.get_terminal_size(input_fd)
    return TerminalSpec(
        size.lines,
        size.columns,
        environment.get("TERM") or "xterm-256color",
    )


def _write_all(descriptor: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(descriptor, view)
        view = view[written:]


def relay_local_terminal(
    connection: LocalSessionConnection,
    *,
    input_fd: int | None = None,
    output_fd: int | None = None,
    environment: Mapping[str, str] | None = None,
) -> TerminalConnectionOutcome:
    """Relay one local attachment in raw mode until exit or Ctrl-P Ctrl-Q."""

    if os.name == "nt":
        try:
            if connection._endpoint.relay(DetachInput()):
                return connection.disconnect()
            return connection._finished_outcome()
        except (OSError, ValueError, subprocess.SubprocessError):
            return connection._lost_outcome()

    host_input = sys.stdin.fileno() if input_fd is None else input_fd
    host_output = sys.stdout.fileno() if output_fd is None else output_fd
    terminal_environment = os.environ if environment is None else environment
    original_mode = termios.tcgetattr(host_input)
    previous_handlers: dict[int, signal.Handlers] = {}
    resize_pending = False
    suspend_pending = False
    continue_pending = False
    termination_pending: int | None = None
    parser = DetachInput()
    selector: selectors.BaseSelector | None = None

    def request_termination(received: int, _frame: object) -> None:
        nonlocal termination_pending
        if termination_pending is None:
            termination_pending = received

    def request_resize(_received: int, _frame: object) -> None:
        nonlocal resize_pending
        resize_pending = True

    def request_suspend(_received: int, _frame: object) -> None:
        nonlocal suspend_pending
        suspend_pending = True

    def request_continue(_received: int, _frame: object) -> None:
        nonlocal continue_pending
        continue_pending = True

    def resume_client() -> None:
        nonlocal continue_pending, resize_pending
        tty.setraw(host_input, termios.TCSANOW)
        connection.resize(_current_terminal(host_input, terminal_environment))
        resize_pending = False
        continue_pending = False
        connection._endpoint.signal_client(signal.SIGCONT)

    def coordinate_suspend() -> None:
        nonlocal suspend_pending
        suspend_pending = False
        previous_mask = signal.pthread_sigmask(
            signal.SIG_BLOCK,
            {signal.SIGTSTP},
        )
        try:
            termios.tcsetattr(host_input, termios.TCSANOW, original_mode)
            connection._endpoint.signal_client(signal.SIGSTOP)
            signal.signal(signal.SIGTSTP, signal.SIG_DFL)
            os.kill(os.getpid(), signal.SIGTSTP)
            signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGCONT})
            if (
                continue_pending
                or signal.SIGCONT in signal.sigpending()
            ):
                if signal.SIGTSTP in signal.sigpending():
                    signal.sigwait({signal.SIGTSTP})
                signal.signal(signal.SIGTSTP, request_suspend)
                resume_client()
                return
            signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTSTP})
            signal.signal(signal.SIGTSTP, request_suspend)
            resume_client()
        finally:
            signal.signal(signal.SIGTSTP, request_suspend)
            signal.pthread_sigmask(signal.SIG_SETMASK, previous_mask)

    try:
        for received in (
            signal.SIGHUP,
            signal.SIGINT,
            signal.SIGQUIT,
            signal.SIGTERM,
        ):
            previous_handlers[received] = signal.getsignal(received)
            signal.signal(received, request_termination)
        previous_handlers[signal.SIGWINCH] = signal.getsignal(signal.SIGWINCH)
        signal.signal(signal.SIGWINCH, request_resize)
        previous_handlers[signal.SIGTSTP] = signal.getsignal(signal.SIGTSTP)
        signal.signal(signal.SIGTSTP, request_suspend)
        previous_handlers[signal.SIGCONT] = signal.getsignal(signal.SIGCONT)
        signal.signal(signal.SIGCONT, request_continue)
        tty.setraw(host_input, termios.TCSANOW)
        connection.resize(_current_terminal(host_input, terminal_environment))
        selector = selectors.DefaultSelector()
        selector.register(host_input, selectors.EVENT_READ, "host")
        selector.register(connection._endpoint.fileno(), selectors.EVENT_READ, "guest")
        while True:
            if termination_pending is not None:
                return connection.disconnect()
            expired = parser.flush_expired()
            if expired:
                connection.write(expired)
            if suspend_pending:
                coordinate_suspend()
            elif continue_pending:
                resume_client()
            if resize_pending:
                resize_pending = False
                connection.resize(
                    _current_terminal(host_input, terminal_environment)
                )
            if connection._endpoint.poll() is not None:
                while True:
                    trailing = connection.read(64 * 1024)
                    if not trailing:
                        break
                    _write_all(host_output, trailing)
                return connection._finished_outcome()
            try:
                prefix_timeout = parser.wait_timeout()
                events = selector.select(
                    0.1
                    if prefix_timeout is None
                    else min(0.1, prefix_timeout)
                )
            except InterruptedError:
                continue
            for key, _events in events:
                if key.data == "guest":
                    output = connection.read(64 * 1024)
                    if output:
                        _write_all(host_output, output)
                        continue
                    return connection._finished_outcome()

                try:
                    incoming = os.read(host_input, 64 * 1024)
                except OSError as error:
                    if error.errno != errno.EIO:
                        raise
                    incoming = b""
                if not incoming:
                    pending = parser.finish()
                    if pending:
                        connection.write(pending)
                    return connection.disconnect()
                parsed = parser.feed(incoming)
                if parsed.data:
                    connection.write(parsed.data)
                if parsed.detached:
                    return connection.disconnect()
    except (OSError, ValueError, subprocess.SubprocessError):
        return connection._lost_outcome()
    finally:
        try:
            if selector is not None:
                selector.close()
        finally:
            try:
                try:
                    termios.tcsetattr(host_input, termios.TCSANOW, original_mode)
                except termios.error as error:
                    if error.args[0] not in {errno.EIO, errno.ENOTTY}:
                        raise
            finally:
                try:
                    for received, handler in previous_handlers.items():
                        signal.signal(received, handler)
                finally:
                    if termination_pending is not None:
                        signal.signal(termination_pending, signal.SIG_DFL)
                        os.kill(os.getpid(), termination_pending)
                        raise AssertionError(
                            "terminating signal did not terminate local relay"
                        )


class LocalSessionConnection:
    """Provider connection with raw frames and an optional host-terminal relay."""

    def __init__(
        self,
        provider: LocalDtachSessionProvider,
        sandbox: str,
        session_id: SessionId,
        claim_owner: str | None,
        endpoint: RawPtyProcess,
        terminal_client: Callable[
            [LocalSessionConnection], TerminalConnectionOutcome
        ],
    ) -> None:
        self._provider = provider
        self._sandbox = sandbox
        self._session_id = session_id
        self._claim_owner = claim_owner
        self._endpoint = endpoint
        self._terminal_client = terminal_client
        self._outcome: TerminalConnectionOutcome | None = None

    @property
    def session_id(self) -> SessionId:
        return self._session_id

    def write(self, data: bytes) -> None:
        if not isinstance(data, bytes):
            raise TypeError("terminal data must be bytes")
        self._endpoint.write(data)

    def read(self, maximum_bytes: int) -> bytes:
        if (
            not isinstance(maximum_bytes, int)
            or isinstance(maximum_bytes, bool)
            or maximum_bytes <= 0
            or maximum_bytes > MAX_SESSION_RESPONSE_BYTES
        ):
            raise ValueError("terminal read size is outside the supported bound")
        return self._endpoint.read(maximum_bytes)

    def resize(self, terminal: TerminalSpec) -> None:
        if not isinstance(terminal, TerminalSpec):
            raise TypeError("terminal resize requires a terminal specification")
        self._endpoint.resize(terminal)

    def disconnect(self) -> TerminalConnectionOutcome:
        if self._outcome is not None:
            return self._outcome
        self._endpoint.detach()
        if self._claim_owner is not None:
            try:
                self._provider._close_failed_attachment_attempt(
                    self._sandbox,
                    self._session_id,
                    self._claim_owner,
                    None,
                    failed_start=False,
                )
            except LocalSessionError:
                self._outcome = TerminalConnectionOutcome.uncertain(
                    SessionUncertainty(
                        SessionUncertaintyReason.PROVIDER_UNAVAILABLE,
                        "local attachment claim could not be released",
                    )
                )
                return self._outcome
        self._outcome = self._provider._connection_outcome(
            self._sandbox,
            self._session_id,
            disconnected=True,
        )
        return self._outcome

    def _finished_outcome(self) -> TerminalConnectionOutcome:
        if self._outcome is not None:
            return self._outcome
        self._endpoint.wait()
        self._endpoint.close_after_exit()
        self._outcome = self._provider._connection_outcome(
            self._sandbox,
            self._session_id,
            disconnected=False,
        )
        return self._outcome

    def _lost_outcome(self) -> TerminalConnectionOutcome:
        if self._outcome is None:
            self._endpoint.detach()
            if self._claim_owner is not None:
                try:
                    self._provider._close_failed_attachment_attempt(
                        self._sandbox,
                        self._session_id,
                        self._claim_owner,
                        None,
                        failed_start=False,
                    )
                except LocalSessionError:
                    pass
            self._outcome = TerminalConnectionOutcome.uncertain(
                SessionUncertainty(
                    SessionUncertaintyReason.CONNECTION_LOST,
                    "local terminal attachment was interrupted",
                )
            )
        return self._outcome

    def wait(self) -> TerminalConnectionOutcome:
        if self._outcome is not None:
            return self._outcome
        return self._terminal_client(self)


def _parse_datetime(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("creation time is not text")
    created = datetime.fromisoformat(value)
    if created.tzinfo is None or created.utcoffset() is None:
        raise ValueError("creation time has no timezone")
    return created


def _uncertain_record(
    sandbox: str,
    session_id: SessionId,
    reason: SessionUncertaintyReason,
    detail: str,
    *,
    command: str = "?",
    created_at: datetime = _EPOCH,
) -> SessionRecord:
    return SessionRecord(
        sandbox=sandbox,
        session_id=session_id,
        command=command,
        created_at=created_at,
        liveness=SessionLiveness.UNCERTAIN,
        attachment=SessionAttachment.UNCERTAIN,
        uncertainty=SessionUncertainty(reason, detail),
    )


class LocalDtachSessionProvider:
    """Atomic five-operation session provider for local Microsandbox."""

    def __init__(
        self,
        transport: GuestSessionTransport,
        *,
        token: Callable[[], str] = lambda: secrets.token_hex(16),
        claim_token: Callable[[], str] = lambda: secrets.token_hex(16),
        payload_token: Callable[[], str] = lambda: secrets.token_hex(16),
        payload_resolver: Callable[[], os.PathLike[str]] = resolve_dtach_payload,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        terminal_client: Callable[
            [LocalSessionConnection], TerminalConnectionOutcome
        ] = relay_local_terminal,
    ) -> None:
        self._transport = transport
        self._token = token
        self._claim_token = claim_token
        self._payload_token = payload_token
        self._payload_resolver = payload_resolver
        self._now = now
        self._terminal_client = terminal_client

    def _capture(
        self,
        sandbox: str,
        command: Sequence[str],
        *,
        operation: str,
        timeout: float = SESSION_CONTROL_TIMEOUT,
        output_limit: int = MAX_SESSION_RESPONSE_BYTES,
        allowed_statuses: frozenset[int] = frozenset({0}),
    ) -> subprocess.CompletedProcess[bytes]:
        try:
            completed = self._transport.capture(
                sandbox,
                tuple(command),
                timeout=timeout,
                output_limit=output_limit,
            )
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise LocalSessionError(
                f"Could not {operation}; local session transport failed."
            ) from error
        if not isinstance(completed.stdout, bytes) or not isinstance(
            completed.stderr, bytes
        ):
            raise LocalSessionError(
                f"Could not {operation}; local session transport returned "
                "a malformed response."
            )
        if len(completed.stdout) + len(completed.stderr) > output_limit:
            raise LocalSessionError(
                f"Could not {operation}; guest output exceeded the supported bound."
            )
        if completed.returncode not in allowed_statuses:
            raise LocalSessionError(
                f"Could not {operation}; guest session control failed."
            )
        return completed

    @staticmethod
    def _selected_executable(
        completed: subprocess.CompletedProcess[bytes],
    ) -> str:
        try:
            executable = completed.stdout.decode("utf-8")
        except UnicodeError as error:
            raise LocalSessionError(
                "Guest returned an invalid detachable-session executable."
            ) from error
        if executable.endswith("\n"):
            executable = executable[:-1]
        if (
            not executable.startswith("/")
            or not executable
            or "\n" in executable
            or "\r" in executable
            or "\0" in executable
            or len(executable.encode("utf-8")) > 4096
        ):
            raise LocalSessionError(
                "Guest returned an invalid detachable-session executable."
            )
        return executable

    def _lookup_dtach(self, sandbox: str) -> str | None:
        completed = self._capture(
            sandbox,
            (
                "/bin/sh",
                "-c",
                _DTACH_AVAILABILITY_LOOKUP,
                "libresbx-dtach-lookup",
                GUEST_DTACH_DIRECTORY,
                GUEST_DTACH_EXECUTABLE,
            ),
            operation="look up a detachable-session executable",
            timeout=DTACH_AVAILABILITY_TIMEOUT,
            output_limit=4096,
            allowed_statuses=frozenset({0, 66, 69}),
        )
        if completed.returncode == 66:
            raise LocalSessionError(
                "Could not look up a detachable-session executable; the system "
                "dtach path or fixed fallback namespace has an unexpected type "
                "or permissions."
            )
        if completed.returncode == 69:
            return None
        return self._selected_executable(completed)

    def _payload_stage(self) -> str:
        token = self._payload_token()
        if re.fullmatch(r"[0-9a-f]{32}", token) is None:
            raise LocalSessionError(
                "Local dtach staging token generator returned an unsafe value."
            )
        return f"{GUEST_DTACH_DIRECTORY}/.dtach-{token}.stage"

    def _copy_payload(
        self,
        sandbox: str,
        host_path: str,
        stage: str,
    ) -> None:
        try:
            completed = self._transport.copy_to_guest(
                sandbox,
                host_path,
                stage,
                timeout=DTACH_COPY_TIMEOUT,
                output_limit=4096,
            )
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise LocalSessionError(
                "Could not copy bundled dtach into the sandbox; Microsandbox "
                "copy transport failed."
            ) from error
        if not isinstance(completed.stdout, bytes) or not isinstance(
            completed.stderr, bytes
        ):
            raise LocalSessionError(
                "Could not copy bundled dtach into the sandbox; Microsandbox "
                "copy transport returned a malformed response."
            )
        if len(completed.stdout) + len(completed.stderr) > 4096:
            raise LocalSessionError(
                "Could not copy bundled dtach into the sandbox; Microsandbox "
                "copy output exceeded the supported bound."
            )
        if completed.returncode != 0:
            raise LocalSessionError(
                "Could not copy bundled dtach into the sandbox; Microsandbox "
                "copy rejected the staged payload."
            )
        if os.name == "nt":
            self._capture(
                sandbox,
                ("/bin/sh", "-c", _MAKE_DTACH_EXECUTABLE, "libresbx-dtach-mode",
                 GUEST_DTACH_DIRECTORY, stage),
                operation="make the staged Windows copy of dtach executable",
                output_limit=4096,
            )

    def _cleanup_payload_stage(self, sandbox: str, stage: str) -> None:
        self._capture(
            sandbox,
            (
                "/bin/sh",
                "-c",
                _CLEAN_DTACH_STAGE,
                "libresbx-dtach-clean",
                GUEST_DTACH_DIRECTORY,
                stage,
            ),
            operation="clean the staged dtach fallback",
            output_limit=4096,
        )

    def _install_dtach(self, sandbox: str) -> str:
        try:
            host_payload = os.fspath(self._payload_resolver())
        except (DtachPayloadError, OSError, TypeError, ValueError) as error:
            raise LocalSessionError(
                "Bundled dtach fallback is unavailable or invalid; reinstall "
                "LibreSBX and retry the detachable session."
            ) from error
        if not os.path.isabs(host_payload):
            raise LocalSessionError(
                "Bundled dtach fallback resolved to a non-absolute host path."
            )
        stage = self._payload_stage()
        stage_prepared = False
        primary_error: LocalSessionError | None = None
        try:
            prepared = self._capture(
                sandbox,
                (
                    "/bin/sh",
                    "-c",
                    _PREPARE_DTACH_STAGE,
                    "libresbx-dtach-prepare",
                    GUEST_DTACH_DIRECTORY,
                    stage,
                ),
                operation="prepare the guest dtach fallback namespace",
                output_limit=4096,
                allowed_statuses=frozenset({0, 66, 67, 68}),
            )
            if prepared.returncode != 0:
                raise LocalSessionError(
                    "Could not prepare the guest dtach fallback namespace; "
                    "the fixed namespace is inaccessible, altered, or the "
                    "unique staging path is already occupied."
                )
            stage_prepared = True
            self._copy_payload(sandbox, host_payload, stage)
            published = self._capture(
                sandbox,
                (
                    "/bin/sh",
                    "-c",
                    _PUBLISH_DTACH_STAGE,
                    "libresbx-dtach-publish",
                    GUEST_DTACH_DIRECTORY,
                    stage,
                    GUEST_DTACH_EXECUTABLE,
                ),
                operation="validate and publish the bundled dtach fallback",
                output_limit=4096,
                allowed_statuses=frozenset({0, 66, 67, 69, 70}),
            )
            if published.returncode != 0:
                detail = {
                    66: "the fixed fallback namespace changed unexpectedly",
                    67: "the staged payload is missing or has an unexpected type",
                    69: "the atomic payload rename failed",
                    70: "the published executable has an unexpected type or mode",
                }[published.returncode]
                raise LocalSessionError(
                    "Could not publish the bundled dtach fallback; "
                    f"{detail}."
                )
            if self._selected_executable(published) != GUEST_DTACH_EXECUTABLE:
                raise LocalSessionError(
                    "Could not publish the bundled dtach fallback; guest "
                    "publication returned an unexpected executable."
                )
            return GUEST_DTACH_EXECUTABLE
        except LocalSessionError as error:
            primary_error = error
            raise
        finally:
            if stage_prepared:
                try:
                    self._cleanup_payload_stage(sandbox, stage)
                except LocalSessionError as cleanup_error:
                    if primary_error is None:
                        raise
                    raise LocalSessionError(
                        f"{primary_error} Cleanup of this request's staging "
                        "path also failed."
                    ) from cleanup_error

    def _require_dtach(self, sandbox: str) -> str:
        executable = self._lookup_dtach(sandbox)
        if executable is not None:
            return executable
        return self._install_dtach(sandbox)

    @staticmethod
    def _new_session_id(allocation: int) -> SessionId:
        session_id = SessionId(str(allocation))
        if not _is_local_session_id(session_id.value):
            raise LocalSessionError(
                "Local session ID generator returned an unsafe value."
            )
        return session_id

    def _new_claim_owner(self) -> str:
        owner = f"c-{self._claim_token()}"
        if re.fullmatch(r"c-[0-9a-f]{32}", owner) is None:
            raise LocalSessionError(
                "Local attachment claim generator returned an unsafe value."
            )
        return owner

    def _session_document(
        self,
        sandbox: str,
        session_id: SessionId,
        display_command: str,
        metadata: SessionMetadata,
    ) -> str:
        created_at = self._now()
        if created_at.tzinfo is None or created_at.utcoffset() is None:
            raise LocalSessionError("Local session clock returned a naive timestamp.")
        document = json.dumps(
            {
                "version": 1,
                "session_id": session_id.value,
                "sandbox": sandbox,
                "command": display_command,
                "created_at": created_at.isoformat(),
                "metadata": dict(metadata.values),
            },
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        if len(document.encode("utf-8")) > SESSION_ARTIFACT_LIMIT:
            raise LocalSessionError("Local session metadata exceeds 65536 bytes.")
        return document

    def start_terminal(
        self,
        sandbox: str,
        command: Sequence[str],
        terminal: TerminalSpec,
        metadata: SessionMetadata,
    ) -> LocalSessionConnection:
        return self._start_terminal_impl(
            sandbox, command, terminal, metadata, [False]
        )

    def start_terminal_with_intent(
        self,
        sandbox: str,
        command: Sequence[str],
        terminal: TerminalSpec,
        metadata: SessionMetadata,
        *,
        discard_intent: Callable[[], None],
    ) -> LocalSessionConnection:
        """Start while retaining host intent whenever guest durability is uncertain."""

        guest_may_remain = [False]
        try:
            return self._start_terminal_impl(
                sandbox, command, terminal, metadata, guest_may_remain
            )
        except BaseException:
            if not guest_may_remain[0]:
                discard_intent()
            raise

    def _start_terminal_impl(
        self,
        sandbox: str,
        command: Sequence[str],
        terminal: TerminalSpec,
        metadata: SessionMetadata,
        guest_may_remain: list[bool],
    ) -> LocalSessionConnection:
        if (
            not command
            or any(not isinstance(argument, str) for argument in command)
            or not isinstance(terminal, TerminalSpec)
            or not isinstance(metadata, SessionMetadata)
        ):
            raise SessionContractError(
                "local detachable terminal requires command, terminal, and metadata"
            )
        display_command = (
            metadata.values[SESSION_DISPLAY_COMMAND_METADATA]
            if SESSION_DISPLAY_COMMAND_METADATA in metadata.values
            else format_session_command(command)
        )
        dtach_executable = self._require_dtach(sandbox)
        workload_command = tuple(command)
        working_directory = metadata.values.get("libresbx.cwd")
        if working_directory is not None:
            if not posixpath.isabs(working_directory):
                raise SessionContractError(
                    "detachable session working directory must be absolute"
                )
            workload_command = (
                "/bin/sh",
                "-c",
                _WORKLOAD_CWD_WRAPPER,
                "libresbx-session-cwd",
                working_directory,
                *workload_command,
            )
        claim_owner = self._new_claim_owner()
        session_id: SessionId | None = None
        for allocation in range(1, MAX_SESSION_RECORDS + 1):
            candidate = self._new_session_id(allocation)
            document = self._session_document(
                sandbox, candidate, display_command, metadata
            )
            initialize_command = (
                "/bin/sh",
                "-c",
                _INITIALIZE_SESSION,
                "libresbx-session-init",
                GUEST_SESSION_DIRECTORY,
                candidate.value,
                document,
            )
            for attempt in range(50):
                guest_may_remain[0] = True
                completed = self._capture(
                    sandbox,
                    initialize_command,
                    operation="initialize detachable session",
                    allowed_statuses=frozenset({0, 75, 77, 78}),
                )
                if completed.returncode != 0:
                    guest_may_remain[0] = False
                if completed.returncode != 78:
                    break
                if attempt < 49:
                    time.sleep(0.01)
            if completed.returncode == 75:
                continue
            if completed.returncode == 77:
                raise LocalSessionError(
                    f"Local session catalog already has {MAX_SESSION_RECORDS} "
                    "live or pending records; reconcile an ended session and retry."
                )
            if completed.returncode == 78:
                raise LocalSessionError(
                    "Local session admission is busy; retry the detachable session."
                )
            session_id = candidate
            break
        if session_id is None:
            raise LocalSessionError(
                "Could not allocate a unique local session ID within the bounded "
                "session catalog; reconcile an ended session and retry."
            )
        guest_command = (
            "/bin/sh",
            "-c",
            _START_ATTACHMENT,
            "libresbx-session-start",
            GUEST_SESSION_DIRECTORY,
            session_id.value,
            claim_owner,
            _WORKLOAD_WRAPPER,
            dtach_executable,
            *workload_command,
        )
        try:
            endpoint = self._transport.open_terminal(
                sandbox, guest_command, terminal
            )
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            cleaned = self._close_failed_attachment_attempt(
                sandbox,
                session_id,
                claim_owner,
                None,
                failed_start=True,
            )
            guest_may_remain[0] = not cleaned
            raise LocalSessionError(
                "Could not start detachable terminal attachment."
            ) from error
        try:
            readiness_conflict = self._wait_until_ready(
                sandbox,
                session_id,
                claim_owner,
                dtach_executable,
                operation="start detachable terminal",
            )
        except LocalSessionError:
            cleaned = self._close_failed_attachment_attempt(
                sandbox,
                session_id,
                claim_owner,
                endpoint,
                failed_start=True,
            )
            guest_may_remain[0] = not cleaned
            raise
        if (
            readiness_conflict is not None
            and readiness_conflict is not SessionAttachConflict.EXITED
        ):
            cleaned = self._close_failed_attachment_attempt(
                sandbox,
                session_id,
                claim_owner,
                endpoint,
                failed_start=True,
            )
            guest_may_remain[0] = not cleaned
            raise LocalSessionError(
                "Could not start detachable terminal; guest dtach attachment "
                "did not become ready."
            )
        return LocalSessionConnection(
            self,
            sandbox,
            session_id,
            claim_owner,
            endpoint,
            self._terminal_client,
        )

    def _parse_record(
        self,
        sandbox: str,
        fields: Sequence[bytes],
    ) -> SessionRecord:
        raw_id, raw_document, raw_socket, raw_attached, raw_exit, raw_status = fields
        try:
            session_id = SessionId(raw_id.decode("ascii"))
        except (UnicodeError, SessionContractError) as error:
            raise LocalSessionError(
                "Guest session inventory contains an unsafe session ID."
            ) from error
        if not _is_local_session_id(session_id.value):
            raise LocalSessionError(
                "Guest session inventory contains a non-provider session ID."
            )
        if len(raw_document) > SESSION_ARTIFACT_LIMIT:
            return _uncertain_record(
                sandbox,
                session_id,
                SessionUncertaintyReason.MALFORMED_STATE,
                "session metadata exceeds the supported bound",
            )
        command = "?"
        created_at = _EPOCH
        malformed: str | None = None
        try:
            document = json.loads(raw_document.decode("utf-8"))
            if (
                not isinstance(document, dict)
                or document.get("version") != 1
                or document.get("session_id") != session_id.value
                or document.get("sandbox") != sandbox
                or not isinstance(document.get("command"), str)
                or not isinstance(document.get("metadata"), dict)
            ):
                raise ValueError("metadata schema mismatch")
            candidate_command = normalize_session_field(
                document["command"],
                field="session command",
            )
            candidate_created_at = _parse_datetime(document.get("created_at"))
            SessionMetadata(document["metadata"])
            command = candidate_command
            created_at = candidate_created_at
        except (UnicodeError, ValueError, TypeError, RecursionError, OverflowError, SessionContractError):
            malformed = "session metadata is malformed"

        flags = {raw_socket, raw_attached, raw_exit}
        if not flags <= {b"0", b"1"}:
            malformed = "session state flags are malformed"
        socket_exists = raw_socket == b"1"
        attached = raw_attached == b"1"
        exit_exists = raw_exit == b"1"
        if attached and not socket_exists:
            malformed = "attached state has no session socket"
        if exit_exists and socket_exists:
            malformed = "exited state still has a session socket"

        if malformed is not None:
            return _uncertain_record(
                sandbox,
                session_id,
                SessionUncertaintyReason.MALFORMED_STATE,
                malformed,
                command=command,
                created_at=created_at,
            )
        if exit_exists:
            if (
                len(raw_status) > SESSION_ARTIFACT_LIMIT
                or _EXIT_STATUS_RE.fullmatch(raw_status) is None
            ):
                return _uncertain_record(
                    sandbox,
                    session_id,
                    SessionUncertaintyReason.MALFORMED_STATE,
                    "session exit status is malformed",
                    command=command,
                    created_at=created_at,
                )
            exit_code = int(raw_status)
            if exit_code > 255:
                return _uncertain_record(
                    sandbox,
                    session_id,
                    SessionUncertaintyReason.MALFORMED_STATE,
                    "session exit status is outside the supported range",
                    command=command,
                    created_at=created_at,
                )
            return SessionRecord(
                sandbox=sandbox,
                session_id=session_id,
                command=command,
                created_at=created_at,
                liveness=SessionLiveness.EXITED,
                attachment=SessionAttachment.DETACHED,
                exit=SessionExit(CommandOutcome(exit_code=exit_code)),
            )
        if not socket_exists:
            return _uncertain_record(
                sandbox,
                session_id,
                SessionUncertaintyReason.MALFORMED_STATE,
                "live session socket is missing",
                command=command,
                created_at=created_at,
            )
        return SessionRecord(
            sandbox=sandbox,
            session_id=session_id,
            command=command,
            created_at=created_at,
            liveness=SessionLiveness.LIVE,
            attachment=(
                SessionAttachment.ATTACHED
                if attached
                else SessionAttachment.DETACHED
            ),
        )

    def list_sessions(self, sandbox: str) -> SessionInventory:
        completed = self._capture(
            sandbox,
            (
                "/bin/sh",
                "-c",
                _LIST_SESSIONS,
                "libresbx-session-list",
                GUEST_SESSION_DIRECTORY,
            ),
            operation="list detachable sessions",
            allowed_statuses=frozenset({0, 74}),
        )
        if completed.returncode == 74:
            raise LocalSessionError(
                "Could not list detachable sessions; guest session namespace "
                "is inaccessible or has an unexpected type."
            )
        response_bytes = len(completed.stdout) + len(completed.stderr)
        if not completed.stdout:
            return SessionInventory((), response_bytes)
        pieces = completed.stdout.split(b"\0")
        if pieces[-1] != b"":
            raise LocalSessionError("Guest session inventory has an incomplete frame.")
        pieces.pop()
        if len(pieces) % 6:
            raise LocalSessionError("Guest session inventory has malformed framing.")
        if len(pieces) // 6 > MAX_SESSION_RECORDS:
            raise LocalSessionError(
                f"Guest session inventory exceeds {MAX_SESSION_RECORDS} records."
            )
        records = [
            self._parse_record(sandbox, pieces[index : index + 6])
            for index in range(0, len(pieces), 6)
        ]
        records.sort(key=lambda record: int(record.session_id.value))
        return SessionInventory(tuple(records), response_bytes)

    def _record(
        self,
        sandbox: str,
        session_id: SessionId,
    ) -> SessionRecord | None:
        return next(
            (
                record
                for record in self.list_sessions(sandbox).records
                if record.session_id == session_id
            ),
            None,
        )

    def _wait_until_ready(
        self,
        sandbox: str,
        session_id: SessionId,
        owner: str,
        dtach_executable: str,
        *,
        operation: str,
    ) -> SessionAttachConflict | None:
        completed = self._capture(
            sandbox,
            (
                "/bin/sh",
                "-c",
                _WAIT_ATTACHMENT_READY,
                "libresbx-session-ready",
                GUEST_SESSION_DIRECTORY,
                session_id.value,
                owner,
                dtach_executable,
            ),
            operation=operation,
            timeout=SESSION_ATTACH_WAIT_TIMEOUT + 1.0,
            output_limit=4096,
            allowed_statuses=frozenset({0, 70, 71, 72, 73}),
        )
        return {
            0: None,
            70: SessionAttachConflict.MISSING,
            71: SessionAttachConflict.EXITED,
            72: SessionAttachConflict.UNCERTAIN,
            73: SessionAttachConflict.ATTACHED,
        }[completed.returncode]

    def _wait_until_shared_attachment_ready(
        self,
        sandbox: str,
        session_id: SessionId,
        owner: str,
        dtach_executable: str,
        endpoint: RawPtyProcess,
        *,
        operation: str,
    ) -> SessionAttachConflict | None:
        completed = self._capture(
            sandbox,
            (
                "/bin/sh",
                "-c",
                _WAIT_SHARED_ATTACHMENT_READY,
                "libresbx-session-shared-ready",
                GUEST_SESSION_DIRECTORY,
                session_id.value,
                owner,
                dtach_executable,
            ),
            operation=operation,
            timeout=SESSION_ATTACH_WAIT_TIMEOUT + 1.0,
            output_limit=4096,
            allowed_statuses=frozenset({0, 70, 71, 72}),
        )
        conflict = {
            0: None,
            70: SessionAttachConflict.MISSING,
            71: SessionAttachConflict.EXITED,
            72: SessionAttachConflict.UNCERTAIN,
        }[completed.returncode]
        if conflict is None and endpoint.poll() is not None:
            return SessionAttachConflict.UNCERTAIN
        return conflict

    def _close_failed_attachment_attempt(
        self,
        sandbox: str,
        session_id: SessionId,
        owner: str | None,
        endpoint: RawPtyProcess | None,
        *,
        failed_start: bool,
    ) -> bool:
        if endpoint is not None:
            endpoint.detach()
        if owner is None:
            return False
        script = _CLEAN_FAILED_START if failed_start else _RELEASE_ATTACHMENT
        label = (
            "libresbx-session-clean"
            if failed_start
            else "libresbx-session-release"
        )
        operation = (
            "clean failed detachable session"
            if failed_start
            else "release detachable session attachment"
        )
        completed = self._capture(
            sandbox,
            (
                "/bin/sh",
                "-c",
                script,
                label,
                GUEST_SESSION_DIRECTORY,
                session_id.value,
                owner,
            ),
            operation=operation,
            allowed_statuses=(
                frozenset({0, 73}) if failed_start else frozenset({0})
            ),
        )
        return completed.returncode == 0

    def attach_terminal(
        self,
        sandbox: str,
        session_id: SessionId,
        terminal: TerminalSpec,
    ) -> SessionAttachResult:
        if not isinstance(session_id, SessionId) or not isinstance(
            terminal, TerminalSpec
        ):
            raise SessionContractError(
                "local session attachment requires normalized identity and terminal"
            )
        if not _is_local_session_id(session_id.value):
            return SessionAttachResult.rejected(SessionAttachConflict.MISSING)
        dtach_executable = self._require_dtach(sandbox)
        owner = f"a-{self._claim_token()}"
        guest_command = (
            "/bin/sh",
            "-c",
            _ATTACH_EXISTING,
            "libresbx-session-attach",
            GUEST_SESSION_DIRECTORY,
            session_id.value,
            owner,
            dtach_executable,
        )
        try:
            endpoint = self._transport.open_terminal(
                sandbox, guest_command, terminal
            )
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise LocalSessionError(
                "Could not open detachable terminal attachment."
            ) from error
        try:
            readiness_conflict = self._wait_until_shared_attachment_ready(
                sandbox,
                session_id,
                owner,
                dtach_executable,
                endpoint,
                operation="attach detachable terminal",
            )
        except LocalSessionError:
            self._close_failed_attachment_attempt(
                sandbox,
                session_id,
                None,
                endpoint,
                failed_start=False,
            )
            raise
        if readiness_conflict is not None:
            self._close_failed_attachment_attempt(
                sandbox,
                session_id,
                None,
                endpoint,
                failed_start=False,
            )
            return SessionAttachResult.rejected(readiness_conflict)
        return SessionAttachResult.claimed(
            LocalSessionConnection(
                self,
                sandbox,
                session_id,
                None,
                endpoint,
                self._terminal_client,
            )
        )

    def _connection_outcome(
        self,
        sandbox: str,
        session_id: SessionId,
        *,
        disconnected: bool,
    ) -> TerminalConnectionOutcome:
        try:
            record = self._record(sandbox, session_id)
        except LocalSessionError:
            return TerminalConnectionOutcome.uncertain(
                SessionUncertainty(
                    SessionUncertaintyReason.PROVIDER_UNAVAILABLE,
                    "local session state could not be inspected",
                )
            )
        if record is None:
            return TerminalConnectionOutcome.uncertain(
                SessionUncertainty(
                    SessionUncertaintyReason.MALFORMED_STATE,
                    "local session state disappeared",
                )
            )
        if record.exit is not None:
            return TerminalConnectionOutcome.exited(record.exit)
        if record.uncertainty is not None:
            return TerminalConnectionOutcome.uncertain(record.uncertainty)
        if disconnected:
            return TerminalConnectionOutcome.detached()
        return TerminalConnectionOutcome.uncertain(
            SessionUncertainty(
                SessionUncertaintyReason.CONNECTION_LOST,
                "terminal attachment ended while the workload remained live",
            )
        )

    def terminate_session(
        self,
        sandbox: str,
        session_id: SessionId,
    ) -> TerminalConnectionOutcome:
        if (
            not isinstance(session_id, SessionId)
            or not _is_local_session_id(session_id.value)
        ):
            return TerminalConnectionOutcome.uncertain(
                SessionUncertainty(
                    SessionUncertaintyReason.MALFORMED_STATE,
                    "local session ID is not provider-generated",
                )
            )
        dtach_executable = self._require_dtach(sandbox)
        completed = self._capture(
            sandbox,
            (
                "/bin/sh",
                "-c",
                _TERMINATE_SESSION,
                "libresbx-session-terminate",
                GUEST_SESSION_DIRECTORY,
                session_id.value,
                dtach_executable,
            ),
            operation="terminate detachable session",
            allowed_statuses=frozenset({0, 72, 79}),
        )
        if completed.returncode == 72:
            return TerminalConnectionOutcome.uncertain(
                SessionUncertainty(
                    SessionUncertaintyReason.MALFORMED_STATE,
                    "live session identity could not be validated",
                )
            )
        record = self._record(sandbox, session_id)
        if record is not None and record.exit is not None:
            return TerminalConnectionOutcome.exited(record.exit)
        return TerminalConnectionOutcome.uncertain(
            SessionUncertainty(
                SessionUncertaintyReason.RECONCILIATION_INCOMPLETE,
                "workload did not confirm exit after remote interrupt",
            )
        )

    def reconcile_sessions(self, sandbox: str) -> ReconciliationResult:
        records = self.list_sessions(sandbox).records
        if len(records) > MAX_RECONCILIATION_WORK_ITEMS:
            raise LocalSessionError(
                "Local session reconciliation exceeds the supported work bound."
            )
        work_items: list[ReconciliationItem] = []
        for record in records:
            if record.liveness is SessionLiveness.LIVE:
                work_items.append(
                    ReconciliationItem(
                        record.session_id,
                        ReconciliationState.LIVE,
                    )
                )
            elif record.exit is not None:
                work_items.append(
                    ReconciliationItem(
                        record.session_id,
                        ReconciliationState.PENDING,
                        exit=record.exit,
                    )
                )
            else:
                assert record.uncertainty is not None
                work_items.append(
                    ReconciliationItem(
                        record.session_id,
                        ReconciliationState.UNCERTAIN,
                        uncertainty=record.uncertainty,
                    )
                )
        return ReconciliationResult(tuple(work_items))

    def acknowledge_reconciled(
        self, sandbox: str, session_id: SessionId
    ) -> None:
        if (
            not isinstance(session_id, SessionId)
            or not _is_local_session_id(session_id.value)
        ):
            raise LocalSessionError(
                "Could not retire reconciled session; session ID is invalid."
            )
        self._capture(
            sandbox,
            (
                "/bin/sh",
                "-c",
                _ACKNOWLEDGE_SESSION,
                "libresbx-session-acknowledge",
                GUEST_SESSION_DIRECTORY,
                session_id.value,
            ),
            operation="retire reconciled detachable session",
            allowed_statuses=frozenset({0}),
        )


def local_socket_path(session_id: SessionId) -> str:
    """Return the fixed guest socket path for one normalized provider ID."""

    if (
        not isinstance(session_id, SessionId)
        or not _is_local_session_id(session_id.value)
    ):
        raise SessionContractError("local socket path requires a generated session ID")
    return posixpath.join(
        GUEST_SESSION_DIRECTORY,
        f"{session_id.value}.socket",
    )
