# Credential isolation

LibreSBX treats the guest, its processes, and its filesystem as untrusted. The
host credential store remains canonical for built-in agent templates and their
no-`FROM` overlays: those templates do not copy or mount the provider's real
credential file into the guest. A standalone custom `FROM` template named
`claude` has a different default described below.

This guide describes the stable user-visible boundary. It also explains the
explicit live-mount fallback, which intentionally removes that boundary.

## Choose the authentication mode

| Provider | Host authentication | Isolated behavior | Host prerequisite |
|---|---|---|---|
| Codex | ChatGPT OAuth | The current access token is restricted to the `Authorization: Bearer` header at `chatgpt.com`. A non-secret guest facade supplies the local account fields Codex needs. Refresh and ID tokens stay out of Microsandbox. | Complete `codex login` on the host. |
| Codex | `OPENAI_API_KEY` | The key is mapped only for `api.openai.com`. | Export a valid key in the host environment. |
| Claude | Subscription OAuth, built-in or no-`FROM` overlay | The current access token is exposed as `CLAUDE_CODE_OAUTH_TOKEN` only for the `Authorization: Bearer` header at `api.anthropic.com`; the real credential stays on the host. | Complete host Claude Code sign-in; macOS Keychain logins are supported. |
| Claude | Subscription OAuth, standalone custom `FROM` | The real host credential file is projected read-write at `/root/.claude/.credentials.json`; this is not the isolated boundary. | Complete host Claude sign-in and accept the writable exposure, or use a built-in/no-`FROM` template. |
| Claude | `ANTHROPIC_API_KEY` | API-key authentication is passed independently of the subscription credential file. | Export a valid key in the host environment. |
| OpenCode 2 | OpenRouter | Only a placeholder enters the guest; substitution is restricted to the `Authorization` header at `openrouter.ai`. The host database is never projected. | Host `OPENROUTER_API_KEY` or an active host OpenCode 2 OpenRouter login; Microsandbox 0.7+. |
| OpenCode 2 | Local model | Only the selected local endpoint and model names are copied; no OpenRouter mapping is created. | An OpenAI-compatible loopback model server configured in host OpenCode settings. |

Codex and Claude use separate persistent sandboxes. Isolated and live-mounted
authentication also select different sandbox identities, so switching modes
does not silently reuse a sandbox created under the other boundary.

Credential handling is keyed to selecting the `codex` or `claude` agent
template, including a standalone custom template with that name. A command
override with `--template claude` is therefore still a Claude agent invocation:
a built-in or no-`FROM` template keeps its brokered boundary, while a standalone
custom `FROM` template keeps its read-write credential projection.

## Stable isolated boundary

### Codex

In an isolated Git workspace, the built-in `sbx codex` command trusts
the guest repository for that invocation. Codex can load project settings
inside the VM without asking about folder access. This does not change
host Codex settings or grant trust to live-mounted projects.

Built-in Codex never mounts or copies the host's real `auth.json` by default.
With ChatGPT OAuth, the host Codex store is canonical. LibreSBX reads the
current access token and account metadata before each new Codex invocation. It
asks the host `codex app-server` to refresh when the access token needs it,
then updates the sandbox mapping before starting the workload.

The guest auth facade contains a placeholder access token, an empty refresh
token, and only the account metadata Codex needs locally. The real access token
is supplied separately through the destination- and header-bound mapping. The
host refresh token and real auth file do not enter the guest.

With `OPENAI_API_KEY`, LibreSBX creates or updates the provider mapping for
`api.openai.com`; it does not use the ChatGPT OAuth facade.

### Claude

Built-in Claude subscription OAuth and no-`FROM` Claude overlays keep the host's
real `~/.claude/.credentials.json` out of the guest. LibreSBX reads the current
access token and account identity from that file, or from Claude Code's
macOS Keychain entry when that file is absent. The host credential store remains
canonical; Keychain tokens are never exported to a host file.

Before an invocation, LibreSBX rereads the host credential. When the token is
within its refresh window, it invokes the host Claude CLI in safe,
non-interactive mode so Claude's own client can rotate and rewrite its
credential store. LibreSBX does not implement Anthropic's OAuth refresh
protocol. Claude has no metadata-only forced refresh, so a token that is close
to expiry but remains server-valid may be retried at the next invocation.

