# `aipass-opencode-bridge` Public Repository Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the standalone, clean-history, public-ready `aipass-opencode-bridge` repository supporting Mode 1 (Local PC for OpenCode CLI/Web/Serve + T3 Code) and Mode 2 (24/7 Server via Docker Compose or bare-metal Linux `systemd` with automatic pre-send-only local browser fallback).

**Architecture:** Migrate the proven core bridge, OpenAI text-to-tool adapter, upstream router, T3 Code backend, credit CLI, and MV3 Chromium extension from the source `$SOURCE_BRIDGE_DIR` into a clean repository layout (`root` runtime + `extension/` + `client/` + `deploy/docker/` + `deploy/systemd/` + `docs/` + `tests/`). Apply the 5 deferred polish fixes and cross-platform/genericization updates test-first, add turnkey Docker Compose and Linux/LXC `systemd` deployments, and gate the entire repository with automated deploy, syntax, config, and privacy/secret hygiene tests.

**Tech Stack:** Python 3.11+ (`aiohttp>=3.11,<4`, `jsonschema>=4.19,<5`, `pytest`/`unittest`), Node.js (`node --test`), Bash, PowerShell 5.1 (pure ASCII for optional Windows+WSL helpers), Docker Compose + Playwright Chrome for Testing + Xvfb + on-demand loopback noVNC, `systemd --user`.

**Spec:** `docs/superpowers/specs/2026-12-20-public-repo-design.md`

## Global Constraints

- Clean git history from commit 1: zero personal usernames, zero private RFC 1918 / CGNAT IPs, zero personal tailnet hostnames, zero real secrets, zero scratch paths, and zero unrelated coordinator files.
- Never publish or push to GitHub automatically; all work stays local until explicit user approval.
- Preserve MIT license attribution (`github.com/niawjunior/aipass-bridge@5e19e78`, MIT) and prominent AiPASS Terms §3.4 compliance notice.
- Never expose `/extension` (`:47837`) or raw VNC (`:5900`) outside loopback (`127.0.0.1`); never auto-start VNC on container/service boot; never run container Chromium/bridge as `root`.
- Never log `pair-pin`, `api-key`, `OPENCODE_SERVER_PASSWORD`, or browser cookies to stdout, container logs, process `argv`, or git.
- Never duplicate-submit prompts to AiPASS on any post-connect failure or client retry (strict pre-send-only local fallback).
- Never break any running files on existing local or remote setups; work exclusively inside this repository (and temp directories in tests).
- Every shell command during execution runs through `rtk` (`rtk proxy ...` when piping/grepping full output); apply ponytail rules (smallest complete change, reuse before writing, no speculative abstraction).

## Review Focus

1. **Non-regular `upstream.json` (symlink or directory) in `load_upstream`**: Calling `chmod(0o600)` on a non-regular path can fail or mutate an unintended target; `load_upstream` must guard `chmod(0o600)` with `stat.S_ISREG(st.st_mode)` and return `None` cleanly on a directory. *(Pinned in Task 2, `tests/test_upstream.py`.)*
2. **Client disconnect mid-SSE stream in `UpstreamRouter._stream`**: When OpenCode or T3 Code aborts an in-flight stream (`ConnectionError` during `out.write`), `_stream` must close the upstream connection immediately and return `out` quietly without raising an unhandled exception, while still cancelling and re-raising `asyncio.CancelledError`. *(Pinned in Task 2, `tests/test_upstream.py`.)*
3. **Unreachable `upstream.json` or `--no-upstream` during CLI `launch()`**: If a user configures `upstream.json` and goes offline, `opencode-aipass` must fall back cleanly to waiting for local browser pairing without crashing; `--no-upstream` must skip remote probing altogether. *(Pinned in Task 2, `tests/test_bridge.py`.)*
4. **Running `desktop()` / `mobile.py` on macOS (`sys.platform != "linux"`)**: Linux `prctl(PR_SET_PDEATHSIG)` does not exist on macOS; `die_with_parent()` must be a safe no-op on non-Linux platforms. *(Pinned in Task 2, `tests/test_desktop.py`.)*
5. **Docker healthcheck before first-time VNC login/pairing & `argv` token hygiene**: Before initial pairing, `/healthz` returns HTTP 200 with `connected: false`; `deploy/docker/healthcheck.sh` must exit `0` on HTTP 200 (even when `connected: false`), exit non-zero on `401` or unreachable bridge, and pass the Bearer header via `curl -fsS -K -` stdin so `api-key` never appears in `ps` / `argv`. *(Pinned in Task 4, `tests/test_deploy.py`.)*

---

### Task 1: Core Bridge, Extension & Baseline Test Suite Migration

**Files:**
- Create: `.gitignore`, `LICENSE`, `requirements.txt`
- Create: `bridge.py`, `protocol.py`, `upstream.py`, `mobile.py`, `v2shim.py`, `credit.py`
- Create: `extension/manifest.json`, `extension/open.js`, `extension/connect.html`, `extension/connect.mjs`, `extension/aipass-page.mjs`, `extension/LICENSE`
- Create: `tests/test_bridge.py`, `tests/test_server.py`, `tests/test_upstream.py`, `tests/test_mobile.py`, `tests/test_credit_cli.py`, `tests/test_credit_display.py`, `tests/test_desktop.py`
- Create: `tests/connect.test.mjs`, `tests/desktop.test.mjs`, `tests/open.test.mjs`, `tests/page.test.mjs`, `tests/refresh.test.mjs`, `tests/testpool.mjs`

**Interfaces:**
- Consumes: Source files from `$SOURCE_BRIDGE_DIR` (supplied by the coordinator).
- Produces: Clean root-level Python modules (`bridge`, `protocol`, `upstream`, `mobile`, `v2shim`, `credit`), MV3 `extension/`, and working baseline tests under `tests/` using `REPO_ROOT = Path(__file__).resolve().parent.parent` and `../extension/` imports.

- [ ] **Step 1: Migrate baseline Python and Node tests into `tests/` (TDD red baseline)**

