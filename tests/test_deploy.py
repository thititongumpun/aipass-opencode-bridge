"""Deployment, installer, and client artifact tests."""
import asyncio
import configparser
import hmac
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from aiohttp import web

import upstream

REPO_ROOT = Path(__file__).resolve().parent.parent
DOCKER_DIR = REPO_ROOT / "deploy" / "docker"
SYSTEMD_DIR = REPO_ROOT / "deploy" / "systemd"


class ClientArtifactTests(unittest.TestCase):
    def test_install_local_syntax_and_wrapper_generation(self):
        script = REPO_ROOT / "client" / "install-local.sh"
        self.assertTrue(script.is_file(), f"missing {script}")
        self.assertTrue(os.access(script, os.X_OK), f"{script} must be executable")
        syntax = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
        self.assertEqual(syntax.returncode, 0, syntax.stderr)

        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp) / "app"
            bin_dir = Path(tmp) / "bin"
            env = {
                **os.environ,
                "AIPASS_INSTALL_DIR": str(app_dir),
                "AIPASS_BIN_DIR": str(bin_dir),
                "AIPASS_SKIP_PIP": "1",
            }
            run = subprocess.run(["bash", str(script)], env=env, capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr + run.stdout)

            for rel in (
                "bridge.py",
                "protocol.py",
                "upstream.py",
                "mobile.py",
                "v2shim.py",
                "credit.py",
                "requirements.txt",
                "extension/manifest.json",
            ):
                self.assertTrue((app_dir / rel).is_file(), f"missing installed {rel}")

            expected_wrappers = {
                "opencode-aipass": "bridge.py",
                "aipass-bridge": "mobile.py",
                "aipass-credit": "credit.py",
            }
            for name, target in expected_wrappers.items():
                wrapper = bin_dir / name
                self.assertTrue(wrapper.is_file(), f"missing wrapper {name}")
                self.assertTrue(os.access(wrapper, os.X_OK), f"wrapper {name} must be executable")
                ws = subprocess.run(["bash", "-n", str(wrapper)], capture_output=True, text=True)
                self.assertEqual(ws.returncode, 0, ws.stderr)
                body = wrapper.read_text()
                self.assertIn(f'exec "$APP_DIR/.venv/bin/python" "$APP_DIR/{target}"', body)
            self.assertIn("not in PATH", run.stdout + run.stderr)

    def test_install_local_python_discovery_and_override(self):
        script = REPO_ROOT / "client" / "install-local.sh"
        real_py = shutil.which("python3.14") or shutil.which("python3.12") or shutil.which("python3")
        self.assertIsNotNone(real_py)
        with tempfile.TemporaryDirectory() as tmp:
            fake_bin = Path(tmp) / "fake-bin"
            fake_bin.mkdir()
            old_py = fake_bin / "python3"
            old_py.write_text("#!/usr/bin/env bash\nif [[ \"${1:-}\" == \"-c\" ]]; then exit 1; fi\necho 'Python 3.9.18'\n")
            old_py.chmod(0o755)
            (fake_bin / "python3.12").symlink_to(real_py)

            # Fallback finds python3.12 when python3 is < 3.11
            app_dir = Path(tmp) / "app1"
            bin_dir = Path(tmp) / "bin1"
            env = {
                **os.environ,
                "PATH": f"{fake_bin}:{os.environ['PATH']}",
                "AIPASS_INSTALL_DIR": str(app_dir),
                "AIPASS_BIN_DIR": str(bin_dir),
                "AIPASS_SKIP_PIP": "1",
            }
            res = subprocess.run(["bash", str(script)], env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)

            # Explicit PYTHON override wins even when python3 is < 3.11
            app_dir2 = Path(tmp) / "app2"
            bin_dir2 = Path(tmp) / "bin2"
            env2 = {
                **os.environ,
                "PATH": f"{fake_bin}:{os.environ['PATH']}",
                "PYTHON": real_py,
                "AIPASS_INSTALL_DIR": str(app_dir2),
                "AIPASS_BIN_DIR": str(bin_dir2),
                "AIPASS_SKIP_PIP": "1",
            }
            res2 = subprocess.run(["bash", str(script)], env=env2, capture_output=True, text=True)
            self.assertEqual(res2.returncode, 0, res2.stderr + res2.stdout)

            # Too-old explicit PYTHON override fails clearly
            env3 = {**env2, "PYTHON": str(old_py)}
            res3 = subprocess.run(["bash", str(script)], env=env3, capture_output=True, text=True)
            self.assertNotEqual(res3.returncode, 0)

    def test_upstream_example_json_matches_schema_and_uses_doc_addresses(self):
        example = REPO_ROOT / "client" / "upstream.example.json"
        self.assertTrue(example.is_file(), f"missing {example}")
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "upstream.json"
            shutil.copyfile(example, dest)
            dest.chmod(0o600)
            cfg = upstream.load_upstream(Path(tmp))
            self.assertIsNotNone(cfg)
            self.assertEqual(len(cfg.urls), 2)
            self.assertTrue(any(".example.ts.net" in u for u in cfg.urls), cfg.urls)
            self.assertTrue(any("198.51.100." in u for u in cfg.urls), cfg.urls)


