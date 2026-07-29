# Draft: Provider-neutral detachable sessions

WRS: 100/100.

The design has crystallized in [DESIGN.md](DESIGN.md). It preserves multiple
concurrent workloads per sandbox, adds opt-in detachable PTYs plus session
inventory and attachment, tests the contract first on local Microsandbox with
transparent guest-side dtach sessions, and leaves Cloudflare to implement the
same boundary with its native session API.

The design explicitly rejects a private guest tmux adapter because nested tmux
would expose prefix, window, status, configuration, and screen-model behavior
that does not belong in LibreSBX's provider-neutral contract.

The attachment UX uses an empty selector when omitted. Singular sandbox
selection is shared across commands: prefer one exact/fragment match among
CWD-associated sandboxes, otherwise require one global match. Bare
`sbx attach` then also requires exactly one live detachable session.
