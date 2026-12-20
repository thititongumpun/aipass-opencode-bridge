# Design: `aipass-opencode-bridge` Public Shareable Repository

- **Date:** 2026-12-20
- **Target Repo:** `aipass-opencode-bridge` (standalone local repository; remote NOT created or pushed until explicit user approval)
- **Language:** Thai-first documentation with a concise English summary & Quick Start

## 1. Intent & Why

Turn the working AiPASS ↔ OpenCode / T3 Code bridge (currently embedded inside an earlier monorepo/fork with ad-hoc server scripts living on a personal homelab host) into a clean, standalone, public-ready repository that anyone with an authorized AiPASS account can deploy in **two clear modes**:

1. **Mode 1 — Local PC (`ใช้บนเครื่องตัวเอง`)**: Run the browser extension + local bridge on macOS, Linux, or Windows+WSL for OpenCode CLI / Web / Serve and T3 Code.
2. **Mode 2 — 24/7 Server (`Deploy Server 24/7`)**: Keep the AiPASS browser session and bridge API running 24/7 on a VPS, homelab server, or Proxmox LXC via **Docker Compose** (primary) or **bare-metal Linux `systemd`** (for environments without Docker), with **automatic pre-send-only local browser fallback** when the remote server is unreachable.

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
- Clean git history from commit 1 with zero personal usernames, private LAN IPs, tailnet hostnames, secrets, or files from an earlier monorepo/fork.
- Preserve MIT license attribution (`github.com/niawjunior/aipass-bridge@5e19e78`, MIT) and prominent AiPASS Terms §3.4 compliance notice.
- Cross-platform local setup (`macOS`, `Linux`, `Windows+WSL`) supporting any Chromium-family browser (`Chrome`, `Edge`, `Brave`, `Dia`), plus an optional genericized Windows+WSL tray launcher (`client/windows/`).
- Two turnkey 24/7 server deployment paths:
  - **2A. Docker Compose (`deploy/docker/`)**: single `docker compose up -d` starting headless Xvfb + Playwright Chrome for Testing + `bridge.py --server`, with on-demand loopback-only noVNC for one-time login/pairing.
  - **2B. Bare-metal Linux / LXC (`deploy/systemd/`)**: `install-server.sh` + `%h`-templated `systemd --user` units + on-demand `aipass-vnc` script.
- Include the 5 small polish fixes deferred from the previous review:
  1. `bridge.py`: reject `--port == --extension-port` in `--server` mode.
  2. `upstream.py`: guard `chmod(0o600)` with `stat.S_ISREG`; return `out` quietly on client `ConnectionError` in `_stream`; genericize error wording (no host/browser hardcodes).
  3. `credit.py`: update `MSG_OFFLINE` to reference `AiPASS Bridge`.
  4. `client/windows/mobile.ps1`: remove hardcoded user home path (resolve `$HOME/.local/share/opencode-aipass/mobile.py` dynamically in WSL), remove host-specific wording, allow any Chromium browser path via `$Browser` (defaulting to auto-detect Dia/Chrome/Edge).
  5. Clean `README.md` with zero stale links.
- Full automated verification: all existing Python & Node unit tests passing + new `tests/test_deploy.py` covering deployment artifacts, shell syntax, Docker Compose config validation, systemd unit structure, and a repository-wide privacy/secret hygiene scan.

### Non-Goals
- Publishing or pushing to GitHub automatically (user must approve before creating/pushing the remote).
- Rewriting core bridge protocol (`protocol.py`) or extension chat mechanics (`extension/aipass-page.mjs`).
- Supporting non-Chromium browsers (Firefox/Safari) or adding non-AiPASS backends (e.g. Gemini Enterprise).
- Publishing pre-built Docker images to GHCR/Docker Hub (local `build:` in `docker-compose.yml` is sufficient and zero-infrastructure).