Copy `test_bridge.py`, `test_server.py`, `test_upstream.py`, `test_mobile.py`, `test_credit_cli.py`, `test_credit_display.py`, `test_desktop.py`, `connect.test.mjs`, `desktop.test.mjs`, `open.test.mjs`, `page.test.mjs`, `refresh.test.mjs`, and `testpool.mjs` from `$SOURCE_BRIDGE_DIR` into `tests/`. Update relative paths for the `tests/` directory:
- In `tests/*.test.mjs`: change `./extension/` imports and `new URL('./extension/...', import.meta.url)` to `../extension/`.
- In `tests/test_desktop.py`: set `HERE = Path(__file__).resolve().parent.parent` so `LifetimeTests` inserts the repo root on `sys.path`.
- In `tests/test_upstream.py` and `tests/test_mobile.py`: replace any personal hostname fixture with `https://aipass-bridge.example.ts.net`, and point `REPO_ROOT = Path(__file__).resolve().parent.parent` for `mobile.py` / `v2shim.py` executable checks. Temporarily keep Windows `mobile.ps1` launcher assertions skipped or deferred until Task 3 creates `client/windows/mobile.ps1` (do NOT import `test_native.py` yet — Task 3 owns `client/windows/` and `tests/test_native.py`).

- [ ] **Step 2: Run tests to verify they fail before runtime migration**

Run: `rtk proxy bash -c 'PYTHONPATH=. pytest tests/test_bridge.py tests/test_server.py -v'`
Expected: FAIL with `ModuleNotFoundError: No module named 'bridge'`.

Run: `rtk proxy node --test tests/*.test.mjs`
Expected: FAIL with `ERR_MODULE_NOT_FOUND` / `ENOENT` for `../extension/...`.

- [ ] **Step 3: Copy runtime modules, extension, `requirements.txt`, `LICENSE`, and `.gitignore`**

- Copy `bridge.py`, `protocol.py`, `upstream.py`, `mobile.py`, `v2shim.py`, `credit.py`, `requirements.txt`, and `extension/*` from `$SOURCE_BRIDGE_DIR` into the repository root and `extension/`. Ensure `bridge.py`, `mobile.py`, `v2shim.py`, and `credit.py` retain executable permissions (`chmod +x`).
- Create root `LICENSE`: MIT License (2026) preserving upstream attribution to `github.com/niawjunior/aipass-bridge@5e19e78` (MIT).
- Create `.gitignore`: ignore `__pycache__/`, `*.pyc`, `.pytest_cache/`, `.venv/`, `*.egg-info/`, `.DS_Store`, `upstream.json`, `api-key`, `pair-pin`, `server-password`, `desktop-trust.json`, `*.sock`.

- [ ] **Step 4: Run migrated Python and Node suites to verify they pass**

Run: `rtk proxy bash -c 'PYTHONPATH=. pytest tests/test_bridge.py tests/test_server.py tests/test_upstream.py tests/test_credit_cli.py tests/test_credit_display.py tests/test_desktop.py tests/test_mobile.py -k "not LauncherFileTests and not SlimLauncherFunctionTests" -v'`
Expected: PASS (0 failures).

Run: `rtk proxy node --test tests/*.test.mjs`
Expected: PASS (all Node test files pass).

- [ ] **Step 5: Commit**

```bash
rtk git add -- .gitignore LICENSE requirements.txt bridge.py protocol.py upstream.py mobile.py v2shim.py credit.py extension/ tests/
rtk git commit -m "feat: migrate core bridge, extension, and baseline tests"
```

---

### Task 2: Core Bridge, Upstream, Credit & Binary Discovery Polish

**Files:**
- Modify: `bridge.py`
- Modify: `upstream.py`
- Modify: `credit.py`
- Modify: `v2shim.py`
- Modify: `mobile.py`
- Test: `tests/test_server.py`, `tests/test_bridge.py`, `tests/test_upstream.py`, `tests/test_credit_cli.py`, `tests/test_desktop.py`, `tests/test_mobile.py`

**Interfaces:**
- Consumes: Baseline modules from Task 1 (`bridge`, `upstream`, `credit`, `v2shim`, `mobile`).
- Produces:
  - `bridge.parse_args(argv: list[str] | None = None) -> argparse.Namespace` (adds `--no-upstream` for CLI mode; rejects `--port == --extension-port` in `--server` mode).
  - `bridge.default_upstream_dir() -> Path` (`${XDG_STATE_HOME:-~/.local/state}/opencode-aipass-mobile`).
  - `bridge.launch(args, port: int = PORT, upstream_dir: Path | None = None, spawn_fn=None) -> int` (loads `upstream.json` unless `args.no_upstream`, spawns immediately on healthy probe while keeping `/extension` mounted for pre-send-only local fallback, waits for local pairing when absent/unreachable).
  - `bridge.die_with_parent() -> None` (guarded by `sys.platform == "linux"`).
  - `upstream.load_upstream(root: Path) -> UpstreamConfig | None` (guards `chmod(0o600)` with `stat.S_ISREG(st.st_mode)`).
  - `upstream.FALLBACK_OFFLINE_MSG: str` (generic Thai message referencing `remote server` and `เบราว์เซอร์`, zero host/browser hardcodes).
  - `credit.MSG_OFFLINE: str` (references `AiPASS Bridge`, not `OpenCode AiPASS (Desktop V2)`).
  - `v2shim.resolve_opencode_bin(root: Path = ROOT, environ=None) -> Path | None` (resolution order: `OPENCODE_BIN` env var -> `root / "bin/opencode"` -> `shutil.which("opencode")`), reused by `mobile.run(...)`.

- [ ] **Step 1: Write failing tests for all 5 polish fixes, CLI upstream routing, macOS guard, and binary discovery**

Add targeted tests:
1. In `tests/test_server.py`:
   ```python
   def test_server_rejects_equal_api_and_extension_ports(self):
       with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
           bridge.parse_args(["--server", "--port", "47837", "--extension-port", "47837"])
       self.assertEqual(cm.exception.code, 2)
   ```
2. In `tests/test_bridge.py`:
   - `test_launch_uses_healthy_upstream_immediately_and_keeps_extension_fallback`: writes `upstream.json` pointing to a mock `/v1/models` server in a temp `upstream_dir`, calls `await bridge.launch(bridge.parse_args([]), port=free_port(), upstream_dir=tmp, spawn_fn=fake_spawn)`, asserts `fake_spawn` ran without waiting for local extension pairing, `bridge.models` populated from remote, stderr logged the active remote route, and `/extension` remained mounted.
   - `test_launch_falls_back_to_local_when_upstream_unreachable_or_disabled`: verifies both an unreachable `upstream.json` and `bridge.parse_args(["--no-upstream"])` wait for local browser pairing and spawn after WS handshake.
