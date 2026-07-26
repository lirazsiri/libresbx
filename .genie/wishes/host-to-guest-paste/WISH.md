# Wish: Paste host clipboard images and files into guest agents

| Field | Value |
|-------|-------|
| **Status** | IN_PROGRESS |
| **Slug** | `host-to-guest-paste` |
| **Date** | 2026-07-26 |
| **Author** | Codex |
| **Appetite** | medium |
| **Branch** | `feature/host-to-guest-paste` |
| **Repos touched** | libresbx |
| **Design** | [DESIGN.md](../../brainstorms/host-to-guest-paste/DESIGN.md) |

## Summary

Interactive managed Codex and Claude processes cannot read the host GUI
clipboard from inside a Microsandbox guest, so image and copied-file Ctrl+V
fails even though text paste works. This wish adds a session-scoped,
user-triggered host input shim that transfers only the requested clipboard
payload through existing `msb copy` and pastes a guest-valid path, without
monitoring the clipboard, proxying TUI output, or exposing the host display.

## Scope

### IN

- Recognize Ctrl+V only when the resolved plan is a real managed agent workload:
  `agent` is `codex` or `claude`, `tty` is true, the command is nonempty, and
  `basename(command[0]) == agent`.
- Read copied local file/directory lists or `image/png` from the supported Linux
  host through `wl-paste` or `xclip`.
- Copy each selected payload into a unique guest `/tmp` path through the
  existing Microsandbox `copy` command and inject each path as a separate
  bracketed paste.
- Give child `msb` a sized PTY on stdin while inheriting the real host
  stdout/stderr directly, and preserve raw-mode restoration, signals, resize,
  and exit status.
- Add focused unit/contract and opt-in real-Microsandbox coverage, documentation
  of prerequisites and the trust-boundary behavior, and bump the package from
  `0.11.0` to `0.12.0`.

### OUT

- No clipboard monitoring, synchronization, history, polling, background
  daemon, or fan-out to inactive/other sandboxes.
- No guest-callable clipboard proxy, host display/Wayland/X11 socket exposure,
  guest-to-host clipboard writes, or persistent clipboard configuration.
- No custom transfer protocol, changes to Microsandbox/Codex/Claude, guest
  plugin/skill, or new Python package dependency.
- No behavior change for ordinary text paste, redirected/non-interactive
  agents, generic commands, `sbx exec`, drag-and-drop host-path text, macOS,
  Windows, or remote hosts.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Treat the trusted user's literal Ctrl+V in the active managed session as the authorization event. | Clipboard data crosses only when requested; untrusted guest code receives no independently callable host capability. |
| 2 | Use an input-only PTY shim and inherit stdout/stderr directly. | LibreSBX must observe the paste key, but update-heavy TUI rendering needs no extra proxy hop. |
| 3 | Reuse `msb copy` for host-to-guest transfer. | Microsandbox already supplies and secures this operation; a second protocol or shared host mount is unnecessary. |
| 4 | In one user-triggered transaction, discover a copied-file target and fetch it, otherwise discover and fetch `image/png`; do not poll or retain clipboard state. | This preserves original files/directories, handles screenshots that exist only as clipboard pixels, and defines “read once” without assuming a provider-specific command count. |
| 5 | Use conventional `wl-paste`/`xclip` host tools with no new package dependency. | These are the narrow off-the-shelf Linux clipboard readers; missing tools remain an ordinary optional-feature failure. |
| 6 | Forward Ctrl+V unchanged when no supported payload can be produced. | The optional bridge cannot trap input or replace the agent's native behavior. |
| 7 | Generate safe unique guest `/tmp` names and invoke all host tools without a shell. | Guest paths remain printable and collision-free without trusting or exposing arbitrary host path text. |
| 8 | Let guest lifecycle clean guest paste files and delete host staging immediately after each copy attempt. | The agent needs guest paths for the session, while a cleanup daemon or manifest state adds no current value. |
| 9 | Accept file lists only as `text/uri-list` or `x-special/gnome-copied-files`. | Parse CRLF or LF-separated entries, ignore blank lines and URI-list `#` comments, strip the GNOME leading `copy`/`cut` action line, accept only local `file://` URIs (empty authority or `localhost`) after strict percent decoding, and reject non-file, remote-authority, malformed, NUL-containing, or mixed-invalid lists as unsupported. |
| 10 | Capture and bound clipboard-tool and `msb copy` output, and never inject it into child stdin. | Provider details, clipboard bytes, and raw host paths must not become prompt bytes. During the active TUI the bridge is silent and uses native fallback; any optional host diagnostic is concise, sanitized, and emitted only where it cannot corrupt the TUI. |

