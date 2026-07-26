# Design: Host-to-guest image and file paste

| Field | Value |
|-------|-------|
| **Slug** | `host-to-guest-paste` |
| **Date** | 2026-07-26 |
| **WRS** | 100/100 |

<!-- Sections cover the five WRS dimensions plus the chosen approach. -->

## Problem

Interactive Codex and Claude processes inside a LibreSBX microVM cannot read
image or file data from the host GUI clipboard, so Ctrl+V that works when the
agent runs on the host fails in the guest. Text paste already works because the
terminal transports text bytes; binary clipboard content needs an explicit,
user-triggered host-to-guest transfer without exposing the host desktop to
untrusted guest code.

## Scope

### IN

- Interactive built-in or host-projected Codex and Claude sessions launched
  through LibreSBX on the currently supported Linux host.
- Ctrl+V image clipboard data and copied local file/directory lists.
- Host-side Wayland (`wl-paste`) and X11 (`xclip`) clipboard discovery, private
  transfer through Microsandbox `copy` to unique guest `/tmp` paths, and
  bracketed-paste injection of those guest paths.
- Unit, contract, and opt-in real-Microsandbox coverage, user documentation,
  and the required `0.x` minor version bump.

### OUT

- Mounting or forwarding host Wayland/X11 sockets, a desktop session, or the
  complete host clipboard into the untrusted guest.
- A daemon, network listener, new clipboard protocol, guest package,
  agent plugin/skill, or changes to Codex, Claude, or Microsandbox.
- Clipboard writes from guest to host, clipboard history/synchronization, text
  clipboard replacement, or clipboard access initiated by guest processes.
- Non-interactive agents, arbitrary `sbx exec` commands, remote hosts, macOS or
  Windows hosts, drag-and-drop parsing, and automatic URL ingestion.

## Approach

Add a small host-side input relay around only managed `codex` and `claude`
`msb exec --tty` workloads. The child inherits the real host stdout/stderr
unchanged, so update-heavy ANSI rendering goes directly from `msb` to the host
terminal without an extra output read/write loop. Only child stdin is attached
to a pseudoterminal whose size follows the real terminal; LibreSBX puts real
host input in raw mode and forwards it to that PTY, so `msb` still sees an
interactive terminal while the Ctrl+V byte is observable.

When host input contains Ctrl+V, the relay asks an installed conventional
clipboard tool for a copied-file MIME list, preferring it when present, or for
`image/png`; copies each payload to a collision-free guest `/tmp` path with the
existing `msb copy` process boundary; removes any host staging file immediately
after the copy attempt; and injects each guest path as a separate
bracketed-paste item instead of forwarding Ctrl+V. If no supported payload or
reader is available, it forwards Ctrl+V unchanged so the agent retains its
native behavior. A clipboard transfer may momentarily delay further keyboard
input, but it cannot stall TUI output because output bypasses the relay.

This follows two established patterns rather than inventing a new transfer
system. Docker Sandboxes provides host-side image clipboard proxying for Codex
and Claude, and remote-agent tools such as Claude Paste transfer clipboard bytes
then inject a remote path. LibreSBX can implement the same boundary without a
daemon because it owns the parent terminal session and Microsandbox already
provides `copy`:

- <https://docs.docker.com/ai/sandboxes/faq/#can-i-paste-images-into-an-agent>
- <https://marketplace.visualstudio.com/items?itemName=TheHumanRace.claude-paste-image>
- <https://github.com/superradcompany/microsandbox/blob/main/docs/cli/sandbox-commands.mdx>

Current Codex directly reads its process-local system clipboard through
`arboard`, prefers image files from a clipboard file list, and otherwise writes
clipboard image bytes to a temporary PNG. That confirms the root cause: inside
the guest it sees the guest display environment, not the host clipboard:
<https://github.com/openai/codex/blob/main/codex-rs/tui/src/clipboard_paste.rs>.

Rejected alternatives:

- Forwarding the host display socket grants the untrusted guest a much broader
  GUI capability than a user-initiated paste and is inconsistent with the
  project boundary.
- Cloning Docker's long-lived proxy or an SSH image daemon adds a service,
  protocol, lifecycle, guest client, and authentication surface that the local
  parent/child session does not need.
- Waiting for agent hooks does not solve the current request: Codex has an open
  external-reader proposal but no such hook in the inspected source, while
  Claude has no documented compatible hook and general files remain uncovered:
  <https://github.com/openai/codex/issues/25465>.
- OSC 52 clipboard reads are inconsistently supported and text-oriented, with
  no portable image/file MIME contract:
  <https://pkg.go.dev/github.com/junkblocker/osc#readme-compatibility>.

## Simplicity Case

- **Simplest complete design:** One session-scoped host input PTY relay
  translates a user Ctrl+V into existing `msb copy` operations plus guest-path
  bracketed paste while leaving child output directly attached to the host
  terminal.
- **Added machinery:** The relay is required because LibreSBX currently hands
  the terminal to `msb` and otherwise cannot observe the paste key; host
  clipboard probing is required because binary/file MIME data is not terminal
  input. One dependency-free module isolates both concerns.