### Anti-Goals
- Exposing `/extension` (`:47837`) or raw VNC (`:5900`) outside loopback (`127.0.0.1`), or auto-starting VNC on container/service boot.
- Logging `pair-pin`, `api-key`, `OPENCODE_SERVER_PASSWORD`, or browser cookies to stdout, container logs, or git.
- Duplicate-submitting prompts to AiPASS on any post-connect failure or client retry.
- Running the container Chromium/bridge as `root`.
- Breaking any running files on the user's existing local or remote setups.

## 3. Approaches Considered

1. **Publish from an earlier monorepo/fork**
   - *Trade-off:* Keeps git history, but drags along unrelated Obsidian/coordinator code, upstream README, and personal planning history. Confusing for users who just want the AiPASS bridge. Rejected.
2. **Standalone clean repo with Docker Compose + Linux/LXC `systemd` + Local client (Picked)**
   - *Trade-off:* Slightly more deployment files to test (`deploy/docker/` + `deploy/systemd/`), but cleanly serves both casual VPS users (`docker compose up -d`) and LXC/no-Docker users (`install-server.sh`), with zero unrelated clutter and verified hygiene.
3. **Standalone clean repo with bare-metal `systemd` script only**
   - *Trade-off:* Fewer files, but forces every VPS user to install system Xvfb/noVNC/Playwright packages manually on their host OS. Rejected per user choice (Option A).

## 4. Repository Layout & Architecture

```text
aipass-opencode-bridge/
├── README.md                       # Thai-first overview, comparison table, Quick Start (Local + 24/7), brief EN summary
├── LICENSE                         # MIT (2026, preserving upstream aipass-bridge attribution)
├── .gitignore
├── requirements.txt                # aiohttp>=3.11,<4, jsonschema>=4.19,<5
├── bridge.py                       # Core bridge, OpenCode launcher, and `--server` split-app daemon
├── protocol.py                     # Text-to-tool OpenAI adapter & credit footer scrubber
├── upstream.py                     # Remote primary + pre-send-only local browser fallback router
├── mobile.py                       # Headless OpenCode V2 backend (:4098) for T3 Code
├── v2shim.py                       # Isolated loopback-only V2 `serve` shim
├── credit.py                       # Read-only terminal credit viewer (`--watch`)
├── extension/                      # MV3 Chromium extension (Chrome / Edge / Brave / Dia)
│   ├── manifest.json
│   ├── open.js
│   ├── connect.html
│   ├── connect.mjs
│   ├── aipass-page.mjs
│   └── LICENSE
├── deploy/
│   ├── docker/                     # Mode 2A: Docker Compose 24/7 server
│   │   ├── Dockerfile
│   │   ├── docker-compose.yml
│   │   ├── entrypoint.sh
│   │   ├── aipass-vnc.sh
│   │   └── healthcheck.sh
│   └── systemd/                    # Mode 2B: Bare-metal Linux / Proxmox LXC 24/7 server
│       ├── install-server.sh
│       ├── start-chrome.sh
│       ├── aipass-vnc
│       ├── aipass-bridge-server.service
│       └── aipass-chrome.service
├── client/
│   ├── upstream.example.json       # Remote upstream config template (RFC 5737 doc IP + example ts.net)
│   ├── install-local.sh            # Cross-platform macOS/Linux/WSL installer (venv + CLI symlinks)
│   └── windows/                    # Optional Windows+WSL launcher & Chromium native host (pure ASCII PS 5.1)
│       ├── mobile.ps1
│       ├── native-host.ps1
│       ├── native-host.cmd
│       └── install-native.ps1
├── docs/
│   ├── local-setup.md              # Detailed Mode 1 guide (OpenCode CLI/Web/Serve + T3 Code + credit commands)
│   ├── server-24x7.md              # Detailed Mode 2 guide (Docker + systemd/LXC + Tailscale Serve + Local Fallback)
│   └── superpowers/                # Design spec & implementation plan
└── tests/                          # Python unittest/pytest + Node test runner + deploy/hygiene tests
    ├── test_bridge.py
    ├── test_server.py
    ├── test_upstream.py
    ├── test_mobile.py
    ├── test_credit_cli.py
    ├── test_credit_display.py
    ├── test_desktop.py
    ├── test_native.py
    ├── test_deploy.py
    ├── connect.test.mjs
    ├── desktop.test.mjs
    ├── open.test.mjs
    ├── page.test.mjs
    ├── refresh.test.mjs
    └── testpool.mjs
```

