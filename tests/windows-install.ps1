# Run in a fresh PowerShell process after building the wheel on a Windows runner.
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
$scratch = Join-Path $env:RUNNER_TEMP "libresbx-$([guid]::NewGuid())"
$before = [Environment]::GetEnvironmentVariable('Path', 'User')
$env:UV_TOOL_DIR = "$scratch\user tools"
$env:UV_TOOL_BIN_DIR = "$scratch\user bin"
$env:UV_PYTHON_INSTALL_DIR = "$scratch\python"
$env:UV_PYTHON_PREFERENCE = 'only-managed'
$env:XDG_CONFIG_HOME = "$scratch\config"
$env:MSB_HOME = "$scratch\msb"
$env:Path = "$env:SystemRoot\System32;$env:SystemRoot;$PSHOME"

# Use the exact release wheel, even when this version is not on PyPI.
$env:UV_FIND_LINKS = "$scratch\packages"
New-Item -ItemType Directory -Path $env:UV_FIND_LINKS | Out-Null
Copy-Item "$root\dist\*-win_amd64.whl" -Destination $env:UV_FIND_LINKS
& "$root\build\smoke\Scripts\python.exe" -m pip download --require-hashes --only-binary=:all: -r "$root\distribution\runtime.txt" -d $env:UV_FIND_LINKS
if ($LASTEXITCODE) { throw 'Could not stage the locked dependencies' }
$env:UV_NO_INDEX = '1'
& "$root\install.ps1" -NoModifyPath
foreach ($name in 'uv.exe', 'sbx.exe', 'libresbx.exe') {
    if ((Get-Command $name).Source -ne "$env:UV_TOOL_BIN_DIR\$name") {
        throw "Unexpected command location for $name"
    }
}
if (Get-Command git.exe -ErrorAction SilentlyContinue) { throw 'Unexpected Git on PATH' }
$uvHash = (Get-FileHash "$env:UV_TOOL_BIN_DIR\uv.exe").Hash
$env:UV_FIND_LINKS = $null
$env:UV_NO_INDEX = $null
& "$root\install.ps1" -Source $root -NoModifyPath
if ((Get-FileHash "$env:UV_TOOL_BIN_DIR\uv.exe").Hash -ne $uvHash) { throw 'Replaced uv' }
if ($before -ne [Environment]::GetEnvironmentVariable('Path', 'User')) { throw 'Changed user PATH' }

# Hosted runners need no hypervisor to check the installation.
Set-Location $scratch
sbx --dry-run . /bin/true
if ($LASTEXITCODE) { throw 'Could not preview a launch' }
libresbx --help
if ($LASTEXITCODE) { throw 'Could not run libresbx' }
