# Installs (or removes) the OpenCode AiPASS native messaging host for Chromium-family browsers. Windows PowerShell 5.1,
# pure ASCII, current user only, no admin. Run from the folder holding native-host.ps1 / native-host.cmd:
#   powershell.exe -NoProfile -File install-native.ps1 -ExtensionId <32 letters a-p from chrome://extensions> [-Browser Chromium|Chrome|Edge|Brave]
#   powershell.exe -NoProfile -File install-native.ps1 -Uninstall [-Browser Chromium|Chrome|Edge|Brave]
# Writes only %LOCALAPPDATA%\OpenCode-AiPASS\{native-host.ps1,native-host.cmd,net.aipass.opencode_desktop.json} and the
# matching HKCU native messaging host key for -Browser (default: Chromium). It never touches another key, and
# refuses to take over or delete that key when it does not point at this install's manifest.
[CmdletBinding(DefaultParameterSetName = 'Install')]
param(
    [Parameter(Mandatory, ParameterSetName = 'Install')][ValidatePattern('^[a-p]{32}$')][string]$ExtensionId,
    [Parameter(Mandatory, ParameterSetName = 'Uninstall')][switch]$Uninstall,
    [ValidateSet('Chromium', 'Chrome', 'Edge', 'Brave')][string]$Browser = 'Chromium'
)
$ErrorActionPreference = 'Stop'
$HostName = 'net.aipass.opencode_desktop'
$Dir = Join-Path $env:LOCALAPPDATA 'OpenCode-AiPASS'
$Manifest = Join-Path $Dir ($HostName + '.json')
$Files = @('native-host.ps1', 'native-host.cmd')
$BrowserKeys = @{
    Chromium = 'Software\Chromium\NativeMessagingHosts\'
    Chrome   = 'Software\Google\Chrome\NativeMessagingHosts\'
    Edge     = 'Software\Microsoft\Edge\NativeMessagingHosts\'
    Brave    = 'Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\'
}
$KeyPath = $BrowserKeys[$Browser] + $HostName

function New-ManifestJson($id, $hostCmd) {
    [ordered]@{ name = $HostName; description = 'OpenCode AiPASS launcher'; path = $hostCmd; type = 'stdio'
                allowed_origins = @('chrome-extension://' + $id + '/') } | ConvertTo-Json
}

# The key's default value if it exists, '' if it is empty, $null if there is no key.
function Get-KeyTarget {
    $k = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey($KeyPath)
    if ($null -eq $k) { return $null }
    try { return [string]$k.GetValue('') } finally { $k.Dispose() }
}

function Install-Host {
    if ($ExtensionId -cnotmatch '\A[a-p]{32}\z') { throw 'Invalid extension ID.' }
    $cur = Get-KeyTarget
    if ($null -ne $cur -and $cur -ne $Manifest) { throw "HKCU\$KeyPath already points at '$cur', not this install. Not touching it." }
    foreach ($f in $Files) { if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot $f))) { throw "Missing $f next to this script." } }
    [void](New-Item -ItemType Directory -Force -Path $Dir)
    foreach ($f in $Files) { Copy-Item -LiteralPath (Join-Path $PSScriptRoot $f) -Destination (Join-Path $Dir $f) -Force }
    [System.IO.File]::WriteAllText($Manifest, (New-ManifestJson $ExtensionId (Join-Path $Dir 'native-host.cmd')), (New-Object System.Text.UTF8Encoding($false)))
    $k = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey($KeyPath)
    try { $k.SetValue('', $Manifest) } finally { $k.Dispose() }
    "Installed ($Browser). Allowed origin: chrome-extension://$ExtensionId/  Manifest: $Manifest"
}

function Uninstall-Host {
    $cur = Get-KeyTarget
    if ($null -ne $cur -and $cur -ne $Manifest) { Write-Warning "HKCU\$KeyPath points at '$cur', not this install: left alone." }
    elseif ($null -ne $cur) { [Microsoft.Win32.Registry]::CurrentUser.DeleteSubKey($KeyPath, $false) }
    foreach ($f in ($Files + ($HostName + '.json'))) { Remove-Item -LiteralPath (Join-Path $Dir $f) -Force -ErrorAction SilentlyContinue }
    # mobile.ps1 lives here too: the folder goes only when nothing else is in it.
    if ((Test-Path -LiteralPath $Dir) -and -not (Get-ChildItem -LiteralPath $Dir -Force)) { Remove-Item -LiteralPath $Dir -Force }
    "Uninstalled ($Browser)."
}

if ($MyInvocation.InvocationName -ne '.') { if ($Uninstall) { Uninstall-Host } else { Install-Host } }
