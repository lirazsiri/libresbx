# Draft: Host-to-guest image and file paste

| Dimension | Status | Notes |
|-----------|--------|-------|
| Problem | Filled | Managed Codex and Claude sessions run inside a microVM whose process cannot read the host GUI clipboard, so image/file paste that works natively on the host fails in the guest. |
| Scope | Filled | Support interactive managed `codex`/`claude` Ctrl+V image and copied-file paste on the currently supported Linux host; leave text paste, generic commands, clipboard writes, and full GUI/display sharing unchanged. |
| Decisions | Filled | Intercept the user’s Ctrl+V at LibreSBX’s host PTY boundary, read the host clipboard with an installed `wl-paste` or `xclip`, copy payloads through Microsandbox’s existing `copy` command, and inject collision-free guest paths as bracketed paste. |
| Risks | Filled | Nested PTY correctness, clipboard backend availability, concurrent `msb copy`, path quoting, multiple files, and preserving normal terminal/signal behavior require focused unit and real-Microsandbox evidence. |
| Criteria | Filled | Host clipboard images and file lists become readable guest paths in both managed agents; text paste and non-agent execution do not regress; the guest receives no host display socket or independently callable clipboard service. |

## Problem

LibreSBX currently delegates an interactive agent session directly to
`msb exec --tty`. Text paste works because terminals transmit text bytes, but
Codex and Claude handle Ctrl+V by asking the operating system running the agent
process for image/file clipboard data. Inside the guest there is no host X11 or
Wayland clipboard, so the same operation fails.

## Research

- Docker Sandboxes solves this exact class of problem with a narrow host-side
  clipboard proxy and explicitly distinguishes ordinary terminal text paste
  from image data. Its proxy is opt-in because guest processes can request host
  clipboard reads independently:
  <https://docs.docker.com/ai/sandboxes/faq/#can-i-paste-images-into-an-agent>
- Current Codex reads the local system clipboard through `arboard`, prefers
  clipboard file lists when they contain an image, otherwise encodes clipboard
  image data as PNG, and writes a temporary local file:
  <https://github.com/openai/codex/blob/main/codex-rs/tui/src/clipboard_paste.rs>
- A current Codex proposal recognizes the same headless/container limitation
  and proposes an external PNG reader, but that hook is not present in the
  current Codex source and would not solve Claude or arbitrary copied files:
  <https://github.com/openai/codex/issues/25465>
- Existing remote-agent tools converge on transferring clipboard bytes to a
  remote file and injecting/referencing the remote path. Examples include
  Claude Paste and `claude-ssh-image-skill`:
  <https://marketplace.visualstudio.com/items?itemName=TheHumanRace.claude-paste-image>
  and
  <https://github.com/AlexZeitler/claude-ssh-image-skill>.
- OSC 52 clipboard reads are text-oriented, disabled or unsupported in many
  terminals, and do not provide a portable image/file MIME transfer:
  <https://pkg.go.dev/github.com/junkblocker/osc#readme-compatibility>.
- Microsandbox already provides the required host-to-guest filesystem transfer
  primitive through `msb copy`; no second file-transfer protocol is needed:
  <https://github.com/superradcompany/microsandbox/blob/main/docs/cli/sandbox-commands.mdx>.

## Scope

### IN

- Interactive built-in or host-projected Codex and Claude sessions launched
  through LibreSBX on the project’s supported Linux host.
- Ctrl+V image clipboard data and copied local file/directory lists.
- Host-side Wayland (`wl-paste`) and X11 (`xclip`) clipboard discovery with a
  clear fallback to the agents’ existing behavior when neither can supply a
  supported payload.
- Private transfer through the existing Microsandbox `copy` command to unique
  guest `/tmp` paths, followed by bracketed-paste injection of those paths.
- Unit, contract, and opt-in real-Microsandbox coverage; user documentation and
  the required `0.x` minor version bump.

### OUT

- Mounting or forwarding host Wayland/X11 sockets, a desktop session, or the
  complete host clipboard into the untrusted guest.
- A daemon, network listener, new clipboard protocol, guest package, agent
  plugin/skill, or changes to Codex, Claude, or Microsandbox.
- Clipboard writes from guest to host, clipboard history/synchronization, text
  clipboard replacement, or clipboard access initiated by guest processes.
- Non-interactive agents, arbitrary `sbx exec` commands, remote hosts, macOS or
  Windows hosts, drag-and-drop parsing, and automatic ingestion of URLs.

## Chosen approach

Add a small host-side input relay around only managed `codex` and `claude`
`msb exec --tty` workloads. The child inherits the real host stdout/stderr
unchanged so TUI rendering never crosses an extra proxy; only its stdin is a
pseudoterminal whose size follows the real terminal. LibreSBX puts the real
host input in raw mode and forwards it to that child PTY, preserving an
interactive terminal for `msb` while making the Ctrl+V byte observable.
Terminal resize/signal/exit behavior remains explicit and testable. When host
input contains the agent image-paste key (Ctrl+V), the relay:

