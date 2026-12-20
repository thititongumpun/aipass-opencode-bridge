"""Windows native messaging host (client/windows/native-host.ps1 / native-host.cmd / install-native.ps1).
Offline: the real functions run in Windows PowerShell against memory streams, temp manifests and a private mutex.
Nothing is installed, no registry key is written, no shortcut is started."""
import base64
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

WIN_DIR = Path(__file__).resolve().parent.parent / "client" / "windows"
ID = "a" * 32
ALLOWED_KEYS = {
    "Software\\Chromium\\NativeMessagingHosts\\",
    "Software\\Google\\Chrome\\NativeMessagingHosts\\",
    "Software\\Microsoft\\Edge\\NativeMessagingHosts\\",
    "Software\\BraveSoftware\\Brave-Browser\\NativeMessagingHosts\\",
}


def ps_function(text, name):
    return re.search(rf"^function {re.escape(name)}\b.*?^\}}$", text, re.S | re.M).group(0)


HARNESS = r"""
$ErrorActionPreference = 'Stop'
$MaxBytes = 256; $ShortcutName = 'AiPASS Bridge.lnk'; $HostName = 'net.aipass.opencode_desktop'
__FUNCTIONS__
function Frame([byte[]]$b) { [byte[]]([BitConverter]::GetBytes([uint32]$b.Length) + $b) }
function Utf8($s) { [System.Text.Encoding]::UTF8.GetBytes($s) }
function Stream([byte[]]$b) { , (New-Object System.IO.MemoryStream(, $b)) }
function Read($bytes) { Read-Frame (Stream $bytes) }
$out = [ordered]@{}
$good = '{"action":"open"}'
$out.read_good = Read (Frame (Utf8 $good))
$out.read_empty = Read ([byte[]]@())
$out.read_short_head = Read ([byte[]]@(1, 0, 0))
$out.read_len1 = Read (Frame (Utf8 '{'))
$out.read_len_max = (Read (Frame (Utf8 ('"' + ('x' * 254) + '"')))).Length
$out.read_len_over = Read (Frame (Utf8 ('"' + ('x' * 255) + '"')))
$out.read_len_huge = Read ([byte[]]@(255, 255, 255, 255) + (Utf8 $good))
$out.read_truncated = Read ((Frame (Utf8 $good))[0..10])
$out.read_bad_utf8 = Read (Frame ([byte[]]@(0x7B, 0xFF, 0xFE, 0x7D)))
$s = Stream (Frame (Utf8 ('"' + ('x' * 300) + '"')))
[void](Read-Frame $s); $out.over_body_unread = $s.Position
$s = Stream ((Frame (Utf8 $good)) + (Frame (Utf8 $good))); [void](Read-Frame $s); $out.one_frame_consumed = $s.Position

$o = 'chrome-extension://__ID__/'
$out.req_good = Test-Request $o $good $o
$out.req_spaces = Test-Request $o ' { "action" : "open" } ' $o
$out.req_other_origin = Test-Request ('chrome-extension://' + ('b' * 32) + '/') $good $o
$out.req_no_origin = Test-Request '' $good $o
$out.req_null_origin = Test-Request $null $good $o
$out.req_case_origin = Test-Request $o.ToUpper() $good $o
$out.req_no_allowed = Test-Request $o $good $null
$out.req_null_json = Test-Request $o $null $o
$out.req_bad = @('{"action":"close"}', '{"action":"Open"}', '{"action":"open","x":1}', '{"action":"open","cmd":"calc"}', '{"Action":"open"}', '{"x":"open"}',
    '{"action":"other","action":"open"}', '[{"action":"open"}]', '{"action":["open"]}', '{"action":true}', '{"action":null}', '{}', '[]', 'null', '"open"', '5', 'not json', '', '{"action":"open"} x') |
    ForEach-Object { Test-Request $o $_ $o }

function Manifest($text) { $p = Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString() + '.json'); [IO.File]::WriteAllText($p, $text); $p }
$made = @()
$case = [ordered]@{
    good = ('{"allowed_origins":["' + $o + '"]}')
    two = ('{"allowed_origins":["' + $o + '","chrome-extension://' + ('b' * 32) + '/"]}')
    wildcard = '{"allowed_origins":["chrome-extension://*/"]}'
    upper = ('{"allowed_origins":["chrome-extension://' + ('A' * 32) + '/"]}')
    noslash = ('{"allowed_origins":["chrome-extension://' + ('a' * 32) + '"]}')
    short = ('{"allowed_origins":["chrome-extension://' + ('a' * 31) + '/"]}')
    hexid = ('{"allowed_origins":["chrome-extension://' + ('q' * 32) + '/"]}')
    http = '{"allowed_origins":["https://de.aipass.net/"]}'
    none = '{"name":"x"}'
    notjson = 'nope'
}
$out.allowed = [ordered]@{}
foreach ($k in $case.Keys) { $p = Manifest $case[$k]; $made += $p; $out.allowed[$k] = Get-AllowedOrigin $p }
$out.allowed.missing = Get-AllowedOrigin (Join-Path ([IO.Path]::GetTempPath()) 'no-such-manifest.json')
$made | Remove-Item -Force

# Invoke-Open: with the launcher mutex present it is ok without even looking at the Desktop; without it a missing shortcut is false.
$empty = Join-Path ([IO.Path]::GetTempPath()) ('ocaip-' + [guid]::NewGuid())
[void](New-Item -ItemType Directory -Path $empty)
$name = 'Local\OcAiPassTest.' + [guid]::NewGuid()
$out.open_no_mutex_no_lnk = Invoke-Open $empty $name
$m = New-Object System.Threading.Mutex($true, $name)
$event = [System.Threading.EventWaitHandle]::new($false, 'AutoReset', ($name + 'Show'))
$out.open_running = Invoke-Open $empty $name
$out.raised_existing = $event.WaitOne(0)
$event.Dispose()
$m.ReleaseMutex(); $m.Dispose()
$out.open_after_release = Invoke-Open $empty $name
Remove-Item $empty -Force

$ms = New-Object System.IO.MemoryStream; Write-Reply $ms $true; $out.reply_true = ($ms.ToArray() | ForEach-Object { [int]$_ })
$ms = New-Object System.IO.MemoryStream; Write-Reply $ms $false; $out.reply_false = ($ms.ToArray() | ForEach-Object { [int]$_ })

$j = New-ManifestJson $('__ID__') 'C:\MockLocalAppData\OpenCode-AiPASS\native-host.cmd' | ConvertFrom-Json
$out.manifest = [ordered]@{ name = $j.name; type = $j.type; path = $j.path; origins = @($j.allowed_origins); keys = @($j.PSObject.Properties.Name) }
'RESULT=' + ($out | ConvertTo-Json -Depth 6 -Compress)
"""


