[CmdletBinding()]
param(
    [Parameter(Mandatory = $false)]
    [string] $AcceptanceId = ([guid]::NewGuid().ToString('D'))
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$ExpectedUser = 'DESKTOP-KPNC6JO\Cypress'
$ExpectedSid = ([Security.Principal.NTAccount] $ExpectedUser).Translate(
    [Security.Principal.SecurityIdentifier]).Value
$Python = 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'
$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$TaskPrefix = 'M13d-Synthetic-B1-'
$TaskName = $TaskPrefix + $AcceptanceId
$Description = 'M13d synthetic B1 UUID=' + $AcceptanceId
$TaskArguments = '-m autonomous_ai autonomy-run --synthetic-acceptance-id ' + $AcceptanceId + ' --synthetic-acceptance-phase deployment'
$ControllerModuleName = 'scripts.m13d_windows_logon_controller'
$ControllerTimeoutsMs = @{ status = 3000; snapshot = 3000; stop = 5000 }
$ControllerMaximumOutputBytes = 262144
$ControllerTailBytes = 8192
$ControllerCallIndex = 0
$EvidenceBase = Join-Path $ProjectRoot 'work\m13d-logon-acceptance'
$EvidenceRoot = Join-Path $EvidenceBase $AcceptanceId
$SyntheticBase = Join-Path ([IO.Path]::GetTempPath()) 'autonomous-ai-synthetic-acceptance'
$SyntheticRoot = Join-Path $SyntheticBase $AcceptanceId
$ManifestPath = Join-Path $EvidenceRoot 'manifest.json'
$TaskCreated = $false
$TaskRemoved = $false
$StartedPid = $null
$StartedRunId = $null
$Phase = 'preflight'

function Assert-CanonicalUuid([string] $Value) {
    $parsed = [guid]::Empty
    if (-not [guid]::TryParseExact($Value, 'D', [ref] $parsed) -or
        $parsed.ToString('D') -cne $Value) {
        throw 'AcceptanceId must be a lowercase canonical UUID.'
    }
}

function Test-ExpectedUserId([string] $Value) {
    return ($Value -ieq $ExpectedUser -or $Value -ceq $ExpectedSid)
}

function Assert-Contained([string] $Base, [string] $Candidate) {
    $basePath = [IO.Path]::GetFullPath($Base).TrimEnd('\') + '\'
    $candidatePath = [IO.Path]::GetFullPath($Candidate)
    if (-not $candidatePath.StartsWith($basePath, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Evidence path escapes its fixed UUID evidence directory.'
    }
}

function Assert-NoReparsePoints([string] $Candidate) {
    $current = [IO.Path]::GetFullPath($Candidate)
    while ($current -and $current.StartsWith($ProjectRoot, [StringComparison]::OrdinalIgnoreCase)) {
        if (Test-Path -LiteralPath $current) {
            $item = Get-Item -LiteralPath $current -Force
            if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
                throw 'Evidence path contains a reparse point.'
            }
        }
        if ($current -ieq $ProjectRoot) { break }
        $current = Split-Path -Parent $current
    }
}

function Save-Json([string] $Path, $Value) {
    Assert-Contained $EvidenceRoot $Path
    $json = ConvertTo-Json -InputObject $Value -Depth 20
    [IO.File]::WriteAllText($Path, $json, [Text.UTF8Encoding]::new($false))
}

function Get-TaskInventory {
    @(Get-ScheduledTask | ForEach-Object {
        [ordered]@{ TaskName = $_.TaskName; TaskPath = $_.TaskPath; State = [string]$_.State }
    } | Sort-Object TaskPath, TaskName)
}

function Get-TaskXml([string] $Name) {
    $task = Get-ScheduledTask -TaskName $Name -ErrorAction Stop
    [xml]$xml = Export-ScheduledTask -TaskName $Name -ErrorAction Stop
    return @{ Task = $task; Xml = $xml }
}

function Test-OwnedTask([string] $Name) {
    if (-not (Test-Path -LiteralPath $ManifestPath -PathType Leaf)) { return $false }
    try {
        $manifest = Get-Content -LiteralPath $ManifestPath -Raw | ConvertFrom-Json
        $definition = Get-TaskXml $Name
        $exec = $definition.Xml.Task.Actions.Exec
        return ($manifest.acceptance_id -ceq $AcceptanceId -and
            $manifest.task_name -ceq $Name -and
            $definition.Task.Description -ceq $Description -and
            [IO.Path]::GetFullPath([string]$exec.Command) -ieq [IO.Path]::GetFullPath($Python) -and
            [string]$exec.Arguments -ceq $TaskArguments -and
            [IO.Path]::GetFullPath([string]$exec.WorkingDirectory) -ieq [IO.Path]::GetFullPath($ProjectRoot))
    } catch { return $false }
}

function Get-ControllerOutputLength([string] $Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return 0L }
    return (Get-Item -LiteralPath $Path -Force).Length
}

function Read-ControllerOutputTail([string] $Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return '' }
    $stream = [IO.File]::Open($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read,
        [IO.FileShare]::ReadWrite)
    try {
        $truncated = $stream.Length -gt $ControllerTailBytes
        if ($truncated) { $stream.Seek(-$ControllerTailBytes, [IO.SeekOrigin]::End) | Out-Null }
        $take = [int][Math]::Min($stream.Length, $ControllerTailBytes)
        $bytes = [byte[]]::new($take)
        $read = $stream.Read($bytes, 0, $take)
        $text = [Text.Encoding]::UTF8.GetString($bytes, 0, $read)
        if ($truncated) { return "[truncated tail]`n$text" }
        return $text
    } finally { $stream.Dispose() }
}

