"""CLI argument parsing and help/usage output."""

from conftest import run_sandbox
from libresbx.cli import main, parse_args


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

    def test_net_flag_is_not_part_of_the_interface(self, sandbox_bin):
        r = run_sandbox(["--net", "true"])
        assert r.returncode == 1
        assert "Unknown option: --net" in r.stdout or "Unknown option: --net" in r.stderr

    def test_kvm_options_preserve_exact_command(self):
        options, command = parse_args(
            [
                "--no-net",
                "--cpus=4",
                "--memory",
                "2g",
                "--env",
                "MODE=test",
                "command",
                "argument with spaces",
            ]
        )

        assert options.kvm is None
        assert options.net is False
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
            ["--dry-run", "--env", "TOKEN=secret", "echo", "hello"],
            environment={"HOME": str(tmp_path)},
        )
        captured = capsys.readouterr()

        assert result == 0
        assert "# create-if-missing\n" in captured.out
        assert "# execute\n" in captured.out
        assert "--no-net" not in captured.out
        assert "TOKEN=<redacted>" in captured.out
        assert "secret" not in captured.out

    def test_kvm_is_default_backend(self, tmp_path, monkeypatch, capsys):
        binary = tmp_path / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text("fixture")
        binary.chmod(0o755)

        result = main(
            ["--dry-run", "echo", "hello"],
            environment={"HOME": str(tmp_path)},
        )
        captured = capsys.readouterr()

        assert result == 0
        assert "# create-if-missing\n" in captured.out
        assert "# execute\n" in captured.out

    def test_kvm_no_net_overrides_microsandbox_default(
        self, tmp_path, monkeypatch, capsys
    ):
        binary = tmp_path / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text("fixture")
        binary.chmod(0o755)

        result = main(
            ["--no-net", "--dry-run", "echo", "hello"],
            environment={"HOME": str(tmp_path)},
        )
        captured = capsys.readouterr()

        assert result == 0
        assert "--no-net" in captured.out

    def test_kvm_no_net_config_overrides_default(
        self, tmp_path, monkeypatch, capsys
    ):
        binary = tmp_path / "home" / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text("fixture")
        binary.chmod(0o755)
        (tmp_path / ".libresbx").write_text("no-net\n")
        monkeypatch.chdir(tmp_path)

        result = main(
            ["--dry-run", "echo", "hello"],
            environment={"HOME": str(tmp_path / "home")},
        )
        captured = capsys.readouterr()

        assert result == 0
        assert "--no-net" in captured.out

    def test_save_records_kvm_resources_without_backend_directive(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.chdir(tmp_path)

        result = main(
            [
                "--cpus",
                "3",
                "--memory",
                "2G",
                "--env",
                "MODE=test",
                "--save",
            ]
        )

        assert result == 0
        assert (tmp_path / ".libresbx").read_text() == (
            "cpus 3\nmemory 2G\nenv MODE=test\n"
        )

    def test_kvm_config_resources_are_masked_in_dry_run(
        self, tmp_path, monkeypatch, capsys
    ):
        binary = tmp_path / "home" / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text("fixture")
        binary.chmod(0o755)
        writable = tmp_path / "output"
        writable.mkdir()
        config = tmp_path / ".libresbx"
        config.write_text(
            f"cpus 3\nmemory 2G\nenv MODE=config\nbind {writable}\n"
        )
        monkeypatch.chdir(tmp_path)

        result = main(
            ["--dry-run", "--env", "MODE=cli", "echo", "hello"],
            environment={"HOME": str(tmp_path / "home")},
        )
        rendered = capsys.readouterr().out

        assert result == 0
        assert "# create-if-missing\n" in rendered
        assert "--cpus 3" in rendered
        assert "--memory 2G" in rendered
        assert f"--mount-dir {writable}:{writable}" in rendered
        assert f":{config}:ro" in rendered
        assert "MODE=<redacted>" in rendered
        assert "MODE=config" not in rendered
