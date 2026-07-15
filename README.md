# bwrapwrap

A [bubblewrap](https://github.com/containers/bubblewrap) wrapper that sandboxes commands with sensible defaults. Network is blocked, the filesystem is read-only (except the current directory), and namespaces are unshared — all with a single command.

## Prerequisites

```
sudo apt install bubblewrap
```

## Installation

```
pipx install .
```

Or for development:

```
pipx install -e .
```

## Usage

```
bww [OPTIONS] <command> [args...]
```

### Options

| Flag | Description |
|------|-------------|
| `--net` | Allow network access (blocked by default) |
| `--no-net` | Block network access, overriding project configuration |
| `--ptrace` | Allow ptrace (for strace/gdb) |
| `--no-ptrace` | Deny ptrace, overriding project configuration |
| `--bind PATH` | Bind-mount an existing path read-write |
| `--ro-bind PATH` | Bind-mount an existing path read-only |
| `--save` | Amend `.bwrapwrap` with the supplied options and exit |
| `--dry-run` | Preview the bwrap command without acquiring resources or running it |
| `--help`, `-h` | Show help |

### Examples

```bash
# Run a script with no network
bww python3 script.py

# Allow network access
bww --net curl https://example.com

# Persist network access for this directory
bww --net --save

# Run Claude with only this project's session state writable
bww --net claude

# Share an additional directory read-write
bww --bind /data python3 app.py

# Inspect the generated bwrap command
bww --dry-run echo hello
```

`--dry-run` is side-effect free: it does not copy an external executable,
create a staging directory, mount filesystems, or start `bwrap`. Paths shown
for command staging describe what a real execution would acquire.

### What gets mounted

| Mount | Mode |
|-------|------|
| `/usr`, `/lib`, `/lib64`, `/bin`, `/sbin` | read-only |
| `/etc/alternatives`, `/etc/fonts`, `/etc/ssl`, `/etc/ca-certificates` | read-only |
| `/proc`, `/dev` | standard |
| `/tmp` | tmpfs |
| Current working directory | **read-write** |
| `~/.cargo`, `~/.rustup` (if they exist) | read-only |
| PATH directories | read-only |
| `~/.claude/projects/<cwd-session>/` (claude only) | read-write |
| `~/.claude.json` (claude only) | read-write |
| `~/.claude/{.credentials.json,settings.json,CLAUDE.md,statsig,skills}` (claude only) | read-only |

### Claude detection

When the command name contains "claude", `bww` binds the project session directory for the current working directory (`~/.claude/projects/<encoded-cwd>/`) and `~/.claude.json` read-write. Shared config (`.credentials.json`, `settings.json`, `CLAUDE.md`, `statsig`, and `skills/`) is bound read-only. It never binds all of `~/.claude` read-write, so other projects' session data is not exposed.

## Testing

Install the test dependencies, then run the suite against this checkout:

```bash
python3 -m pip install -e ".[test]"
PYTHONPATH="$PWD/src" python3 -m pytest tests/ -v
```

The checkout is the default implementation under test. To exercise a real,
already-built executable instead, explicitly set its absolute path:

```bash
SANDBOX_BIN=/absolute/path/to/bww python3 -m pytest tests/ -v
```
