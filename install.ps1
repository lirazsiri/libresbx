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

    function Enable-LibreSBXHypervisor {
        # Check from the user's session. Only the Windows utility needs elevation.
        try {
            $feature = Get-CimInstance Win32_OptionalFeature -Filter "Name='HypervisorPlatform'"
            if ($feature.InstallState -in 2, 3) {
                $tool = 'dism.exe'
                $arguments = '/Online', '/Enable-Feature', '/FeatureName:HypervisorPlatform', '/All', '/NoRestart', '/Quiet'
                $action = 'enable Windows Hypervisor Platform'
            } elseif ($feature.InstallState -eq 1 -and (Get-CimInstance Win32_ComputerSystem).HypervisorPresent -eq $false) {
                if (!(Get-CimInstance Win32_Processor | Where-Object VirtualizationFirmwareEnabled)) {
                    Write-Warning 'Enable CPU virtualization in the firmware settings, restart Windows and run sbx doctor.'
                    return $false
                }
                $tool = 'bcdedit.exe'
                $arguments = '/set', 'hypervisorlaunchtype', 'auto'
                $action = 'start the Windows hypervisor at boot'
            } else {
                return $true
            }
        } catch {
            Write-Warning "Could not query Windows features. Checking with sbx doctor instead. $_"
            return $true
        }

        $system = [Environment]::SystemDirectory
        $exe = Join-Path $system $tool
        $label = (Get-Item -LiteralPath $exe).VersionInfo.FileDescription
        Write-Host "LibreSBX needs administrator approval to $action."
        Write-Host "Windows will ask to run '$label' ($tool) from Microsoft Windows."
        Write-Host "  $exe $arguments"
        Write-Host 'Only this Windows utility runs elevated. Your computer will not restart automatically.'
        try {
            $process = Start-Process -FilePath $exe -WorkingDirectory $system -Verb RunAs `
                -ArgumentList $arguments -WindowStyle Hidden -Wait -PassThru -ErrorAction Stop
            if ($process.ExitCode -notin 0, 3010) {
                throw "$tool returned exit code $($process.ExitCode)."
            }
        } catch {
            Write-Warning "LibreSBX is installed but could not $action. Run the installer again to retry. $_"
            return $false
        }
        Write-Host 'LibreSBX is installed. Restart Windows, then run sbx doctor in regular PowerShell.'
        return $false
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
        # Select the wheel and its digest from the same immutable release.
        $releases = 'https://github.com/lirazsiri/libresbx/releases'
        $sums = Invoke-RestMethod "$releases/latest/download/SHA256SUMS"
        $pattern = '(?m)^([0-9a-f]{64})  (libresbx-(\d+\.\d+\.\d+)-py3-none-win_amd64\.whl)\r?$'
        if ($sums -notmatch $pattern) { throw 'No Windows wheel found in the latest release.' }
        $hash, $name, $version = $Matches[1], $Matches[2], $Matches[3]
        $temp = New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) "libresbx-$([guid]::NewGuid())")
        $wheel = Join-Path $temp.FullName $name
        try {
            Invoke-WebRequest -UseBasicParsing -Uri "$releases/download/v$version/$name" -OutFile $wheel
            if ((Get-FileHash -LiteralPath $wheel -Algorithm SHA256).Hash -ne $hash) {
                throw 'LibreSBX Windows wheel checksum mismatch.'
            }
            & $uv tool install --python 3.12 --no-build --upgrade $wheel
        } finally {
            if (Test-Path -LiteralPath $wheel) { Remove-Item -LiteralPath $wheel }
            Remove-Item -LiteralPath $temp.FullName
        }
    }
    if ($LASTEXITCODE) { throw 'LibreSBX installation failed.' }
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
    if (!(Enable-LibreSBXHypervisor)) { return }
    & "$bin\sbx.exe" doctor
    if ($LASTEXITCODE) {
        Write-Warning 'LibreSBX is installed. Review the checks above and run sbx doctor again.'
    } else {
        Write-Host 'LibreSBX is ready. Open your project directory and run sbx codex.'
    }
}