@unittest.skipUnless(shutil.which("powershell.exe"), "Windows PowerShell not reachable")
class NativeHostFunctionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        host = (WIN_DIR / "native-host.ps1").read_text()
        install = (WIN_DIR / "install-native.ps1").read_text()
        funcs = "\n".join([ps_function(host, n) for n in ("Read-Frame", "Get-AllowedOrigin", "Test-Request", "Invoke-Open", "Write-Reply")]
                          + [ps_function(install, "New-ManifestJson")])
        script = HARNESS.replace("__FUNCTIONS__", funcs).replace("__ID__", ID)
        encoded = base64.b64encode(script.encode("utf-16-le")).decode()
        run = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                             capture_output=True, text=True, timeout=120)
        line = next((l for l in run.stdout.splitlines() if l.startswith("RESULT=")), None)
        if line is None:
            raise AssertionError("harness failed: " + run.stderr[-800:] + run.stdout[-400:])
        cls.r = json.loads(line[7:])

    def test_frame_reader_is_bounded_and_strict(self):
        r = self.r
        self.assertEqual(r["read_good"], '{"action":"open"}')
        for k in ("read_empty", "read_short_head", "read_len1", "read_len_over", "read_len_huge", "read_truncated", "read_bad_utf8"):
            self.assertIsNone(r[k], k)
        self.assertEqual(r["read_len_max"], 256)
        self.assertEqual(r["over_body_unread"], 4)  # an over-limit body is never read
        self.assertEqual(r["one_frame_consumed"], 4 + 17)

    def test_only_the_pinned_origin_and_the_exact_action_pass(self):
        r = self.r
        self.assertTrue(r["req_good"])
        self.assertTrue(r["req_spaces"])
        for k in ("req_other_origin", "req_no_origin", "req_null_origin", "req_case_origin", "req_no_allowed", "req_null_json"):
            self.assertFalse(r[k], k)
        self.assertEqual(r["req_bad"], [False] * 19)

    def test_allowed_origin_is_one_well_formed_extension_origin(self):
        a = self.r["allowed"]
        self.assertEqual(a["good"], f"chrome-extension://{ID}/")
        for k in ("two", "wildcard", "upper", "noslash", "short", "hexid", "http", "none", "notjson", "missing"):
            self.assertIsNone(a[k], k)

    def test_a_running_launcher_is_ok_and_a_missing_shortcut_is_not(self):
        r = self.r
        self.assertFalse(r["open_no_mutex_no_lnk"])
        self.assertTrue(r["open_running"])
        self.assertFalse(r["raised_existing"])
        self.assertFalse(r["open_after_release"])

    def test_replies_are_length_prefixed_json(self):
        for k, body in (("reply_true", b'{"ok":true}'), ("reply_false", b'{"ok":false}')):
            self.assertEqual(bytes(self.r[k]), len(body).to_bytes(4, "little") + body)

    def test_manifest_pins_one_origin_and_the_installed_cmd(self):
        m = self.r["manifest"]
        self.assertEqual((m["name"], m["type"]), ("net.aipass.opencode_desktop", "stdio"))
        self.assertEqual(m["origins"], [f"chrome-extension://{ID}/"])
        self.assertTrue(m["path"].endswith("native-host.cmd"))
        self.assertEqual(sorted(m["keys"]), sorted(["name", "description", "path", "type", "allowed_origins"]))