## 5. Component Specifications

### 5.1 Core Bridge & Client Polish
- **`bridge.py`**:
  - In `--server` mode, validate `args.port != args.extension_port` (exit with argparse error if equal).
  - In `launch()` (the `opencode-aipass` CLI/Web/Serve entry point): load `upstream.json` from the shared state directory (`${XDG_STATE_HOME:-~/.local/state}/opencode-aipass-mobile/upstream.json`) via `load_upstream()` when present (and optional `--no-upstream` flag to force local-only). When `router.probe()` succeeds, populate `bridge.models`, print the active remote route to stderr, and spawn OpenCode immediately without waiting for local browser pairing — while keeping `/extension` mounted on loopback for seamless pre-send-only local browser fallback if the remote server becomes unreachable. When no `upstream.json` exists or the remote is unreachable, wait for local browser pairing as before.
  - Guard `die_with_parent()` to `sys.platform == "linux"` so `desktop()` and `mobile.py` run cleanly on macOS as well as Linux/WSL.
  - Keep existing split-app invariants untouched: `/extension` bound strictly to `127.0.0.1:<extension_port>`, `/v1/*` and `/healthz` on `<host>:<port>` (all requiring `Authorization: Bearer <api-key>`), `api-key` (`0600`) and `pair-pin` (`0600`, cleared on pair & exit, never logged).
- **`upstream.py`**:
  - In `load_upstream`, check `stat.S_ISREG(st.st_mode)` before calling `chmod(0o600)`.
  - In `UpstreamRouter._stream`, return `out` quietly on client `ConnectionError` after cancelling upstream instead of propagating an unhandled exception.
  - Replace host/browser-specific offline error string with a generic Thai message (`remote server` / `เบราว์เซอร์`).
- **`credit.py`**:
  - Update `MSG_OFFLINE` to reference `AiPASS Bridge` (not `OpenCode AiPASS (Desktop V2)`). Note: `/aipass-usage` and the automatic credit footer work in both `opencode-aipass` and T3 Code (`aipass-bridge`); `aipass-credit` reads the single-instance `credit.sock` served by `aipass-bridge`.
- **`mobile.py`, `v2shim.py`, & `client/windows/`**:
  - Unify binary discovery in `v2shim.py` & `mobile.py`: resolve OpenCode binary in order: (1) `OPENCODE_BIN` env var if set, (2) isolated `~/.local/share/opencode-aipass/v2/bin/opencode` if present, (3) `shutil.which("opencode")` on `PATH`. If none exists, emit `v2-not-found` / exit cleanly.
  - `mobile.py` docstring & comments genericized (`remote server` + local browser fallback).
  - `client/windows/mobile.ps1` stays pure ASCII PowerShell 5.1:
    - `$Mobile` defaults to `''`; when empty, WSL invokes `bash -lc 'exec "$HOME/.local/bin/aipass-bridge"'` (which runs inside the installed `.venv`, avoiding PEP 668 system-Python errors and hardcoded usernames); when explicitly provided, WSL invokes `--exec $Mobile`.
    - `$Browser` replaces Dia-only hardcode (auto-detects Dia, Chrome, Edge in standard Windows paths when unset).
    - All status messages use `Remote server` / `Browser` instead of host-specific or single-browser names.
  - `client/windows/install-native.ps1`: add `-Browser` parameter (`Chromium`, `Chrome`, `Edge`, `Brave`; default `Chromium` for Dia/Chromium compatibility), mapping strictly to the 4 standard `HKCU\Software\...\NativeMessagingHosts\net.aipass.opencode_desktop` registry keys, and update `tests/test_native.py` to assert the exact 4-key allowlist.

