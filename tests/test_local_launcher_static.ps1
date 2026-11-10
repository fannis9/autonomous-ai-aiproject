$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$scriptPath = Join-Path $root 'scripts\start_local_assistant.ps1'
$tokens = $null
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($scriptPath, [ref]$tokens, [ref]$errors)
if ($errors.Count -gt 0) { throw "Launcher PowerShell parse failed: $($errors[0].Message)" }

$source = Get-Content -LiteralPath $scriptPath -Raw
$required = @(
    'CheckOnly',
    "'127.0.0.1'",
    'StartAutonomy',
    'Test-ModelReady',
    'Test-DashboardReady',
    'Start-HiddenHelper',
    'UseShellExecute = $false',
    'CreateNoWindow = $true',
    'not_started_'
)
foreach ($token in $required) {
    if (-not $source.Contains($token)) { throw "Launcher contract token missing: $token" }
}

if ($source -match '(?i)Stop-Process|taskkill|Register-ScheduledTask|New-Service|Set-NetFirewall') {
    throw 'Launcher contains a forbidden process/system mutation command.'
}
if ($source -match '(?i)autonomy-resume') { throw 'Launcher must not issue autonomy-resume.' }
'Local launcher AST and static contract checks: OK'
