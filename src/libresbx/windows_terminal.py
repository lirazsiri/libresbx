"""Windows console relay for interactive Microsandbox clients."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import psutil
import pywintypes
import win32clipboard
import win32console
from winpty import Backend, PTY, WinptyError


def clipboard_payload(limit):
    """Read explicitly pasted local files or an image, leaving text to the terminal."""
    try:
        win32clipboard.OpenClipboard()
        try:
            if win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_HDROP):
                paths = win32clipboard.GetClipboardData(win32clipboard.CF_HDROP)
                if not paths or any(not Path(p).is_absolute() or p.startswith("\\\\") for p in paths):
                    return None
                data = "\n".join(Path(p).as_uri() for p in paths).encode()
                return ("text/uri-list", data) if len(data) <= limit else None
            png = win32clipboard.RegisterClipboardFormat("PNG")
            if win32clipboard.IsClipboardFormatAvailable(png):
                data = win32clipboard.GetClipboardData(png)
                return ("image/png", data) if len(data) <= limit else None
            if not win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_DIB):
                return None
            sequence = win32clipboard.GetClipboardSequenceNumber()
        finally:
            win32clipboard.CloseClipboard()
        return _clipboard_bitmap(sequence, limit)
    except (pywintypes.error, OSError, ValueError, TypeError, subprocess.SubprocessError):
        return None


def _clipboard_bitmap(sequence: int, limit: int):
    """Let Windows convert legacy bitmaps when the producer did not offer PNG."""
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    # Windows Forms requires an STA thread and access to the closed clipboard.
    script = """
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
$image = [Windows.Forms.Clipboard]::GetImage()
if ($null -eq $image) { exit 1 }
$buffer = [IO.MemoryStream]::new()
$image.Save($buffer, [Drawing.Imaging.ImageFormat]::Png)
if ($buffer.Length -le LIMIT) { $buffer.WriteTo([Console]::OpenStandardOutput()) }
"""
    data = subprocess.check_output(
        [str(shell), "-NoProfile", "-NonInteractive", "-STA", "-Command",
         script.replace("LIMIT", str(limit))],
        stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    # Ignore a different image copied while PowerShell was starting.
    if data and win32clipboard.GetClipboardSequenceNumber() == sequence:
        return "image/png", data
    return None


class WindowsTerminal:
    """ConPTY owns the msb client only. Detaching leaves the guest dtach server live."""

    def __init__(self, argv, environment, size=None):
        self.size = size or shutil.get_terminal_size()
        self.pty = PTY(*self.size, backend=Backend.ConPTY)
        block = "".join(f"{k}={v}\0" for k, v in sorted(environment.items()))
        try:
            self.pty.spawn(argv[0], cmdline=" " + subprocess.list2cmdline(argv[1:]),
                           cwd=os.getcwd(), env=block)
        except WinptyError as exc:
            raise OSError(str(exc)) from exc
        self._pending = b""

    def poll(self):
        return self.pty.get_exitstatus()

    def write(self, data):
        self.pty.write(data.decode("utf-8", "replace"))

    def read(self, maximum):
        if not self._pending:
            try:
                self._pending = self.pty.read().encode()
            except WinptyError:
                if self.pty.isalive():
                    raise
        data, self._pending = self._pending[:maximum], self._pending[maximum:]
        return data

    def resize(self, terminal):
        self.size = (terminal.columns, terminal.rows)
        self.pty.set_size(*self.size)

    def wait(self):
        while self.poll() is None:
            time.sleep(0.01)
        return self.poll()

    def close_after_exit(self):
        self.pty = None

    def detach(self):
        if self.pty is None:
            return
        if self.pty.isalive():
            try:
                process = psutil.Process(self.pty.pid)
                process.terminate()
                process.wait(timeout=3)
            except psutil.NoSuchProcess:
                pass
        self.close_after_exit()

    def relay(self, parser, paste=None):
        """Pass Windows VT input and resize events through until exit or detach."""
        console = win32console.GetStdHandle(win32console.STD_INPUT_HANDLE)
        output = win32console.GetStdHandle(win32console.STD_OUTPUT_HANDLE)
        old_in, old_out = console.GetConsoleMode(), output.GetConsoleMode()
        try:
            # ENABLE_VIRTUAL_TERMINAL_INPUT and ENABLE_VIRTUAL_TERMINAL_PROCESSING.
            output.SetConsoleMode(old_out | 4)
            # The outer console must deliver VT input, not ConPTY's private
            # key event protocol. Ctrl-P Ctrl-Q and Ctrl-V are host shortcuts.
            sys.stdout.write("\x1b[?9001l")
            sys.stdout.flush()
            console.SetConsoleMode(0x0200 | win32console.ENABLE_WINDOW_INPUT)
            while True:
                data = self.read(65536)
                if data:
                    sys.stdout.write(data.decode("utf8", "replace").replace("\x1b[?9001h", ""))
                    sys.stdout.flush()
                elif self.poll() is not None:
                    return False
                if pending := parser.flush_expired():
                    self.write(pending)
                count = console.GetNumberOfConsoleInputEvents()
                if not count:
                    if not data:
                        time.sleep(0.01)
                    continue
                records = console.ReadConsoleInput(min(count, 256))
                for event in records:
                    if event.EventType == win32console.WINDOW_BUFFER_SIZE_EVENT:
                        self.size = shutil.get_terminal_size()
                        self.pty.set_size(*self.size)
                text = "".join(e.Char * e.RepeatCount for e in records
                               if e.EventType == win32console.KEY_EVENT and e.KeyDown and e.Char != "\0")
                if not text:
                    continue
                incoming = text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace").encode()
                if paste is None:
                    event = parser.feed(incoming)
                    if event.data:
                        self.write(event.data)
                    if event.detached:
                        return True
                else:
                    for fragment in parser.feed(incoming):
                        if fragment is not None:
                            self.write(fragment)
                        else:
                            result = paste()
                            for sequence in result.sequences:
                                self.write(sequence)
                            if result.forward_native:
                                self.write(b"\x16")
        except (WinptyError, pywintypes.error) as exc:
            raise OSError(str(exc)) from exc
        finally:
            console.SetConsoleMode(old_in)
            output.SetConsoleMode(old_out)