### 5.2 Mode 1 — Local PC (`client/install-local.sh` + `docs/local-setup.md`)
- `client/install-local.sh`:
  - Checks `python3 >= 3.11`, installs runtime files (`bridge.py`, `protocol.py`, `upstream.py`, `mobile.py`, `v2shim.py`, `credit.py`, `requirements.txt`, `extension/`) and `.venv` into `${AIPASS_INSTALL_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/aipass-opencode-bridge}`.
  - Creates three executable wrapper scripts in `~/.local/bin/` using the venv's Python:
    - `opencode-aipass` → `exec "$APP_DIR/.venv/bin/python" "$APP_DIR/bridge.py" "$@"`
    - `aipass-bridge` → `exec "$APP_DIR/.venv/bin/python" "$APP_DIR/mobile.py" "$@"`
    - `aipass-credit` → `exec "$APP_DIR/.venv/bin/python" "$APP_DIR/credit.py" "$@"`
  - Prints next steps: load `extension/` in `chrome://extensions`, open `https://de.aipass.net/chat`, run `opencode-aipass` (OpenCode CLI/Web/Serve) or `aipass-bridge` (T3 Code backend on `127.0.0.1:4098`).

### 5.3 Mode 2A — Docker Compose (`deploy/docker/`)
- **`Dockerfile`**:
  - Base: `python:3.12-slim` (Debian).
  - Installs system packages: `xvfb`, `x11vnc`, `novnc`, `websockify`, `ca-certificates`, `curl`, plus Playwright's Chromium dependencies (`playwright install --with-deps chromium` into a fixed `PLAYWRIGHT_BROWSERS_PATH=/ms-playwright` readable by the non-root user).
  - Creates non-root user `aipass` (UID 1000), copies `bridge.py`, `protocol.py`, `requirements.txt`, `extension/`, `deploy/docker/entrypoint.sh`, `deploy/docker/aipass-vnc.sh`, and `deploy/docker/healthcheck.sh` to `/app` (installing `/usr/local/bin/aipass-vnc` and `/usr/local/bin/aipass-healthcheck`).
  - Installs Python runtime deps (`requirements.txt`).
  - Sets `USER aipass`, `ENV XDG_STATE_HOME=/data/state`, `ENV AIPASS_PROFILE_DIR=/data/chrome-profile`, `ENV AIPASS_DISPLAY=:98`.
  - `HEALTHCHECK`: executes `/usr/local/bin/aipass-healthcheck` (interval 30s, timeout 5s, start-period 20s).
- **`healthcheck.sh` (`/usr/local/bin/aipass-healthcheck`)**:
  - Reads `/data/state/opencode-aipass-server/api-key` and sends `Authorization: Bearer <key>` to `http://127.0.0.1:47838/healthz` via `curl -fsS -K -` (header passed on stdin so the API key never appears in process `argv`/`ps`).
  - Exits `0` on HTTP 200 (even while `connected: false` before first-time VNC login/pairing so a fresh container stays healthy while awaiting pairing); exits non-zero if bridge is down or rejects auth. `/healthz` remains strictly authenticated (`401` without Bearer key).
- **`entrypoint.sh`**:
  - Ensures `/data/state` and `/data/chrome-profile` exist with mode `0700`.
  - Locates the installed Playwright `chrome` binary dynamically under `$PLAYWRIGHT_BROWSERS_PATH` (never hardcodes a Playwright revision number like `chromium-1260`).
  - Starts `Xvfb "$AIPASS_DISPLAY" -screen 0 1280x900x24 -nolisten tcp`, waits for `/tmp/.X11-unix/X<num>`, launches Chrome for Testing with `--load-extension=/app/extension`, `--disable-extensions-except=/app/extension`, `--user-data-dir="$AIPASS_PROFILE_DIR"`, `--no-sandbox` (needed inside unprivileged containers without `SYS_ADMIN`), `--disable-dev-shm-usage`, `--disable-gpu`, `--disable-background-timer-throttling`, `--disable-renderer-backgrounding`, opening `https://de.aipass.net/chat#opencode-aipass`.
  - Launches `python3 /app/bridge.py --server --host 0.0.0.0 --port 47838 --extension-port 47837 --footer` (or flags via `AIPASS_BRIDGE_ARGS`).
  - Traps `INT`/`TERM` to stop all child processes cleanly; uses `wait -n` so if either `bridge.py` or Chrome/Xvfb dies, the remaining children are terminated and the container exits non-zero for Docker `restart: unless-stopped`.