### Failure behavior

Each Ctrl+V is one discovery-and-fetch transaction. Clipboard providers are
invoked only for that transaction, with bounded captured output; there is no
polling, watcher, cached clipboard payload, or fan-out.

| Condition | Original Ctrl+V | Successful sibling paths | User-visible behavior | Cleanup and session guarantee |
|-----------|-----------------|--------------------------|-----------------------|-------------------------------|
| No reader is available | Forward unchanged | None | Silent native fallback in the TUI; no provider detail is injected | Session continues; no staging artifact exists |
| Clipboard is empty or has no supported MIME target | Forward unchanged | None | Silent native fallback | Session continues; no staging artifact exists |
| Target discovery, list parsing, PNG read, or host staging fails | Forward unchanged | None | Silent native fallback; raw paths, clipboard bytes, and tool output are suppressed from prompt input | Session continues; remove any staging artifact already created |
| A single item copy fails | Forward unchanged if it is the only item; otherwise swallow when another item succeeds | Inject every successful guest path as its own bracketed paste | Skip the failed item; do not inject copy output or a raw host path | Remove that item's host staging artifact after its copy attempt; session continues |
| Some items in a multi-file copy fail | Swallow because at least one copy succeeded | Inject all successful guest paths, in clipboard order, as separate bracketed pastes | Skip failed siblings; no rollback and no provider detail in prompt input | Remove each host staging artifact after its copy attempt; successful guest files remain for the sandbox lifetime |
| Every item in a multi-file copy fails | Forward unchanged | None | Silent native fallback; do not inject partial diagnostics | Remove each host staging artifact after its copy attempt; session continues |

Items are copied sequentially. The original Ctrl+V is swallowed if and only if
at least one copy succeeds. Successful guest files are intentionally retained
for the active sandbox lifetime; no rollback, recovery state, or cleanup daemon
is introduced.

## Simplicity Case

- **Simplest complete design:** A session-scoped input PTY shim translates one
  trusted-user Ctrl+V into existing `msb copy` operations plus guest-path
  bracketed paste; child output remains directly attached to the terminal.
- **Added machinery:** One focused host-paste module is required to own terminal
  input/raw-mode/resize restoration and clipboard MIME reads. The only new
  concurrency is the already supported second `msb copy` client during an
  active exec; the real-runtime test must prove it.
- **Deferred until measured:** Add a clipboard backend only after a supported
  Linux desktop cannot use `wl-paste` or `xclip`; adopt an agent hook only after
  both Codex and Claude ship one compatible supported interface; consider
  drag-and-drop rewriting only after a separate reproduced request.
- **Complexity removed:** No daemon, socket, network endpoint, protocol, cache,
  clipboard history, display sharing, persistent setting, retry state machine,
  trust database, or output relay.

## Dependencies

**depends-on:** none
**blocks:** none

## Success Criteria

- [ ] In an interactive managed Codex or Claude session, one Ctrl+V with a host
  clipboard image performs one user-triggered discovery-and-fetch transaction,
  privately copies a PNG only into that active sandbox, and produces an
  attachment/readable guest image path without polling.
- [ ] One Ctrl+V with one or more copied host files/directories copies each
  through `msb copy` and injects distinct readable guest paths without exposing
  the original host paths to the guest.
