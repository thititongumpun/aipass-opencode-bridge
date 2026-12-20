# AiPASS Bridge - compact Windows launcher for T3 Code (remote server primary + automatic local browser fallback).
# Windows PowerShell 5.1, pure ASCII. Shortcut target (hidden console; -STA is needed for the clipboard):
#   powershell.exe -NoProfile -WindowStyle Hidden -STA -Command "& \"$env:LOCALAPPDATA\OpenCode-AiPASS\mobile.ps1\""
# Starts aipass-bridge in WSL (local router on loopback 47837 + headless OpenCode V2 serve on loopback 4098).
# When the remote server is reachable, the browser is not opened; when unreachable, it opens for local fallback.
# Closing this window stops the WSL bridge and headless V2 serve cleanly.
param(
    [string]$Distro = 'Ubuntu',
    [string]$Mobile = '',
    [string]$Browser = '',
    [string]$Marker = 'https://de.aipass.net/chat#opencode-aipass'
)
$ErrorActionPreference = 'Stop'
$Title = 'AiPASS Bridge'
$ServePort = 4098
$PairWaitSeconds = 45

if ([System.Threading.Thread]::CurrentThread.GetApartmentState() -ne 'STA') {
    Start-Process -FilePath 'powershell.exe' -WindowStyle Hidden -ArgumentList @('-NoProfile', '-STA', '-File', ('"' + $PSCommandPath + '"'))
    exit 0
}
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()

$ShowEvent = New-Object System.Threading.EventWaitHandle($false, [System.Threading.EventResetMode]::AutoReset, 'Local\OpenCodeAiPASS.MobileShow')
$mutex = New-Object System.Threading.Mutex($false, 'Local\OpenCodeAiPASS.Mobile')
$owned = $false
try { $owned = $mutex.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $owned = $true }
if (-not $owned) { [void]$ShowEvent.Set(); exit 0 }
$iconSignal = $null
$fromIcon = [System.Threading.EventWaitHandle]::TryOpenExisting('Local\OpenCodeAiPASS.FromIcon', [ref]$iconSignal)
if ($fromIcon) { [void]$iconSignal.Set(); $iconSignal.Dispose() }

$S = @{ Listening = $false; Connected = $false; Serving = $false; Trusted = $false; Stopped = $false
        Route = 'local'; Upstream = ''; ListenAt = $null; Note = '' }

# ---- compact window --------------------------------------------------------------------------------------------
$form = New-Object System.Windows.Forms.Form
$form.Text = $Title
$form.FormBorderStyle = 'FixedDialog'
$form.MaximizeBox = $false
$form.StartPosition = 'CenterScreen'
$form.ClientSize = New-Object System.Drawing.Size(480, 220)

function New-Label($text, $y, $height) {
    $l = New-Object System.Windows.Forms.Label
    $l.Text = $text; $l.Left = 12; $l.Top = $y; $l.Width = 456; $l.Height = $height
    $form.Controls.Add($l)
    return $l
}
function New-Button($text, $left, $y, $width) {
    $b = New-Object System.Windows.Forms.Button
    $b.Text = $text; $b.Left = $left; $b.Top = $y; $b.Width = $width; $b.Height = 28
    $form.Controls.Add($b)
    return $b
}
$statusLabel = New-Label '' 12 64
[void](New-Label 'Pair code for browser extension (local fallback first use only)' 82 18)
$pinBox = New-Object System.Windows.Forms.TextBox
$pinBox.ReadOnly = $true; $pinBox.Left = 12; $pinBox.Top = 104; $pinBox.Width = 360
$form.Controls.Add($pinBox)
$pinCopy = New-Button 'Copy' 382 102 86
$pinCopy.Add_Click({ if ($pinBox.Text) { try { [System.Windows.Forms.Clipboard]::SetText($pinBox.Text) } catch { } } })
[void](New-Label 'Use T3 Code (Provider: AiPASS). Minimize this window to keep the bridge running.' 142 32)
$closeButton = New-Button 'Stop and close' 308 180 160
$form.Add_FormClosing({ Stop-All })
$closeButton.Add_Click({ $form.Close() })

function Set-Status {
    $text = 'Starting AiPASS Bridge in WSL...'
    if ($S.Serving -and $S.Route -eq 'remote') {
        $via = if ($S.Upstream) { 'Remote (' + $S.Upstream + ')' } else { 'Remote' }
        $text = 'Ready for T3 Code (127.0.0.1:' + $ServePort + ') - Route: ' + $via + '.'
    } elseif ($S.Serving -and $S.Connected) {
        $text = 'Ready for T3 Code (127.0.0.1:' + $ServePort + ') - Route: Local (Browser).'
    } elseif ($S.Serving) {
        $text = 'Remote server unreachable and browser disconnected. Click the AiPASS icon in your browser for local fallback.'
    } elseif ($S.Route -eq 'remote' -and $S.Listening) {
        $text = 'Remote server reachable. Starting T3 Code backend...'
    } elseif ($S.Connected) {
        $text = 'Browser extension connected. Starting T3 Code backend...'
    } elseif ($S.Listening -and $S.Trusted) {
        $text = 'Waiting for browser extension to reconnect (local fallback). Check AiPASS login or use Pair code.'
    } elseif ($S.Listening) {
        $text = 'Local fallback: enter the Pair code in browser extension, tick Remember, press Connect.'
    }
    $statusLabel.Text = ($text + ' ' + $S.Note).Trim()
}

