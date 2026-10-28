$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class ForegroundActionWindow {
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, System.Text.StringBuilder text, int count);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint processId);
}
'@

# The request is sent on stdin so user-entered content does not appear in process arguments.
$inputReader = [System.IO.StreamReader]::new([Console]::OpenStandardInput(), [System.Text.UTF8Encoding]::new($false), $false)
$requestJson = $inputReader.ReadToEnd()
$inputReader.Dispose()
$request = $requestJson | ConvertFrom-Json
$hwnd = [ForegroundActionWindow]::GetForegroundWindow()
if ($hwnd -eq [IntPtr]::Zero) { throw 'No foreground window is available.' }
$titleBuffer = New-Object System.Text.StringBuilder 1024
[void][ForegroundActionWindow]::GetWindowText($hwnd, $titleBuffer, $titleBuffer.Capacity)
[uint32]$processId = 0
[void][ForegroundActionWindow]::GetWindowThreadProcessId($hwnd, [ref]$processId)
$fingerprintText = "${processId}:$($hwnd.ToInt64()):$($titleBuffer.ToString())"
$sha = [System.Security.Cryptography.SHA256]::Create()
try {
    $fingerprint = [BitConverter]::ToString($sha.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($fingerprintText))).Replace('-', '').ToLowerInvariant().Substring(0, 16)
} finally { $sha.Dispose() }
if ($fingerprint -cne [string]$request.window_fingerprint) {
    throw 'Foreground window changed since observation; refusing action.'
}

$root = [System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
if ($null -eq $root) { throw 'UI Automation could not access the foreground window.' }
$matches = New-Object System.Collections.Generic.List[object]
$queue = New-Object System.Collections.Generic.Queue[object]
$queue.Enqueue($root)
while ($queue.Count -gt 0 -and $matches.Count -lt 2) {
    $element = $queue.Dequeue()
    try {
        $current = $element.Current
        if (-not $current.IsOffscreen -and -not $current.IsPassword -and
            $current.ControlType -eq [System.Windows.Automation.ControlType]::Edit -and
            $current.AutomationId -ceq [string]$request.automation_id -and
            $current.Name -ceq [string]$request.name) {
            $matches.Add($element)
        }
        $walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
        $child = $walker.GetFirstChild($element)
        while ($null -ne $child -and $queue.Count -lt 1000) {
            $queue.Enqueue($child)
            $child = $walker.GetNextSibling($child)
        }
    } catch { }
}
if ($matches.Count -ne 1) { throw 'Target must resolve to exactly one foreground, non-password Edit control.' }
$target = $matches[0]
if (-not $target.Current.IsEnabled) { throw 'Target Edit control is disabled.' }
$pattern = $null
if (-not $target.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$pattern)) {
    throw 'Target Edit control does not support ValuePattern.'
}
if ($pattern.Current.IsReadOnly) { throw 'Target Edit control is read-only.' }

$desired = [string]$request.value
$pattern.SetValue($desired)
# Read back independently from the control after the write. Never click/submit the form.
$verifiedValue = [string]$pattern.Current.Value
if ($verifiedValue -cne $desired) { throw 'Target value did not match after write; no retry was attempted.' }
$valueBytes = [System.Text.Encoding]::UTF8.GetBytes($desired)
$sha = [System.Security.Cryptography.SHA256]::Create()
try { $valueHash = [BitConverter]::ToString($sha.ComputeHash($valueBytes)).Replace('-', '').ToLowerInvariant() }
finally { $sha.Dispose() }
$result = @{
    action_id = [string]$request.action_id
    verified = $true
    value_sha256 = $valueHash
    value_utf8_bytes = $valueBytes.Length
    captured_at = [DateTime]::UtcNow.ToString('o')
}
$json = $result | ConvertTo-Json -Depth 4 -Compress
[Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($json))