- [ ] LibreSBX never watches or polls the clipboard, never copies to another
  sandbox, and exposes no guest-callable clipboard or host-display interface.
- [ ] Child stdout/stderr remain inherited directly by the host terminal; stdin
  is a newly allocated PTY whose slave is the child's controlling terminal and
  whose child process group is foreground; host window-size updates,
  non-paste input, Ctrl+C bytes, external signals, EOF, child exit status, and
  terminal-mode restoration behave correctly while stdout/stderr remain
  inherited.
- [ ] Empty, unsupported, missing-tool, clipboard-read, staging, and
  Microsandbox-copy failures preserve the live session; the original Ctrl+V is
  forwarded if and only if zero copies succeed, all successful sibling paths
  are injected in order, staging is cleaned, and no raw host path, clipboard
  data, or provider output enters guest input.
- [ ] Redirected/non-agent/generic execution, ordinary bracketed text paste,
  command overrides such as `sbx --template codex bash` and the corresponding
  Claude override, and existing `sbx cp` behavior remain unchanged under the
  complete test suite.
- [ ] A non-skipped real-Microsandbox test proves a deterministic clipboard
  fixture can be copied while the interactive PTY workload is active and read
  through the injected guest path.
- [ ] README and CLI-facing documentation explain Ctrl+V behavior,
  `wl-paste`/`xclip` prerequisites, one-shot host-data exposure, supported
  sessions, and failure fallback; package metadata reports `0.12.0`.
- [ ] Before release, a human validates the actual terminal Ctrl+V path in both
  real Codex and real Claude on at least one supported terminal, confirming an
  image becomes an attachment or a readable guest path.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 0 — deterministic transient primitive | `engineer-trivial` / low | Implement bounded clipboard discovery, parsing, staging, copy, injection, cleanup, and deterministic failure semantics. |

### Wave 2 (after Group 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 4 — orchestration/routing (+2) and stateful terminal lifecycle (+2) | `engineer-complex` / high | Add the split-stream PTY lifecycle and wire it only for verified managed agent workloads. |

### Wave 3 (after Group 2)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 3 | engineer | 6 — real orchestration (+2), subjective manual acceptance (+2), no fully deterministic validation (+1), and release/version work (+1) | `engineer-complex` / high | Prove the real runtime, complete docs and manual terminal gates, bump the version, and run release validation. |

Complexity scoring rubric: score each group independently and record the total plus a short rationale in **Complexity**. Add:

- **+2** each for orchestration / agent-lifecycle / routing; cost / model / escalation; stateful work; subjective acceptance.
- **+1** each for multi-package work; OTel-label dependency; no deterministic test; prior rework; prompt-skill change; CI / release work.

Route the total in **Model** by portable role and reasoning effort: **0–1** →
`engineer-trivial` / low; **2–3** → `engineer-standard` / medium or high;
**4–6** → `engineer-complex` / high; **7+** → `engineer-complex` plus an
independent `final-gate` at the highest justified effort. Codex maps these to
the `genie_*` profiles; other runtimes use their matching native roles. Keep
model and effort in runtime session/agent configuration, never skill frontmatter.

## Execution Groups

### Group 1: Implement clipboard and transfer primitives

**Goal:** Build a deterministic one-shot clipboard-to-guest-path transaction
that can be driven by a later PTY runner without exposing host/provider data.

**Deliverables:**
1. Add a focused `host_paste` module with injected clipboard/process seams.
   Implement one discovery-and-fetch transaction per call, supporting only
   `text/uri-list`, `x-special/gnome-copied-files`, and `image/png` with the
   parsing rules in Decision 9.
2. Stage PNG bytes safely, sequentially copy items through argv-only `msb copy`
   to printable unique guest `/tmp` names, create one bracketed-paste sequence
   per successful guest path, and remove each host staging artifact after its
   copy attempt.