# ---- bridge in WSL ---------------------------------------------------------------------------------------------
$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = 'wsl.exe'
$psi.Arguments = if ($Mobile) {
    '-d ' + $Distro + ' --cd ~ --exec ' + $Mobile
} else {
    '-d ' + $Distro + ' --cd ~ -- bash -lc "exec \"$HOME/.local/bin/aipass-bridge\""'
}
$psi.UseShellExecute = $false
$psi.CreateNoWindow = $true
$psi.RedirectStandardInput = $true
$psi.RedirectStandardOutput = $true
$psi.RedirectStandardError = $true
$psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8

function Resolve-Browser {
    if ($Browser) { return $Browser }
    $candidates = @()
    if ($env:LOCALAPPDATA) { $candidates += (Join-Path $env:LOCALAPPDATA 'Microsoft\WindowsApps\Dia.exe') }
    if ($env:ProgramFiles) { $candidates += (Join-Path $env:ProgramFiles 'Google\Chrome\Application\chrome.exe') }
    if ($env:LOCALAPPDATA) { $candidates += (Join-Path $env:LOCALAPPDATA 'Google\Chrome\Application\chrome.exe') }
    if (${env:ProgramFiles(x86)}) { $candidates += (Join-Path ${env:ProgramFiles(x86)} 'Microsoft\Edge\Application\msedge.exe') }
    if ($env:ProgramFiles) { $candidates += (Join-Path $env:ProgramFiles 'Microsoft\Edge\Application\msedge.exe') }
    foreach ($c in $candidates) {
        if (Test-Path -LiteralPath $c) { return $c }
    }
    return $null
}

function Open-Marker {
    $exe = Resolve-Browser
    if ($exe -and (Test-Path -LiteralPath $exe)) { Start-Process -FilePath $exe -ArgumentList $Marker }
    else { $S.Note = 'No supported browser found (Dia/Chrome/Edge). Pass -Browser or open ' + $Marker + ' manually.' }
}

function Stop-All {
    if ($S.Stopped) { return }
    $S.Stopped = $true
    $timer.Stop()
    try { $stdin.WriteLine('stop'); $stdin.Close() } catch { }
    if (-not $p.WaitForExit(8000)) { try { $p.Kill() } catch { } }
    try { $mutex.ReleaseMutex() } catch { }
}

function Read-Event($line) {
    try { $m = $line | ConvertFrom-Json } catch { return }
    switch ($m.event) {
        'listening' {
            $S.Listening = $true; $S.Trusted = [bool]$m.trusted; $S.ListenAt = Get-Date
            $S.Route = if ($m.route) { [string]$m.route } else { 'local' }
            $S.Upstream = if ($m.upstream) { [string]$m.upstream } else { '' }
            $pinBox.Text = [string]$m.pin
            # Only open the browser when starting in local fallback mode (and not already launched from the icon).
            if ($S.Route -ne 'remote' -and -not $fromIcon) { Open-Marker }
        }
        'route' {
            $S.Route = if ($m.mode) { [string]$m.mode } else { 'local' }
            $S.Upstream = if ($m.upstream) { [string]$m.upstream } else { '' }
        }
        'extension' { $S.Connected = [bool]$m.connected }
        'serving' { $S.Serving = $true }
        'error' {
            $reason = [string]$m.reason
            $S.Note = 'Error: ' + $reason
            if ($reason -eq 'bridge-port-busy') { $S.Note = 'Port 47837 is busy: close any other AiPASS Bridge instance first.' }
        }
    }
    Set-Status
}

function Bridge-Exited {
    $detail = ''
    if ($errTask.Wait(1000)) { $detail = ($errTask.Result -replace "`0", '').Trim() }
    if ($detail.Length -gt 600) { $detail = $detail.Substring($detail.Length - 600) }
    [void][System.Windows.Forms.MessageBox]::Show(('AiPASS Bridge stopped. ' + $detail + ' ' + $S.Note), $Title, 'OK', 'Warning')
    $form.Close()
}

$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 400
$timer.Add_Tick({
    if ($S.Stopped) { return }
    try {
        if ($ShowEvent.WaitOne(0)) {
            $form.WindowState = 'Normal'; [void]$form.Activate()
            if ($S.Route -ne 'remote' -and -not $S.Connected) { Open-Marker }
        }
        while ($readTask.IsCompleted) {
            $line = $readTask.Result
            if ($null -eq $line) { Bridge-Exited; return }
            $script:readTask = $p.StandardOutput.ReadLineAsync()
            Read-Event $line
        }
        if ($S.Listening -and $S.Route -ne 'remote' -and -not $S.Connected -and -not $S.Serving -and ((Get-Date) - $S.ListenAt).TotalSeconds -gt $PairWaitSeconds -and -not $form.Visible) {
            $form.Show()
        }
    } catch {
        $S.Note = [string]$_.Exception.Message
        Set-Status
    }
})

try {
    $p = [System.Diagnostics.Process]::Start($psi)
} catch {
    [void][System.Windows.Forms.MessageBox]::Show(('Cannot start wsl.exe: ' + $_.Exception.Message), $Title, 'OK', 'Error')
    $mutex.ReleaseMutex()
    exit 1
}
$stdin = New-Object System.IO.StreamWriter($p.StandardInput.BaseStream, (New-Object System.Text.UTF8Encoding($false)))
$stdin.AutoFlush = $true
$stdin.NewLine = "`n"
$errTask = $p.StandardError.ReadToEndAsync()
$readTask = $p.StandardOutput.ReadLineAsync()
Set-Status
$timer.Start()
[System.Windows.Forms.Application]::Run($form)