- **`aipass-vnc.sh` (`/usr/local/bin/aipass-vnc`)**:
  - On-demand only (never started by `entrypoint.sh`).
  - Cleans stale `websockify`/`x11vnc` processes for the current user, binds `x11vnc` to `127.0.0.1:5900` and `websockify --web /usr/share/novnc` to `0.0.0.0:6080` *inside the container* (published strictly to `127.0.0.1:6080` on the Docker host by `docker-compose.yml`!).
  - Traps `EXIT INT TERM HUP` to kill both cleanly on `Ctrl+C`.
- **`docker-compose.yml`**:
  - Single service `aipass-bridge`, `build: { context: ../.., dockerfile: deploy/docker/Dockerfile }`.
  - `restart: unless-stopped`, `shm_size: "1gb"` (prevents Chromium tab crashes), `init: true`.
  - `ports:`
    - `"${AIPASS_BIND_HOST:-127.0.0.1}:${AIPASS_API_PORT:-47838}:47838"` (loopback by default; pair with Tailscale Serve / reverse proxy, or set `AIPASS_BIND_HOST=0.0.0.0` on trusted LAN)
    - `"127.0.0.1:${AIPASS_VNC_PORT:-6080}:6080"` (loopback ONLY; never published on `0.0.0.0`)
    - Port `47837` is NEVER published.
  - Named volumes: `aipass-state:/data/state` and `aipass-chrome-profile:/data/chrome-profile`.

### 5.4 Mode 2B — Bare-Metal Linux / Proxmox LXC (`deploy/systemd/`)
- **`start-chrome.sh`**:
  - Configurable `AIPASS_DISPLAY="${AIPASS_DISPLAY:-:98}"`, `AIPASS_APP_DIR="${AIPASS_APP_DIR:-$HOME/.local/share/aipass-bridge}"`, `AIPASS_CHROME_BIN` (auto-discovers Playwright `chrome` under `$HOME/.cache/ms-playwright` if unset).
  - Removes stale lock for `$AIPASS_DISPLAY`, starts `Xvfb`, waits for socket, traps cleanup, `exec`s Chrome for Testing with `--load-extension="$AIPASS_APP_DIR/extension"`.
- **`aipass-vnc`**:
  - Configurable `AIPASS_DISPLAY="${AIPASS_DISPLAY:-:98}"`, loopback-only `x11vnc` (`-localhost -rfbport 5900`) + `websockify` (`127.0.0.1:6080`), cleans stale processes, traps `EXIT INT TERM HUP`.
- **`aipass-bridge-server.service` & `aipass-chrome.service`**:
  - Uses systemd `%h` specifier (never hardcoded `/home/<user>`).
  - `aipass-bridge-server.service` binds `--host "${AIPASS_BIND_HOST:-127.0.0.1}"` (or `127.0.0.1` by default, with a clear comment / `Environment=AIPASS_BIND_HOST=127.0.0.1` so users on Tailscale Serve stay loopback-only and LAN users can flip to `0.0.0.0`).
- **`install-server.sh`**:
  - Checks required commands (`python3`, `Xvfb`, `x11vnc`, `websockify`, `/usr/share/novnc`); if missing and `--install-deps` is NOT passed, prints the exact `sudo apt-get install -y ...` command and exits non-zero (never invokes `sudo` silently).
  - Copies `bridge.py`, `protocol.py`, `requirements.txt`, `extension/`, `start-chrome.sh` to `~/.local/share/aipass-bridge/`, copies `aipass-vnc` to `~/.local/bin/aipass-vnc`, creates `.venv`, installs `requirements.txt` + `playwright`, runs `playwright install chromium`.
  - Installs systemd user units to `~/.config/systemd/user/` and runs `systemctl --user daemon-reload` if systemd user bus is available.
  - Prints exact next steps (`loginctl enable-linger`, `systemctl --user enable --now`, `ssh -t -L 6080:127.0.0.1:6080 ... ~/.local/bin/aipass-vnc`, reading `pair-pin` and `api-key`, `tailscale serve --bg http://127.0.0.1:47838`).

