param([Parameter(Mandatory = $true)][string] $ProjectRoot)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$sourcePath = Join-Path $ProjectRoot 'scripts\m13d_windows_logon_acceptance.ps1'
$tokens = $null
$parseErrors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($sourcePath, [ref]$tokens, [ref]$parseErrors)
if ($parseErrors.Count) { throw 'Production orchestrator did not parse.' }
$functionNames = @('Assert-Contained', 'Get-ControllerOutputLength', 'Read-ControllerOutputTail',
    'Write-ControllerCallRecord', 'Invoke-Controller')
foreach ($name in $functionNames) {
    $functionAst = $ast.Find({ param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name }, $true)
    if (-not $functionAst) { throw "Missing production controller runner function: $name" }
    . ([scriptblock]::Create($functionAst.Extent.Text))
}

$script:Python = 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'
$script:ControllerModuleName = 'tests.fixtures.m13d_controller_hang_helper'
$script:AcceptanceId = 'b1b2f170-0000-4000-8000-000000000001'
$script:EvidenceRoot = Join-Path $ProjectRoot ('work\m13d-logon-acceptance\' + [guid]::NewGuid().ToString('D'))
$script:ControllerTimeoutsMs = @{ status = 3000; snapshot = 3000; stop = 5000 }
$script:ControllerMaximumOutputBytes = 262144
$script:ControllerTailBytes = 8192
$script:ControllerCallIndex = 0
if (Test-Path -LiteralPath $script:EvidenceRoot) { throw 'Generated timeout-test evidence path already exists.' }
New-Item -ItemType Directory -Path $script:EvidenceRoot | Out-Null

try {
    $watch = [Diagnostics.Stopwatch]::StartNew()
    $timedOut = $false
    $timeoutError = $null
    try { Invoke-Controller -Action snapshot -TimeoutMilliseconds 700 | Out-Null }
    catch { $timeoutError = $_.Exception.Message; $timedOut = $timeoutError.Contains('exceeded 700ms') }
    $watch.Stop()
    if (-not $timedOut -or $watch.Elapsed.TotalSeconds -ge 5) {
        throw "Hanging controller did not meet the bounded timeout/reap window (timedOut=$timedOut, elapsed=$($watch.Elapsed.TotalSeconds), error=$timeoutError)."
    }

    $status = Invoke-Controller -Action status -TimeoutMilliseconds 3000
    if ($status.action -ne 'status' -or $status.acceptance_id -ne $script:AcceptanceId) {
        throw 'Controller runner did not continue successfully after timeout cleanup.'
    }

    $invalidJsonRejected = $false
    try { Invoke-Controller -Action stop -TimeoutMilliseconds 3000 | Out-Null }
    catch { $invalidJsonRejected = $_.Exception.Message.Contains('invalid JSON') }
    if (-not $invalidJsonRejected) { throw 'Controller runner accepted malformed JSON.' }

    $script:AcceptanceId = 'b1b2f170-0000-4000-8000-000000000002'
    $oversizedRejected = $false
    try { Invoke-Controller -Action status -TimeoutMilliseconds 3000 | Out-Null }
    catch { $oversizedRejected = $_.Exception.Message.Contains('output exceeded its fixed byte limit') }
    if (-not $oversizedRejected) { throw 'Controller runner accepted oversized JSON.' }

    $records = @(Get-Content -LiteralPath (Join-Path $script:EvidenceRoot 'controller-call-records.jsonl') |
        ForEach-Object { ConvertFrom-Json -InputObject $_ })
    if ($records.Count -ne 4 -or $records[0].termination -ne 'timeout_kill' -or
        -not $records[0].reaped -or $records[0].exit_code -eq 0 -or
        $records[1].exit_code -ne 0 -or $records[1].termination -ne 'completed' -or
        $records[2].exit_code -ne 0 -or $records[2].error -notlike '*invalid JSON*' -or
        $records[3].termination -ne 'output_limit' -or $records[3].error -notlike '*output exceeded*') {
        throw 'Controller call records did not preserve timeout, exit, and parse outcomes.'
    }
    'bounded controller runner fixture passed'
} finally {
    Remove-Item -LiteralPath $script:EvidenceRoot -Recurse -Force -ErrorAction SilentlyContinue
}
