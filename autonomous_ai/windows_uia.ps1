param(
    [int]$MaxElements = 120,
    [int]$MaxChars = 12000,
    [int]$ExpectedProcessId = 0,
    [long]$ExpectedWindowHandle = 0,
    [string]$ExpectedTitleSha256 = ''
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class ForegroundWindow {
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, System.Text.StringBuilder text, int count);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint processId);
}
'@
$hwnd = [ForegroundWindow]::GetForegroundWindow()
if ($hwnd -eq [IntPtr]::Zero) { throw 'No foreground window is available.' }
$titleBuffer = New-Object System.Text.StringBuilder 1024
[void][ForegroundWindow]::GetWindowText($hwnd, $titleBuffer, $titleBuffer.Capacity)
[uint32]$processId = 0
[void][ForegroundWindow]::GetWindowThreadProcessId($hwnd, [ref]$processId)
if ($ExpectedProcessId -gt 0 -and $processId -ne $ExpectedProcessId) {
    throw 'Foreground window changed before capture.'
}
if ($ExpectedWindowHandle -gt 0 -and $hwnd.ToInt64() -ne $ExpectedWindowHandle) {
    throw 'Foreground window changed before capture.'
}
if ($ExpectedTitleSha256) {
    $sha256 = [System.Security.Cryptography.SHA256]::Create()
    try {
        $titleBytes = [System.Text.Encoding]::UTF8.GetBytes($titleBuffer.ToString())
        $actualTitleSha256 = ([BitConverter]::ToString($sha256.ComputeHash($titleBytes))).Replace('-', '').ToLowerInvariant()
    } finally { $sha256.Dispose() }
    if ($actualTitleSha256 -ne $ExpectedTitleSha256) {
        throw 'Foreground window changed before capture.'
    }
}
$root = [System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
if ($null -eq $root) { throw 'UI Automation could not access the foreground window.' }
$items = New-Object System.Collections.Generic.List[object]
$queue = New-Object System.Collections.Generic.Queue[object]
$queue.Enqueue(@($root, 0))
$totalChars = 0
while ($queue.Count -gt 0 -and $items.Count -lt $MaxElements -and $totalChars -lt $MaxChars) {
    $entry = $queue.Dequeue(); $element = $entry[0]; $depth = [int]$entry[1]
    try {
        $current = $element.Current
        if (-not $current.IsOffscreen) {
            $name = [string]$current.Name
            $text = ''
            if ($current.IsPassword) {
                if ($name) { $text = '[REDACTED: password control]' }
            } else {
                try {
                    if ($element.TryGetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern, [ref]$pattern)) {
                        $remaining = [Math]::Max(0, $MaxChars - $totalChars)
                        if ($remaining -gt 0) { $text = $pattern.DocumentRange.GetText($remaining) }
                    }
                } catch { $text = '' }
                if (-not $text) {
                    try {
                        $valuePattern = $null
                        if ($element.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$valuePattern)) {
                            $text = [string]$valuePattern.Current.Value
                        }
                    } catch { $text = '' }
                }
                if (-not $text) { $text = $name }
            }
            $text = ([string]$text).Trim()
            $isPassword = [bool]$current.IsPassword
            $isEdit = ($current.ControlType -eq [System.Windows.Automation.ControlType]::Edit)
            $remaining = [Math]::Max(0, $MaxChars - $totalChars)
            if ($text.Length -gt $remaining) { $text = $text.Substring(0, $remaining) }
            $safeName = $name
            $automationId = [string]$current.AutomationId
            if ($isPassword) { $safeName = '[REDACTED: password control]'; $automationId = '' }
            $remaining = [Math]::Max(0, $MaxChars - $totalChars - $text.Length)
            if ($safeName.Length -gt $remaining) { $safeName = $safeName.Substring(0, $remaining) }
            $remaining -= $safeName.Length
            if ($automationId.Length -gt $remaining) { $automationId = $automationId.Substring(0, $remaining) }
            $items.Add(@{control_type=$current.ControlType.ProgrammaticName; text=$text; depth=$depth;
                automation_id=$automationId; name=$safeName; is_enabled=[bool]$current.IsEnabled; is_password=$isPassword})
            $totalChars += $text.Length + $safeName.Length + $automationId.Length
        }
        if ($depth -lt 16) {
            $walker = [System.Windows.Automation.TreeWalker]::RawViewWalker
            $child = $walker.GetFirstChild($element)
            while ($null -ne $child -and $queue.Count -lt ($MaxElements * 2)) {
                $queue.Enqueue(@($child, $depth + 1))
                $child = $walker.GetNextSibling($child)
            }
        }
    } catch { continue }
}
$result = @{
    captured_at = [DateTime]::UtcNow.ToString('o')
    process_id = $processId
    window_handle = $hwnd.ToInt64()
    window_title = $titleBuffer.ToString()
    elements = $items
    truncated = ($queue.Count -gt 0 -or $items.Count -ge $MaxElements -or $totalChars -ge $MaxChars)
}
$json = $result | ConvertTo-Json -Depth 6 -Compress
[Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($json))
