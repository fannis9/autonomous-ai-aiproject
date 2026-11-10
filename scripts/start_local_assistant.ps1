[CmdletBinding()]
param(
    [string]$PythonPath = (Get-Command python -ErrorAction Stop).Source,
    [string]$LlamaServerPath = 'E:\dsh\local-llm\runtime\llama-server.exe',
    [string]$ModelPath = 'E:\dsh\local-llm\models\Qwen3-8B-Q4_K_M.gguf',
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$ModelHost = '127.0.0.1',
    [ValidateRange(1024,65535)][int]$ModelPort = 8080,
    [ValidateRange(1024,65535)][int]$DashboardPort = 8765,
    [ValidateRange(1,300)][int]$ReadyTimeoutSeconds = 45,
    [switch]$StartAutonomy,
    [switch]$CheckOnly
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Get-CanonicalPath([string]$Path) {
    return [System.IO.Path]::GetFullPath($Path)
}

function Start-HiddenHelper([string]$FilePath, [string[]]$Arguments, [string]$WorkingDirectory) {
    # Direct process creation avoids the shell association/elevation path. It
    # does not change Windows protections or request elevated privileges.
    $info = [System.Diagnostics.ProcessStartInfo]::new()
    $info.FileName = $FilePath
    $info.WorkingDirectory = $WorkingDirectory
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    if ($null -ne $info.PSObject.Properties['ArgumentList']) {
        foreach ($argument in $Arguments) { $info.ArgumentList.Add($argument) }
    } else {
        # .NET Framework / Windows PowerShell: quote using Windows argv rules.
        $quoted = foreach ($argument in $Arguments) {
            if ($argument -eq '') { '""' }
            elseif ($argument -notmatch '[\s"]') { $argument }
            else {
                $escaped = [regex]::Replace($argument, '(\\*)"', '$1$1\"')
                $escaped = [regex]::Replace($escaped, '(\\+)$', '$1$1')
                '"' + $escaped + '"'
            }
        }
        $info.Arguments = $quoted -join ' '
    }
    $process = [System.Diagnostics.Process]::Start($info)
    try { return $process.Id } finally { $process.Dispose() }
}

function Get-ListeningOwners([int]$Port) {
    $connections = @(Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue)
    $owners = @{}
    foreach ($connection in $connections) {
        $processId = [int]$connection.OwningProcess
        if (-not $owners.ContainsKey($processId)) {
            $owners[$processId] = [System.Collections.Generic.List[string]]::new()
        }
        $owners[$processId].Add([string]$connection.LocalAddress)
    }
    return $owners
}

function Get-ProcessMetadata([int]$ProcessId) {
    try {
        $process = Get-CimInstance Win32_Process -Filter "ProcessId=$ProcessId" -ErrorAction Stop
        if (-not $process) { return $null }
        $workingDirectory = $null
        try {
            $directory = Get-CimInstance Win32_ProcessWorkingDirectory -Filter "ProcessId=$ProcessId" -ErrorAction Stop
            if ($directory) { $workingDirectory = [string]$directory.WorkingDirectory }
        } catch { }
        return [pscustomobject]@{
            ProcessId = [int]$process.ProcessId
            Name = [string]$process.Name
            ExecutablePath = [string]$process.ExecutablePath
            CommandLine = [string]$process.CommandLine
            WorkingDirectory = $workingDirectory
        }
    } catch {
        return $null
    }
}

function Test-LoopbackEndpoint([int]$Port) {
    $client = [System.Net.Sockets.TcpClient]::new()
    try {
        $task = $client.ConnectAsync('127.0.0.1', $Port)
        if (-not $task.Wait(800)) { return $false }
        return $client.Connected
    } catch {
        return $false
    } finally {
        $client.Dispose()
    }
}

function Test-ModelReady([int]$Port) {
    try {
        $response = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 2 -UseBasicParsing
        return ($response.StatusCode -eq 200)
    } catch {
        return $false
    }
}

function Test-DashboardReady([int]$Port) {
    try {
        $response = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/" -TimeoutSec 2 -UseBasicParsing
        return ($response.StatusCode -eq 200)
    } catch {
        return $false
    }
}

function Get-PortAssessment([int]$Port, [string]$Role) {
    $owners = Get-ListeningOwners $Port
    if ($owners.Count -eq 0) {
        if (Test-LoopbackEndpoint $Port) {
            return [pscustomobject]@{ State='unknown_listener'; ProcessId=$null; Addresses=@() }
        }
        return [pscustomobject]@{ State='available'; ProcessId=$null; Addresses=@() }
    }
    if ($owners.Count -ne 1) {
        return [pscustomobject]@{ State='ambiguous_listener'; ProcessId=$null; Addresses=@() }
    }
    $id = [int]@($owners.Keys)[0]
    $metadata = Get-ProcessMetadata $id
    if (-not $metadata) {
        return [pscustomobject]@{ State='unverified_owner'; ProcessId=$id; Addresses=@($owners[$id]) }
    }
    $command = $metadata.CommandLine
    $isExpected = $false
    if ($Role -eq 'model') {
        $expectedExe = (Get-CanonicalPath $LlamaServerPath)
        $expectedModel = (Get-CanonicalPath $ModelPath)
        $isExpected = ((Get-CanonicalPath $metadata.ExecutablePath) -ieq $expectedExe) -and
            ($command -match '(?i)(^|\s)-m(\s|=)' ) -and ($command -like "*$expectedModel*") -and
            ($command -match "(?i)--host\s+$([regex]::Escape($ModelHost))") -and
            ($command -match "(?i)--port\s+$Port(?:\s|$)")
    } elseif ($Role -eq 'dashboard') {
        $isPython = ($metadata.Name -ieq 'python.exe') -and $metadata.ExecutablePath -and
            ($command -match '(?i)-m\s+autonomous_ai\s+dashboard') -and
            ($command -match "(?i)--port\s+$Port(?:\s|$)")
        $isExpected = $isPython
    } elseif ($Role -eq 'autonomy') {
        $isExpected = ($metadata.Name -ieq 'python.exe') -and
            ($command -match '(?i)-m\s+autonomous_ai\s+autonomy-run')
    }
    if (-not $isExpected) {
        return [pscustomobject]@{ State='conflict'; ProcessId=$id; Addresses=@($owners[$id]) }
    }
    $ready = if ($Role -eq 'model') { Test-ModelReady $Port }
        elseif ($Role -eq 'dashboard') { Test-DashboardReady $Port }
        else { $true }
    return [pscustomobject]@{
        State = if ($ready) { 'reusable' } else { 'expected_process_not_ready' }
        ProcessId = $id
        Addresses = @($owners[$id])
    }
}

function Get-AutonomyControlState {
    $python = (Get-CanonicalPath $PythonPath)
    $script = @'
import json
from autonomous_ai.config import Settings
from autonomous_ai.store import SQLiteStore
from autonomous_ai.autonomy import autonomy_status
s = Settings.from_env()
with SQLiteStore(s.database_path) as db:
    x = autonomy_status(db)
    print(json.dumps({"run": (x.get("run") or {}).get("status"), "control": (x.get("control") or {}).get("command")}))
'@
    $output = @($script | & $python - 2>$null)
    if ($LASTEXITCODE -ne 0 -or $output.Count -eq 0) { throw 'Unable to read autonomy state safely.' }
    $state = $output[-1] | ConvertFrom-Json -ErrorAction Stop
    return [pscustomobject]@{ Run=[string]$state.run; Control=[string]$state.control }
}

$result = [ordered]@{
    check_only = [bool]$CheckOnly
    model = $null
    dashboard = $null
    autonomy = 'not_requested'
    actions = [System.Collections.Generic.List[string]]::new()
}

try {
    $pythonResolved = Get-CanonicalPath $PythonPath
    $llamaResolved = Get-CanonicalPath $LlamaServerPath
    $modelResolved = Get-CanonicalPath $ModelPath
    $rootResolved = Get-CanonicalPath $ProjectRoot
    if (-not (Test-Path -LiteralPath $pythonResolved -PathType Leaf)) { throw 'Configured Python executable is unavailable.' }
    if (-not (Test-Path -LiteralPath $llamaResolved -PathType Leaf)) { throw 'Configured llama-server executable is unavailable.' }
    if (-not (Test-Path -LiteralPath $modelResolved -PathType Leaf)) { throw 'Configured model file is unavailable.' }
    if (-not (Test-Path -LiteralPath (Join-Path $rootResolved 'autonomous_ai\__main__.py') -PathType Leaf)) { throw 'Project root is invalid.' }
    if ($ModelPort -eq $DashboardPort) { throw 'Model and Dashboard ports must differ.' }
    if ($ModelHost -notin @('127.0.0.1', '::1')) { throw 'Model host must be a loopback address.' }

    $modelState = Get-PortAssessment $ModelPort 'model'
    $dashboardState = Get-PortAssessment $DashboardPort 'dashboard'
    $result.model = [ordered]@{ state=$modelState.State; port=$ModelPort; process_id=$modelState.ProcessId; addresses=$modelState.Addresses }
    $result.dashboard = [ordered]@{ state=$dashboardState.State; port=$DashboardPort; process_id=$dashboardState.ProcessId; addresses=$dashboardState.Addresses }

    if ($StartAutonomy) {
        $autonomyProcesses = @(Get-CimInstance Win32_Process -Filter "name='python.exe'" -ErrorAction Stop |
            Where-Object { $_.CommandLine -match '(?i)-m\s+autonomous_ai\s+autonomy-run' })
        if ($autonomyProcesses.Count -gt 1) { throw 'Multiple autonomy-run processes exist; refusing to start another.' }
        if ($autonomyProcesses.Count -eq 1) {
            $result.autonomy = 'reusable'
            $result.actions.Add('Reused matching autonomy-run process; no control command sent.')
        } else {
            $state = Get-AutonomyControlState
            if ($state.Run -in @('paused','stopped','faulted') -or $state.Control -in @('pause','stop')) {
                $result.autonomy = "not_started_$($state.Run)_$($state.Control)"
            } elseif ($state.Run -eq 'running') {
                throw 'Durable lifecycle reports running without a matching process; refusing duplicate start.'
            } else {
                $result.autonomy = 'would_start'
            }
        }
    }

    if ($modelState.State -in @('conflict','unverified_owner','ambiguous_listener','unknown_listener','expected_process_not_ready')) {
        throw "Model port assessment is $($modelState.State); refusing to launch or replace a model process."
    }
    if ($dashboardState.State -in @('conflict','unverified_owner','ambiguous_listener','unknown_listener','expected_process_not_ready')) {
        throw "Dashboard port assessment is $($dashboardState.State); refusing to launch or replace Dashboard."
    }
    if ($StartAutonomy -and $result.autonomy -like 'not_started_*') {
        throw "Autonomy is not running and durable control is $($result.autonomy); no resume was sent."
    }

    if ($CheckOnly) {
        $result.actions.Add('Inspection only; no process started and no files written.')
    } else {
        if ($modelState.State -eq 'available') {
            $modelArgs = @('-m', $modelResolved, '--host', $ModelHost, '--port', [string]$ModelPort,
                '-c', '8192', '-ngl', '99', '--flash-attn', 'on', '--reasoning', 'auto', '--log-disable')
            Start-HiddenHelper $llamaResolved $modelArgs (Split-Path -Parent $llamaResolved) | Out-Null
            $result.actions.Add('Started configured llama-server hidden.')
            $deadline = [DateTime]::UtcNow.AddSeconds($ReadyTimeoutSeconds)
            do {
                Start-Sleep -Milliseconds 500
                $modelState = Get-PortAssessment $ModelPort 'model'
                if ($modelState.State -eq 'conflict') { throw 'Model port became occupied by an unexpected process.' }
                if ($modelState.State -eq 'reusable') { break }
            } while ([DateTime]::UtcNow -lt $deadline)
            if ($modelState.State -ne 'reusable') { throw 'Model readiness timed out; no second model process was started.' }
        }
        if ($dashboardState.State -eq 'available') {
            $dashboardArgs = @('-m', 'autonomous_ai', 'dashboard', '--port', [string]$DashboardPort)
            Start-HiddenHelper $pythonResolved $dashboardArgs $rootResolved | Out-Null
            $result.actions.Add('Started Dashboard hidden on loopback.')
            $deadline = [DateTime]::UtcNow.AddSeconds($ReadyTimeoutSeconds)
            do {
                Start-Sleep -Milliseconds 500
                $dashboardState = Get-PortAssessment $DashboardPort 'dashboard'
                if ($dashboardState.State -eq 'conflict') { throw 'Dashboard port became occupied by an unexpected process.' }
                if ($dashboardState.State -eq 'reusable') { break }
            } while ([DateTime]::UtcNow -lt $deadline)
            if ($dashboardState.State -ne 'reusable') { throw 'Dashboard readiness timed out; no second process was started.' }
        }
        if ($StartAutonomy -and $result.autonomy -eq 'would_start') {
            $autonomyArgs = @('-m', 'autonomous_ai', 'autonomy-run')
            Start-HiddenHelper $pythonResolved $autonomyArgs $rootResolved | Out-Null
            $result.autonomy = 'started_hidden'
            $result.actions.Add('Started autonomy-run hidden without sending resume.')
        }
    }
    $result.model.state = $modelState.State
    $result.model.process_id = $modelState.ProcessId
    $result.dashboard.state = $dashboardState.State
    $result.dashboard.process_id = $dashboardState.ProcessId
    $result | ConvertTo-Json -Depth 6
    exit 0
} catch {
    $result | ConvertTo-Json -Depth 6
    [Console]::Error.WriteLine("Launcher failed safely: $($_.Exception.Message)")
    exit 1
}