Only a fresh sandbox created through a verified built-in `sbx claude`
invocation with subscription authentication can receive the optional account
metadata snapshot. The host `~/.claude.json` must contain
`hasCompletedOnboarding: true` as a boolean and complete non-empty account
email, organization UUID, and organization name values. The guest-local
`/home/agent/.claude.json` copy contains only those fields, the onboarding
marker, and a trust marker for the current guest project. Tokens, project
history, and other Claude state are excluded. Missing or malformed state keeps
the launch credential-only, so Claude may show onboarding or incomplete
identity fields.

When the same complete subscription state has a recognized built-in theme in
host `~/.claude/settings.json`, LibreSBX also projects only that validated theme.
No other host setting is projected. The metadata and theme projection does not
grant authentication, and guest changes to the metadata copy do not affect the
host.

API-key authentication, Codex, standalone custom `FROM` templates, and command
overrides whose first word is not `claude` do not receive the Claude metadata
snapshot. A no-`FROM` Claude overlay retains the verified built-in behavior.

For subscription authentication without `ANTHROPIC_API_KEY`, a standalone
custom `FROM` template named `claude` projects the real host
`~/.claude/.credentials.json` read-write at
`/root/.claude/.credentials.json`. Selecting that template remains a Claude
agent invocation even when its command is overridden. The override changes
neither this writable credential boundary nor the absence of the filtered
account-metadata snapshot.

### OpenCode

On first creation, built-in OpenCode sandboxes and no-`FROM` overlays copy your
OpenCode terminal preferences from `$XDG_CONFIG_HOME/opencode/cli.json`, or
`~/.config/opencode/cli.json` when no absolute XDG config directory is set.
This includes settings such as thinking visibility, themes, and keybindings.
The guest receives its own editable copy; reconnecting or restarting does not
overwrite guest preferences. Configure these once in host OpenCode to use them
in new sandboxes. This copies only `cli.json`, not its surrounding directory.

`sbx opencode` runs OpenCode 2 using the model in your host
`~/.config/opencode/opencode.json` or `.jsonc`. If no model is configured,
LibreSBX automatically discovers a running host Ollama server and uses its
first installed model. No OpenCode provider configuration is needed for
Ollama; `OLLAMA_HOST` can select another loopback port.
Select a model explicitly with
`sbx opencode -m ollama/qwen3.5:9b`, or run a prompt with
`sbx opencode run -m openrouter/openrouter/free 'Explain this project'`.
For another local OpenAI-compatible provider, configure a loopback `settings.baseURL`
such as `http://127.0.0.1:11434/v1` and declare its model names in that file.
For OpenRouter, sign in with host OpenCode 2 or export `OPENROUTER_API_KEY`.
OpenRouter isolation requires Microsandbox 0.7 or newer.

Built-in OpenCode and no-`FROM` overlays use a guest-only provider configuration.
For OpenRouter, LibreSBX reads the host environment key or uses the host
`opencode auth export openrouter` command to retrieve the active key without
copying the host database. The guest environment contains
`$MSB_OPENROUTER_API_KEY`, and the runtime substitutes the real key only for
the allowed HTTPS authority and header. The current host key is reconciled on
each ordinary OpenCode invocation, including reuse after a stop.

Local provider settings are reduced to model names and an OpenAI-compatible
loopback endpoint. The endpoint is rewritten to `host.microsandbox.internal`,
with access to that TCP port. Host plugins, hooks, MCP servers, custom headers,
provider keys, and arbitrary configuration are not copied. Local and OpenRouter
configurations select separate sandbox identities. Changing the provider or
model selects matching guest settings; rotating a key does not change identity.

The raw key stays out of guest files and process environments. This does not
prevent an untrusted guest from using the allowed OpenRouter API and consuming
credits. As with the other isolated providers, response reflection by the
allowed service and path-specific restrictions are outside the boundary.
`--disable-credential-isolation` is not supported for OpenCode.

## Refresh and retry

Credential reconciliation happens immediately before a new managed agent
invocation; there is no background refresh monitor. A reused sandbox receives
the current mapping for future connections without replacing its private state.

An existing network connection keeps the credential snapshot it opened with.
If it outlives the old token, an in-session request can still fail after the
sandbox mapping has been updated. Recover at the invocation boundary:

1. Exit the failed guest agent session.
2. Verify or refresh authentication with the provider's host client. For
   Codex OAuth, use `codex login` when sign-in is no longer valid. For Claude
   subscription OAuth, run the host Claude client so it can refresh an invalid
   token.
3. Start a new `sbx codex` or `sbx claude` invocation.
4. Retry the request on the new connection.

For API keys, correct the host environment before starting the new invocation.
Do not wait for an isolated guest login or a background rotation: neither is
part of this boundary.

## Runtime requirements

### Harness program cache