function Write-ControllerCallRecord($Record) {
    $recordPath = Join-Path $EvidenceRoot 'controller-call-records.jsonl'
    Assert-Contained $EvidenceRoot $recordPath
    $line = ConvertTo-Json -InputObject $Record -Depth 8 -Compress
    [IO.File]::AppendAllText($recordPath, $line + [Environment]::NewLine,
        [Text.UTF8Encoding]::new($false))
}

function Get-LoopControllerTimeout([Diagnostics.Stopwatch] $Clock,
                                   [int] $TotalBudgetMilliseconds,
                                   [int] $ActionLimitMilliseconds) {
    $remaining = $TotalBudgetMilliseconds - [int][Math]::Ceiling($Clock.Elapsed.TotalMilliseconds)
    if ($remaining -le 100) { throw 'Controller loop reached its overall deadline.' }
    return [Math]::Min($ActionLimitMilliseconds, $remaining - 100)
}

function Invoke-Controller {
    param(
        [Parameter(Mandatory = $true)]
        [ValidateSet('status', 'stop', 'snapshot')]
        [string] $Action,
        [Parameter(Mandatory = $false)]
        [int] $TimeoutMilliseconds
    )
    if (-not $TimeoutMilliseconds) { $TimeoutMilliseconds = $ControllerTimeoutsMs[$Action] }
    if ($TimeoutMilliseconds -lt 100 -or $TimeoutMilliseconds -gt $ControllerTimeoutsMs[$Action]) {
        throw "Controller action '$Action' timeout is outside its fixed bound."
    }

    $script:ControllerCallIndex++
    $callId = '{0:D4}-{1}' -f $script:ControllerCallIndex, $Action
    $stdoutPath = Join-Path $EvidenceRoot "controller-$callId.stdout.tmp"
    $stderrPath = Join-Path $EvidenceRoot "controller-$callId.stderr.tmp"
    $stdinPath = Join-Path $EvidenceRoot 'controller.stdin.empty'
    Assert-Contained $EvidenceRoot $stdoutPath
    Assert-Contained $EvidenceRoot $stderrPath
    Assert-Contained $EvidenceRoot $stdinPath
    if (-not (Test-Path -LiteralPath $stdinPath -PathType Leaf)) {
        [IO.File]::WriteAllBytes($stdinPath, [byte[]]::new(0))
    }

    $process = $null
    $exitCode = $null
    $termination = 'not_started'
    $reaped = $true
    $callError = $null
    $clock = [Diagnostics.Stopwatch]::StartNew()
    try {
        $arguments = @('-m', $ControllerModuleName, $Action, $AcceptanceId)
        $process = Start-Process -FilePath $Python -ArgumentList $arguments `
            -WorkingDirectory $ProjectRoot -RedirectStandardInput $stdinPath `
            -RedirectStandardOutput $stdoutPath -RedirectStandardError $stderrPath `
            -PassThru -WindowStyle Hidden
        $termination = 'completed'
        while (-not $process.HasExited) {
            if ((Get-ControllerOutputLength $stdoutPath) -gt $ControllerMaximumOutputBytes -or
                (Get-ControllerOutputLength $stderrPath) -gt $ControllerMaximumOutputBytes) {
                $termination = 'output_limit_kill'
                $process.Kill()
                $reaped = $process.WaitForExit(2000)
                throw 'Controller output exceeded its fixed byte limit.'
            }
            if ($clock.ElapsedMilliseconds -ge $TimeoutMilliseconds) {
                $termination = 'timeout_kill'
                $process.Kill()
                $reaped = $process.WaitForExit(2000)
                throw "Controller action '$Action' exceeded ${TimeoutMilliseconds}ms."
            }
            [void]$process.WaitForExit(100)
        }
        $exitCode = $process.ExitCode
        if ($exitCode -ne 0) { throw "Controller action '$Action' exited with code $exitCode." }
        if ((Get-ControllerOutputLength $stdoutPath) -gt $ControllerMaximumOutputBytes -or
            (Get-ControllerOutputLength $stderrPath) -gt $ControllerMaximumOutputBytes) {
            $termination = 'output_limit'
            throw 'Controller output exceeded its fixed byte limit.'
        }
        $json = [IO.File]::ReadAllText($stdoutPath, [Text.Encoding]::UTF8)
        try {
            $result = ConvertFrom-Json -InputObject $json -AsHashtable -ErrorAction Stop
        } catch {
            throw "Controller action '$Action' returned invalid JSON: $($_.Exception.Message)"
        }
        if ($result -isnot [System.Collections.IDictionary]) {
            throw "Controller action '$Action' JSON must be one object."
        }
    } catch {
        $callError = $_.Exception.Message
    } finally {
        $clock.Stop()
        if ($process -and $process.HasExited) { $exitCode = $process.ExitCode }
        $stdoutTail = Read-ControllerOutputTail $stdoutPath
        $stderrTail = Read-ControllerOutputTail $stderrPath
        $record = [ordered]@{
            call_id = $callId; action = $Action; timeout_ms = $TimeoutMilliseconds
            elapsed_ms = [int][Math]::Ceiling($clock.Elapsed.TotalMilliseconds)
            process_id = if ($process) { $process.Id } else { $null }
            exit_code = $exitCode; termination = $termination; reaped = $reaped
            stdout_tail = $stdoutTail; stderr_tail = $stderrTail; error = $callError
        }
        Write-ControllerCallRecord $record
    }
    if ($callError) {
        Remove-Item -LiteralPath $stdoutPath, $stderrPath -Force -ErrorAction SilentlyContinue
        throw "Controller action '$Action' failed: $callError"
    }

    Remove-Item -LiteralPath $stdoutPath, $stderrPath -Force -ErrorAction SilentlyContinue
    return $result
}

function Find-HostProcesses {
    @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" | ForEach-Object {
        $line = [string]$_.CommandLine
        if ($line -and $line.Contains($AcceptanceId) -and
            [IO.Path]::GetFullPath([string]$_.ExecutablePath) -ieq [IO.Path]::GetFullPath($Python)) {
            $owner = $_ | Invoke-CimMethod -MethodName GetOwner
            [ordered]@{ ProcessId = [int]$_.ProcessId; ParentProcessId = [int]$_.ParentProcessId;
                ExecutablePath = $_.ExecutablePath; CommandLine = $line;
                Owner = if ($owner.ReturnValue -eq 0) { "$($owner.Domain)\$($owner.User)" } else { $null } }
        }
    })
}

function Wait-Ready {
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $budgetMilliseconds = 40000
    while ($clock.ElapsedMilliseconds -lt $budgetMilliseconds) {
        $rootDatabase = Join-Path $SyntheticRoot 'autonomy.sqlite3'
        if (-not (Test-Path -LiteralPath $rootDatabase -PathType Leaf) -or
            -not (Test-Path -LiteralPath (Join-Path $SyntheticRoot 'database-initialized') -PathType Leaf)) {
            Start-Sleep -Milliseconds 250
            continue
        }
        $timeout = Get-LoopControllerTimeout $clock $budgetMilliseconds $ControllerTimeoutsMs.snapshot
        $state = Invoke-Controller -Action 'snapshot' -TimeoutMilliseconds $timeout
        $run = $state.run
        $scheduler = $state.scheduler
        $tempRoot = [IO.Path]::GetTempPath()
        $acceptanceRoot = Join-Path (Join-Path $tempRoot 'autonomous-ai-synthetic-acceptance') $AcceptanceId
        $markers = Join-Path $acceptanceRoot 'markers\deployment'
        $metadataPath = Join-Path $markers 'host-metadata.json'
        $counterPath = Join-Path $markers 'counters.json'
        $goal = $state.goals | Where-Object { $_.goal_id -eq 'literal-cli-recovery-zero-tool-sentinel' } | Select-Object -First 1
        $processes = @(Find-HostProcesses)
        if ($run -and $run.status -eq 'running' -and $scheduler.run -and
            $scheduler.run.status -eq 'idle' -and $scheduler.run.dispatches -eq 1 -and
            $state.supervisor.run.status -eq 'monitoring' -and
            $state.supervisor.checkpoint.status -eq 'processed' -and
            $state.model_health.status -eq 'healthy' -and $goal.status -eq 'completed' -and
            (Test-Path -LiteralPath $metadataPath) -and (Test-Path -LiteralPath $counterPath) -and
            $processes.Count -eq 1) {
            return @{ State = $state; Processes = $processes; Markers = $markers;
                Metadata = (Get-Content -LiteralPath $metadataPath -Raw | ConvertFrom-Json -AsHashtable);
                Counters = (Get-Content -LiteralPath $counterPath -Raw | ConvertFrom-Json -AsHashtable) }
        }
        Start-Sleep -Milliseconds 250
    }
    throw 'Synthetic durable readiness timed out.'
}

function Assert-SafeTaskReadback([string] $Name) {
    $definition = Get-TaskXml $Name
    $xml = $definition.Xml
    # Optional false/default XML nodes may be omitted by Task Scheduler. Verify the
    # normalized CIM settings object while retaining the exported XML as evidence.
    $settings = $definition.Task.Settings
    $normalizedPrincipal = $definition.Task.Principal
    $principal = $xml.Task.Principals.Principal
    $xmlRunLevelNode = @($principal.ChildNodes | Where-Object { $_.LocalName -eq 'RunLevel' }) |
        Select-Object -First 1
    $xmlRunLevel = if ($null -eq $xmlRunLevelNode) { '' } else { [string]$xmlRunLevelNode.InnerText }
    $trigger = $xml.Task.Triggers.LogonTrigger
    $exec = $xml.Task.Actions.Exec
    $checks = [ordered]@{
        Action = ([IO.Path]::GetFullPath([string]$exec.Command) -ieq [IO.Path]::GetFullPath($Python) -and
            [string]$exec.Arguments -ceq $TaskArguments -and
            [IO.Path]::GetFullPath([string]$exec.WorkingDirectory) -ieq [IO.Path]::GetFullPath($ProjectRoot))
        Principal = ((Test-ExpectedUserId ([string]$principal.UserId)) -and
            [string]$principal.LogonType -ceq 'InteractiveToken' -and
            ([string]::IsNullOrEmpty($xmlRunLevel) -or $xmlRunLevel -ceq 'LeastPrivilege') -and
            [string]$normalizedPrincipal.RunLevel -ceq 'Limited')
        Trigger = (Test-ExpectedUserId ([string]$trigger.UserId))
        TriggerType = ($xml.Task.Triggers.ChildNodes.Count -eq 1 -and $null -ne $trigger)
        Settings = ([string]$settings.MultipleInstances -ceq 'IgnoreNew' -and
            -not [bool]$settings.WakeToRun -and
            -not [bool]$settings.RunOnlyIfNetworkAvailable -and
            [bool]$settings.DisallowStartIfOnBatteries -and
            [bool]$settings.StopIfGoingOnBatteries -and
            [string]$settings.ExecutionTimeLimit -ceq 'PT2H')
        Description = ($definition.Task.Description -ceq $Description)
    }
    Save-Json (Join-Path $EvidenceRoot 'readback.json') $checks
    Assert-Contained $EvidenceRoot (Join-Path $EvidenceRoot 'exported-task.xml')
    # Export-ScheduledTask emits a UTF-16 declaration; keep bytes consistent so
    # the saved XML remains independently parseable.
    [IO.File]::WriteAllText((Join-Path $EvidenceRoot 'exported-task.xml'), $xml.OuterXml,
        [Text.Encoding]::Unicode)
    if ($checks.Values -contains $false) { throw 'Scheduled Task read-back did not match the fixed safety contract.' }
}

Assert-CanonicalUuid $AcceptanceId
$resolvedEvidenceBase = [IO.Path]::GetFullPath($EvidenceBase)
$resolvedEvidenceRoot = [IO.Path]::GetFullPath($EvidenceRoot)
Assert-Contained $ProjectRoot $resolvedEvidenceBase
Assert-Contained $resolvedEvidenceBase $resolvedEvidenceRoot
Assert-NoReparsePoints $resolvedEvidenceBase
if (Test-Path -LiteralPath $EvidenceRoot) { throw "Evidence UUID directory already exists: $EvidenceRoot" }
New-Item -ItemType Directory -Path $EvidenceRoot | Out-Null
Assert-NoReparsePoints $EvidenceRoot

try {
    $Phase = 'preflight-identity'
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    $environment = [ordered]@{
        phase = $Phase; identity = $identity; expected_identity = $ExpectedUser
        powershell = $PSVersionTable.PSVersion.ToString(); project_root = $ProjectRoot
        python = $Python; python_version = (& $Python --version 2>&1 | Out-String).Trim()
        task_cmdlet = (Get-Command Register-ScheduledTask).Source
    }
    Save-Json (Join-Path $EvidenceRoot 'host-environment.json') $environment
    if ($identity -ine $ExpectedUser) { throw "Interactive identity mismatch: expected $ExpectedUser; observed $identity." }

    $Phase = 'preflight-task-inventory'
    $preInventory = @(Get-TaskInventory)
    Save-Json (Join-Path $EvidenceRoot 'pre-task-inventory.json') $preInventory
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        throw 'Unique task name already exists; preserving the existing task.'
    }

    $manifest = [ordered]@{ acceptance_id = $AcceptanceId; task_name = $TaskName;
        description = $Description; python = $Python; arguments = $TaskArguments;
        working_directory = $ProjectRoot; created_utc = [DateTime]::UtcNow.ToString('o') }
    Save-Json $ManifestPath $manifest
    $Phase = 'register'
    $action = New-ScheduledTaskAction -Execute $Python -Argument $TaskArguments -WorkingDirectory $ProjectRoot
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $ExpectedUser
    $principal = New-ScheduledTaskPrincipal -UserId $ExpectedUser -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -WakeToRun:$false `
        -RunOnlyIfNetworkAvailable:$false -ExecutionTimeLimit (New-TimeSpan -Hours 2)
    Register-ScheduledTask -TaskName $TaskName -Description $Description -Action $action `
        -Trigger $trigger -Principal $principal -Settings $settings | Out-Null
    $TaskCreated = $true
    # Keep the new logon task inert until its complete definition has been read back.
    Disable-ScheduledTask -TaskName $TaskName | Out-Null
    if (-not (Test-OwnedTask $TaskName)) { throw 'Registered task does not pass UUID ownership proof.' }
    Assert-SafeTaskReadback $TaskName
    Save-Json (Join-Path $EvidenceRoot 'post-registration-task-inventory.json') @(Get-TaskInventory)

    $Phase = 'manual-start'
    if (Test-Path -LiteralPath $SyntheticRoot) {
        throw 'Synthetic acceptance UUID directory must not exist before the task starts.'
    }
    Save-Json (Join-Path $EvidenceRoot 'pre-start-synthetic.json') @{
        acceptance_root = $SyntheticRoot; existed = $false; event_count = 0
    }
    Enable-ScheduledTask -TaskName $TaskName | Out-Null
    Start-ScheduledTask -TaskName $TaskName
    $ready = Wait-Ready
    $hostMetadata = $ready.Metadata
    $proc = $ready.Processes[0]
    $StartedPid = [int]$proc.ProcessId
    $StartedRunId = [string]$ready.State.lease.run_id
    $expectedCommandPattern = '^"?' + [regex]::Escape($Python) + '"? -m autonomous_ai autonomy-run --synthetic-acceptance-id ' +
        [regex]::Escape($AcceptanceId) + ' --synthetic-acceptance-phase deployment$'
    $expectedHostArgv = @((Join-Path $ProjectRoot 'autonomous_ai\__main__.py'), 'autonomy-run',
        '--synthetic-acceptance-id', $AcceptanceId, '--synthetic-acceptance-phase', 'deployment')
    $forbiddenCounterNames = @('launcher','cloud','model','network','tool','desktop')
    $hostChecks = [ordered]@{
        process_count = ($ready.Processes.Count -eq 1)
        process_owner = ($proc.Owner -ieq $ExpectedUser)
        process_executable = ([IO.Path]::GetFullPath($proc.ExecutablePath) -ieq [IO.Path]::GetFullPath($Python))
        process_command = ($proc.CommandLine -match $expectedCommandPattern)
        metadata_id = ($hostMetadata.acceptance_id -ceq $AcceptanceId)
        metadata_phase = ($hostMetadata.phase -ceq 'deployment')
        metadata_pid = ([int]$hostMetadata.pid -eq $StartedPid)
        metadata_executable = ([IO.Path]::GetFullPath($hostMetadata.executable) -ieq [IO.Path]::GetFullPath($Python))
        metadata_cwd = ([IO.Path]::GetFullPath($hostMetadata.cwd) -ieq [IO.Path]::GetFullPath($ProjectRoot))
        metadata_argv = ((ConvertTo-Json -InputObject @($hostMetadata.argv) -Compress) -ceq
            (ConvertTo-Json -InputObject $expectedHostArgv -Compress))
        one_dispatch = ([int]$ready.State.scheduler.run.dispatches -eq 1)
        one_interpretation = ([int]$ready.Counters.interpret -eq 1)
        one_runner = ([int]$ready.Counters.runner -eq 1)
        zero_forbidden = (@($forbiddenCounterNames | Where-Object { [int]$ready.Counters[$_] -ne 0 }).Count -eq 0)
    }
    Save-Json (Join-Path $EvidenceRoot 'process-and-host-checks.json') $hostChecks
    Save-Json (Join-Path $EvidenceRoot 'process-inventory.json') $ready.Processes
    Save-Json (Join-Path $EvidenceRoot 'controller-ready.json') $ready.State
    Save-Json (Join-Path $EvidenceRoot 'counters.json') $ready.Counters
    Save-Json (Join-Path $EvidenceRoot 'host-metadata.json') $hostMetadata
    if ($hostChecks.Values -contains $false) { throw 'Started process did not satisfy the fixed synthetic host contract.' }

    $Phase = 'ignore-new'
    Start-ScheduledTask -TaskName $TaskName
    Start-Sleep -Milliseconds 500
    $afterSecondStart = Invoke-Controller 'status'
    $secondProcesses = @(Find-HostProcesses)
    Save-Json (Join-Path $EvidenceRoot 'ignore-new.json') @{ process_inventory = $secondProcesses; controller = $afterSecondStart }
    if ($secondProcesses.Count -ne 1 -or $secondProcesses[0].ProcessId -ne $StartedPid -or
        $afterSecondStart.lease.run_id -cne $StartedRunId -or
        $afterSecondStart.scheduler.run.dispatches -ne 1) { throw 'IgnoreNew failed to preserve the sole host run.' }

    $Phase = 'durable-stop'
    $stopClock = [Diagnostics.Stopwatch]::StartNew()
    $stopBudgetMilliseconds = 30000
    $stopTimeout = Get-LoopControllerTimeout $stopClock $stopBudgetMilliseconds $ControllerTimeoutsMs.stop
    $stop = Invoke-Controller -Action 'stop' -TimeoutMilliseconds $stopTimeout
    Save-Json (Join-Path $EvidenceRoot 'stop-request.json') $stop
    $final = $null
    while ($stopClock.ElapsedMilliseconds -lt $stopBudgetMilliseconds) {
        $statusTimeout = Get-LoopControllerTimeout $stopClock $stopBudgetMilliseconds $ControllerTimeoutsMs.status
        $final = Invoke-Controller -Action 'status' -TimeoutMilliseconds $statusTimeout
        if ($final.run.status -eq 'stopped') { break }
        Start-Sleep -Milliseconds ([Math]::Min(250, [Math]::Max(1,
            $stopBudgetMilliseconds - [int]$stopClock.ElapsedMilliseconds)))
    }
    if (-not $final -or $final.run.status -ne 'stopped' -or $final.lease.owner -or
        @($final.run.workers.Values | Where-Object { $_.outcome -ne 'returned' }).Count -ne 0) {
        throw 'Durable stop did not return all workers and release the parent lease.'
    }
    $exitClock = [Diagnostics.Stopwatch]::StartNew()
    while ((Get-Process -Id $StartedPid -ErrorAction SilentlyContinue) -and $exitClock.Elapsed.TotalSeconds -lt 20) { Start-Sleep -Milliseconds 250 }
    if (Get-Process -Id $StartedPid -ErrorAction SilentlyContinue) { throw 'Synthetic host did not exit normally after durable stop.' }
    $taskInfoClock = [Diagnostics.Stopwatch]::StartNew()
    do {
        $taskInfo = Get-ScheduledTaskInfo -TaskName $TaskName
        if ($taskInfo.LastTaskResult -eq 0) { break }
        Start-Sleep -Milliseconds 250
    } while ($taskInfoClock.Elapsed.TotalSeconds -lt 10)
    if ($taskInfo.LastTaskResult -ne 0) { throw "Task LastTaskResult was $($taskInfo.LastTaskResult)." }
    $independent = Invoke-Controller 'snapshot'
    Save-Json (Join-Path $EvidenceRoot 'post-stop-controller.json') $independent
    Save-Json (Join-Path $EvidenceRoot 'task-info.json') @{ LastTaskResult = $taskInfo.LastTaskResult; LastRunTime = $taskInfo.LastRunTime }
    if ($independent.run.status -ne 'stopped' -or $independent.lease.owner -or
        $independent.supervisor.run.status -ne 'stopped' -or $independent.scheduler.run.status -ne 'stopped' -or
        $independent.supervisor.lease.owner -or $independent.scheduler.lease.owner_id -or
        $independent.scheduler.run.dispatches -ne 1 -or $independent.event_count -le 0) {
        throw 'Independent final controller state failed verification.'
    }
    $countersBeforeNegative = Get-Content -LiteralPath (Join-Path $ready.Markers 'counters.json') -Raw |
        ConvertFrom-Json -AsHashtable
    $markerFilesBeforeNegative = @(Get-ChildItem -LiteralPath $ready.Markers -File -Recurse |
        ForEach-Object { [ordered]@{ path = $_.FullName.Substring($ready.Markers.Length + 1); length = $_.Length;
            sha256 = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash } } | Sort-Object path)

    $Phase = 'remove'
    if (-not (Test-OwnedTask $TaskName)) { throw 'Ownership proof failed before task removal.' }
    Disable-ScheduledTask -TaskName $TaskName | Out-Null
    if (-not (Test-OwnedTask $TaskName)) { throw 'Ownership proof failed before unregister.' }
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    $TaskRemoved = $true
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) { throw 'Task remains after unregister.' }
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Save-Json (Join-Path $EvidenceRoot 'post-removal-task-inventory.json') @(Get-TaskInventory)
    $negativeStart = $false
    try { Start-ScheduledTask -TaskName $TaskName -ErrorAction Stop } catch { $negativeStart = $true; $negativeMessage = $_.Exception.Message }
    if (-not $negativeStart -or (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue)) {
        throw 'Post-removal negative start did not fail because the exact task is absent.'
    }
    $postNegative = Invoke-Controller 'snapshot'
    $postProcesses = @(Find-HostProcesses)
    $markerFilesAfterNegative = @(Get-ChildItem -LiteralPath $ready.Markers -File -Recurse |
        ForEach-Object { [ordered]@{ path = $_.FullName.Substring($ready.Markers.Length + 1); length = $_.Length;
            sha256 = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash } } | Sort-Object path)
    $postCountersPath = Join-Path $ready.Markers 'counters.json'
    $postCounters = Get-Content -LiteralPath $postCountersPath -Raw | ConvertFrom-Json -AsHashtable
    Save-Json (Join-Path $EvidenceRoot 'post-removal-negative-start.json') @{ failed_as_expected = $negativeStart;
        message = $negativeMessage; processes = $postProcesses; controller = $postNegative; counters = $postCounters }
    if ($postProcesses.Count -ne 0 -or $postNegative.scheduler.run.dispatches -ne 1) {
        throw 'Post-removal attempt changed process or durable dispatch state.'
    }
    if ($postNegative.event_count -ne $independent.event_count -or
        (ConvertTo-Json $postCounters -Compress) -cne (ConvertTo-Json $countersBeforeNegative -Compress) -or
        (ConvertTo-Json $markerFilesBeforeNegative -Compress) -cne (ConvertTo-Json $markerFilesAfterNegative -Compress)) {
        throw 'Post-removal attempt wrote a new durable event or synthetic marker.'
    }
    Save-Json (Join-Path $EvidenceRoot 'marker-inventory-post-negative-start.json') $markerFilesAfterNegative
    $afterInventory = @(Get-TaskInventory | Where-Object { $_.TaskName -cne $TaskName })
    $beforeOther = @($preInventory | Where-Object { $_.TaskName -cne $TaskName })
    $inventoryChanged = (Compare-Object ($beforeOther | ConvertTo-Json -Compress) ($afterInventory | ConvertTo-Json -Compress))
    Save-Json (Join-Path $EvidenceRoot 'inventory-comparison.json') @{ changed = [bool]$inventoryChanged; difference = $inventoryChanged }
    Save-Json (Join-Path $EvidenceRoot 'result.json') @{ result = 'passed'; phase = 'complete'; acceptance_id = $AcceptanceId;
        task_name = $TaskName; run_id = $StartedRunId; process_id = $StartedPid }
} catch {
    $failure = [ordered]@{ result = 'blocked'; phase = $Phase; error_type = $_.Exception.GetType().FullName;
        error = $_.Exception.Message; acceptance_id = $AcceptanceId; task_name = $TaskName }
    Save-Json (Join-Path $EvidenceRoot 'result.json') $failure
    throw
} finally {
    $forcedTermination = $false
    if ($StartedPid -and (Get-Process -Id $StartedPid -ErrorAction SilentlyContinue)) {
        try {
            Invoke-Controller -Action 'stop' -TimeoutMilliseconds $ControllerTimeoutsMs.stop | Out-Null
            $cleanupClock = [Diagnostics.Stopwatch]::StartNew()
            while ((Get-Process -Id $StartedPid -ErrorAction SilentlyContinue) -and $cleanupClock.Elapsed.TotalSeconds -lt 20) {
                Start-Sleep -Milliseconds 250
            }
        } catch { }
    }
    if ($TaskCreated -and -not $TaskRemoved) {
        try {
            $current = Get-ScheduledTask -TaskName $TaskName -ErrorAction Stop
            if ([string]$current.State -eq 'Running') { Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue }
            # A task created by this invocation is disabled even if later ownership read-back fails.
            Disable-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue | Out-Null
            if (Test-OwnedTask $TaskName) { Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue }
            $TaskRemoved = -not [bool](Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue)
        } catch { }
    }
    if ($StartedPid -and (Get-Process -Id $StartedPid -ErrorAction SilentlyContinue)) {
        $owned = Find-HostProcesses | Where-Object { $_.ProcessId -eq $StartedPid }
        if ($owned.Count -eq 1 -and $owned[0].CommandLine.Contains($AcceptanceId)) {
            try { Stop-Process -Id $StartedPid -ErrorAction Stop; $forcedTermination = $true } catch { }
        }
    }
    if (Test-Path -LiteralPath $EvidenceRoot) {
        try { Save-Json (Join-Path $EvidenceRoot 'cleanup.json') @{ task_removed = $TaskRemoved;
            forced_termination = $forcedTermination; phase = $Phase } } catch { }
    }
}