3. Implement the exact failure table above, including ordered partial success,
   forwarding the original Ctrl+V when no item succeeds, and suppressing
   bounded/captured provider output and clipboard data from prompt bytes.
4. Add pure unit coverage for MIME precedence, accepted/rejected URI lists,
   safe names, bracketed-paste bytes, sequential multi-item behavior, every
   failure-table row, cleanup, no polling/fan-out, and no raw host/provider data
   in injected bytes.

**Acceptance Criteria:**

- [ ] A synthetic Ctrl+V produces the expected `msb copy` argv for only the
  active named sandbox and injects one guest-path paste per selected payload.
- [ ] A transaction performs only bounded target discovery and payload fetch;
  repeated non-paste input and idle time cause zero clipboard reads or copies.
- [ ] `wl-paste` and `xclip` file-list/PNG discovery is deterministic and
  shell-free; only the two defined local-file MIME formats are accepted and
  unsafe host names cannot influence guest path syntax.
- [ ] Every failure-table row is deterministic: copies are sequential, all and
  only successful sibling paths are emitted in order, native Ctrl+V is
  forwarded exactly when none succeeds, and per-item staging cleanup occurs.
- [ ] Captured provider/clipboard/copy details are bounded and never appear in
  guest input; the primitive returns only safe path-paste bytes or native
  fallback.

**Validation:**

```bash
PYTHONPATH=src python3 -m pytest -q \
  tests/unit/test_host_paste.py
```

**depends-on:** none

---

### Group 2: Add PTY lifecycle and guarded workload wiring

**Goal:** Observe Ctrl+V only for real managed Codex/Claude workloads while
preserving terminal semantics and keeping TUI output off the relay.

**Deliverables:**
1. Add an input-only PTY session runner. Allocate a PTY for child stdin, make
   its slave the child controlling terminal, put the child process group in the
   foreground, keep child stdout/stderr inherited from the host terminal, relay
   host input byte-for-byte except handled Ctrl+V, and inject Group 1 results.
2. Own and restore host raw mode; propagate initial and changed window size;
   define and preserve Ctrl+C byte delivery, external signal forwarding, host
   EOF, child exit status, descriptor closure, and restoration on success and
   error.
3. Guard the runner only when `plan.agent in {"codex", "claude"}`, `tty` is
   true, `command` is nonempty, and `basename(command[0]) == plan.agent`.
   Preserve the existing execution path for every other plan.
4. Add PTY-backed lifecycle and CLI/backend contract tests using real local
   processes, not copy-only mocks, including Codex/Claude command overrides,
   resize, Ctrl+C bytes, external signals, EOF, exit status, restoration, and
   direct stdout/stderr inheritance.

**Acceptance Criteria:**

- [ ] A real local child sees PTY stdin as its controlling terminal and
  foreground process group while stdout/stderr retain their inherited host
  descriptors and bypass LibreSBX's input relay.
- [ ] Real-process tests prove byte-transparent input, Ctrl+C bytes, external
  signals, EOF, resize, child exit status, descriptor cleanup, and host terminal
  restoration after normal exit, error, EOF, and signal.
- [ ] The bridge activates only for the exact four-part workload guard.
  `sbx --template codex bash`, the corresponding Claude command override,
  redirected input, generic commands, and existing `sbx cp` stay on their
  existing paths.
- [ ] Provider/copy output stays captured and out of stdin; failure during the
  TUI is silent native fallback unless a concise sanitized host diagnostic can
  be emitted without corrupting the active display.

**Validation:**

```bash
PYTHONPATH=src python3 -m pytest -q \
  tests/unit/test_host_paste.py \
  tests/unit/test_microsandbox_backend.py \
  tests/test_cli_contract.py \
  tests/test_cli.py \
  tests/unit/test_sbx_compat.py
```

**depends-on:** 1

---

### Group 3: Prove the real runtime, document, and release

**Goal:** Make live Microsandbox and human terminal evidence release-blocking,
then publish the user-visible feature with matching documentation and version.

