<#
.SYNOPSIS
  Installs manga-lens on Windows: Python environment, models, and the bridge that lets the extension start the engine.

.DESCRIPTION
  Run it from a clone of the repository. It asks where to keep the models and which translators to download,
  then:
    1. creates engine\.venv (with uv if it is installed, otherwise with Python 3.11 or newer);
    2. installs PyTorch (CUDA build when an NVIDIA GPU is present) and the engine;
    3. downloads the models, verified with SHA-256 (asks before downloading);
    4. registers the native messaging host for Chrome and Edge (current user only, no administrator rights);
    5. checks the installation.
  Folders outside your user profile (the clone, the data and the models folder) are made private to your account,
  SYSTEM and Administrators: on other drives Windows lets every local user change files by default, and another account
  could then put code in the engine that runs as you. Pass -KeepPermissions to leave them as they are.
  Running it again repairs or updates the installation; files already in place are not downloaded again.
  Finally, load the extension once: chrome://extensions > Developer mode > Load unpacked > extension\src.

.PARAMETER ModelsDir
  Folder for the models (about 4 GB for the fast translator, 9 GB with both). Asked when not given.

.PARAMETER Translators
  fast (Index-Translate 2B), quality (Gemma 4 E4B) or both. Asked when not given.

.PARAMETER DataDir
  Folder for the cache, logs, settings and token. Default: %USERPROFILE%\.manga-lens.

.PARAMETER KeepPermissions
  Do not change the permissions of the folders.

.PARAMETER Yes
  Do not ask: use the defaults for what was not given and download without confirmation.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\install.ps1

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\install.ps1 -ModelsDir D:\models -Translators both -Yes
#>
param(
    [string]$ModelsDir,
    [ValidateSet('', 'fast', 'quality', 'both')]
    [string]$Translators = '',
    [string]$DataDir,
    [switch]$KeepPermissions,
    [switch]$Yes
)

$ErrorActionPreference = 'Stop'
$TorchIndexCuda = 'https://download.pytorch.org/whl/cu130'
$TorchIndexCpu = 'https://download.pytorch.org/whl/cpu'

# ---------------------------------------------------------------- helpers (pure ones are tested in install.Tests.ps1)
function Get-ProfileList([string]$Choice) {
    switch ($Choice) {
        'fast' { return @('fast') }
        'quality' { return @('quality') }
        'both' { return @('fast', 'quality') }
        default { throw "Unknown translator choice: '$Choice' (use fast, quality or both)" }
    }
}

function Test-PythonVersionText([string]$Text) {
    # "Python 3.12.4" -> $true when 3.11 or newer
    if ($Text -notmatch 'Python (\d+)\.(\d+)') { return $false }
    $major = [int]$Matches[1]; $minor = [int]$Matches[2]
    return ($major -gt 3) -or ($major -eq 3 -and $minor -ge 11)
}

function Get-TorchIndex([bool]$HasNvidia) {
    if ($HasNvidia) { return $TorchIndexCuda } else { return $TorchIndexCpu }
}

function Test-SafePath([string]$Path) {
    # The native host launcher is a .cmd file: these characters would break it.
    return -not ($Path -match '["%''\r\n]')
}

function Read-Choice([string]$Prompt, [string]$Default, [bool]$NoPrompt) {
    if ($NoPrompt) { return $Default }
    $answer = Read-Host "$Prompt [$Default]"
    if ([string]::IsNullOrWhiteSpace($answer)) { return $Default }
    return $answer.Trim()
}

function Invoke-Checked([string]$Exe, [string[]]$Arguments) {
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Failed ($LASTEXITCODE): $Exe $($Arguments -join ' ')" }
}

function Find-Python {
    $candidates = @()
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($v in '3.13', '3.12', '3.11') { $candidates += , @('py', "-$v") }
    }
    if (Get-Command python -ErrorAction SilentlyContinue) { $candidates += , @('python') }
    foreach ($c in $candidates) {
        $exe = $c[0]; $rest = @($c | Select-Object -Skip 1)
        try { $text = & $exe @rest --version 2>&1 | Out-String } catch { continue }
        if ($LASTEXITCODE -eq 0 -and (Test-PythonVersionText $text)) { return , $c }
    }
    return $null
}

function Save-UserVariable([string]$Name, [string]$Value) {
    [Environment]::SetEnvironmentVariable($Name, $Value, 'User')
    Set-Item -Path "env:$Name" -Value $Value
}

