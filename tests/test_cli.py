"""CLI argument parsing and help/usage output."""

from conftest import run_sandbox
from bwrapwrap.cli import main, parse_args


class TestUsage:
    def test_no_args_shows_usage(self, sandbox_bin):
        r = run_sandbox([])
        assert r.returncode == 1
        assert "Usage" in r.stdout or "Usage" in r.stderr

    def test_help_flag(self, sandbox_bin):
        r = run_sandbox(["--help"])
        assert r.returncode == 0
        assert "Options" in r.stdout
        assert "Examples" in r.stdout

    def test_help_short_flag(self, sandbox_bin):
        r = run_sandbox(["-h"])
        assert r.returncode == 0
        assert "Options" in r.stdout

    def test_unknown_flag(self, sandbox_bin):
        r = run_sandbox(["--bogus"])
        assert r.returncode == 1
        assert "Unknown option" in r.stdout or "Unknown option" in r.stderr

    def test_kvm_options_preserve_exact_command(self):
        options, command = parse_args(
            [
                "--kvm",
                "--net",
                "--cpus=4",
                "--memory",
                "2g",
                "--env",
                "MODE=test",
                "command",
                "argument with spaces",
            ]
        )

        assert options.kvm is True
        assert options.net is True
        assert options.cpus == "4"
        assert options.memory == "2g"
        assert options.environment == (("MODE", "test"),)
        assert command == ("command", "argument with spaces")

    def test_kvm_dry_run_is_provider_free_and_redacts_environment(
        self, tmp_path, monkeypatch, capsys
    ):
        binary = tmp_path / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text("fixture")
        binary.chmod(0o755)

        result = main(
            ["--kvm", "--dry-run", "--env", "TOKEN=secret", "echo", "hello"],
            environment={"HOME": str(tmp_path)},
        )
        captured = capsys.readouterr()

        assert result == 0
        assert "create-if-missing:" in captured.out
        assert "execute:" in captured.out
        assert "TOKEN=<redacted>" in captured.out
        assert "secret" not in captured.out

    def test_kvm_save_fails_before_mutating_config(self, tmp_path, monkeypatch, capsys):
        monkeypatch.chdir(tmp_path)

        result = main(["--kvm", "--save", "echo"])

        assert result == 1
        assert "--save applies only to --bwrap" in capsys.readouterr().err
        assert not (tmp_path / ".bwrapwrap").exists()