**Deliverables:**
1. Add an opt-in real-Microsandbox test with a deterministic fake clipboard
   provider. Trigger Ctrl+V while a PTY workload is active, prove concurrent
   `msb copy`, consume every injected path in the guest, and fail rather than
   skip when explicitly enabled.
2. Have the real-runtime test cover terminal behavior—not only copying—including
   controlling-terminal/foreground-process-group state, direct stdout/stderr,
   Ctrl+C bytes, external signals, EOF, resize, child exit status, descriptor
   cleanup, and terminal restoration.
3. Document the exact workload guard, supported MIME types and Linux tools,
   one-transaction/no-polling behavior, active-sandbox exposure, partial-failure
   fallback, guest lifetime, and unsupported surfaces.
4. Before release, manually paste a real clipboard image through actual Ctrl+V
   in both Codex and Claude on at least one supported terminal and record the
   terminal/tool and attachment-or-readable-path outcome in the validation
   evidence.
5. Bump `[project].version` from `0.11.0` to `0.12.0`, extend
   docs/packaging assertions, and run the focused and complete suites.

**Acceptance Criteria:**

- [ ] Explicit real-runtime mode completes with zero skips and proves the
  clipboard transaction and concurrent copy during an active guest workload.
- [ ] The real probe passes every terminal lifecycle behavior listed in
  Deliverable 2 and confirms output is not relayed by LibreSBX.
- [ ] Recorded pre-ship evidence shows actual Ctrl+V image insertion or
  attachment in real Codex and real Claude on at least one supported terminal.
- [ ] Documentation accurately describes prerequisites, parsing and failure
  behavior, the exact workload guard, no polling/fan-out, and unsupported
  contexts.
- [ ] Package metadata reports `0.12.0`; focused tests, docs/packaging checks,
  the enabled real test, and the complete suite pass.

**Validation:**

```bash
test -n "${LIBRESBX_TEST_MSB:-}"
test -x "$LIBRESBX_TEST_MSB"
test -n "${LIBRESBX_TEST_MSB_HOME:-}"
test -d "$LIBRESBX_TEST_MSB_HOME"
test -n "${LIBRESBX_TEST_MSB_IMAGE:-}"
LIBRESBX_REAL_HOST_PASTE=1 \
PYTHONPATH=src python3 -m pytest -q \
  tests/test_real_microsandbox_host_paste.py -rs
PYTHONPATH=src python3 -m pytest -q tests/test_docs.py tests/test_packaging.py
PYTHONPATH=src python3 -m pytest -q tests/
# Release evidence must additionally record successful manual Ctrl+V image
# insertion/attachment in actual Codex and Claude on a supported terminal.
```

**depends-on:** 2

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [ ] Release evidence already contains actual Ctrl+V of a screenshot in both
  Codex and Claude on at least one supported terminal; QA may repeat it on
  additional supported Wayland/X11 hosts.
- [ ] Copied files/directories with spaces and shell metacharacters arrive at
  distinct safe guest paths in only the active sandbox.
- [ ] A rapidly updating agent TUI remains smooth because output bypasses the
  input relay; terminal resizing, Ctrl+C, EOF, and workload exit behave as
  before.
- [ ] With clipboard tools absent or no supported payload selected, the agent
  session remains usable and native Ctrl+V behavior is preserved.
- [ ] Text paste, redirected commands, generic shells, `sbx exec`, and `sbx cp`
  retain their previous behavior.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Split stdin PTY plus inherited stdout/stderr behaves differently across terminal implementations. | High | Unit-test descriptor topology and restoration, then manually exercise Codex/Claude plus resize/signals on supported terminals. |
