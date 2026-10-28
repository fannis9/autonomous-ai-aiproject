param([Parameter(Mandatory=$true)][string]$ReadyFile)
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type @'
using System;
using System.Runtime.InteropServices;
public static class UiaFixtureNative {
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
}
'@
$form = New-Object System.Windows.Forms.Form
$form.Text = 'Autonomous AI UIA Compatibility Fixture'
$form.Name = 'AutonomousAIFixtureWindow'
$form.StartPosition = 'CenterScreen'
$form.Size = New-Object System.Drawing.Size(520, 180)
$label = New-Object System.Windows.Forms.Label
$label.Text = 'Disposable WinForms UIA fixture; no file or network access.'
$label.AutoSize = $true
$label.Location = New-Object System.Drawing.Point(16, 18)
$box = New-Object System.Windows.Forms.TextBox
$box.Name = 'ScratchInput'
$box.AccessibleName = 'Scratch input'
$box.Text = 'initial fixture value'
$box.Location = New-Object System.Drawing.Point(16, 58)
$box.Size = New-Object System.Drawing.Size(460, 28)
$form.Controls.Add($label)
$form.Controls.Add($box)
$form.Add_Shown({
    $foregroundSet = [UiaFixtureNative]::SetForegroundWindow($form.Handle)
    [ordered]@{ pid = $PID; title = $form.Text; foreground_set = $foregroundSet; launched_at = [DateTime]::UtcNow.ToString('o') } |
        ConvertTo-Json -Compress | Set-Content -LiteralPath $ReadyFile -Encoding UTF8
    $box.Focus() | Out-Null
})
[System.Windows.Forms.Application]::Run($form)
