# AiPASS Bridge - Chrome/Chromium native messaging host (Windows PowerShell 5.1, pure ASCII).
# Started by the browser (through native-host.cmd) when the AiPASS extension is clicked. It accepts exactly ONE message,
# {"action":"open"}, from exactly the extension id pinned in net.aipass.opencode_desktop.json (next to this file), and
# starts the fixed 'AiPASS Bridge.lnk' on the Windows Desktop. No other action, argument, path or command exists.
# Reply: {"ok":true} (started, or the launcher already runs) or {"ok":false}. stdout carries ONLY that one frame.
$MaxBytes = 256
$MutexName = 'Local\OpenCodeAiPASS.Mobile'
$ShortcutName = 'AiPASS Bridge.lnk'
$ManifestName = 'net.aipass.opencode_desktop.json'

# Native messaging frame: 4-byte little-endian length, then UTF-8 JSON. Returns $null for EOF, a short read or a frame
# over $MaxBytes (the body is never read then, so a huge declared length costs nothing).
function Read-Frame($stream) {
    $head = New-Object byte[] 4
    $got = 0
    while ($got -lt 4) { $n = $stream.Read($head, $got, 4 - $got); if ($n -le 0) { return $null }; $got += $n }
    $len = [BitConverter]::ToUInt32($head, 0)
    if ($len -lt 2 -or $len -gt $MaxBytes) { return $null }
    $body = New-Object byte[] $len
    $got = 0
    while ($got -lt $len) { $n = $stream.Read($body, $got, $len - $got); if ($n -le 0) { return $null }; $got += $n }
    try { return (New-Object System.Text.UTF8Encoding($false, $true)).GetString($body) } catch { return $null }
}

# The one pinned origin: the single allowed_origins entry of the installed manifest, which must be a well-formed extension origin.
function Get-AllowedOrigin($manifestPath) {
    try {
        $o = @((Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json).allowed_origins)
        if ($o.Count -eq 1 -and $o[0] -cmatch '^chrome-extension://[a-p]{32}/$') { return [string]$o[0] }
    } catch { }
    return $null
}

# Chrome passes the caller origin as the first argument. Anything but the exact pinned origin and the exact action is refused.
function Test-Request($origin, $json, $allowed) {
    if (-not $allowed -or $origin -cne $allowed -or $null -eq $json) { return $false }
    return $json -cmatch '\A[ \r\n\t]*\{\s*"action"\s*:\s*"open"\s*\}[ \r\n\t]*\z'
}

# If the launcher already runs, return ok quietly so the extension tab connects directly for local fallback.
# Otherwise ShellExecute the shortcut through the shell so it is not tied to this host process, which the browser
# tears down right after the reply.
function Invoke-Open($desktopDir, $mutexName) {
    $held = $null
    if ([System.Threading.Mutex]::TryOpenExisting($mutexName, [ref]$held)) {
        $held.Dispose()
        return $true
    }
    $lnk = Join-Path $desktopDir $ShortcutName
    if (-not (Test-Path -LiteralPath $lnk -PathType Leaf)) { return $false }
    # Tell the shortcut that the extension is already handling the chat tab. No persistent flag.
    $signal = [System.Threading.EventWaitHandle]::new($false, 'ManualReset', 'Local\OpenCodeAiPASS.FromIcon')
    try {
        (New-Object -ComObject Shell.Application).ShellExecute($lnk)
        [void]$signal.WaitOne(6000)
        return $true
    } catch { return $false } finally { $signal.Dispose() }
}

function Write-Reply($stream, [bool]$ok) {
    $body = [System.Text.Encoding]::ASCII.GetBytes($(if ($ok) { '{"ok":true}' } else { '{"ok":false}' }))
    [byte[]]$frame = [BitConverter]::GetBytes([uint32]$body.Length) + $body
    $stream.Write($frame, 0, $frame.Length); $stream.Flush()
}

function Invoke-Host($origin) {
    $ok = $false
    try {
        $json = Read-Frame ([Console]::OpenStandardInput())
        $ok = (Test-Request $origin $json (Get-AllowedOrigin (Join-Path $PSScriptRoot $ManifestName))) -and
              (Invoke-Open ([Environment]::GetFolderPath('DesktopDirectory')) $MutexName)
    } catch { $ok = $false }
    Write-Reply ([Console]::OpenStandardOutput()) $ok
}

if ($MyInvocation.InvocationName -ne '.') { Invoke-Host ([string]$args[0]) }