| Microsandbox serializes or rejects `copy` while the main interactive exec is active. | High | Make the explicit real-runtime concurrency test a release blocker. |
| Clipboard MIME targets vary across Wayland/X11 desktops. | Medium | Prefer file lists, support conventional variants in one bounded reader, test both tools, and preserve native fallback. |
| Clipboard copy takes noticeable time for large files. | Medium | Keep TUI output direct and allow only keyboard input to wait for the explicit transfer; do not add background queues or monitoring. |
| Terminal/path bytes cause injection or confusing rendering. | Medium | Generate printable guest names, use argv-only subprocesses, bracket and shell-quote each guest path independently, and test controls/metacharacters. |
| Host clipboard utilities are missing. | Low | Document the prerequisite, probe both supported tools, and preserve the session/native Ctrl+V path. |

---

## Review Results

### Plan review — 2026-07-26T09:07:49Z

- **Context:** Fix loop 1 re-review of the executable plan against the linked
  digest-verified design and repository threat model.
- **Target commit:** `4c40906ed7abd0be07b93a77de13e7ac77cd3eb4`
- **Target blob:** `aed7cce2e21f6c3e2a06abc48686bfe62af982bb`
- **Content SHA-256:** `70f008a36016ff98f6419675997e7f5896d014c502ff6447a2722c105915daed`
- **Reviewer:** `/root/design_review`
- **Verdict:** **SHIP**
- **Gaps:** None.
- **Evidence:** Verified design-review evidence; structural heading,
  dependency, fence, checkbox, placeholder, and diff checks passed; three ready
  tasks link to groups 1–3; `PYTHONPATH=src python3 -m pytest -q
  tests/test_docs.py tests/test_packaging.py` passed (`19 passed`). This
  repository does not provide a `wishes:lint` script.

Questioner-lens execution cautions were non-blocking and do not change the SHIP
verdict: use a small fixed internal timeout for clipboard target discovery and
payload fetch (not for legitimate `msb copy` of large files); require and
preflight the resolved `LIBRESBX_TEST_MSB` executable alongside the real-test
home/image; keep active-TUI failures silent; treat an injection write after
child exit as normal cleanup/outcome handling with no retry or rollback; and
append the manual Codex/Claude evidence here with terminal, display protocol,
clipboard provider, agent versions, keystroke, and observed result.

### Group 1 execution review — 2026-07-26T09:46:50Z

- **Candidate commit:** `83b174a1aa1f17584ad21bcc50946744baea5df1`
- **Execution reviewer:** `/root/paste_group1_review`
- **Quality reviewer:** `/root/paste_group1_quality`
- **Verdict:** **SHIP** from both reviewers after two fix loops.
- **Evidence:** The final candidate implements the one-shot clipboard and
  transfer primitive without a watcher or guest-callable surface. Independent
  probes verified strict LF/CRLF local-file parsing, bounded stdout/stderr,
  wall-clock clipboard deadlines including descendant-held pipes, cleanup on
  injected selector/read/setup failures, sequential argv-only `msb copy`
  without a transfer timeout, ordered partial success, and native Ctrl+V
  fallback exactly when zero copies succeed. Orchestrator validation passed:
  `PYTHONPATH=src python3 -m pytest -q tests/unit/test_host_paste.py`
  (`45 passed`), `git diff --check`, and source compilation.

### Group 2 execution review — 2026-07-26T10:46:00Z

- **Candidate commit:** `ddb96ffe4805df6170f30f2a491397617f302865`
- **Execution reviewer:** `/root/paste_group1_review`
- **Quality reviewer:** `/root/paste_group1_quality`
- **Verdict:** **SHIP** from both reviewers after two fix loops.
- **Evidence:** Real local-process probes verified controlling/foreground PTY
  stdin, direct inherited stdout/stderr, drain-only master handling, exact
  four-term activation, byte-transparent input, streaming bracketed-paste
  protection, Ctrl+C, resize, external signal and job-control coordination,
  raw/canonical host-EOF hangup, exit status, restoration, and exception-safe
  descriptor cleanup. Orchestrator validation passed the required five-file
  suite (`613 passed`), compilation, and `git diff --check`.
