# Install LibreSBX for the current Windows user. Run from regular PowerShell.
# Use .\install.ps1 -Source . to install a local checkout.
param([string]$Source, [switch]$NoModifyPath)

# Keep helpers and preferences local when invoked with Invoke-Expression.
& {
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'

    function Install-LibreSBXGit {
        Write-Host 'Installing a private copy of Git for Windows (MinGit)...'
        $release = Invoke-RestMethod 'https://api.github.com/repos/git-for-windows/git/releases/latest'
        $asset = @($release.assets | Where-Object { $_.name -match '^MinGit-[0-9.]+-64-bit\.zip$' })
        if ($asset.Count -ne 1 -or $asset[0].digest -notmatch '^sha256:[a-f0-9]{64}$') {
            throw 'Could not identify a verified MinGit release. Install Git for Windows and retry.'
        }
        $destination = Join-Path $env:LOCALAPPDATA 'LibreSBX\MinGit'
        $archive = [IO.Path]::GetTempFileName()
        try {
            Invoke-WebRequest -UseBasicParsing -Uri $asset[0].browser_download_url -OutFile $archive
            $hash = (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash
            if ("sha256:$hash" -ne $asset[0].digest) { throw 'MinGit download checksum mismatch.' }
            Add-Type -AssemblyName System.IO.Compression.FileSystem
            [IO.Compression.ZipFile]::ExtractToDirectory($archive, $destination)
        } finally {
            Remove-Item -LiteralPath $archive
        }
    }

    if ($env:OS -ne 'Windows_NT' -or $env:PROCESSOR_ARCHITECTURE -ne 'AMD64') {
        throw 'LibreSBX requires x64 Windows and 64-bit PowerShell.'
    }
    if ($Source) {
        $Source = (Resolve-Path -LiteralPath $Source).ProviderPath
        if (!(Test-Path -LiteralPath "$Source\pyproject.toml" -PathType Leaf) -or
            !(Test-Path -LiteralPath "$Source\src\libresbx" -PathType Container)) {
            throw 'Use -Source with a LibreSBX checkout.'
        }
    }

    $uv = (Get-Command uv.exe -CommandType Application -ErrorAction SilentlyContinue).Source
    if (!$uv) {
        $bin = if ($env:UV_TOOL_BIN_DIR) { $env:UV_TOOL_BIN_DIR } else { "$env:USERPROFILE\.local\bin" }
        $uv = Join-Path $bin 'uv.exe'
        if (!(Test-Path -LiteralPath $uv -PathType Leaf)) {
            Write-Host 'Installing uv for this user...'
            $savedDir = $env:UV_INSTALL_DIR
            $savedPathOption = $env:UV_NO_MODIFY_PATH
            try {
                $env:UV_INSTALL_DIR = $bin
                $env:UV_NO_MODIFY_PATH = '1'
                & ([scriptblock]::Create((Invoke-RestMethod 'https://astral.sh/uv/install.ps1')))
            } finally {
                $env:UV_INSTALL_DIR = $savedDir
                $env:UV_NO_MODIFY_PATH = $savedPathOption
            }
        }
    }

    Write-Host 'Installing LibreSBX, Python and Microsandbox...'
    if ($Source) {
        & $uv tool install --python 3.12 --reinstall-package libresbx $Source
    } else {
        # Older source releases predate Windows support.
        & $uv tool install --python 3.12 --no-build --upgrade libresbx
    }
    if ($LASTEXITCODE) { throw 'LibreSBX installation failed. Use -Source for an unreleased checkout.' }
    $tools = & $uv tool dir
    if ($LASTEXITCODE) { throw 'Could not locate the uv tool directory.' }
    # Match install.sh. Only standalone installations own sbx update.
    New-Item -Path "$tools\libresbx\.libresbx-standalone" -ItemType File -Force | Out-Null
    $bin = & $uv tool dir --bin
    if ($LASTEXITCODE) { throw 'Could not locate the uv executable directory.' }
    if (!$NoModifyPath) {
        & $uv tool update-shell
        if ($LASTEXITCODE) { throw "Add $bin to your user PATH to use sbx in new terminals." }
    }
    if (($env:Path -split ';')[0] -ne $bin) { $env:Path = "$bin;$env:Path" }

    # Share the runtime's Git discovery, including installations outside PATH.
    $python = Join-Path $tools 'libresbx\Scripts\python.exe'
    $probe = 'from libresbx.windows_host import find_git; print(find_git() or str())'
    $git = & $python -I -c $probe
    if ($LASTEXITCODE) { throw 'Could not check for Git.' }
    if (!$git) {
        Install-LibreSBXGit
        $git = & $python -I -c $probe
        if (!$git) { throw 'Git for Windows was not found after installing MinGit.' }
    }
    & $git --version
    if ($LASTEXITCODE) { throw "Git failed to run at $git." }
    & "$bin\sbx.exe" doctor
    if ($LASTEXITCODE) {
        Write-Warning 'LibreSBX is installed. Review the checks above. If Windows Hypervisor Platform is disabled, ask an administrator to enable it and restart Windows. Then run sbx doctor again in regular PowerShell.'
    } else {
        Write-Host 'LibreSBX is ready. Open your project directory and run sbx codex.'
    }
}