3. In `tests/test_desktop.py`:
   ```python
   def test_die_with_parent_is_noop_on_non_linux(self):
       with mock.patch.object(sys, "platform", "darwin"):
           bridge.die_with_parent()  # must not touch ctypes/prctl
   ```
4. In `tests/test_upstream.py`:
   - `test_load_upstream_skips_chmod_on_non_regular_file_and_rejects_directory`: creates a symlink to a valid `upstream.json` (`0o644`) and mocks `Path.chmod` (or uses `lstat` vs `stat` / FIFO / directory) — specifically test (a) a directory named `upstream.json` returns `None` without calling `chmod`, and (b) a FIFO or patched `st_mode` without `S_IFREG` does not call `chmod(0o600)`.
   - `test_stream_returns_quietly_on_client_connection_error_and_closes_upstream`: mocks `out.write` raising `ConnectionResetError` mid-stream, asserts `UpstreamRouter._stream` returns the `StreamResponse` without raising and calls `resp.close()`, while `asyncio.CancelledError` still closes `resp` and re-raises.
   - `test_fallback_offline_msg_is_generic`: asserts `"remote server"` and `"เบราว์เซอร์"` in `upstream.FALLBACK_OFFLINE_MSG`, and asserts no host-specific or Dia-specific substrings exist.
5. In `tests/test_credit_cli.py`:
   ```python
   def test_offline_message_references_aipass_bridge(self):
       self.assertIn("AiPASS Bridge", credit.MSG_OFFLINE)
       self.assertNotIn("Desktop V2", credit.MSG_OFFLINE)
   ```
6. In `tests/test_mobile.py`:
   - `test_resolve_opencode_bin_precedence_and_fallback`: tests `v2shim.resolve_opencode_bin(root, environ)` precedence: (1) `OPENCODE_BIN` wins over `root/bin/opencode` and `PATH`, (2) `root/bin/opencode` wins over `PATH`, (3) `PATH` `opencode` is found when isolated binary is absent, (4) returns `None` when none exist.
   - `test_mobile_run_uses_resolve_opencode_bin`: verifies `mobile.run(...)` succeeds when `OPENCODE_BIN` points to an executable even if `V2_BIN` does not exist, and emits `v2-not-found` when `resolve_opencode_bin` returns `None`.
   - Update existing `RunTests` / `UpstreamRoutingTests` setup in `tests/test_mobile.py` to patch `v2shim.resolve_opencode_bin` (or `OPENCODE_BIN`) cleanly.

- [ ] **Step 2: Run the new tests to verify they fail**

Run: `rtk proxy bash -c 'PYTHONPATH=. pytest tests/test_server.py tests/test_bridge.py tests/test_upstream.py tests/test_credit_cli.py tests/test_desktop.py tests/test_mobile.py -k "equal_api_and_extension_ports or launch_uses_healthy_upstream or launch_falls_back or die_with_parent or skips_chmod or client_connection_error or fallback_offline_msg_is_generic or offline_message_references or resolve_opencode_bin" -v'`
Expected: FAIL across all newly added test cases.

- [ ] **Step 3: Implement minimal changes in `bridge.py`, `upstream.py`, `credit.py`, `v2shim.py`, and `mobile.py`**

- **`bridge.py`**:
  - Extract `parse_args(argv=None)` with `--no-upstream` (`action="store_true"`, incompatible with `--desktop`/`--desktop-forget`/`--server`); validate `if args.server and args.port == args.extension_port: parser.error("--port and --extension-port must differ in --server mode")`.
  - Add `default_upstream_dir() -> Path` returning `Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "opencode-aipass-mobile"`.
  - Update `launch(args, port=PORT, upstream_dir=None, spawn_fn=None)`: lazily `from upstream import UpstreamRouter, load_upstream` inside `launch` to avoid circular imports; load `upstream.json` unless `args.no_upstream`; mount `application(bridge, upstream=router)` on `127.0.0.1:port`; if `router` probes successfully, set `bridge.models`, log active remote route to `sys.stderr`, and spawn immediately without waiting for `bridge.ready.wait()`; otherwise wait for `bridge.ready.wait()` as before; always close `router` in `finally`.
  - Guard `die_with_parent()` with `if sys.platform != "linux": return`.
- **`upstream.py`**:
  - Import `stat`; in `load_upstream`, check `if not stat.S_ISREG(st.st_mode): return None` (or skip `chmod` when not regular and reject non-regular files cleanly before `read_text()` — note: using `path.lstat()` detects symlinks while `stat.S_ISREG(st.st_mode)` guards regular files; check `st = path.stat()`, guard `if stat.S_ISREG(st.st_mode) and (st.st_mode & 0o077): path.chmod(0o600)`, and return `None` if `not stat.S_ISREG(st.st_mode)`).
  - In `UpstreamRouter._stream`: separate `except ConnectionError:` (close `resp`, return `out` quietly) from `except asyncio.CancelledError:` (close `resp`, `raise`).
  - Update `FALLBACK_OFFLINE_MSG` to generic Thai copy referencing `remote server` and `เบราว์เซอร์`.
- **`credit.py`**:
  - Update `MSG_OFFLINE` to reference `AiPASS Bridge`.
- **`v2shim.py` & `mobile.py`**:
  - Add `resolve_opencode_bin(root=ROOT, environ=None) -> Path | None` in `v2shim.py` checking (1) `environ.get("OPENCODE_BIN")`, (2) `root / "bin/opencode"`, (3) `shutil.which("opencode", path=environ.get("PATH"))`. Use it in `v2shim.main()`.
  - In `mobile.py`, call `v2shim.resolve_opencode_bin()` instead of checking only `V2_BIN`, and genericize the module docstring.

- [ ] **Step 4: Run full Python & Node test suites to verify all pass**

Run: `rtk proxy bash -c 'PYTHONPATH=. pytest tests/test_bridge.py tests/test_server.py tests/test_upstream.py tests/test_credit_cli.py tests/test_credit_display.py tests/test_desktop.py tests/test_mobile.py -k "not LauncherFileTests and not SlimLauncherFunctionTests" -v'`
Expected: PASS (0 failures).