class NativeHostStaticTests(unittest.TestCase):
    def setUp(self):
        self.host = (WIN_DIR / "native-host.ps1").read_text()
        self.install = (WIN_DIR / "install-native.ps1").read_text()

    def test_install_validates_id_and_browser_allowlist(self):
        pat = re.search(r"ValidatePattern\('([^']+)'\)", self.install).group(1)
        self.assertTrue(re.fullmatch(pat, ID))
        for bad in ("", "a" * 31, "a" * 33, "q" * 32, "A" * 32, "*", "a" * 32 + "\n", "a" * 31 + "/"):
            self.assertIsNone(re.fullmatch(pat, bad), bad)
        self.assertIn("Mandatory", self.install.split("$ErrorActionPreference")[0])
        self.assertRegex(
            self.install,
            r"\[ValidateSet\('Chromium',\s*'Chrome',\s*'Edge',\s*'Brave'\)\]\[string\]\$Browser\s*=\s*'Chromium'",
        )
        keys = re.findall(r"Software\\[^\s'\"]+", self.install)
        self.assertTrue(keys)
        self.assertEqual(set(keys), ALLOWED_KEYS)
        self.assertNotRegex(self.install, r"HKLM|LocalMachine|RunAs|-Verb|Start-Process|\*\*")

    def test_install_and_uninstall_only_touch_their_own_key_and_files(self):
        self.assertEqual(self.install.count("DeleteSubKey"), 1)
        self.assertNotIn("DeleteSubKeyTree", self.install)
        self.assertIn("$cur -ne $Manifest", self.install)  # both paths refuse a key that points elsewhere
        self.assertIn("-not (Get-ChildItem", self.install)  # the shared folder (mobile.ps1) is only removed when empty

    def test_host_has_no_command_surface_and_pins_the_launcher(self):
        for bad in ("Invoke-Expression", "iex ", "Start-Process", "cmd /c", "Add-Type", "[Diagnostics.Process]", "System.Diagnostics.Process", "-Command"):
            self.assertNotIn(bad, self.host)
        self.assertEqual(self.host.count("ShellExecute("), 1)
        self.assertIn("$lnk = Join-Path $desktopDir $ShortcutName", self.host)
        self.assertIn("$ShortcutName = 'AiPASS Bridge.lnk'", self.host)
        self.assertNotIn("opencode-desktop", self.host)
        self.assertIn("$MutexName = 'Local\\OpenCodeAiPASS.Mobile'", self.host)
        self.assertIn("Invoke-Host ([string]$args[0])", self.host)

    def test_cmd_passes_only_the_origin_and_no_execution_policy_override(self):
        cmd = (WIN_DIR / "native-host.cmd").read_text()
        self.assertIn('-File "%~dp0native-host.ps1" "%~1"', cmd)
        self.assertNotIn("Bypass", cmd + self.host + self.install)

    def test_files_are_ascii(self):
        for f in ("native-host.ps1", "native-host.cmd", "install-native.ps1"):
            (WIN_DIR / f).read_text().encode("ascii")


if __name__ == "__main__":
    unittest.main()