- **Deferred until measured:** Adopt an agent external-reader hook only after
  both Codex and Claude ship a compatible supported interface; add another
  clipboard backend only after a supported Linux desktop cannot use
  `wl-paste` or `xclip`; add drag-and-drop host-path rewriting only after a
  separate reproduced user story.
- **Complexity removed:** No daemon, socket, network endpoint, trust database,
  cache, clipboard history, display sharing, new transfer format, cleanup
  service, or persistent configuration state.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Reuse Microsandbox `copy` rather than define a transfer protocol or shared host mount. | It is the off-the-shelf host-to-guest primitive already supported and wrapped by LibreSBX. |
| 2 | Observe Ctrl+V in an input-only host PTY relay, inherit stdout/stderr directly, and inject guest paths. | Both agents already understand readable image/file paths, the user input event prevents guest-initiated reads, and direct output avoids adding a throughput-sensitive TUI rendering hop. |
| 3 | Restrict the relay to interactive managed Codex/Claude workloads. | This is the stated UX and avoids changing byte semantics for generic shells, `sbx exec`, and redirected commands. |
| 4 | Prefer copied-file MIME entries, then PNG image data. | It mirrors current Codex behavior, preserves original files/directories, and still handles screenshots that exist only as pixels. |
| 5 | Use installed `wl-paste` or `xclip` without adding a Python image/GUI dependency. | Conventional desktop tools provide the narrow MIME reads needed on supported Linux hosts; the docs can make the optional prerequisite explicit. |
| 6 | Forward Ctrl+V unchanged when the bridge cannot produce a payload. | Native behavior and diagnostics remain available, and an optional convenience cannot crash or trap the session. |
| 7 | Keep guest paste files under unique `/tmp` names until the sandbox ends. | Agents need the path after input; guest lifecycle already owns cleanup, so no host cleanup service or durable manifest state is necessary. |
| 8 | Do not add an enable/disable setting in the first version. | Clipboard access occurs only on the trusted user's literal paste input, unlike a guest-callable proxy; the keypress itself is the authorization event. |

## Risks & Assumptions

| # | Risk | Severity | Mitigation |
|---|------|----------|------------|
| 1 | A PTY input wrapper regresses resize, signals, raw mode, or child exit status. | High | Inherit stdout/stderr directly, isolate the stdin shim behind a small interface, and unit-test those behaviors plus byte-transparent non-paste input and direct output descriptors. |
| 2 | A second `msb copy` client cannot coexist with an active interactive exec on a supported runtime. | High | Require an opt-in real-Microsandbox test before shipping. |
| 3 | Clipboard MIME offerings differ across Wayland and X11 desktops. | Medium | Inject and test the clipboard reader; cover file-list, PNG, empty, unsupported, timeout, and tool-failure cases. |
| 4 | Host paths contain whitespace, controls, leading dashes, or shell metacharacters. | Medium | Never invoke a shell, generate safe guest basenames, and inject printable shell-quoted guest paths. |
| 5 | Multiple files collapse into one unrecognized agent paste. | Medium | Inject each guest path as a separate bracketed-paste item and contract-test the generated byte stream. |
| 6 | Clipboard tools are not installed although the agent can read the native host clipboard directly. | Medium | Document `wl-paste`/`xclip`, probe both, and preserve native Ctrl+V behavior if neither is available. |
| 7 | Invalid, missing, or very large trusted host clipboard selections fail operationally. | Low | Surface a bounded operational failure and preserve the session; do not add a scanner or bespoke policy engine for trusted host state. |

## Success Criteria

- [ ] In interactive managed Codex and Claude sessions, Ctrl+V with a host
  clipboard image copies a PNG into the current guest and produces an agent
  attachment/readable image path without exposing a host GUI socket.
- [ ] Ctrl+V with one or more copied host files/directories copies each through
  Microsandbox and injects distinct readable guest paths.
- [ ] Ordinary bracketed text paste, all non-Ctrl+V bytes, terminal
  resize/signals, child exit status, redirected sessions, generic commands, and
  existing `sbx cp` behavior remain unchanged; child stdout/stderr remain
  directly inherited rather than crossing the paste relay.
- [ ] Clipboard probing and transfer failures do not crash the session, leak
  host paths or raw tool diagnostics into the guest, or leave host staging
  files.
- [ ] Unit and contract tests pass, and an opt-in real-Microsandbox test proves
  a fixture clipboard payload can be copied during an active PTY workload and
  consumed through the injected guest path.
- [ ] Documentation names the Linux clipboard utility prerequisite and explains
  that host clipboard content crosses into the guest only when the user presses
  Ctrl+V in a managed interactive Codex/Claude session.

## Next Step

After an independent design review returns SHIP, persist the evidence below and
verify its content digest before running `wish`.

<!-- genie-design-review:start -->
## Design Review Evidence

- **Verdict:** SHIP
- **Reviewed content SHA-256:** `941951ee4432d1bc6fda1d05da57ce74ea27737420f8ef64eea49b2c1188dd72`
- **Reviewer:** /root/design_review
- **Reviewed at:** 2026-07-26T08:53:03.000Z
<!-- genie-design-review:end -->