Run: `rtk proxy node --test tests/*.test.mjs`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
rtk git add -- bridge.py upstream.py credit.py v2shim.py mobile.py tests/
rtk git commit -m "fix: polish bridge CLI, upstream routing, credit wording, and binary discovery"
```

---

### Task 3: Cross-Platform Local Installer & Genericized Windows+WSL Client

**Files:**
- Create: `client/upstream.example.json`
- Create: `client/install-local.sh`
- Create: `client/windows/mobile.ps1`
- Create: `client/windows/native-host.ps1`
- Create: `client/windows/native-host.cmd`
- Create: `client/windows/install-native.ps1`
- Create: `tests/test_native.py`
- Create: `tests/test_deploy.py` (initial client/installer tests; extended in Tasks 4–6)
- Modify: `tests/test_mobile.py` (re-enable & update `LauncherFileTests` and `SlimLauncherFunctionTests` for `client/windows/mobile.ps1`)

**Interfaces:**
- Consumes: Root runtime scripts (`bridge.py`, `protocol.py`, `upstream.py`, `mobile.py`, `v2shim.py`, `credit.py`, `requirements.txt`, `extension/`) from Tasks 1–2; `upstream.load_upstream`.
- Produces:
  - `client/install-local.sh` (honors `AIPASS_INSTALL_DIR`, `AIPASS_BIN_DIR`, `AIPASS_SKIP_PIP=1` for offline tests; creates `opencode-aipass`, `aipass-bridge`, `aipass-credit` wrappers).
  - `client/upstream.example.json` (valid `load_upstream` JSON using RFC 5737 `198.51.100.10:47838` and `https://aipass-bridge.example.ts.net`).
  - `client/windows/{mobile.ps1,native-host.ps1,native-host.cmd,install-native.ps1}` (pure ASCII PS 5.1; `install-native.ps1` accepts `-Browser Chromium|Chrome|Edge|Brave`).

- [ ] **Step 1: Write failing tests for local installer, `upstream.example.json`, `mobile.ps1`, and `install-native.ps1`**

1. Create `tests/test_native.py` adapted from `$SOURCE_BRIDGE_DIR/test_native.py`:
   - Point `WIN_DIR = Path(__file__).resolve().parent.parent / "client" / "windows"`.
   - Update `test_install_validates_the_id_and_stays_in_hkcu_chromium` -> `test_install_validates_id_and_browser_allowlist`: assert `ValidateSet('Chromium', 'Chrome', 'Edge', 'Brave')`, default `'Chromium'`, and that every registry key path in `install-native.ps1` matches the exact 4-key allowlist:
     - `Software\Chromium\NativeMessagingHosts\`
     - `Software\Google\Chrome\NativeMessagingHosts\`
     - `Software\Microsoft\Edge\NativeMessagingHosts\`
     - `Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\`
   - Keep pure ASCII, no-admin/HKLM, no-`Bypass`, and `native-host.ps1` command-surface assertions intact.
2. Update `tests/test_mobile.py` (`LauncherFileTests` and `SlimLauncherFunctionTests`):
   - Point at `REPO_ROOT / "client" / "windows" / "mobile.ps1"`.
   - Assert `$Mobile = ''` default and dynamic WSL invocation `bash -lc 'exec "$HOME/.local/bin/aipass-bridge"'` (zero `/home/` paths).
   - Assert `$Browser` parameter (auto-detecting Dia, Chrome, Edge when unset), generic `Remote server` / `Browser` status text, and pure ASCII bytes.
   - Update `SLIM_HARNESS` to use `https://aipass-bridge.example.ts.net` and expect `Local (Browser)` / `Remote`.
3. Create `tests/test_deploy.py` with initial `ClientArtifactTests`:
   - `test_install_local_syntax_and_wrapper_generation`: runs `bash -n client/install-local.sh`, then executes `AIPASS_INSTALL_DIR=<tmp>/app AIPASS_BIN_DIR=<tmp>/bin AIPASS_SKIP_PIP=1 bash client/install-local.sh` and verifies:
     - `bridge.py`, `protocol.py`, `upstream.py`, `mobile.py`, `v2shim.py`, `credit.py`, `requirements.txt`, `extension/manifest.json` exist in `<tmp>/app`.
     - `<tmp>/bin/opencode-aipass`, `<tmp>/bin/aipass-bridge`, `<tmp>/bin/aipass-credit` exist, are executable, and exec `"$APP_DIR/.venv/bin/python"` on `bridge.py`, `mobile.py`, `credit.py` respectively.
   - `test_upstream_example_json_matches_schema_and_uses_doc_addresses`: copies `client/upstream.example.json` into a temp dir as `upstream.json`, asserts `upstream.load_upstream(tmp)` returns a valid `UpstreamConfig`, and asserts URLs use RFC 5737 / `.example.ts.net` (no private IPs).

- [ ] **Step 2: Run the new tests to verify they fail**

Run: `rtk proxy bash -c 'PYTHONPATH=. pytest tests/test_native.py tests/test_deploy.py tests/test_mobile.py -k "LauncherFileTests or SlimLauncherFunctionTests or test_native or ClientArtifactTests" -v'`
Expected: FAIL with `FileNotFoundError` for `client/` files.

- [ ] **Step 3: Implement `client/upstream.example.json`, `client/install-local.sh`, and `client/windows/*`**

- **`client/upstream.example.json`**:
  ```json
  {
    "urls": [
      "https://aipass-bridge.example.ts.net",
      "http://198.51.100.10:47838"
    ],
    "key": "REPLACE_WITH_YOUR_API_KEY_AT_LEAST_32_CHARS",
    "connect_timeout": 2.5
  }
  ```
- **`client/install-local.sh`** (`chmod +x`):
  - `set -euo pipefail`; verifies `python3` exists and version `>= 3.11`.
  - Copies `bridge.py`, `protocol.py`, `upstream.py`, `mobile.py`, `v2shim.py`, `credit.py`, `requirements.txt`, and `extension/` into `APP_DIR="${AIPASS_INSTALL_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/aipass-opencode-bridge}"`.
  - Creates `"$APP_DIR/.venv"` if missing (`python3 -m venv`) and runs `"$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"` unless `AIPASS_SKIP_PIP=1`.
  - Writes executable wrappers `opencode-aipass`, `aipass-bridge`, `aipass-credit` into `BIN_DIR="${AIPASS_BIN_DIR:-$HOME/.local/bin}"`.
  - Prints concise next steps (load `extension/` in `chrome://extensions`, open `https://de.aipass.net/chat`, run `opencode-aipass` or `aipass-bridge`).