LibreSBX caches Linux Codex, Claude Code, and OpenCode releases on the host,
then mounts the selected release read-only into new sandboxes. The cache is
`$XDG_CACHE_HOME/libresbx/agent-payloads` when `XDG_CACHE_HOME` is absolute,
otherwise `~/.cache/libresbx/agent-payloads`. It contains program files only;
credential substitution remains separate.

An empty cache starts with the host harness version, or the latest official
npm release when no host version is available. Ordinary launches reuse the
cached release without checking for host upgrades. `--refresh` checks the
official release channel and caches a newer release for new compatible
sandboxes. Existing sandbox mounts remain pinned to their immutable release;
this is not an in-place or background updater. Cached Claude has its own
updater disabled, and OpenCode uses `update: disable`.

The host uses npm to download the correct Linux architecture package with
install scripts disabled; it never executes that Linux code. Concurrent
downloads share a host lock, and a release becomes visible only after complete
extraction. Guests cannot write to the shared payload, download staging, or
cache locks. npm is needed on the host to populate an empty cache. If caching
is unavailable, preparation reuses a working image CLI and installs a missing
CLI inside the guest, with ongoing progress messages.

### Credential mapping

Exact-header Codex and Claude OAuth isolation requires Microsandbox 0.6.7 or
newer. Codex API-key authentication retains the Microsandbox 0.6.6 minimum.
The real `msb --version` command must emit one canonical stable release line,
such as `msb 0.6.7`, to stdout without stderr output.

New OAuth sandboxes use Microsandbox's exact-header secret mapping. On
Microsandbox 0.7 and newer, which no longer offers that mapping, they instead
limit substitution to the `Authorization` header; 0.7 cannot also require the
`Bearer` scheme. New
Codex API-key sandboxes use its authority-bound secret mapping. Reused
sandboxes rotate either mapping for future connections. These runtime
mechanisms are stated here to make the version and connection-lifetime
contract actionable; they are not additional configuration surfaces.

Destination, verified-TLS authority, and exact-header binding prevent the
runtime from placing a real OAuth credential on an attacker-controlled
destination or outside the allowed header. This is destination and
header-placement isolation, not complete credential non-exportability from an
actively compromised guest. Protection against response reflection from the
allowed authority and path-specific substitution is outside the current
boundary.

## TLS interception

To place the real credential, Microsandbox routes the sandbox's HTTPS traffic
through a TLS-intercepting proxy. The sandbox trusts the proxy's certificate
through its system bundle, `SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE`,
`CURL_CA_BUNDLE`, and `NODE_EXTRA_CA_CERTS`. A client with its own certificate
store or certificate pinning may reject it.

Exempt such hosts when the sandbox is created:

```bash
sbx --tls-bypass api.example.com --tls-bypass '*.internal.example' claude
```

Save the exemption for the project with `-s`, or add `tls-bypass HOST` lines to
a configuration file. The list is fixed at creation, so changing it selects a
different sandbox. LibreSBX refuses to exempt a host that receives a protected
credential, because the agent could no longer authenticate.

## Explicit live-mount fallback

Use `--disable-credential-isolation` only as a temporary escape hatch when the
normal isolated mode cannot serve the provider session:

```bash
sbx --disable-credential-isolation codex
sbx --disable-credential-isolation claude
```

The option live-mounts the provider's existing host credential file read-write
at a fixed guest destination:

| Agent template | Built-in image destination | Other custom `FROM` destination |
|---|---|---|
| Codex | `/home/agent/.codex/auth.json` | `/root/.codex/auth.json` |
| Claude | `/home/agent/.claude/.credentials.json` | `/root/.claude/.credentials.json` |

The host source is `~/.codex/auth.json` for Codex and
`~/.claude/.credentials.json` for Claude. Each file must already exist. The
fallback cannot be combined with `OPENAI_API_KEY` for Codex or
`ANTHROPIC_API_KEY` for Claude; `OPENAI_API_KEY` does not affect Claude.

This fallback bypasses the brokered secret mapping, boundary labels, version
preflight, and credential reconciliation. It is invocation-only and cannot be
saved. The built-in Claude fallback can still receive the filtered account
metadata described above; standalone custom `FROM` templates do not.

The security consequence is direct and intentional: the untrusted guest can
read, modify, and refresh the real host credential, and its changes affect the
host immediately. With Claude, guest processes receive read, write, and
refresh authority. Surviving guest processes retain that authority for the
mount lifetime, until the sandbox is stopped or removed. Removing a sandbox
cannot undo a credential change already made through the live mount.