- **Residual risk:** A deliberately premature `SIGCONT` can theoretically land
  in the tiny interval after the resume check and before self-`SIGTSTP`.
  Reviewers rated this LOW and non-blocking: normal controllers resume only
  after observing the stopped process; the host terminal is already restored
  and the child stopped throughout the residual window.

### Group 3 code review — 2026-07-26T11:45:00Z

- **Candidate commit:** `45eecda4067df6e277ce99131c9133bab246bb98`
- **Execution reviewer:** `/root/paste_group1_review`
- **Quality reviewer:** `/root/paste_group1_quality`
- **Code verdict:** **SHIP** from both reviewers after three bounded harness
  fix loops.
- **Evidence:** The opt-in module collects exactly one test and skips only when
  real mode is not selected. Enabled-mode preflight fails rather than skips for
  missing or invalid explicit inputs. The deterministic harness retains real
  `msb copy`, proves active-workload ordering, exact-sandbox cleanup,
  controlling/foreground PTY state, inherited `msb exec` stdout/stderr,
  resize, signals, Ctrl+C, actual host-input hangup with raw guest EOF/EIO
  evidence, status, restoration, and descriptor cleanup. Generated guest code
  compiles under Python 3.10. Docs, manual, packaging, and metadata consistently
  describe version `0.12.0`.
- **Release verdict:** **BLOCKED** on external evidence only. This environment
  has no configured `LIBRESBX_TEST_MSB`, `LIBRESBX_TEST_MSB_HOME`, or
  `LIBRESBX_TEST_MSB_IMAGE`, and no display/provider/real Codex or Claude
  terminal. The enabled real-runtime test and both manual Ctrl+V checks remain
  unclaimed and required before SHIPPED status.

### Current-main integration — 2026-07-26T11:55:00Z

- **Main base:** `f28d402546aed120bc790d2826e6f1767ea1faab`
- **Version:** rebased from current-main `0.11.0` and bumped to `0.12.0`.
- **Focused validation:** `755 passed, 1 expected opt-in skip` across the PTY,
  backend, CLI, compatibility, docs, packaging, architecture, and default real
  host-paste test gates.
- **Explicit-enabled preflight:** with real mode selected and no configured
  executable, the real test failed (never skipped) at
  `LIBRESBX_TEST_MSB is required`.
- **Complete suite:** `1099 passed, 11 skipped, 3 failed`. The three failures
  are the same unrelated `git_return` descendant `/proc` disappearance timing
  failures reproduced on clean main before integration; this feature does not
  modify `git_return`.
- **Still required:** a zero-skip enabled real-Microsandbox run with explicit
  resolved runtime inputs, followed by actual Ctrl+V image checks in both real
  Codex and real Claude on a supported display terminal.

### Final aggregate review — 2026-07-26T12:00:00Z

- **Candidate commit:** `c8b9c71a192f7a920af0622a3fa446f535c3eb05`
- **Base:** `f28d402546aed120bc790d2826e6f1767ea1faab`
- **Execution reviewer:** `/root/paste_group1_review`
- **Quality reviewer:** `/root/paste_group1_quality`
- **Code verdict:** **SHIP** from both reviewers. The rebase preserved all
  previously reviewed blobs and left live Git synchronization downstream of
  the PTY session without changing `git_return`, CLI lifecycle ownership, or
  provider command routing.
- **Overall release verdict:** **BLOCKED** only on the enabled real-Microsandbox
  zero-skip run and actual image Ctrl+V evidence in real Codex and Claude. The
  wish remains `IN_PROGRESS`; the feature branch must not fast-forward main
  until those release gates pass.

---

## Files to Create/Modify

```text
src/libresbx/host_paste.py
src/libresbx/microsandbox_backend.py
src/libresbx/cli.py
tests/unit/test_host_paste.py
tests/unit/test_microsandbox_backend.py
tests/test_cli_contract.py
tests/test_real_microsandbox_host_paste.py
tests/test_docs.py
tests/test_packaging.py
README.md
sbx.1
pyproject.toml
```