- **`client/windows/mobile.ps1`** (pure ASCII PS 5.1):
  - Params: `[string]$Distro = 'Ubuntu'`, `[string]$Mobile = ''`, `[string]$Browser = ''`, `[string]$Marker = 'https://de.aipass.net/chat#opencode-aipass'`.
  - When `$Mobile` is empty, `wsl.exe` arguments use `-d $Distro --cd ~ -- bash -lc 'exec "$HOME/.local/bin/aipass-bridge"'`; when set, `-d $Distro --cd ~ --exec $Mobile`.
  - Add `Resolve-Browser` helper: if `$Browser` is set, use it; else return first existing path among Dia (`%LOCALAPPDATA%\Microsoft\WindowsApps\Dia.exe`), Chrome (`%ProgramFiles%\Google\Chrome\Application\chrome.exe`, `%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe`), Edge (`%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe`, `%ProgramFiles%\Microsoft\Edge\Application\msedge.exe`).
  - Genericize all labels/status messages to `Remote server` / `Browser`.
- **`client/windows/native-host.ps1` & `client/windows/native-host.cmd`**: copy from `$SOURCE_BRIDGE_DIR` (pure ASCII, verify zero host/user hardcodes).
- **`client/windows/install-native.ps1`** (pure ASCII PS 5.1):
  - Add `[ValidateSet('Chromium', 'Chrome', 'Edge', 'Brave')][string]$Browser = 'Chromium'` mapped via hashtable strictly to the 4 `Software\...\NativeMessagingHosts\$HostName` keys.

- [ ] **Step 4: Run tests to verify all pass**

Run: `rtk proxy bash -c 'PYTHONPATH=. pytest tests/test_native.py tests/test_mobile.py tests/test_deploy.py -v'`
Expected: PASS (0 failures; PowerShell harness tests skip gracefully on Linux if `powershell.exe` is absent, while all static/installer/schema tests pass).

- [ ] **Step 5: Commit**

```bash
rtk git add -- client/ tests/test_native.py tests/test_mobile.py tests/test_deploy.py
rtk git commit -m "feat: add cross-platform local installer and genericized Windows client"
```

---

### Task 4: Mode 2A — Docker Compose 24/7 Server Deployment (`deploy/docker/`)

**Files:**
- Create: `deploy/docker/Dockerfile`
- Create: `deploy/docker/docker-compose.yml`
- Create: `deploy/docker/entrypoint.sh`
- Create: `deploy/docker/aipass-vnc.sh`
- Create: `deploy/docker/healthcheck.sh`
- Modify: `tests/test_deploy.py`

**Interfaces:**
- Consumes: Root `bridge.py`, `protocol.py`, `requirements.txt`, and `extension/` from Tasks 1–2.
- Produces: Turnkey `deploy/docker/` build context (`docker compose -f deploy/docker/docker-compose.yml up -d`) with non-root `aipass` user, authenticated stdin-only healthcheck `/usr/local/bin/aipass-healthcheck`, and on-demand loopback-published `/usr/local/bin/aipass-vnc`.

- [ ] **Step 1: Write failing Docker deployment tests in `tests/test_deploy.py`**

Add `DockerDeployTests` to `tests/test_deploy.py`:
- `test_docker_scripts_pass_bash_n`: `bash -n` on `entrypoint.sh`, `aipass-vnc.sh`, `healthcheck.sh`, and assert all three are executable (`os.X_OK`).
- `test_dockerfile_security_and_structure`: asserts `FROM python:3.12-slim`, `PLAYWRIGHT_BROWSERS_PATH=/ms-playwright`, `USER aipass`, `HEALTHCHECK` invoking `/usr/local/bin/aipass-healthcheck`, installs `xvfb`/`x11vnc`/`novnc`/`websockify`/`curl`, copies `bridge.py`, `protocol.py`, `requirements.txt`, `extension/`, and contains NO hardcoded Playwright revision (`chromium-\d+`).
- `test_docker_compose_ports_volumes_and_config`:
  - Asserts `47837` does not appear in any `ports:` mapping, VNC `6080` is bound strictly to `127.0.0.1:`, API `47838` defaults to `127.0.0.1`, `shm_size: "1gb"`, `init: true`, `restart: unless-stopped`, and named volumes `aipass-state` + `aipass-chrome-profile` are mounted at `/data/state` and `/data/chrome-profile`.
  - When `docker` CLI is available (`shutil.which("docker")`), runs `docker compose -f deploy/docker/docker-compose.yml config` and asserts exit code `0`.
- `test_entrypoint_and_vnc_invariants`:
  - `entrypoint.sh` searches both `chrome-linux/chrome` and `chrome-linux64/chrome` under `$PLAYWRIGHT_BROWSERS_PATH`, sets `0700` on `/data/state` and `/data/chrome-profile`, launches `Xvfb` with `-nolisten tcp`, passes `--load-extension=/app/extension`, uses `wait -n` + `INT`/`TERM` trap, and never starts `x11vnc` or `websockify`.
  - `aipass-vnc.sh` binds `x11vnc` with `-localhost -rfbport 5900`, runs `websockify --web /usr/share/novnc 0.0.0.0:6080 127.0.0.1:5900`, cleans stale processes, and traps `EXIT INT TERM HUP`.
- `test_healthcheck_uses_stdin_config_and_handles_auth_and_unpaired_200`:
  - Static check: `healthcheck.sh` uses `curl` with `-K -` (never `-H "Authorization: ..."`).
  - Functional test: starts a local `aiohttp` mock `/healthz` requiring Bearer `<key>`, runs `healthcheck.sh` with `XDG_STATE_HOME=<tmp>` and `AIPASS_HEALTHZ_URL=http://127.0.0.1:<port>/healthz`:
    - Returns exit `0` when `/healthz` returns `200 {"connected": false, "models": 0, "selected": null}` with matching `api-key`.
    - Returns non-zero when `api-key` is wrong (`401`) or missing.

