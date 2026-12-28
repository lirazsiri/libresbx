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
# Run the complete installer without changing the hosted runner's boot settings.
function Test-WindowsSetup {
    param([int]$State, [bool]$Running, [string]$Expected, [switch]$Cancel, [switch]$FromSource, [switch]$Corrupt)
    $requests = [Collections.Generic.List[string]]::new()
    $built = Get-Item "$root\dist\*-win_amd64.whl"
    $version = $built.Name.Split('-')[1]
    $base = 'https://github.com/lirazsiri/libresbx/releases'
    function Invoke-RestMethod($Uri) {
        if ($Uri -eq "$base/latest/download/SHA256SUMS") {
            return "$((Get-FileHash $built.FullName).Hash.ToLowerInvariant())  $($built.Name)"
        }
        Microsoft.PowerShell.Utility\Invoke-RestMethod $Uri
    }
    function Invoke-WebRequest {
        param([switch]$UseBasicParsing, $Uri, $OutFile)
        if ($Uri -eq "$base/download/v$version/$($built.Name)") {
            Copy-Item -LiteralPath $built.FullName -Destination $OutFile
            if ($Corrupt) { Add-Content -LiteralPath $OutFile -Value 'changed' }
            return
        }
        Microsoft.PowerShell.Utility\Invoke-WebRequest @PSBoundParameters
    }
    function Get-CimInstance($ClassName, $Filter) {
        switch ($ClassName) {
            'Win32_OptionalFeature' {
                if ($Filter -ne "Name='HypervisorPlatform'") { throw 'Wrong feature' }
                @{ InstallState = $State }
            }
            'Win32_ComputerSystem' { @{ HypervisorPresent = $Running } }
            'Win32_Processor' { [pscustomobject]@{ VirtualizationFirmwareEnabled = $true } }
            default { throw "Unexpected query for $ClassName" }
        }
    }
    function Start-Process {
        param($FilePath, $WorkingDirectory, $Verb, $ArgumentList, $WindowStyle,
              [switch]$Wait, [switch]$PassThru, $ErrorAction)
        $requests.Add("$FilePath $ArgumentList")
        if ($Verb -ne 'RunAs' -or $WorkingDirectory -ne [Environment]::SystemDirectory -or !$Wait -or !$PassThru) {
            $requests.Add('Incorrect elevation parameters')
        }
        if ($Cancel) { throw 'User cancelled the elevation prompt' }
        @{ ExitCode = 3010 }
    }

    $options = @{ NoModifyPath = $true }
    if ($FromSource) { $options.Source = $root }
    $messages = & "$root\install.ps1" @options 3>&1 6>&1 | Out-String
    Write-Host $messages
    if (!$Expected) {
        if ($requests.Count) { throw 'Unexpected elevation on a ready system' }
        return
    }
    if ($requests.Count -ne 1 -or $requests[0] -ne "$([Environment]::SystemDirectory)\$Expected") {
        throw "Unexpected setup request $requests"
    }
    if ($messages -notmatch 'Microsoft Windows' -or $messages -notmatch 'LibreSBX needs administrator approval') {
        throw 'Missing explanation of the Windows prompt'
    }
    if ($Cancel) {
        if ($messages -notmatch 'Run the installer again to retry') { throw 'Missing cancellation message' }
    } elseif ($messages -notmatch 'Restart Windows') {
        throw 'Missing restart instructions'
    }
}

$enable = 'dism.exe /Online /Enable-Feature /FeatureName:HypervisorPlatform /All /NoRestart /Quiet'
Test-WindowsSetup -State 2 -Running $false -Expected $enable
try {
    Test-WindowsSetup -State 1 -Running $true -Corrupt
    throw 'The installer accepted a corrupt wheel'
} catch {
    if ($_.Exception.Message -ne 'LibreSBX Windows wheel checksum mismatch.') { throw }
}
Test-WindowsSetup -State 2 -Running $true -Expected $enable -Cancel
Test-WindowsSetup -State 1 -Running $false -Expected 'bcdedit.exe /set hypervisorlaunchtype auto'
foreach ($name in 'uv.exe', 'sbx.exe', 'libresbx.exe') {
    if ((Get-Command $name).Source -ne "$env:UV_TOOL_BIN_DIR\$name") {
        throw "Unexpected command location for $name"
    }
}
if (Get-Command git.exe -ErrorAction SilentlyContinue) { throw 'Unexpected Git on PATH' }
$uvHash = (Get-FileHash "$env:UV_TOOL_BIN_DIR\uv.exe").Hash
$env:UV_FIND_LINKS = $null
$env:UV_NO_INDEX = $null
Test-WindowsSetup -State 1 -Running $true -FromSource
if ((Get-FileHash "$env:UV_TOOL_BIN_DIR\uv.exe").Hash -ne $uvHash) { throw 'Replaced uv' }
if ($before -ne [Environment]::GetEnvironmentVariable('Path', 'User')) { throw 'Changed user PATH' }

# Hosted runners need no hypervisor to check the installation.
Set-Location $scratch
sbx --dry-run . /bin/true
if ($LASTEXITCODE) { throw 'Could not preview a launch' }
libresbx --help
if ($LASTEXITCODE) { throw 'Could not run libresbx' }