### 5.5 Documentation (`README.md`, `docs/local-setup.md`, `docs/server-24x7.md`)
- **`README.md`** (Thai primary + concise English section at bottom):
  - Architecture diagram (ASCII showing Mode 1 Local & Mode 2 24/7 Server + Automatic Local Fallback).
  - Comparison table: **วิธีที่ 1 ใช้บนเครื่องตัวเอง** vs **วิธีที่ 2 Deploy Server 24/7** (pros/cons, when to pick each).
  - Prerequisites, Legal/ToS warning (AiPASS §3.4), Quick Start for both modes linking to `docs/local-setup.md` and `docs/server-24x7.md`.
  - Security model summary (loopback `/extension`, static Bearer `api-key`, on-demand loopback VNC, pre-send-only fallback with no duplicate prompts).
  - Credits & MIT License (`niawjunior/aipass-bridge`).
- **`docs/local-setup.md`**:
  - Step-by-step for macOS / Linux / Windows+WSL: install → load extension → pair → OpenCode CLI/Web/Serve → T3 Code setup → optional Windows tray shortcut → credit checking (`/aipass-usage`, footer, `aipass-credit --watch`).
- **`docs/server-24x7.md`**:
  - Step-by-step for **Docker Compose** (including first-time login/pairing via SSH port-forward + `docker compose exec aipass-bridge aipass-vnc`, copying `pair-pin` & `api-key`, verifying `/healthz`).
  - Step-by-step for **Linux / Proxmox LXC (`systemd`)** including `--tun=userspace-networking` Tailscale Serve note for unprivileged LXC containers.
  - Configuring local PC `upstream.json` (`0600`) for Remote Primary + Automatic Local Browser Fallback.
  - Troubleshooting (re-login after session expiry, frozen tab wakeup, noVNC clipboard paste tip).

### 5.6 Automated Verification & Privacy Hygiene (`tests/test_deploy.py`)
- All existing Python (`tests/test_*.py`) and Node (`tests/*.test.mjs`) tests migrated cleanly and passing.
- New `tests/test_deploy.py`:
  - Validates `bash -n` on all `.sh` scripts and `deploy/systemd/aipass-vnc`.
  - Validates `docker-compose.yml` structure (no `:47837` published, VNC bound to `127.0.0.1`, API defaults to `127.0.0.1`, `shm_size`, non-root user in `Dockerfile`, `HEALTHCHECK` present).
  - Validates `systemd` unit files use `%h` (no hardcoded `/home/<user>`), valid `[Unit]`/`[Service]`/`[Install]` sections, and `start-chrome.sh` / `aipass-vnc` support configurable `AIPASS_DISPLAY`.
  - Validates `client/upstream.example.json` parses cleanly and passes `load_upstream` shape checks (excluding placeholder key warning/format).
  - **Repository hygiene & secret scan**: walks all tracked files and asserts zero occurrences of personal home paths (`/home/<user>/`), private RFC 1918 / CGNAT IPs, real tokens (`ghp_` + suffix, `tskey-` + suffix), or scratch workspace paths.
  - Runs `docker compose -f deploy/docker/docker-compose.yml config` if `docker compose` is available.

## 6. Left to the Builder
- Exact wording and formatting of Thai/English docs (within the structure above).
- Exact implementation of Playwright binary discovery glob in `entrypoint.sh` and `start-chrome.sh` (must find both `chrome-linux/chrome` and `chrome-linux64/chrome`).
- Exact auto-detection order of Chromium browsers in `client/windows/mobile.ps1` (e.g., Dia, Chrome, Edge) while preserving pure ASCII PowerShell 5.1 compatibility.
