param(
    [Parameter(Mandatory=$true)][string]$ReadyFile,
    [string]$WindowTitle = 'Autonomous AI WPF Acceptance Fixture'
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName PresentationFramework
Add-Type -AssemblyName PresentationCore
Add-Type -AssemblyName WindowsBase
Add-Type @'
using System;
using System.Runtime.InteropServices;
public static class WpfFixtureNative {
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
}
'@

[xml]$xaml = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Autonomous AI WPF Acceptance Fixture"
        Width="540" Height="190" WindowStartupLocation="CenterScreen">
  <StackPanel Margin="18">
    <TextBlock Text="Disposable WPF UIA fixture; no file or network access." Margin="0,0,0,16" />
    <TextBox x:Name="ScratchInput"
             AutomationProperties.AutomationId="ScratchInput"
             AutomationProperties.Name="Scratch input"
             Text="initial fixture value" Height="30" />
  </StackPanel>
</Window>
'@

$reader = New-Object System.Xml.XmlNodeReader $xaml
$window = [Windows.Markup.XamlReader]::Load($reader)
$window.Title = $WindowTitle
$box = $window.FindName('ScratchInput')
$window.Add_ContentRendered({
    $handle = (New-Object System.Windows.Interop.WindowInteropHelper($window)).Handle
    $foregroundSet = [WpfFixtureNative]::SetForegroundWindow($handle)
    [ordered]@{
        pid = $PID
        title = $window.Title
        foreground_set = $foregroundSet
        launched_at = [DateTime]::UtcNow.ToString('o')
    } | ConvertTo-Json -Compress | Set-Content -LiteralPath $ReadyFile -Encoding UTF8
    [void]$box.Focus()
})

[void]$window.ShowDialog()
