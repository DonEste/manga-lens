<#
.SYNOPSIS
  Starts the manga-lens server for the unpacked browser extension.

.DESCRIPTION
  Uses the virtual environment in engine\.venv and writes extension\src\local.json (port and token) so the extension
  finds the server. It creates no environment and installs nothing: run install.ps1 once first.
  Stop it with Ctrl+C; that also stops llama-server.

.PARAMETER Port
  Port to listen on (default 8777).

.PARAMETER Translator
  Translator preset: fast or quality (default: the [translator] table of the config).

.PARAMETER FakeEngine
  Run the test engine (draws a frame, no models needed).
#>
param(
    [int]$Port = 8777,
    [ValidateSet('', 'fast', 'quality')]
    [string]$Translator = '',
    [switch]$FakeEngine
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repo 'engine\.venv\Scripts\python.exe'
if (-not (Test-Path $python)) {
    Write-Error "engine\.venv not found. Create it first (see README.md, 'Install')."
    exit 1
}

$serveArgs = @('-m', 'manga_lens', 'serve', '--port', $Port, '--extension-dir', (Join-Path $repo 'extension\src'))
if ($Translator) { $serveArgs += @('--profile', $Translator) }
if ($FakeEngine) { $serveArgs += '--fake-engine' }

& $python @serveArgs
exit $LASTEXITCODE