1. asks a conventional installed host clipboard tool for a copied-file MIME
   list, preferring it when present;
2. otherwise asks for `image/png`;
3. sends each trusted host payload to a collision-free guest `/tmp` path using
   the already supported `msb copy` process boundary;
4. deletes any host staging file immediately after the copy attempt; and
5. injects each guest path as its own bracketed-paste item instead of forwarding
   Ctrl+V.

If no supported payload or reader is available, the relay forwards Ctrl+V
unchanged so the agent retains its native error/behavior. Ordinary text paste
never enters this path. Because only an actual host input event invokes the
reader, the guest cannot query the host clipboard at will; no persistent opt-in
setting or guest-callable proxy is required.

## Alternatives

1. **Forward the host display/clipboard socket.** This is superficially small
   but gives untrusted guest code a much broader GUI capability than paste and
   may permit clipboard reads, display observation, or input actions. Rejected.
2. **Clone Docker’s long-lived clipboard proxy or use an SSH image daemon.**
   These prove the host-proxy pattern but add a service, protocol,
   authentication/lifecycle state, and a guest client. Docker’s implementation
   is not reusable through Microsandbox, while the SSH tools are image- and
   agent-specific. Rejected for this local parent/child session.
3. **Wait for agent-specific external clipboard hooks.** Codex has an open
   proposal but no released hook in the inspected source; Claude has no
   documented equivalent, and neither covers general file clipboard entries.
   Reconsider if both agents standardize one compatible interface.
4. **Use OSC 52 paste.** Clipboard-read support is inconsistent and text-only
   in practice, with no portable image/file MIME contract. Rejected.

## Simplicity gate

- **Simplest complete design:** one session-scoped host input PTY relay that
  translates a user Ctrl+V into existing `msb copy` operations plus guest-path
  paste while leaving child output directly attached to the host terminal.
- **Added machinery:** the relay is required because LibreSBX currently hands
  the terminal to `msb` and otherwise cannot observe the paste key; host
  clipboard probing is required because binary/file MIME data is not terminal
  input. One dependency-free module isolates both concerns.
- **Deferred until measured:** adopt an agent external-reader hook only after
  both Codex and Claude ship a compatible supported interface; add another
  clipboard backend only after a supported Linux desktop cannot use either
  `wl-paste` or `xclip`; add drag-and-drop host-path rewriting only after a
  separate reproduced user story.
- **Complexity removed:** no daemon, socket, network endpoint, trust database,
  cache, clipboard history, display sharing, new transfer format, cleanup
  service, or persistent configuration state.

## Risks and mitigations

- A PTY input wrapper can regress resize, signal, raw-mode, or exit-code
  behavior. Keep it isolated, inherit stdout/stderr directly rather than
  relaying TUI output, use standard-library primitives, and test all four
  behaviors plus byte-transparent non-paste input.
- A second `msb copy` client might not coexist with an active interactive exec
  on all supported Microsandbox versions. Prove it in an opt-in real runtime
  test before shipping.
- Clipboard MIME offerings vary between Wayland and X11 desktops. Model
  discovery and reads as a small injected interface; cover file-list, PNG,
  empty, unsupported, timeout, and tool failure cases.
- Paths can contain whitespace, controls, leading dashes, or shell metacharacters.
  Never invoke a shell for host commands, generate guest basenames rather than
  reusing unsafe names, and inject shell-quoted printable guest paths.
- Multiple copied files must not collapse into one unrecognized paste event.
  Inject each path as a separate bracketed-paste item and contract-test both
  agent-facing streams.
- Host clipboard and selected files are trusted user state under the repository
  threat model. Invalid/missing/oversized host data is an operational failure,
  not an adversarial boundary; do not add a scanner or bespoke policy engine.

## Success criteria

- In interactive managed Codex and Claude sessions, pressing Ctrl+V with a host
  clipboard image copies a PNG into the current guest and produces an agent
  image attachment/readable image path without exposing a host GUI socket.
- Pressing Ctrl+V with one or more copied host files/directories copies each
  through Microsandbox and injects distinct readable guest paths.
- Ordinary bracketed text paste, all non-Ctrl+V bytes, terminal resize/signals,
  child exit status, direct unproxied TUI output, redirected sessions, generic
  commands, and existing `sbx cp` behavior remain unchanged.
- Clipboard probing and transfer failures do not crash the session, leak host
  paths or raw tool diagnostics into the guest, or leave host staging files.
- Unit and contract tests pass, and an opt-in real-Microsandbox test proves a
  clipboard fixture can be copied during an active PTY workload and consumed
  through the injected guest path.
- Documentation names the Linux clipboard utility prerequisite and explains
  that host clipboard content crosses into the guest only when the user presses
  Ctrl+V in a managed interactive Codex/Claude session.

## WRS

WRS: ██████████ 100/100

Problem ✅ | Scope ✅ | Decisions ✅ | Risks ✅ | Criteria ✅
