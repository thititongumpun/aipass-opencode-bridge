# aipass-opencode-bridge

สะพานเชื่อมต่อ **AiPASS** (`https://de.aipass.net/chat`) เข้ากับ **OpenCode** (CLI / Web / Serve / Desktop) และ **T3 Code** ผ่านส่วนขยาย Chromium (MV3) และ OpenAI-compatible API พร้อมระบบสลับใช้งานระหว่าง **โหมดเครื่องตัวเอง (Mode 1)** กับ **โหมด Server 24/7 + Automatic Local Fallback (Mode 2)**

> [!WARNING]
> **ข้อกำหนดการใช้งาน AiPASS Terms §3.4 (กรุณาอ่านก่อนใช้งาน)**
>
> โปรเจกต์นี้เชื่อมต่อผ่านเซสชันเบราว์เซอร์ที่ผู้ใช้ล็อกอินด้วยบัญชี AiPASS ของตนเองเท่านั้น ผู้ใช้งานต้องตรวจสอบและปฏิบัติตาม [ข้อกำหนดและเงื่อนไขการใช้งาน AiPASS (§3.4)](https://aipass.go.th/term-and-cond-th) รวมถึงนโยบายขององค์กร/หน่วยงานที่ออกบัญชีให้คุณ ห้ามนำเครื่องมือนี้ไปแชร์บัญชี ปล่อยเช่า API สาธารณะ หรือใช้งานนอกเหนือสิทธิ์ที่ได้รับอนุญาต

---

## สถาปัตยกรรมระบบ (Architecture)

```text
Mode 1: Local PC (ใช้บนเครื่องตัวเอง)
┌───────────────────────────┐     127.0.0.1:47836/47837      ┌────────────────────────────┐
│ OpenCode / T3 Code        │ ─────────────────────────────► │ bridge.py / mobile.py      │
│ (CLI / Web / Serve :4098) │                                │ (/v1/* + /extension WS)    │
└───────────────────────────┘                                └──────────────┬─────────────┘
                                                                            │ WebSocket (Loopback)
                                                                            ▼
                                                             ┌────────────────────────────┐
                                                             │ Chromium MV3 Extension     │
                                                             │ (Chrome/Edge/Brave/Dia)    │
                                                             │ <-> de.aipass.net/chat     │
                                                             └────────────────────────────┘

Mode 2: 24/7 Server + Automatic Pre-send-only Local Fallback
┌───────────────────────────┐   upstream.json (Bearer Key)   ┌────────────────────────────┐
│ Local PC                  │ ─────────────────────────────► │ 24/7 Server (Docker/systemd│
│ opencode-aipass (:47836)  │   https://...ts.net or :47838  │ bridge.py --server :47838  │
│ aipass-bridge   (:47837)  │                                │ /extension 127.0.0.1:47837 │
└─────────────┬─────────────┘                                └──────────────┬─────────────┘
              │ (เฉพาะกรณีติดต่อ server ไม่ได้ก่อนส่งพรอมต์เท่านั้น)                    │
              ▼                                                             ▼
┌───────────────────────────┐                                ┌────────────────────────────┐
│ Local Browser Fallback    │                                │ Headless Xvfb + Chromium   │
│ (เปิดแท็บ AiPASS ในเครื่อง)  │                                │ + on-demand loopback noVNC │
└───────────────────────────┘                                └────────────────────────────┘
```

---

## เปรียบเทียบโหมดการใช้งาน: วิธีที่ 1 vs วิธีที่ 2

| หัวข้อ | วิธีที่ 1: ใช้บนเครื่องตัวเอง (Local PC) | วิธีที่ 2: Deploy Server 24/7 (Remote + Local Fallback) |
| :--- | :--- | :--- |
| **เหมาะกับใคร** | ผู้ใช้ทั่วไปที่เปิดเบราว์เซอร์ทำงานบนเครื่องอยู่แล้ว | ผู้ที่ใช้หลายเครื่อง, ต้องการรันงานยาว/เปิดตลอด 24 ชม. หรือใช้ผ่าน Tailscale |
| **จุดเริ่มต้น** | [client/install-local.sh](client/install-local.sh) + โหลด [extension/](extension/manifest.json) | **2A Docker:** [deploy/docker/docker-compose.yml](deploy/docker/docker-compose.yml)<br>**2B Linux/LXC:** [deploy/systemd/install-server.sh](deploy/systemd/install-server.sh) |
| **เปิดเบราว์เซอร์ทิ้งไว้บนเครื่อง** | ต้องเปิดแท็บ `de.aipass.net/chat` บนเครื่องตัวเอง | ไม่ต้องเปิดบนเครื่องตัวเอง (ไปรันใน Xvfb บนเซิร์ฟเวอร์แทน) |
| **Fallback อัตโนมัติ** | ใช้เบราว์เซอร์ในเครื่องโดยตรง | ถ้าเซิร์ฟเวอร์ปลายทางล่มก่อนส่งพรอมต์ จะสลับมาใช้เบราว์เซอร์ในเครื่องให้ทันที |
| **ความซับซ้อน** | ต่ำมาก (ติดตั้ง 2 นาที) | ปานกลาง (ต้องตั้ง Docker/systemd + login ผ่าน SSH tunnel noVNC 1 ครั้ง) |

---

## ความต้องการของระบบ (Prerequisites)

- **บัญชี AiPASS** ที่ใช้งาน `https://de.aipass.net/chat` ได้ตามปกติ
- **Mode 1 (เครื่องตัวเอง):**
  - **macOS:** Python `3.11+` (`brew install python@3.12`), OpenCode, เพิ่ม `export PATH="$HOME/.local/bin:$PATH"` ใน `~/.zshrc`, และเบราว์เซอร์ Chrome / Dia / Arc / Brave / Edge
  - **Linux / Windows+WSL2:** Python `3.11+` (`python3 -m venv`), OpenCode, และเบราว์เซอร์ตระกูล Chromium (Chrome, Edge, Brave, Dia)
  - T3 Code (ถ้าใช้งานผ่าน `aipass-bridge` บน `127.0.0.1:4098`) — ต้องใช้ OpenCode **`2.0.18` ขึ้นไป** (`opencode --version`)
- **Mode 2 (Server 24/7):**
  - **2A Docker Compose:** Docker + Docker Compose v2 และ SSH client สำหรับเปิด noVNC ครั้งแรก
  - **2B Linux / Proxmox LXC:** Debian/Ubuntu + Python `3.11+` + `systemd --user` (สคริปต์ช่วยตรวจ/ติดตั้ง `xvfb`, `x11vnc`, `websockify`, `novnc`)
  - **เครือข่าย (แนะนำ):** Tailscale Serve (`https://...ts.net`) หรือ reverse proxy HTTPS / trusted LAN

---

## เริ่มต้นอย่างรวดเร็ว (Quick Start)

### วิธีที่ 1: ใช้บนเครื่องตัวเอง (Local PC — macOS / Linux / Windows+WSL)

```bash
git clone https://github.com/thititongumpun/aipass-opencode-bridge.git
cd aipass-opencode-bridge
./client/install-local.sh
```

- **ผู้ใช้ macOS:** หาก `python3 --version` ต่ำกว่า `3.11` ให้ติดตั้งด้วย `brew install python@3.12` และเพิ่ม `export PATH="$HOME/.local/bin:$PATH"` ลงใน `~/.zshrc` (อ่านละเอียดใน [docs/local-setup.md](docs/local-setup.md))

1. เปิด `chrome://extensions` (Chrome / Dia / Arc / Brave / Edge) → เปิด **Developer mode** → **Load unpacked** → เลือกโฟลเดอร์ `extension/`
2. เปิด `https://de.aipass.net/chat` และล็อกอินให้เรียบร้อย
3. รัน `opencode-aipass` (สำหรับ OpenCode CLI/Web/Serve) หรือ `aipass-bridge` (สำหรับ T3 Code บน `127.0.0.1:4098`) แล้วนำ **Pair code** ไปเชื่อมต่อในส่วนขยาย

👉 อ่านคู่มือฉบับเต็ม (รวมส่วน **macOS**, Linux, Windows+WSL, T3 Code, การดูเครดิต `/aipass-usage` และ `aipass-credit --watch`): **[docs/local-setup.md](docs/local-setup.md)** · ติดปัญหา ดู [แก้ปัญหาที่พบบ่อย](docs/local-setup.md#7-แก้ปัญหาที่พบบ่อย-troubleshooting)

---

### วิธีที่ 2: Deploy Server 24/7 + Automatic Local Fallback

#### แบบ 2A: Docker Compose (แนะนำ)

```bash
docker compose -f deploy/docker/docker-compose.yml up -d
```

จากนั้นเปิด SSH tunnel เพื่อเข้า noVNC (`http://127.0.0.1:6080/vnc.html`) สำหรับล็อกอิน AiPASS และ Pair ครั้งแรก:

```bash
ssh -t -L 6080:127.0.0.1:6080 user@server \
  docker compose -f /path/to/aipass-opencode-bridge/deploy/docker/docker-compose.yml exec aipass-bridge aipass-vnc
```

#### แบบ 2B: Bare-metal Linux / Proxmox LXC (`systemd --user`)

```bash
bash deploy/systemd/install-server.sh --install-deps
loginctl enable-linger "$USER"
systemctl --user enable --now aipass-bridge-server aipass-chrome
```

ตั้งค่าไฟล์ `upstream.json` (`chmod 600`) บนเครื่องลูกจากเทมเพลต [client/upstream.example.json](client/upstream.example.json) เพื่อให้ทั้ง `opencode-aipass` และ `aipass-bridge` ใช้ Server 24/7 เป็นหลักและ Fallback มาที่เบราว์เซอร์เครื่องตัวเองอัตโนมัติ

👉 อ่านคู่มือฉบับเต็ม (Docker, systemd, Proxmox LXC + Tailscale Serve, `upstream.json` และวิธีแก้ปัญหา): **[docs/server-24x7.md](docs/server-24x7.md)**

---

## โครงสร้างความปลอดภัย (Security Model)

- **แยกพอร์ต Extension (`/extension`):** พอร์ต `47837` รับการเชื่อมต่อเฉพาะ `127.0.0.1` เท่านั้น ไม่ถูก publish ออกนอกเครื่องหรือ Docker host
- **Bearer API Key:** คำขอไปยัง `/v1/*` และ `/healthz` บนพอร์ต `47838` ต้องส่ง `Authorization: Bearer <api-key>` ที่สร้างแบบสุ่มความยาวสูง (`0600`) และ healthcheck ส่ง key ผ่าน stdin (`curl -K -`) เพื่อไม่ให้ติดใน `argv`
- **VNC แบบ On-demand Loopback เท่านั้น:** `x11vnc` และ `websockify` ไม่ได้รันทิ้งไว้ตอนบูต จะเปิดเฉพาะตอนผู้ใช้สั่ง `aipass-vnc` และ bind บน `127.0.0.1` เพื่อเข้าผ่าน SSH tunnel เท่านั้น
- **Non-root Container & Strict Pre-send-only Fallback:** Docker container รันด้วยผู้ใช้ `aipass` (ไม่ใช่ `root`) และตัวเราเตอร์ [upstream.py](upstream.py) จะ Fallback มาที่เบราว์เซอร์ในเครื่อง **เฉพาะความล้มเหลวก่อนส่งพรอมต์เท่านั้น** (เช่น `connect_timeout` หรือ error พร้อม header `X-AiPASS-Not-Submitted`) เพื่อป้องกันการส่งพรอมต์ซ้ำและเสียเครดิตซ้ำซ้อน

---

## เครดิตและสัญญาอนุญาต (Credits & License)

- เผยแพร่ภายใต้สัญญาอนุญาต **MIT License** — ดูรายละเอียดใน [LICENSE](LICENSE)
- ต่อยอดและดัดแปลงบางส่วนจาก [niawjunior/aipass-bridge@5e19e78](https://github.com/niawjunior/aipass-bridge) (MIT License)

---

## English Summary & Quick Start

**`aipass-opencode-bridge`** connects **AiPASS** (`https://de.aipass.net/chat`) to **OpenCode** (CLI, Web, Serve, Desktop) and **T3 Code** via a Chromium MV3 extension and an OpenAI-compatible bridge.

> **Compliance Notice:** You must use your own authorized AiPASS account and comply with [AiPASS Terms §3.4](https://aipass.go.th/term-and-cond-th). Do not share accounts or expose the bridge as a public multi-tenant service.

### Quick Start

1. **Mode 1 (Local PC — macOS / Linux / Windows+WSL):**
   - Run `bash client/install-local.sh`
   - Load `extension/` unpacked in `chrome://extensions` (Chrome / Edge / Brave / Dia)
   - Sign in at `https://de.aipass.net/chat`, then run `opencode-aipass` (OpenCode) or `aipass-bridge` (T3 Code on `127.0.0.1:4098`)
   - See [docs/local-setup.md](docs/local-setup.md)
2. **Mode 2 (24/7 Server + Automatic Pre-send-only Local Fallback):**
   - **Docker Compose:** `docker compose -f deploy/docker/docker-compose.yml up -d`, tunnel `6080` over SSH and run `docker compose -f deploy/docker/docker-compose.yml exec aipass-bridge aipass-vnc` for one-time AiPASS login & pairing
   - **Linux / LXC `systemd`:** `bash deploy/systemd/install-server.sh --install-deps` + `systemctl --user enable --now aipass-bridge-server aipass-chrome`
   - Copy [client/upstream.example.json](client/upstream.example.json) to `${XDG_STATE_HOME:-$HOME/.local/state}/opencode-aipass-mobile/upstream.json` (`chmod 600`) for automatic remote primary + pre-send-only local browser fallback
   - See [docs/server-24x7.md](docs/server-24x7.md)
