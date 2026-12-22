"""Execute the piped installer with disposable homes and simulated dependencies."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]

# These stand-ins model external tools, while sh, tar, filesystem writes, and
# cleanup are real. No test can install a package or touch the actual user home.
TOOL = r'''
import json, os, pathlib, shutil, sys
name = pathlib.Path(sys.argv[0]).name
args = sys.argv[1:]
home = pathlib.Path(os.environ['HOME'])
with open(os.environ['INSTALL_LOG'], 'a') as log:
    log.write(json.dumps([name, *args]) + '\n')
if name == 'uname':
    print(os.environ['TEST_OS'] if args == ['-s'] else os.environ['TEST_ARCH'])
elif name == 'sysctl':
    if args == ['-n', 'kern.hv_support']:
        print(os.environ.get('TEST_HV_SUPPORT', '1'))
    else:
        print(os.environ.get('TEST_ROSETTA', '0'))
elif name == 'getconf':
    print(os.environ.get('TEST_GLIBC', 'glibc 2.39'))
elif name == 'id':
    print(os.environ.get('TEST_UID', '0'))
elif name == 'sudo':
    import subprocess
    sys.exit(subprocess.call(args))
elif name == 'git':
    print('git version 2.43.0')
elif name == 'curl':
    if os.environ.get('TEST_DOWNLOAD_FAIL'):
        sys.exit(22)
    if '--write-out' in args:
        print(os.environ.get('TEST_RELEASE_URL', 'https://github.com/lirazsiri/libresbx/releases/tag/v0.12.0'), end='')
        sys.exit(0)
    url = args[args.index('--output') - 1]
    output = pathlib.Path(args[args.index('--output') + 1])
    if '/archive/refs/tags/' in url:
        shutil.copyfile(os.environ['TEST_ARCHIVE'], output)
    else:
        tool = 'uv' if 'astral.sh' in url else 'msb'
        output.write_text('#!/bin/sh\nset -eu\nmkdir -p "$HOME/.local/bin"\n'
                          'cp "$TEST_TOOLS/' + tool + '" "$HOME/.local/bin/' + tool + '"\n')
elif name in ('apt-get', 'dnf', 'zypper', 'pacman', 'brew'):
    for package in args:
        source = pathlib.Path(os.environ['TEST_TOOLS']) / package
        if source.exists():
            shutil.copyfile(source, pathlib.Path(os.environ['TEST_BIN']) / package)
            (pathlib.Path(os.environ['TEST_BIN']) / package).chmod(0o755)
elif name == 'msb':
    if args == ['--version']:
        print(os.environ.get('TEST_MSB_VERSION', 'msb 0.7.13') if pathlib.Path(sys.argv[0]).parent != home / '.local/bin' else 'msb 0.7.13')
    elif args == ['doctor']:
        sys.exit(int(os.environ.get('TEST_DOCTOR_FAIL', '0')))
elif name == 'softwareupdate':
    if args == ['--list']:
        if not os.environ.get('TEST_NO_CLT'):
            print('* Label: Command Line Tools for Xcode-26.3\n* Label: Command Line Tools for Xcode-27.0\n* Label: Command Line Tools for Xcode-26.4')
    else:
        assert args == ['--install', 'Command Line Tools for Xcode-27.0']
elif name == 'xcode-select':
    if args == ['--switch', '/Library/Developer/CommandLineTools']:
        shutil.copyfile(pathlib.Path(os.environ['TEST_TOOLS']) / 'git', pathlib.Path(os.environ['TEST_BIN']) / 'git')
        (pathlib.Path(os.environ['TEST_BIN']) / 'git').chmod(0o755)
elif name == 'touch':
    pass  # Never create a real host CLT marker in a simulated Mac test.
elif name == 'rm':
    if args != ['-f', '/tmp/.com.apple.dt.CommandLineTools.installondemand.in-progress']:
        import subprocess
        sys.exit(subprocess.call(['/bin/rm', *args]))
elif name == 'uv':
    if args == ['tool', 'dir']:
        print(home / 'tools')
    if args[:2] == ['tool', 'update-shell'] and os.environ.get('TEST_SHELL_FAIL'):
        sys.exit(1)
    if args[:2] == ['tool', 'install']:
        assert pathlib.Path(args[args.index('--excludes') + 1]).read_text().strip() == 'microsandbox'
        if os.environ.get('TEST_UV_FAIL'):
            sys.exit(1)
        (home / 'tools/libresbx').mkdir(parents=True, exist_ok=True)
        target = pathlib.Path(os.environ['UV_TOOL_BIN_DIR']) / 'sbx'
        target.write_text('#!/bin/sh\nprintf "libresbx test\\n"\n')
        target.chmod(0o755)
        shutil.copyfile(target, target.with_name('libresbx'))
'''


@pytest.fixture
def installation(tmp_path):
    import tarfile

    home = tmp_path / 'home with spaces'
    home.mkdir()
    bindir = tmp_path / 'bin'
    bindir.mkdir()
    payloads = tmp_path / 'payloads'
    payloads.mkdir()
    for name in ('uname', 'sysctl', 'getconf', 'id', 'git', 'curl', 'uv', 'msb',
                 'apt-get', 'dnf', 'zypper', 'pacman', 'brew', 'softwareupdate',
                 'xcode-select', 'touch', 'rm', 'sudo'):
        target = payloads / name
        target.write_text(f'#!{sys.executable}\n' + TOOL)
        target.chmod(0o755)
    for name in ('uname', 'sysctl', 'getconf', 'id', 'git', 'curl', 'apt-get'):
        (bindir / name).symlink_to(payloads / name)
    for name in ('sh', 'cat', 'ln', 'awk', 'mkdir', 'mktemp', 'rm', 'cp', 'tar', 'gzip', 'install', 'sed', 'sort', 'tail'):
        (bindir / name).symlink_to(shutil.which(name))
    # The platform's checksum command is only needed by upstream, which is mocked.
    (bindir / 'sha256sum').symlink_to(shutil.which('true'))
    checkout = tmp_path / 'checkout with spaces'
    checkout.mkdir()
    (checkout / 'pyproject.toml').write_text('[project]\nname="libresbx"\n')
    (checkout / 'sbx.1').write_text('test manual\n')
    archive = tmp_path / 'source.tar.gz'
    with tarfile.open(archive, 'w:gz') as tar:
        tar.add(checkout, arcname='libresbx-main')
    log = tmp_path / 'calls.jsonl'
    env = dict(os.environ, HOME=str(home), PATH=str(bindir), TEST_BIN=str(bindir),
               TEST_TOOLS=str(payloads), TEST_ARCHIVE=str(archive),
               INSTALL_LOG=str(log), TEST_OS='Linux', TEST_ARCH='aarch64',
               TMPDIR=str(tmp_path))
    env.pop('MSB_HOME', None)

    def run(*args, **changes):
        # Match curl | sh: stdin contains the entire script, not a filename.
        result = subprocess.run(['/bin/sh', '-s', '--', *args],
                                input=(ROOT / 'install.sh').read_text(),
                                env=dict(env, **changes), text=True, capture_output=True)
        calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        return result, calls

    return run, home, bindir, payloads, checkout, tmp_path


@pytest.mark.parametrize('os_name,arch', [('Darwin', 'arm64'), ('Linux', 'aarch64'),
                                        ('Linux', 'x86_64'), ('Linux', 'amd64')])
def test_fresh_piped_install_and_rerun(installation, os_name, arch):
    run, home, _, _, _, temporary = installation
    result, calls = run(TEST_OS=os_name, TEST_ARCH=arch)
    assert result.returncode == 0, result.stderr
    assert (home / '.local/bin/sbx').is_file()
    assert (home / '.local/share/man/man1/sbx.1').read_text() == 'test manual\n'
    assert (home / '.local/share/man/man1/libresbx.1').is_file()
    assert (home / 'tools/libresbx/.libresbx-standalone').is_file()
    assert ['msb', 'doctor'] in calls
    assert sum(c[0] == 'curl' for c in calls) == 4
    assert any('https://github.com/lirazsiri/libresbx/archive/refs/tags/v0.12.0.tar.gz' in c for c in calls)
    assert not list(temporary.glob('libresbx-install.*'))
    result, after = run(TEST_OS=os_name, TEST_ARCH=arch)
    assert result.returncode == 0, result.stderr
    # Only release discovery and its tagged source repeat on the second invocation.
    assert sum(c[0] == 'curl' for c in after[len(calls):]) == 2


@pytest.mark.parametrize('changes,message', [
    ({'TEST_OS': 'FreeBSD'}, 'Unsupported operating system'),
    ({'TEST_ARCH': 'riscv64'}, 'Unsupported architecture'),
    ({'TEST_OS': 'Darwin', 'TEST_ARCH': 'x86_64'}, 'Intel Macs'),
    ({'TEST_OS': 'Darwin', 'TEST_ARCH': 'x86_64', 'TEST_ROSETTA': '1'}, 'Rosetta'),
    ({'TEST_OS': 'Darwin', 'TEST_HV_SUPPORT': '0'}, 'macOS hardware virtualization is unavailable'),
    ({'TEST_OS': 'Darwin', 'TEST_HV_SUPPORT': ''}, 'macOS hardware virtualization is unavailable'),
    ({'TEST_GLIBC': 'glibc 2.27'}, 'glibc 2.28'),
    ({'TEST_GLIBC': 'musl'}, 'glibc 2.28'),
])
def test_unsupported_hosts_fail_before_mutation(installation, changes, message):
    run, home, *_ = installation
    result, calls = run(**changes)
    assert result.returncode != 0
    assert message in result.stderr
    assert not (home / '.local').exists()
    assert not any(c[0] in ('curl', 'uv', 'apt-get') for c in calls)


def test_nixos_points_to_native_package_before_installing(installation):
    run, home, bindir, payloads, checkout, _ = installation
    (bindir / 'nixos-version').symlink_to(payloads / 'uname')
    result, calls = run()
    assert result.returncode != 0
    assert 'nix profile add github:lirazsiri/libresbx' in result.stderr
    result, calls = run('--source', str(checkout))
    assert result.returncode != 0
    assert 'nix profile add .' in result.stderr
    assert not (home / '.local').exists()
    assert all(call[0] == 'uname' for call in calls)


def test_existing_tools_and_local_source_need_no_downloads(installation):
    run, home, bindir, payloads, checkout, _ = installation
    for name in ('uv', 'msb'):
        (bindir / name).symlink_to(payloads / name)
    result, calls = run('--source', str(checkout))
    assert result.returncode == 0, result.stderr
    assert not any(c[0] == 'curl' for c in calls)
    assert any(c[:4] == ['uv', 'tool', 'install', '--force'] and c[-1] == str(checkout) for c in calls)


@pytest.mark.parametrize('manager', ['apt-get', 'dnf', 'zypper', 'pacman'])
def test_missing_git_uses_system_package_manager(installation, manager):
    run, _, bindir, payloads, *_ = installation
    (bindir / 'git').unlink()
    (bindir / 'apt-get').unlink()
    (bindir / manager).symlink_to(payloads / manager)
    result, calls = run()
    assert result.returncode == 0, result.stderr
    assert any(c[0] == manager and 'git' in c for c in calls)


@pytest.mark.parametrize('failure,message', [('TEST_DOWNLOAD_FAIL', 'Download failed'),
                                           ('TEST_DOCTOR_FAIL', 'not ready'),
                                           ('TEST_UV_FAIL', '')])
def test_failures_never_report_success_and_clean_up(installation, failure, message):
    run, home, _, _, _, temporary = installation
    result, calls = run(**{failure: '1'})
    assert result.returncode != 0
    assert message in result.stderr
    assert 'Installed. Try:' not in result.stdout
    assert not (home / '.local/share/man/man1/sbx.1').exists()
    assert not list(temporary.glob('libresbx-install.*'))
    if failure == 'TEST_DOCTOR_FAIL':
        assert not any(c[:3] == ['uv', 'tool', 'install'] for c in calls)


def test_invalid_arguments_are_read_only(installation):
    run, home, *_ = installation
    for args in [('--wat',), ('--source',), ('--help',)]:
        result, calls = run(*args)
        assert (result.returncode == 0) == (args == ('--help',))
        assert not calls
        assert not (home / '.local').exists()


@pytest.mark.parametrize('url', [
    'https://github.com/lirazsiri/libresbx/releases',
    'https://github.com/lirazsiri/libresbx/releases/tag/v0.13.0rc1',
    'https://github.com/lirazsiri/libresbx/releases/tag/main',
])
def test_no_stable_release_never_falls_back_to_main(installation, url):
    run, home, *_ = installation
    result, calls = run(TEST_RELEASE_URL=url)
    assert result.returncode != 0
    assert 'Installed. Try:' not in result.stdout
    assert not any('/archive/' in part for call in calls for part in call)
    assert not (home / '.local/bin/sbx').exists()


def test_bare_linux_bootstraps_curl_and_git_together(installation):
    run, _, bindir, *_ = installation
    for name in ('git', 'curl'):
        (bindir / name).unlink()
    result, calls = run()
    assert result.returncode == 0, result.stderr
    installs = [c for c in calls if c[:2] == ['apt-get', 'install']]
    assert len(installs) == 1
    assert set(('git', 'curl', 'ca-certificates')) <= set(installs[0])


@pytest.mark.parametrize('version', ['msb 0.6.7', 'msb 0.6.8rc1', 'unexpected'])
def test_outdated_runtime_is_replaced_and_rechecked(installation, version):
    run, home, bindir, payloads, *_ = installation
    (bindir / 'msb').symlink_to(payloads / 'msb')
    result, calls = run(TEST_MSB_VERSION=version)
    assert result.returncode == 0, result.stderr
    assert any(
        call[0] == 'curl' and call[-3:-1] == ['https://install.microsandbox.dev', '--output']
        for call in calls
    )
    assert (home / '.local/bin/msb').exists()


def test_shell_setup_failure_leaves_a_usable_install(installation):
    run, home, *_ = installation
    result, _ = run(TEST_SHELL_FAIL='1')
    assert result.returncode == 0, result.stderr
    assert 'Shell setup needs attention' in result.stdout
    assert str(home / '.local/bin/sbx') in result.stdout


@pytest.mark.parametrize('catalog_missing', [False, True])
def test_mac_without_homebrew_gets_git_from_apple(installation, catalog_missing):
    run, _, bindir, payloads, *_ = installation
    (bindir / 'git').unlink()
    for name in ('softwareupdate', 'xcode-select', 'touch', 'rm'):
        (bindir / name).unlink(missing_ok=True)
        (bindir / name).symlink_to(payloads / name)
    result, calls = run(TEST_OS='Darwin', TEST_NO_CLT='1' if catalog_missing else '')
    if catalog_missing:
        assert result.returncode != 0
        assert 'Apple did not offer Command Line Tools' in result.stderr
        assert not any(c[0] == 'curl' for c in calls)
    else:
        assert result.returncode == 0, result.stderr
        assert ['softwareupdate', '--install', 'Command Line Tools for Xcode-27.0'] in calls
        assert ['xcode-select', '--switch', '/Library/Developer/CommandLineTools'] in calls
    assert ['rm', '-f', '/tmp/.com.apple.dt.CommandLineTools.installondemand.in-progress'] in calls


@pytest.mark.parametrize('sudo_available', [True, False])
def test_nonroot_system_dependencies_use_sudo(installation, sudo_available):
    run, _, bindir, payloads, *_ = installation
    (bindir / 'git').unlink()
    if sudo_available:
        (bindir / 'sudo').symlink_to(payloads / 'sudo')
    result, calls = run(TEST_UID='1000')
    if sudo_available:
        assert result.returncode == 0, result.stderr
        assert ['sudo', 'apt-get', 'update'] in calls
        assert any(c[:3] == ['sudo', 'apt-get', 'install'] for c in calls)
    else:
        assert result.returncode != 0
        assert 'requires root or sudo' in result.stderr
        assert not any(c[0] == 'curl' for c in calls)


@pytest.mark.parametrize('relative', [False, True])
def test_existing_msb_home_is_reused_without_path_entry(installation, relative):
    run, home, bindir, payloads, checkout, temporary = installation
    runtime = temporary / 'runtime'
    (runtime / 'bin').mkdir(parents=True)
    shutil.copy(payloads / 'msb', runtime / 'bin/msb')
    (bindir / 'uv').symlink_to(payloads / 'uv')
    configured = os.path.relpath(runtime) if relative else str(runtime)
    result, calls = run('--source', str(checkout), MSB_HOME=configured)
    assert result.returncode == 0, result.stderr
    assert not any(c[0] == 'curl' for c in calls)
    assert (home / '.local/bin/msb').resolve() == runtime / 'bin/msb'
