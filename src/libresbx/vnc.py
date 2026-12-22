"""Browser takeover in the public Ubuntu agent images."""

# Tini runs this as the agent on every boot. The first boot waits for the
# installer to publish the complete launcher. Subsequent boots need no APT.
INIT_ARGUMENTS = (
    "--", "/usr/bin/setpriv", "--reuid=agent", "--regid=agent", "--init-groups",
    "/usr/bin/env", "HOME=/home/agent", "USER=agent", "DISPLAY=:1",
    "/bin/sh", "-c",
    "until [ -x /usr/local/bin/libresbx-vnc ]; do sleep 0.2; done; "
    "exec /usr/local/bin/libresbx-vnc",
)

# Limit this transaction to Ubuntu and the Google Linux signing authority.
# Use temporary package indexes and archives, including on failed installs.
INSTALL = r"""
set -eu
export DEBIAN_FRONTEND=noninteractive
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
chmod 755 "$work"
curl -fsSL --retry 3 https://dl.google.com/linux/linux_signing_key.pub -o "$work/google.asc"
cp /etc/apt/sources.list.d/ubuntu.sources "$work/vnc.sources"
cat >> "$work/vnc.sources" <<SOURCES

Types: deb
URIs: https://dl.google.com/linux/chrome/deb/
Suites: stable
Components: main
Signed-By: $work/google.asc EB4C1BFD4F042F6DDDCCEC917721F63BD38B4796
SOURCES
apt() {
    apt-get -o Dir::Etc::sourcelist="$work/vnc.sources" -o Dir::Etc::sourceparts=- \
        -o Dir::State::lists="$work/lists" -o Dir::Cache::archives="$work/archives" \
        -o Acquire::Languages=none -o Acquire::Retries=3 "$@"
}
mkdir -p "$work/lists/partial" "$work/archives/partial"
apt update -o APT::Update::Error-Mode=any > /dev/null
apt install --no-install-recommends -y google-chrome-stable tigervnc-standalone-server \
    novnc websockify openbox x11-utils > /dev/null
cat > /usr/share/novnc/index.html <<'HTML'
<meta http-equiv="refresh" content="0;url=vnc.html?autoconnect=1&amp;resize=scale">
HTML

cat > /usr/local/bin/libresbx-vnc <<'START'
#!/bin/bash
set -eu
cd "$HOME"
exec >.libresbx-vnc.log 2>&1
rm -f /tmp/.X1-lock /tmp/.X11-unix/X1
Xtigervnc "$DISPLAY" -geometry 1440x900 -depth 24 -localhost yes -SecurityTypes None -nolisten tcp &
until xdpyinfo >/dev/null 2>&1; do sleep 0.2; done
openbox &
websockify --web /usr/share/novnc 6901 127.0.0.1:5901 &
# Tini forwards the Microsandbox poweroff signal. Let Chrome save its profile.
trap 'kill "$browser" 2>/dev/null || :; wait "$browser" || :; exit 0' TERM RTMIN+4
while true; do
    google-chrome-stable --user-data-dir="$HOME/.config/libresbx-chrome" \
        --remote-debugging-port=9222 --no-first-run --no-default-browser-check \
        --disable-dev-shm-usage --start-maximized about:blank &
    browser=$!
    wait "$browser" || true
    sleep 1
done
START
chmod 755 /usr/local/bin/libresbx-vnc
"""

# Check both guest endpoints before printing a takeover URL, including on reuse.
WAIT = r"""
for i in $(seq 1 120); do
    if ! curl -fs --max-time 1 http://127.0.0.1:6901/vnc.html >/dev/null; then
        missing=noVNC
    elif ! curl -fs --max-time 1 http://127.0.0.1:9222/json/version >/dev/null; then
        missing="Chrome DevTools"
    else
        exit 0
    fi
    sleep 0.25
done
echo "$missing did not become ready. See /home/agent/.libresbx-vnc.log in the guest." >&2
exit 1
"""