# ---------------------------------------------------------------- main
function Test-NeedsPrivateAcl([string]$Path, [string]$UserProfile) {
    # Folders inside the user profile are private already; elsewhere (D:\, C:\tools) inherited rights let others write.
    $full = [IO.Path]::GetFullPath($Path).TrimEnd('\') + '\'
    $userHome = [IO.Path]::GetFullPath($UserProfile).TrimEnd('\') + '\'
    return -not $full.StartsWith($userHome, [StringComparison]::OrdinalIgnoreCase)
}

function Get-PrivateAclArgumentList([string]$Path, [string]$UserSid) {
    # Well-known SIDs, so it works in every Windows language: S-1-5-18 SYSTEM, S-1-5-32-544 Administrators.
    return @($Path, '/inheritance:r', '/grant:r', "*${UserSid}:(OI)(CI)F", '*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F', '/T', '/C', '/Q')
}

function Protect-Folder {
    [Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidUsingWriteHost', '', Justification = 'interactive installer')]
    param([string]$Path)
    if (-not (Test-NeedsPrivateAcl $Path $env:USERPROFILE)) { return }
    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    Write-Host "Making $Path private to your account"
    & icacls.exe @(Get-PrivateAclArgumentList $Path $sid) | Out-Null
    if ($LASTEXITCODE -ne 0) { Write-Warning "Could not change the permissions of $Path (icacls exit code $LASTEXITCODE)." }
}

function Invoke-Installation {
    [Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidUsingWriteHost', '', Justification = 'interactive installer')]
    param([string]$ModelsDir, [string]$Translators, [string]$DataDir, [bool]$KeepPermissions, [bool]$Yes)
    $repo = Split-Path -Parent $PSScriptRoot
    $engine = Join-Path $repo 'engine'
    $venv = Join-Path $engine '.venv'
    $python = Join-Path $venv 'Scripts\python.exe'
    $manifest = Join-Path $repo 'extension\src\manifest.json'
    if (-not (Test-Path (Join-Path $engine 'pyproject.toml'))) { throw "Run this script from a clone of manga-lens (engine\pyproject.toml not found)." }

    Write-Host "manga-lens installer" -ForegroundColor Cyan

    # -- folders
    if ($DataDir) {
        if (-not (Test-SafePath $DataDir)) { throw "The data folder may not contain quotes or %." }
        New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
        Save-UserVariable 'MANGA_LENS_HOME' (Resolve-Path $DataDir).Path
    }
    $dataHome = if ($env:MANGA_LENS_HOME) { $env:MANGA_LENS_HOME } else { Join-Path $env:USERPROFILE '.manga-lens' }
    if (-not $ModelsDir) {
        $default = if ($env:MANGA_LENS_MODELS) { $env:MANGA_LENS_MODELS } else { Join-Path $dataHome 'models' }
        $ModelsDir = Read-Choice 'Folder for the models' $default $Yes
    }
    if (-not (Test-SafePath $ModelsDir)) { throw "The models folder may not contain quotes or %." }
    New-Item -ItemType Directory -Force -Path $ModelsDir | Out-Null
    $ModelsDir = (Resolve-Path $ModelsDir).Path
    Save-UserVariable 'MANGA_LENS_MODELS' $ModelsDir
    if (-not $Translators) {
        Write-Host "Translators: fast = Index-Translate 2B (2.5 s per page); quality = Gemma 4 E4B (6.5 s per page, better translations)."
        $Translators = Read-Choice 'Which ones to download: fast, quality or both' 'both' $Yes
    }
    $profiles = Get-ProfileList $Translators
    if (-not $KeepPermissions) {
        New-Item -ItemType Directory -Force -Path $dataHome | Out-Null
        foreach ($folder in @($repo, $dataHome, $ModelsDir) | Select-Object -Unique) { Protect-Folder $folder }
    }

    # -- Python environment
    $hasNvidia = [bool](Get-Command nvidia-smi -ErrorAction SilentlyContinue)
    if (-not $hasNvidia) { Write-Warning "No NVIDIA GPU found: translation will run on the processor and be very slow." }
    $uv = Get-Command uv -ErrorAction SilentlyContinue
    if (-not (Test-Path $python)) {
        Write-Host "Creating $venv"
        if ($uv) { Invoke-Checked $uv.Source @('venv', '--python', '3.11', $venv) }
        else {
            $py = Find-Python
            if (-not $py) { throw "Python 3.11 or newer is needed: install it from https://www.python.org/downloads/ and run this script again." }
            $exe = $py[0]; $rest = @($py | Select-Object -Skip 1)
            Invoke-Checked $exe ($rest + @('-m', 'venv', $venv))
        }
    }
    $torchIndex = Get-TorchIndex $hasNvidia
    Write-Host "Installing PyTorch and the engine (several GB the first time)"
    if ($uv) {
        Invoke-Checked $uv.Source @('pip', 'install', '--python', $python, 'torch', 'torchvision', '--index-url', $torchIndex)
        Invoke-Checked $uv.Source @('pip', 'install', '--python', $python, '-e', "$engine[models]")
    }
    else {
        Invoke-Checked $python @('-m', 'pip', 'install', '--upgrade', 'pip')
        Invoke-Checked $python @('-m', 'pip', 'install', 'torch', 'torchvision', '--index-url', $torchIndex)
        Invoke-Checked $python @('-m', 'pip', 'install', '-e', "$engine[models]")
    }

    # -- models, bridge, check
    $setup = @('-m', 'manga_lens', 'setup')
    foreach ($p in $profiles) { $setup += @('--profile', $p) }
    if ($Yes) { $setup += '--yes' }
    Invoke-Checked $python $setup
    Invoke-Checked $python @('-m', 'manga_lens', 'install-host', '--manifest', $manifest)
    & $python -m manga_lens doctor
    if ($LASTEXITCODE -ne 0) { Write-Warning "The check found problems (see above)." }

    Write-Host ""
    Write-Host "Done. Last step, only once:" -ForegroundColor Green
    Write-Host "  1. Open chrome://extensions and turn on Developer mode."
    Write-Host "  2. Load unpacked: $(Join-Path $repo 'extension\src')"
    Write-Host "  3. In the manga-lens popup, choose the translator and press Start engine."
}

if ($MyInvocation.InvocationName -ne '.') {
    Invoke-Installation -ModelsDir $ModelsDir -Translators $Translators -DataDir $DataDir -KeepPermissions $KeepPermissions.IsPresent -Yes $Yes.IsPresent
}