- [ ] **Step 2: Run Docker tests to verify they fail**

Run: `rtk proxy bash -c 'PYTHONPATH=. pytest tests/test_deploy.py -k DockerDeployTests -v'`
Expected: FAIL with `FileNotFoundError` for `deploy/docker/*`.

- [ ] **Step 3: Implement `deploy/docker/` files**

- **`deploy/docker/Dockerfile`**:
  - `FROM python:3.12-slim`
  - `ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright XDG_STATE_HOME=/data/state AIPASS_PROFILE_DIR=/data/chrome-profile AIPASS_DISPLAY=:98`
  - Install `xvfb x11vnc novnc websockify ca-certificates curl` via `apt-get`, clean apt lists.
  - Install `requirements.txt` + `playwright`, run `playwright install --with-deps chromium`, ensure `/ms-playwright` is world-readable (`chmod -R a+rX /ms-playwright`).
  - Create non-root user `aipass` (UID 1000) and `/data/state`, `/data/chrome-profile` owned by `aipass:aipass`.
  - Copy `bridge.py`, `protocol.py`, `requirements.txt`, `extension/` into `/app`; install `deploy/docker/entrypoint.sh` to `/app/entrypoint.sh`, `deploy/docker/aipass-vnc.sh` to `/usr/local/bin/aipass-vnc`, `deploy/docker/healthcheck.sh` to `/usr/local/bin/aipass-healthcheck` (`0755`).
  - `USER aipass`, `WORKDIR /app`, `HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD ["/usr/local/bin/aipass-healthcheck"]`, `ENTRYPOINT ["/app/entrypoint.sh"]`.
- **`deploy/docker/healthcheck.sh`** (`chmod +x`):
  - Reads `${XDG_STATE_HOME:-/data/state}/opencode-aipass-server/api-key`, exits `1` if missing/empty, sends `header = "Authorization: Bearer <key>"` to `curl -fsS --max-time 4 -K - "${AIPASS_HEALTHZ_URL:-http://127.0.0.1:47838/healthz}" >/dev/null`.
- **`deploy/docker/entrypoint.sh`** (`chmod +x`):
  - Creates `$XDG_STATE_HOME` and `$AIPASS_PROFILE_DIR` with `0700`.
  - Dynamically finds Playwright `chrome` binary (`chrome-linux/chrome` or `chrome-linux64/chrome`) under `$PLAYWRIGHT_BROWSERS_PATH`.
  - Cleans stale `/tmp/.X${disp_num}-lock`, starts `Xvfb "$AIPASS_DISPLAY" -screen 0 1280x900x24 -nolisten tcp`, waits for `/tmp/.X11-unix/X${disp_num}`.
  - Launches Chrome for Testing with `--load-extension=/app/extension`, `--disable-extensions-except=/app/extension`, `--user-data-dir="$AIPASS_PROFILE_DIR"`, `--no-sandbox`, `--disable-dev-shm-usage`, `--disable-gpu`, `--disable-background-timer-throttling`, `--disable-renderer-backgrounding`, `https://de.aipass.net/chat#opencode-aipass`.
  - Launches `python3 /app/bridge.py --server --host 0.0.0.0 --port 47838 --extension-port 47837 --footer` (appending optional `AIPASS_BRIDGE_ARGS`).
  - Traps `INT`/`TERM` to clean up child PIDs; `wait -n` exits non-zero if any critical process dies.
- **`deploy/docker/aipass-vnc.sh`** (`chmod +x`):
  - On-demand only; kills stale user `websockify`/`x11vnc`, traps `EXIT INT TERM HUP`, starts `x11vnc -display "$AIPASS_DISPLAY" -localhost -rfbport 5900 -forever -shared -nopw` and `websockify --web /usr/share/novnc 0.0.0.0:6080 127.0.0.1:5900`.
- **`deploy/docker/docker-compose.yml`**:
  - Service `aipass-bridge` with `build: { context: ../.., dockerfile: deploy/docker/Dockerfile }`, `restart: unless-stopped`, `shm_size: "1gb"`, `init: true`, loopback-default API port `"${AIPASS_BIND_HOST:-127.0.0.1}:${AIPASS_API_PORT:-47838}:47838"`, loopback-only VNC port `"127.0.0.1:${AIPASS_VNC_PORT:-6080}:6080"`, and named volumes `aipass-state:/data/state` and `aipass-chrome-profile:/data/chrome-profile`.

- [ ] **Step 4: Run Docker deployment tests and compose config validation**

Run: `rtk proxy bash -c 'PYTHONPATH=. pytest tests/test_deploy.py -k DockerDeployTests -v'`
Expected: PASS (0 failures).

Run: `rtk proxy docker compose -f deploy/docker/docker-compose.yml config`
Expected: Exit code `0` with rendered compose config showing loopback ports and named volumes.

- [ ] **Step 5: Commit**

```bash
rtk git add -- deploy/docker/ tests/test_deploy.py
rtk git commit -m "feat: add Docker Compose 24/7 server deployment"
```

---

### Task 5: Mode 2B — Bare-Metal Linux / Proxmox LXC `systemd` Deployment (`deploy/systemd/`)

**Files:**
- Create: `deploy/systemd/start-chrome.sh`
- Create: `deploy/systemd/aipass-vnc`
- Create: `deploy/systemd/aipass-bridge-server.service`
- Create: `deploy/systemd/aipass-chrome.service`
- Create: `deploy/systemd/install-server.sh`
- Modify: `tests/test_deploy.py`

**Interfaces:**
- Consumes: Root `bridge.py`, `protocol.py`, `requirements.txt`, and `extension/` from Tasks 1–2.
- Produces: Bare-metal Linux / LXC installer (`deploy/systemd/install-server.sh`), `%h`-templated `systemd --user` units, dynamic-Chrome launcher (`start-chrome.sh`), and loopback-only on-demand `aipass-vnc`.

- [ ] **Step 1: Write failing systemd deployment tests in `tests/test_deploy.py`**