class DockerDeployTests(unittest.TestCase):
    def test_docker_scripts_pass_bash_n(self):
        for name in ("entrypoint.sh", "aipass-vnc.sh", "healthcheck.sh"):
            script = DOCKER_DIR / name
            self.assertTrue(script.is_file(), f"missing {script}")
            self.assertTrue(os.access(script, os.X_OK), f"{script} must be executable")
            syntax = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
            self.assertEqual(syntax.returncode, 0, f"{name}: {syntax.stderr}")

    def test_dockerfile_security_and_structure(self):
        dockerfile = DOCKER_DIR / "Dockerfile"
        self.assertTrue(dockerfile.is_file(), f"missing {dockerfile}")
        text = dockerfile.read_text()
        self.assertIn("FROM python:3.12-slim", text)
        self.assertIn("PLAYWRIGHT_BROWSERS_PATH=/ms-playwright", text)
        self.assertIn("USER aipass", text)
        self.assertIn("HEALTHCHECK", text)
        self.assertIn("/usr/local/bin/aipass-healthcheck", text)
        for pkg in ("xvfb", "x11vnc", "novnc", "websockify", "curl"):
            self.assertIn(pkg, text)
        for asset in ("bridge.py", "protocol.py", "requirements.txt", "extension/"):
            self.assertIn(asset, text)
        self.assertIn("a+rX /ms-playwright", text)
        self.assertIsNone(re.search(r"chromium-\d+", text), "hardcoded Playwright chromium revision found")

    def test_docker_compose_ports_volumes_and_config(self):
        compose = DOCKER_DIR / "docker-compose.yml"
        self.assertTrue(compose.is_file(), f"missing {compose}")
        text = compose.read_text()
        self.assertIn('shm_size: "1gb"', text)
        self.assertIn("hostname: aipass-bridge", text)
        self.assertIn("init: true", text)
        self.assertIn("restart: unless-stopped", text)
        self.assertIn("aipass-state:/data/state", text)
        self.assertIn("aipass-chrome-profile:/data/chrome-profile", text)
        self.assertIn('"${AIPASS_BIND_HOST:-127.0.0.1}:${AIPASS_API_PORT:-47838}:47838"', text)
        self.assertIn('"127.0.0.1:${AIPASS_VNC_PORT:-6080}:6080"', text)

        in_ports = False
        port_lines = []
        for line in text.splitlines():
            stripped = line.strip()
            if stripped == "ports:":
                in_ports = True
                continue
            if in_ports:
                if stripped.startswith("- "):
                    port_lines.append(stripped)
                elif stripped and not stripped.startswith("#"):
                    in_ports = False
        self.assertEqual(len(port_lines), 2, port_lines)
        self.assertFalse(any("47837" in p for p in port_lines), f"extension port exposed: {port_lines}")

        if shutil.which("docker"):
            check = subprocess.run(
                ["docker", "compose", "-f", str(compose), "config"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(check.returncode, 0, check.stderr + check.stdout)

    def test_entrypoint_and_vnc_invariants(self):
        entrypoint = DOCKER_DIR / "entrypoint.sh"
        vnc = DOCKER_DIR / "aipass-vnc.sh"
        self.assertTrue(entrypoint.is_file(), f"missing {entrypoint}")
        self.assertTrue(vnc.is_file(), f"missing {vnc}")

        ep = entrypoint.read_text()
        self.assertIn("chrome-linux/chrome", ep)
        self.assertIn("chrome-linux64/chrome", ep)
        self.assertIn("PLAYWRIGHT_BROWSERS_PATH", ep)
        self.assertIn("sort -V | tail -n 1", ep)
        self.assertIn('DISP_NUM="${DISP_NUM%%.*}"', ep)
        for lock_name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
            self.assertIn(f"$AIPASS_PROFILE_DIR/{lock_name}", ep)
        self.assertIn("chmod 700", ep)
        self.assertIn("/data/state", ep)
        self.assertIn("/data/chrome-profile", ep)
        self.assertIn("-nolisten tcp", ep)
        self.assertIn("--load-extension=/app/extension", ep)
        self.assertIn("wait -n", ep)
        self.assertIn("trap ", ep)
        self.assertIn("INT", ep)
        self.assertIn("TERM", ep)
        self.assertNotIn("x11vnc", ep)
        self.assertNotIn("websockify", ep)

        vt = vnc.read_text()
        self.assertIn("x11vnc", vt)
        self.assertIn("-localhost", vt)
        self.assertIn("-rfbport 5900", vt)
        self.assertIn("websockify --web /usr/share/novnc 0.0.0.0:6080 127.0.0.1:5900", vt)
        self.assertIn("trap ", vt)
        self.assertIn("trap - EXIT INT TERM HUP", vt)
        for sig in ("EXIT", "INT", "TERM", "HUP"):
            self.assertIn(sig, vt)

    def test_healthcheck_uses_stdin_config_and_handles_auth_and_unpaired_200(self):
        script = DOCKER_DIR / "healthcheck.sh"
        self.assertTrue(script.is_file(), f"missing {script}")
        text = script.read_text()
        self.assertIn("curl -fsS --max-time 4 -K -", text)
        self.assertNotIn('-H "Authorization', text)
        self.assertNotIn("-H 'Authorization", text)

        async def run_check():
            expected_key = "test-api-key-0123456789abcdef0123456789abcdef"

            async def healthz(req):
                auth = req.headers.get("Authorization") or ""
                if not hmac.compare_digest(auth, f"Bearer {expected_key}"):
                    raise web.HTTPUnauthorized()
                return web.json_response({"connected": False, "models": 0, "selected": None})

            app = web.Application()
            app.router.add_get("/healthz", healthz)
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]
            url = f"http://127.0.0.1:{port}/healthz"
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    state_dir = Path(tmp) / "opencode-aipass-server"
                    base_env = {**os.environ, "XDG_STATE_HOME": tmp, "AIPASS_HEALTHZ_URL": url}

                    # Missing api-key -> non-zero
                    proc = await asyncio.create_subprocess_exec(
                        str(script), env=base_env,
                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                    )
                    await proc.communicate()
                    self.assertNotEqual(proc.returncode, 0, "missing key must fail")

                    # Valid key, unpaired HTTP 200 -> exit 0
                    state_dir.mkdir(mode=0o700)
                    key_file = state_dir / "api-key"
                    key_file.write_text(expected_key + "\n")
                    key_file.chmod(0o600)
                    proc = await asyncio.create_subprocess_exec(
                        str(script), env=base_env,
                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                    )
                    _, err = await proc.communicate()
                    self.assertEqual(proc.returncode, 0, f"expected 0 on unpaired 200: {err.decode()}")

                    # Wrong key -> HTTP 401 -> non-zero
                    key_file.write_text("wrong-key-0123456789abcdef0123456789abcdef\n")
                    proc = await asyncio.create_subprocess_exec(
                        str(script), env=base_env,
                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                    )
                    await proc.communicate()
                    self.assertNotEqual(proc.returncode, 0, "401 must fail")
            finally:
                await runner.cleanup()

        asyncio.run(run_check())


class SystemdDeployTests(unittest.TestCase):
    def test_systemd_scripts_pass_bash_n_and_executable(self):
        for name in ("install-server.sh", "start-chrome.sh", "aipass-vnc"):
            script = SYSTEMD_DIR / name
            self.assertTrue(script.is_file(), f"missing {script}")
            self.assertTrue(os.access(script, os.X_OK), f"{script} must be executable")
            syntax = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
            self.assertEqual(syntax.returncode, 0, f"{name}: {syntax.stderr}")
            self.assertNotIn("/home/", script.read_text(), f"hardcoded /home/ path in {name}")

    def test_systemd_units_parse_and_use_percent_h(self):
        for name in ("aipass-bridge-server.service", "aipass-chrome.service"):
            unit = SYSTEMD_DIR / name
            self.assertTrue(unit.is_file(), f"missing {unit}")
            text = unit.read_text()
            self.assertIn("%h", text, f"{name} must use %h")
            self.assertNotIn("/home/", text, f"hardcoded /home/ path in {name}")
            cfg = configparser.ConfigParser(strict=False)
            cfg.read_string(text)
            for section in ("Unit", "Service", "Install"):
                self.assertTrue(cfg.has_section(section), f"{name} missing [{section}]")

        bridge_cfg = configparser.ConfigParser(strict=False)
        bridge_cfg.read_string((SYSTEMD_DIR / "aipass-bridge-server.service").read_text())
        self.assertEqual(bridge_cfg.get("Service", "Environment", raw=True), "AIPASS_BIND_HOST=127.0.0.1")
        exec_start = bridge_cfg.get("Service", "ExecStart", raw=True)
        for token in ("--server", "--host ${AIPASS_BIND_HOST}", "--port 47838", "--extension-port 47837", "--footer"):
            self.assertIn(token, exec_start)

        chrome_cfg = configparser.ConfigParser(strict=False)
        chrome_text = (SYSTEMD_DIR / "aipass-chrome.service").read_text()
        chrome_cfg.read_string(chrome_text)
        self.assertIn("aipass-bridge-server.service", chrome_cfg.get("Unit", "After", raw=True))
        self.assertIn("aipass-bridge-server.service", chrome_cfg.get("Unit", "Wants", raw=True))
        self.assertIn("%h/.local/share/aipass-bridge/start-chrome.sh", chrome_cfg.get("Service", "ExecStart", raw=True))
        self.assertIn("AIPASS_CHROME_ARGS=--no-sandbox", chrome_text)

    def test_start_chrome_and_vnc_support_configurable_display_and_loopback(self):
        start_chrome = SYSTEMD_DIR / "start-chrome.sh"
        vnc = SYSTEMD_DIR / "aipass-vnc"
        self.assertTrue(start_chrome.is_file(), f"missing {start_chrome}")
        self.assertTrue(vnc.is_file(), f"missing {vnc}")

        sc = start_chrome.read_text()
        self.assertIn('AIPASS_DISPLAY="${AIPASS_DISPLAY:-:98}"', sc)
        self.assertIn("AIPASS_CHROME_BIN", sc)
        self.assertIn("AIPASS_CHROME_ARGS", sc)
        self.assertIn("sort -V | tail -n 1", sc)
        self.assertIn('DISP_NUM="${DISP_NUM%%.*}"', sc)
        for lock_name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
            self.assertIn(f"$AIPASS_PROFILE_DIR/{lock_name}", sc)
        self.assertIn("STOPPING=0", sc)
        self.assertIn('if [[ "$STOPPING" -eq 0 ]]', sc)
        self.assertIn('[[ "$STATUS" -ne 0 ]] || STATUS=1', sc)
        self.assertIn('exit "$STATUS"', sc)
        self.assertIn("$HOME/.cache/ms-playwright", sc)
        self.assertIn("chrome-linux64/chrome", sc)
        self.assertIn("chrome-linux/chrome", sc)
        self.assertIn("chmod 700", sc)
        self.assertIn("AIPASS_PROFILE_DIR", sc)
        self.assertIn('rm -f "/tmp/.X${DISP_NUM}-lock"', sc)
        self.assertIn("-nolisten tcp", sc)
        self.assertIn("trap ", sc)
        self.assertIn('--load-extension="$AIPASS_APP_DIR/extension"', sc)
        self.assertIn('--disable-extensions-except="$AIPASS_APP_DIR/extension"', sc)
        self.assertIn("wait -n", sc)

        vt = vnc.read_text()
        self.assertIn('AIPASS_DISPLAY="${AIPASS_DISPLAY:-:98}"', vt)
        self.assertIn("pkill", vt)
        self.assertIn("x11vnc", vt)
        self.assertIn("-localhost", vt)
        self.assertIn("-rfbport 5900", vt)
        self.assertIn("websockify --web /usr/share/novnc 127.0.0.1:6080 127.0.0.1:5900", vt)
        self.assertIn("trap ", vt)
        self.assertIn("trap - EXIT INT TERM HUP", vt)
        for sig in ("EXIT", "INT", "TERM", "HUP"):
            self.assertIn(sig, vt)

    def test_install_server_never_invokes_sudo_without_flag(self):
        script = SYSTEMD_DIR / "install-server.sh"
        self.assertTrue(script.is_file(), f"missing {script}")
        with tempfile.TemporaryDirectory() as tmp:
            fake_bin = Path(tmp) / "bin"
            fake_bin.mkdir()
            marker = Path(tmp) / "sudo-called"

            spy_sudo = fake_bin / "sudo"
            spy_sudo.write_text(f"#!/bin/bash\n: > '{marker}'\nexit 99\n")
            spy_sudo.chmod(0o755)

            bash_bin = shutil.which("bash")
            self.assertIsNotNone(bash_bin)
            py = shutil.which("python3")
            self.assertIsNotNone(py)
            (fake_bin / "python3").symlink_to(py)
            dirname_bin = shutil.which("dirname")
            if dirname_bin:
                (fake_bin / "dirname").symlink_to(dirname_bin)

            env = {**os.environ, "PATH": str(fake_bin), "HOME": tmp}
            res = subprocess.run([bash_bin, str(script)], env=env, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0, "expected non-zero exit when Xvfb missing")
            self.assertFalse(marker.exists(), "install-server.sh must not invoke sudo without --install-deps")
            out = res.stdout + res.stderr
            self.assertIn("sudo apt-get install", out)
            self.assertIn('playwright" install-deps chromium', out)

        text = script.read_text()
        self.assertIn("import ensurepip", text)
        self.assertIn('sudo "$APP_DIR/.venv/bin/playwright" install-deps chromium', text)
        self.assertGreaterEqual(len(re.findall(r'playwright\\?" install-deps chromium', text)), 3)


class DocsAndHygieneTests(unittest.TestCase):
    def test_docs_exist_have_required_sections_and_no_stale_links(self):
        readme = REPO_ROOT / "README.md"
        local_doc = REPO_ROOT / "docs" / "local-setup.md"
        server_doc = REPO_ROOT / "docs" / "server-24x7.md"
        for doc in (readme, local_doc, server_doc):
            self.assertTrue(doc.is_file(), f"missing {doc}")

        link_re = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
        for doc in (readme, local_doc, server_doc):
            text = doc.read_text(encoding="utf-8")
            for raw_target in link_re.findall(text):
                target = raw_target.strip().split()[0]
                if target.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                rel_path = target.split("#", 1)[0]
                if not rel_path:
                    continue
                resolved = (doc.parent / rel_path).resolve()
                self.assertTrue(
                    resolved.exists(),
                    f"broken relative link {raw_target!r} in {doc.relative_to(REPO_ROOT)}",
                )

        readme_text = readme.read_text(encoding="utf-8")
        self.assertIn("47838", readme_text)
        self.assertIn("47837", readme_text)
        self.assertIn("upstream.json", readme_text)
        self.assertIn("วิธีที่ 1", readme_text)
        self.assertIn("วิธีที่ 2", readme_text)
        self.assertIn("|", readme_text)
        self.assertIn("§3.4", readme_text)
        self.assertIn("https://aipass.go.th/term-and-cond-th", readme_text)
        self.assertIn("English Summary", readme_text)
        self.assertIn("niawjunior/aipass-bridge", readme_text)

        local_text = local_doc.read_text(encoding="utf-8")
        for token in (
            "macOS",
            "brew install python@3.12",
            "~/.zshrc",
            "Arc",
            "pbcopy",
            "server-password",
            "Linux",
            "WSL",
            "client/install-local.sh",
            "chrome://extensions",
            "opencode-aipass",
            "aipass-bridge",
            "AiPASS for OpenCode",
            "เปิดหน้าเชื่อมต่อแบบ Terminal",
            "tr -d '\\r\\n' <",
            "AiPASS Bridge.lnk",
            "47836",
            "47837",
            "T3 Code",
            "127.0.0.1:4098",
            "/aipass-usage",
            "aipass-credit --watch",
        ):
            self.assertIn(token, local_text, f"docs/local-setup.md missing {token!r}")

        server_text = server_doc.read_text(encoding="utf-8")
        for token in (
            "docker compose",
            "exec aipass-bridge aipass-vnc",
            "/healthz",
            "systemd",
            "AIPASS_CHROME_ARGS=--no-sandbox",
            "AiPASS for OpenCode",
            "connect.html#desktop",
            "47837",
            "47836",
            "--tun=userspace-networking",
            "tailscale serve",
            "upstream.json",
            "0600",
            "macOS",
            "Tailscale",
            "session",
            "clipboard",
        ):
            self.assertIn(token, server_text, f"docs/server-24x7.md missing {token!r}")

    def test_repo_privacy_and_secret_hygiene(self):
        tracked = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "ls-files"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.splitlines()
        self.assertGreater(len(tracked), 0)

        patterns = {
            "hardcoded /home/<user>/": re.compile(r"/home/[a-zA-Z0-9._-]+/"),
            "private RFC1918/CGNAT IP": re.compile(
                r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}"
                r"|192\.168\.\d{1,3}\.\d{1,3}"
                r"|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}"
                r"|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3})\b"
            ),
            "credential token": re.compile(
                r"\b(?:ghp_[A-Za-z0-9]{20,}"
                r"|github_pat_[A-Za-z0-9_]{20,}"
                r"|tskey-[a-z]+-[A-Za-z0-9]{10,})"
            ),
            "scratch workspace path": re.compile(r"\.t3" r"/scratch/"),
        }

        violations = []
        for rel in tracked:
            p = REPO_ROOT / rel
            if not p.is_file():
                continue
            try:
                content = p.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for label, rx in patterns.items():
                for m in rx.finditer(content):
                    violations.append(f"{rel}: {label}: {m.group(0)}")

        self.assertTrue((REPO_ROOT / "pytest.ini").is_file(), "missing pytest.ini")
        self.assertIn("pythonpath = .", (REPO_ROOT / "pytest.ini").read_text())
        spec_text = (REPO_ROOT / "docs" / "superpowers" / "specs" / "2026-12-20-public-repo-design.md").read_text()
        self.assertNotIn("Naovaf1", spec_text)
        self.assertNotIn("aipass-bridge-coordinator", spec_text)

        self.assertEqual(violations, [], "\n".join(violations))


if __name__ == "__main__":
    unittest.main()