Add `SystemdDeployTests` to `tests/test_deploy.py`:
- `test_systemd_scripts_pass_bash_n_and_executable`: `bash -n` and `os.X_OK` on `install-server.sh`, `start-chrome.sh`, and `aipass-vnc`.
- `test_systemd_units_parse_and_use_percent_h`: parses `aipass-bridge-server.service` and `aipass-chrome.service` with `configparser.ConfigParser(strict=False)`, asserts `[Unit]`, `[Service]`, `[Install]` exist, asserts `%h` is used and zero `/home/` paths appear, asserts `aipass-bridge-server.service` defaults `AIPASS_BIND_HOST=127.0.0.1` and passes `--port 47838 --extension-port 47837 --footer`.
- `test_start_chrome_and_vnc_support_configurable_display_and_loopback`:
  - `start-chrome.sh`: defaults `AIPASS_DISPLAY="${AIPASS_DISPLAY:-:98}"`, discovers both `chrome-linux/chrome` and `chrome-linux64/chrome` under `$HOME/.cache/ms-playwright`, cleans stale X lock, starts `Xvfb` with `-nolisten tcp`, traps cleanup, `exec`s Chrome with `--load-extension="$AIPASS_APP_DIR/extension"`.
  - `aipass-vnc`: defaults `AIPASS_DISPLAY="${AIPASS_DISPLAY:-:98}"`, binds `x11vnc` with `-localhost -rfbport 5900` and `websockify` strictly to `127.0.0.1:6080`, traps `EXIT INT TERM HUP`.
- `test_install_server_never_invokes_sudo_without_flag`: creates a fake `PATH` directory containing a spy `sudo` (writes a marker file if executed) and `python3` but missing `Xvfb`; runs `bash deploy/systemd/install-server.sh` without `--install-deps`; asserts exit code is non-zero, spy `sudo` was NOT called, and output includes `sudo apt-get install`.

- [ ] **Step 2: Run systemd deployment tests to verify they fail**

Run: `rtk proxy bash -c 'PYTHONPATH=. pytest tests/test_deploy.py -k SystemdDeployTests -v'`
Expected: FAIL with `FileNotFoundError` for `deploy/systemd/*`.

- [ ] **Step 3: Implement `deploy/systemd/` files**

- **`deploy/systemd/start-chrome.sh`** (`chmod +x`):
  - Configurable `AIPASS_DISPLAY="${AIPASS_DISPLAY:-:98}"`, `AIPASS_APP_DIR="${AIPASS_APP_DIR:-$HOME/.local/share/aipass-bridge}"`, `AIPASS_PROFILE_DIR="${AIPASS_PROFILE_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/opencode-aipass-server/chrome-profile}"`, `AIPASS_CHROME_BIN` (auto-discovers Playwright `chrome-linux/chrome` or `chrome-linux64/chrome` under `$HOME/.cache/ms-playwright`).
  - Removes stale lock for `$AIPASS_DISPLAY`, starts `Xvfb` (`-nolisten tcp`), waits for X11 socket, sets trap to stop Xvfb on exit, launches Chrome for Testing with `--load-extension="$AIPASS_APP_DIR/extension"`, `--disable-extensions-except="$AIPASS_APP_DIR/extension"`, `--user-data-dir="$AIPASS_PROFILE_DIR"`, opening `https://de.aipass.net/chat#opencode-aipass`.
- **`deploy/systemd/aipass-vnc`** (`chmod +x`):
  - Configurable `AIPASS_DISPLAY="${AIPASS_DISPLAY:-:98}"`, kills stale user `websockify`/`x11vnc`, traps `EXIT INT TERM HUP`, runs `x11vnc -display "$AIPASS_DISPLAY" -localhost -rfbport 5900 -forever -shared -nopw` and `websockify --web /usr/share/novnc 127.0.0.1:6080 127.0.0.1:5900`.
- **`deploy/systemd/aipass-bridge-server.service`**:
  - Uses `%h/.local/share/aipass-bridge/.venv/bin/python` and `%h/.local/share/aipass-bridge/bridge.py --server --host ${AIPASS_BIND_HOST} --port 47838 --extension-port 47837 --footer`, with `Environment=AIPASS_BIND_HOST=127.0.0.1` and `Restart=on-failure`.
- **`deploy/systemd/aipass-chrome.service`**:
  - `After=aipass-bridge-server.service`, `Wants=aipass-bridge-server.service`, `ExecStart=%h/.local/share/aipass-bridge/start-chrome.sh`, `Restart=on-failure`, `RestartSec=5`.
- **`deploy/systemd/install-server.sh`** (`chmod +x`):
  - Supports optional `--install-deps`; checks `python3`, `Xvfb`, `x11vnc`, `websockify`, `/usr/share/novnc`. If any missing and `--install-deps` is absent, prints exact `sudo apt-get install -y python3-venv xvfb x11vnc websockify novnc` command and exits `1`.
  - Copies `bridge.py`, `protocol.py`, `requirements.txt`, `extension/`, `deploy/systemd/start-chrome.sh` to `~/.local/share/aipass-bridge/`, copies `deploy/systemd/aipass-vnc` to `~/.local/bin/aipass-vnc`, creates `.venv`, installs `requirements.txt` + `playwright` and runs `playwright install chromium`.
  - Copies unit files to `~/.config/systemd/user/`, runs `systemctl --user daemon-reload` when user bus is available, and prints next steps (`loginctl enable-linger`, `systemctl --user enable --now`, SSH tunnel `ssh -t -L 6080:127.0.0.1:6080 ... ~/.local/bin/aipass-vnc`, reading `pair-pin` & `api-key`, `tailscale serve --bg http://127.0.0.1:47838`).

- [ ] **Step 4: Run systemd deployment tests to verify they pass**

Run: `rtk proxy bash -c 'PYTHONPATH=. pytest tests/test_deploy.py -k SystemdDeployTests -v'`
Expected: PASS (0 failures).

- [ ] **Step 5: Commit**

```bash
rtk git add -- deploy/systemd/ tests/test_deploy.py
rtk git commit -m "feat: add bare-metal Linux systemd 24/7 server deployment"
```

---

### Task 6: Thai-First Documentation & Full Repository Hygiene Verification

**Files:**
- Create: `README.md`
- Create: `docs/local-setup.md`
- Create: `docs/server-24x7.md`
- Modify: `tests/test_deploy.py`

**Interfaces:**
- Consumes: All scripts, paths, CLI commands (`opencode-aipass`, `aipass-bridge`, `aipass-credit`), and deploy workflows from Tasks 1–5.
- Produces: Public-ready Thai-first docs with concise English summary, zero stale links, and a repository-wide tracked-file privacy/secret hygiene test.

- [ ] **Step 1: Write failing documentation & repository-wide hygiene tests in `tests/test_deploy.py`**

Add `DocsAndHygieneTests` to `tests/test_deploy.py`:
- `test_docs_exist_have_required_sections_and_no_stale_links`:
  - Verifies `README.md`, `docs/local-setup.md`, and `docs/server-24x7.md` exist.
  - Parses all relative Markdown links `[text](path)` (ignoring `http://`, `https://`, `mailto:`, `#anchors`) across `README.md`, `docs/local-setup.md`, `docs/server-24x7.md` and asserts every target path resolves to an existing file in the repo.
  - Verifies `README.md` includes: ASCII architecture diagram, Mode 1 vs Mode 2 comparison table, AiPASS Terms `§3.4` notice, English summary section, and `niawjunior/aipass-bridge` MIT credit.
  - Verifies `docs/local-setup.md` covers macOS/Linux/WSL, `chrome://extensions`, `opencode-aipass`, `aipass-bridge`, T3 Code (`127.0.0.1:4098`), `/aipass-usage`, and `aipass-credit --watch`.
  - Verifies `docs/server-24x7.md` covers Docker Compose (`docker compose exec aipass-bridge aipass-vnc`, `/healthz`), `systemd` + LXC (`--tun=userspace-networking`, `tailscale serve`), `upstream.json` (`0600`) local fallback, and troubleshooting (session expiry, frozen tab, noVNC clipboard).
- `test_repo_privacy_and_secret_hygiene`:
  - Runs `git ls-files` to enumerate every tracked file in the repository and asserts ZERO matches for:
    - Hardcoded personal home paths: `r"/home/[a-zA-Z0-9._-]+/"`
    - Private RFC 1918 & CGNAT IPs: `r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3})\b"`
    - Real credential tokens: `r"\b(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|tskey-[a-z]+-[A-Za-z0-9]{10,})"`
    - Scratch workspace paths: `r"\.t3" r"/scratch/"` (concatenated so the pattern itself never triggers a false positive)

- [ ] **Step 2: Run docs & hygiene tests to verify they fail**

Run: `rtk proxy bash -c 'PYTHONPATH=. pytest tests/test_deploy.py -k DocsAndHygieneTests -v'`
Expected: FAIL (`README.md`, `docs/local-setup.md`, `docs/server-24x7.md` missing).

- [ ] **Step 3: Write `README.md`, `docs/local-setup.md`, and `docs/server-24x7.md`**

- **`README.md`** (Thai primary + concise English summary & Quick Start at bottom):
  - Clear intro, ASCII architecture diagram showing Mode 1 (Local PC) and Mode 2 (24/7 Server + Automatic Pre-send-only Local Browser Fallback).
  - Comparison table: **วิธีที่ 1 ใช้บนเครื่องตัวเอง** vs **วิธีที่ 2 Deploy Server 24/7**.
  - Prerequisites and prominent AiPASS Terms §3.4 legal/compliance notice.
  - Quick Start for both modes linking to `docs/local-setup.md` and `docs/server-24x7.md`.
  - Security model summary (loopback `/extension`, static Bearer `api-key`, on-demand loopback VNC, strict pre-send-only fallback with zero duplicate prompts).
  - Credits (`niawjunior/aipass-bridge@5e19e78`) & MIT License link (`LICENSE`).
  - Concise English Summary & Quick Start section.
- **`docs/local-setup.md`**:
  - Step-by-step Mode 1 guide for macOS / Linux / Windows+WSL: run `client/install-local.sh` -> load `extension/` in `chrome://extensions` (Chrome/Edge/Brave/Dia) -> open `https://de.aipass.net/chat` -> pair -> use with OpenCode CLI/Web/Serve (`opencode-aipass`) and T3 Code (`aipass-bridge` on `127.0.0.1:4098`) -> optional Windows+WSL launcher (`client/windows/mobile.ps1`, `install-native.ps1 -Browser Chrome|Edge|Brave|Chromium`) -> credit viewing (`/aipass-usage`, automatic credit footer, `aipass-credit --watch`).
- **`docs/server-24x7.md`**:
  - Step-by-step Mode 2A (**Docker Compose**): `docker compose -f deploy/docker/docker-compose.yml up -d`, first-time login/pairing via `ssh -t -L 6080:127.0.0.1:6080 user@server` + `docker compose -f deploy/docker/docker-compose.yml exec aipass-bridge aipass-vnc`, reading `pair-pin` & `api-key` from the `aipass-state` volume, verifying `/healthz` with Bearer auth.
  - Step-by-step Mode 2B (**Bare-metal Linux / Proxmox LXC `systemd`**): `deploy/systemd/install-server.sh`, `loginctl enable-linger`, `systemctl --user enable --now aipass-bridge-server aipass-chrome`, SSH tunnel to `~/.local/bin/aipass-vnc`, and Tailscale Serve (`tailscale serve --bg http://127.0.0.1:47838`, including the `--tun=userspace-networking` note for unprivileged Proxmox LXC containers).
  - Local PC `upstream.json` (`0600`) setup using `client/upstream.example.json` for Remote Primary + Automatic Local Browser Fallback (works in both `opencode-aipass` and `aipass-bridge`).
  - Troubleshooting: session expiry re-login via on-demand VNC, frozen tab wakeup, noVNC clipboard paste tip.

- [ ] **Step 4: Run complete end-to-end repository verification suite**

Run: `rtk proxy bash -c 'PYTHONPATH=. pytest tests/ -v'`
Expected: PASS (all Python tests including `test_deploy.py` privacy/hygiene scan pass with 0 failures).

Run: `rtk proxy node --test tests/*.test.mjs`
Expected: PASS (all Node extension tests pass).

Run: `rtk proxy docker compose -f deploy/docker/docker-compose.yml config`
Expected: Exit code `0`.

- [ ] **Step 5: Commit**

```bash
rtk git add -- README.md docs/local-setup.md docs/server-24x7.md tests/test_deploy.py
rtk git commit -m "docs: add Thai-first README and local/24x7 deployment guides"
```
