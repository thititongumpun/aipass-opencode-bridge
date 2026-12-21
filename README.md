# aipass-opencode-bridge

สะพานเชื่อมต่อ **AiPASS** (`https://de.aipass.net/chat`) เข้ากับ **OpenCode** (CLI / Web / Serve / Desktop) และ **T3 Code** ผ่านส่วนขยาย Chromium (MV3) และ OpenAI-compatible API พร้อมระบบสลับใช้งานระหว่าง **โหมดเครื่องตัวเอง (Mode 1)** กับ **โหมด Server 24/7 + Automatic Local Fallback (Mode 2)**

> [!WARNING]
> **ข้อกำหนดการใช้งาน AiPASS Terms §3.4 (กรุณาอ่านก่อนใช้งาน)**
>
> โปรเจกต์นี้เชื่อมต่อผ่านเซสชันเบราว์เซอร์ที่ผู้ใช้ล็อกอินด้วยบัญชี AiPASS ของตนเองเท่านั้น ผู้ใช้งานต้องตรวจสอบและปฏิบัติตาม [ข้อกำหนดและเงื่อนไขการใช้งาน AiPASS (§3.4)](https://aipass.go.th/term-and-cond-th) รวมถึงนโยบายขององค์กร/หน่วยงานที่ออกบัญชีให้คุณ ห้ามนำเครื่องมือนี้ไปแชร์บัญชี ปล่อยเช่า API สาธารณะ หรือใช้งานนอกเหนือสิทธิ์ที่ได้รับอนุญาต

---

## สารบัญ

- [เลือกโหมดการใช้งาน](#เปรียบเทียบโหมดการใช้งาน-วิธีที่-1-vs-วิธีที่-2)
- [วิธีที่ 1: ติดตั้งบนเครื่องตัวเอง (คู่มือฉบับเต็ม)](#วิธีที่-1-ติดตั้งบนเครื่องตัวเอง-local-pc--คู่มือฉบับเต็ม)
  - [1. ความต้องการและติดตั้ง](#1-ความต้องการเบื้องต้นและติดตั้งตัว-bridge-clientinstall-localsh) · [2. โหลดส่วนขยาย](#2-โหลดส่วนขยาย-chromium-chrome--dia--arc--brave--edge) · [3. รหัสที่ต้องใช้](#3-รหัสที่ต้องใช้-และหาได้จากที่ไหน)
  - [4. OpenCode CLI](#4-การใช้งานกับ-opencode-cli--web--serve) · [5. T3 Code](#5-การใช้งานกับ-t3-code-aipass-bridge-บน-1270014098) · [6. Windows + WSL](#6-ตัวช่วยเสริมสำหรับ-windows--wsl-ไม่บังคับ)
  - [7. ดูเครดิต](#7-การตรวจสอบเครดิต-aipass) · [8. แก้ปัญหาที่พบบ่อย](#8-แก้ปัญหาที่พบบ่อย-troubleshooting)
- [วิธีที่ 2: Server 24/7](#วิธีที่-2-deploy-server-247--automatic-local-fallback-ขั้นสูง)
- [โครงสร้างความปลอดภัย](#โครงสร้างความปลอดภัย-security-model) · [English Summary](#english-summary--quick-start)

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

## วิธีที่ 1: ติดตั้งบนเครื่องตัวเอง (Local PC) — คู่มือฉบับเต็ม

ทำตามหัวข้อ 1 → 2 → 3 แล้วเลือก **4 (OpenCode CLI)** หรือ **5 (T3 Code)** อย่างใดอย่างหนึ่ง ติดปัญหาดู **หัวข้อ 8**

```bash
git clone https://github.com/thititongumpun/aipass-opencode-bridge.git
cd aipass-opencode-bridge
```

### 1. ความต้องการเบื้องต้นและติดตั้งตัว Bridge (`client/install-local.sh`)

#### สำหรับ macOS

1. ตรวจสอบเวอร์ชัน Python (`python3 --version` ต้องเป็น `3.11` ขึ้นไป) หากต่ำกว่าให้ติดตั้งผ่าน Homebrew:

```bash
brew install python@3.12
```

2. ติดตั้ง **OpenCode** ตามคู่มือทางการของ OpenCode (เช่น `brew install anomalyco/tap/opencode` หรือติดตั้งให้คำสั่ง `opencode` อยู่ใน `PATH`)
   - ถ้าจะใช้กับ **T3 Code** ต้องเป็น OpenCode **`2.0.18` ขึ้นไป** ตรวจด้วย `opencode --version` (ถ้าต่ำกว่าให้รัน `opencode upgrade`)
3. เพิ่ม `~/.local/bin` เข้า `PATH` ใน `~/.zshrc` แล้วโหลดใหม่:

```bash
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zshrc
source ~/.zshrc
```

#### สำหรับ Linux / Windows + WSL2

- ใช้ `python3` เวอร์ชัน `3.11` ขึ้นไป (พร้อม `python3 -m venv`) และติดตั้ง OpenCode (ถ้าใช้กับ T3 Code ต้องเป็น `2.0.18` ขึ้นไป)
- สำหรับผู้ใช้ **Windows** ให้ติดตั้งและรันคำสั่งทั้งหมดนี้ภายใน **WSL2** (เช่น Ubuntu)

#### รันตัวติดตั้ง

```bash
./client/install-local.sh
```

สคริปต์ [client/install-local.sh](client/install-local.sh) จะดำเนินการดังนี้:

- คัดลอกซอร์สโค้ดและ `extension/` ไปไว้ที่ `${AIPASS_INSTALL_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/aipass-opencode-bridge}`
- สร้าง virtual environment (`.venv`) และติดตั้งแพ็กเกจจาก [requirements.txt](requirements.txt)
- สร้างคำสั่งใช้งานใน `~/.local/bin` (ตรวจสอบให้ `$HOME/.local/bin` อยู่ใน `PATH` ของคุณ):
  - `opencode-aipass` → รัน [bridge.py](bridge.py) สำหรับ OpenCode CLI / Web / Serve (`127.0.0.1:47836`)
  - `aipass-bridge` → รัน [mobile.py](mobile.py) สำหรับ T3 Code (`127.0.0.1:4098` + local router `127.0.0.1:47837`)
  - `aipass-credit` → รัน [credit.py](credit.py) สำหรับดูเครดิต AiPASS ในเทอร์มินัล

> หมายเหตุ: หากต้องการกำหนดตำแหน่ง OpenCode binary เอง ให้ตั้งตัวแปรสภาพแวดล้อม `OPENCODE_BIN=/path/to/opencode` (ระบบค้นหาตามลำดับ `OPENCODE_BIN` → `~/.local/share/opencode-aipass/v2/bin/opencode` → `PATH`)

---

### 2. โหลดส่วนขยาย Chromium (Chrome / Dia / Arc / Brave / Edge)

ส่วนขยายรองรับเบราว์เซอร์ตระกูล Chromium ทุกตัว (Chrome, Dia, Arc, Brave, Edge):

1. เปิดหน้าส่วนขยายของเบราว์เซอร์:
   - Chrome / Dia / Arc: `chrome://extensions`
   - Edge: `edge://extensions`
   - Brave: `brave://extensions`
2. เปิดสวิตช์ **Developer mode** (โหมดนักพัฒนาซอฟต์แวร์)
3. กด **Load unpacked** (โหลดส่วนขยายที่คลายการบีบอัดแล้ว)
4. เลือกโฟลเดอร์ `extension/` ในคลังโค้ดนี้ หรือโฟลเดอร์ `~/.local/share/aipass-opencode-bridge/extension` (ตัวติดตั้งคัดลอกไว้ให้แล้ว ไม่ต้องดาวน์โหลดจากที่อื่น)
   - *สำหรับผู้ใช้ macOS:* `.local` เป็นโฟลเดอร์ซ่อน ในหน้าต่างเลือกโฟลเดอร์ให้กด `Cmd+Shift+G` แล้ววาง path หรือรัน `open ~/.local/share/aipass-opencode-bridge/extension` เพื่อเปิดใน Finder
   - *สำหรับผู้ใช้ WSL:* สามารถโหลดโฟลเดอร์ผ่าน path เช่น `\\wsl$\Ubuntu\home\<user>\.local\share\aipass-opencode-bridge\extension` หรือคัดลอกโฟลเดอร์ `extension/` ไปไว้ใน Windows ก็ได้
5. ปักหมุดไอคอน **AiPASS for OpenCode** บนแถบเครื่องมือ (กดไอคอนจิ๊กซอว์ 🧩 → ปักหมุด) เพื่อให้กดได้สะดวก
6. เปิดแท็บ `https://de.aipass.net/chat` และล็อกอินบัญชี AiPASS ของคุณให้เรียบร้อย

> กดไอคอนส่วนขยายจะเปิดหน้า **Desktop** (`connect.html#desktop`) เสมอ ซึ่งเชื่อมกับ `aipass-bridge` (T3 Code) เท่านั้น ถ้าใช้ `opencode-aipass` ต้องกดลิงก์ **"เปิดหน้าเชื่อมต่อแบบ Terminal"** ในหน้านั้นต่ออีกครั้ง (ดูหัวข้อ 4)

---

### 3. รหัสที่ต้องใช้ และหาได้จากที่ไหน

มีรหัส 2 ชนิดที่ต้องกรอกเอง (ไม่ต้องสมัครหรือขอจากที่ไหน ตัว bridge สร้างให้ในเครื่อง):

| รหัส | ใช้กับ | กรอกที่ไหน | หาได้จากที่ไหน | เปลี่ยนเมื่อไร |
| :--- | :--- | :--- | :--- | :--- |
| **Pair code** | `opencode-aipass` | หน้า **Terminal** ของส่วนขยาย | บรรทัด `Pair code: …` ในเทอร์มินัลที่รัน `opencode-aipass` | สุ่มใหม่ทุกครั้งที่รัน |
| **Pair code** (`pin`) | `aipass-bridge` | หน้า **Desktop** ของส่วนขยาย | ค่า `"pin"` ในบรรทัด JSON `{"event": "listening", …}` ในเทอร์มินัลที่รัน `aipass-bridge` | สุ่มใหม่ทุกครั้งที่รัน (ไม่ต้องใช้ถ้าติ๊ก **Remember** ไว้แล้ว: บรรทัดเดียวกันจะมี `"trusted": true`) |
| **Server Password** | T3 Code | T3 Code → Settings → Providers → OpenCode → Server Password | ไฟล์ `~/.local/state/opencode-aipass-mobile/server-password` (สร้างตอนรัน `aipass-bridge` ครั้งแรก) | คงเดิมทุกครั้ง กรอกใน T3 ครั้งเดียวพอ |

ตัวอย่างสิ่งที่เทอร์มินัลแสดง (ค่าจริงจะต่างกัน):

```text
# opencode-aipass
Pair code: AbCdEfGh12345678

# aipass-bridge
{"event": "listening", "port": 47837, "serve": 4098, "trusted": false, "pin": "AbCdEfGh12345678", ...}
```

คัดลอก Server Password ไปไว้ใน clipboard:

```bash
# macOS
tr -d '\r\n' < ~/.local/state/opencode-aipass-mobile/server-password | pbcopy
# Linux / WSL
cat "${XDG_STATE_HOME:-$HOME/.local/state}/opencode-aipass-mobile/server-password"
```

> - Pair code ใช้ได้กับ bridge ที่กำลังรันอยู่ตัวนั้นเท่านั้น ถ้าหยุดแล้วรันใหม่ต้องใช้ code ใหม่ (ยกเว้น `aipass-bridge` ที่จำการจับคู่ไว้แล้ว)
> - **Remember** เก็บเฉพาะรหัสเชื่อมซ้ำในเครื่อง ไม่เก็บ Pair code ถ้าต้องการยกเลิก กด **ลืมการจับคู่ที่จดจำไว้** ในหน้า Desktop
> - ห้ามแชร์ Server Password หรือ commit ลง git
> - ถ้าใช้ Server 24/7 (Mode 2) จะมีรหัสเพิ่มอีก 2 ตัวคือ `pair-pin` และ `api-key` บนเซิร์ฟเวอร์ ดู [docs/server-24x7.md](docs/server-24x7.md)

---

### 4. การใช้งานกับ OpenCode (CLI / Web / Serve)

1. รันคำสั่งในเทอร์มินัล:

```bash
opencode-aipass
```

หรือส่งต่อคำสั่งของ OpenCode เช่นเปิด Web UI หรือ Serve:

```bash
opencode-aipass -- web
opencode-aipass -- serve
```

2. เทอร์มินัลจะแสดง **Pair code** และเส้นทางโฟลเดอร์ `extension` (ดู [รหัสที่ต้องใช้](#3-รหัสที่ต้องใช้-และหาได้จากที่ไหน))
3. กดไอคอนส่วนขยาย **AiPASS for OpenCode** บนเบราว์เซอร์ → ในหน้า Desktop ที่เปิดขึ้น กดลิงก์ **"เปิดหน้าเชื่อมต่อแบบ Terminal"** (หน้า `connect.html` แบบไม่มี `#desktop`) → กรอก **Pair code** → ติ๊กช่องยินยอม → กด **เชื่อมต่อ** (หมายเหตุ: ตัวเลือก **Remember** ใช้สำหรับ `aipass-bridge` บนพอร์ต `47837` ส่วน `opencode-aipass` ใช้พอร์ต `47836`)
   - ถ้ากรอก Pair code ในหน้า Desktop จะขึ้น **OFFLINE** เพราะหน้านั้นเชื่อมพอร์ต `47837` ไม่ใช่ `47836`
4. เมื่อ Pair สำเร็จ OpenCode จะเริ่มทำงานและใช้โมเดล `aipass/extension` (ตามโมเดลที่เลือกไว้ในส่วนขยาย) หรือระบุโมเดลเจาะจงด้วย `opencode-aipass --model <model-id>`

> หากมีไฟล์ `upstream.json` บนเครื่องแต่ต้องการบังคับใช้เบราว์เซอร์เครื่องตัวเองอย่างเดียวในรอบนี้ ให้รัน `opencode-aipass --no-upstream`

---

### 5. การใช้งานกับ T3 Code (`aipass-bridge` บน `127.0.0.1:4098`)

`aipass-bridge` เปิด local router บน `127.0.0.1:47837` และ headless OpenCode V2 `serve` บน `127.0.0.1:4098` สำหรับเชื่อมต่อกับ T3 Code (บน macOS, Linux, และ WSL):

1. รันในเทอร์มินัล:

```bash
aipass-bridge
```

2. หน้าต่าง/เอาต์พุต JSON จะแสดง `pin` (Pair code — ดู [รหัสที่ต้องใช้](#3-รหัสที่ต้องใช้-และหาได้จากที่ไหน)) — กดไอคอนส่วนขยาย **AiPASS for OpenCode** (`connect.html#desktop`, พอร์ต `47837`) กรอก Pair code ติ๊ก **Remember** แล้วกด **Connect** ในครั้งแรก
3. คัดลอกรหัสผ่านของเซิร์ฟเวอร์ (ถ้าแอป T3 Code ถามหา Server Password):
   - **บน macOS:**
     ```bash
     tr -d '\r\n' < ~/.local/state/opencode-aipass-mobile/server-password | pbcopy
     ```
   - **บน Linux / WSL:**
     ```bash
     cat "${XDG_STATE_HOME:-$HOME/.local/state}/opencode-aipass-mobile/server-password"
     ```
4. ตั้งค่าใน **T3 Code**: **Settings → Providers → OpenCode** → เปิด **Enabled**
   - **Server URL:** `http://127.0.0.1:4098`
   - **Server Password:** วางรหัสจากข้อ 3
   - กด **Refresh** ที่ provider สถานะควรเปลี่ยนเป็นพร้อมใช้งาน
5. เลือกโมเดล `aipass/extension` ใน T3 Code (ใช้โมเดลที่เลือกไว้ในส่วนขยาย) แล้วลองส่งข้อความ

สิ่งที่ต้องเปิดทิ้งไว้ระหว่างใช้งาน:

- เทอร์มินัลที่รัน `aipass-bridge` (ปิดแล้ว T3 Code จะเชื่อมไม่ได้)
- แท็บ `https://de.aipass.net/chat` และหน้าเชื่อมต่อของส่วนขยาย
- ครั้งถัดไปถ้าติ๊ก **Remember** ไว้ แค่รัน `aipass-bridge` ก็เชื่อมต่อเองโดยไม่ต้องกรอก Pair code ใหม่

ตรวจว่า server บน `4098` เป็น OpenCode V2 และรหัสผ่านถูกต้อง (macOS / Linux):

```bash
curl -s -u "opencode:$(tr -d '\r\n' < ~/.local/state/opencode-aipass-mobile/server-password)" http://127.0.0.1:4098/api/info
```

ต้องได้ JSON ที่มี `"version":"2.…"` ถ้าได้หน้า HTML แสดงว่ายังเป็น OpenCode V1 (ดูหัวข้อ 8)

---

### 6. ตัวช่วยเสริมสำหรับ Windows + WSL (ไม่บังคับ)

ในโฟลเดอร์ [client/windows/](client/windows/mobile.ps1) มีสคริปต์ PowerShell 5.1 สำหรับเปิดใช้งานจากฝั่ง Windows ได้สะดวกขึ้น:

#### 6.1 Launcher หน้าต่างย่อ (`mobile.ps1`)

คัดลอก `client/windows/mobile.ps1` ไปยัง `%LOCALAPPDATA%\OpenCode-AiPASS\mobile.ps1` แล้วรัน:

```powershell
powershell.exe -NoProfile -WindowStyle Hidden -STA -File "$env:LOCALAPPDATA\OpenCode-AiPASS\mobile.ps1"
```

- สคริปต์จะเรียก `wsl.exe` ไปรัน `~/.local/bin/aipass-bridge` ให้อัตโนมัติ (รองรับ `-Distro`, `-Browser` เช่นพาธของ Chrome/Edge/Brave/Dia; ถ้าไม่ระบุ `-Browser` จะค้นหา Dia, Chrome, Edge ให้อัตโนมัติ)
- เมื่อใช้คู่กับ Server 24/7 (`upstream.json`) จะไม่เปิดแท็บเบราว์เซอร์บน Windows เว้นแต่เซิร์ฟเวอร์ปลายทางติดต่อไม่ได้

#### 6.2 Native Messaging Host (`install-native.ps1`)

ใช้เมื่อต้องการให้ส่วนขยายบน Windows สั่งเปิด/แสดงหน้าต่าง launcher อัตโนมัติ (จำกัดสิทธิ์เฉพาะผู้ใช้ปัจจุบัน `HKCU` เท่านั้น ไม่ต้องใช้ Admin และต้องสร้าง Windows Desktop shortcut ชื่อ `AiPASS Bridge.lnk` ไว้ที่หน้า Desktop ด้วย):

```powershell
cd client\windows
powershell.exe -NoProfile -File .\install-native.ps1 -ExtensionId <32-char-id-from-chrome://extensions> -Browser Chrome
```

ค่า `-Browser` ที่รองรับคือ `Chromium` (ค่าเริ่มต้น, ใช้ได้กับ Dia/Chromium), `Chrome`, `Edge`, และ `Brave`

---

### 7. การตรวจสอบเครดิต AiPASS

มี 3 วิธีในการดูเครดิตคงเหลือ (ทุกวิธีเป็นการอ่านภายใน ไม่ส่งข้อความหาโมเดล และไม่เสียเครดิต):

1. **คำสั่งในแชท `/aipass-usage`:** พิมพ์ `/aipass-usage` ในห้องแชทของ OpenCode หรือ T3 Code เพื่อแสดงยอดเครดิตคงเหลือทันที
2. **Footer ท้ายคำตอบอัตโนมัติ:** ทั้ง `aipass-bridge` และ Server (`--footer`) จะแนบยอดเครดิตคงเหลือไว้ท้ายคำตอบแบบข้อความให้อัตโนมัติ (หากต้องการปิดในเครื่องตัวเองให้ตั้ง `OPENCODE_AIPASS_CREDIT_FOOTER=0`)
3. **จอมอนิเตอร์ในเทอร์มินัล (`aipass-credit --watch`):**

```bash
aipass-credit          # แสดงเครดิตครั้งเดียว
aipass-credit --watch  # รีเฟรชทุก 60 วินาที (หรือ --interval 30 ขั้นต่ำ 15 วินาที)
```

> หมายเหตุ: `aipass-credit` อ่านค่าจาก Unix socket ของ `aipass-bridge` (`${XDG_STATE_HOME:-~/.local/state}/opencode-aipass-mobile/credit.sock`) จึงต้องเปิด `aipass-bridge` ทิ้งไว้ระหว่างใช้งานคำสั่งนี้

---

### 8. แก้ปัญหาที่พบบ่อย (Troubleshooting)

| อาการ | สาเหตุ | วิธีแก้ |
| :--- | :--- | :--- |
| กดไอคอนส่วนขยายแล้วไม่มีอะไรเกิดขึ้น | ไอคอนถูกซ่อนในเมนูจิ๊กซอว์ หรือยังไม่ได้โหลดส่วนขยาย | เปิด `chrome://extensions` ตรวจว่ามีการ์ด **AiPASS for OpenCode** แล้วปักหมุดไอคอนจากเมนู 🧩 |
| หน้าเชื่อมต่อขึ้น **OFFLINE** "ตัดการเชื่อมต่อแล้ว ตรวจว่า bridge ยังเปิดอยู่" | ใช้หน้าไม่ตรงกับคำสั่งที่รัน (Desktop ↔ `aipass-bridge` พอร์ต `47837`, Terminal ↔ `opencode-aipass` พอร์ต `47836`) หรือ bridge ไม่ได้รันอยู่ | รันคำสั่งให้ตรงกับหน้า: ใช้ T3 Code ให้รัน `aipass-bridge` แล้วใช้หน้า Desktop / ใช้ OpenCode CLI ให้รัน `opencode-aipass` แล้วใช้หน้า Terminal |
| T3 Code: **Unavailable** · Couldn't reach the configured OpenCode server at `http://127.0.0.1:4098` | T3 ตรวจ server ตอนที่ `aipass-bridge` ยังไม่พร้อม (ตรวจภายใน 5 วินาทีแล้วไม่ลองใหม่เอง) หรือ `aipass-bridge` ไม่ได้รันอยู่ | ตรวจว่า `aipass-bridge` ยังรันอยู่ แล้วกด **Refresh** ที่ provider OpenCode (หรือปิด/เปิด **Enabled**, หรือปิด T3 Code ด้วย `Cmd+Q` แล้วเปิดใหม่) |
| T3 Code: **Limited support** · Use >=2.0.18 | `serve` บนพอร์ต `4098` เป็น OpenCode V1 — เวอร์ชันที่ติดตั้งเก่าเกินไป หรือ `aipass-bridge` ยังรัน binary ตัวเก่าค้างอยู่หลังอัปเดต OpenCode | ตรวจ `opencode --version` ให้เป็น `2.0.18` ขึ้นไป (`opencode upgrade`) แล้ว **หยุด `aipass-bridge` ด้วย `Ctrl+C` และรันใหม่** จากนั้นกด Refresh ใน T3 Code |
| T3 Code: **401 Unauthorized** | Server Password ใน T3 ไม่ตรงกับไฟล์ `server-password` | คัดลอกใหม่ตามหัวข้อ 3 แล้ววางใน T3 Code |
| `aipass-credit` ขึ้นว่าติดต่อไม่ได้ | `aipass-bridge` ไม่ได้รันอยู่ | รัน `aipass-bridge` ก่อน แล้วค่อยใช้ `aipass-credit` |

---

## วิธีที่ 2: Deploy Server 24/7 + Automatic Local Fallback (ขั้นสูง)

ติดตั้งวิธีที่ 1 บนเครื่องตัวเองให้ใช้งานได้ก่อน แล้วค่อยเพิ่มเซิร์ฟเวอร์ ขั้นตอนละเอียดทั้งหมด (2A Docker, 2B systemd/LXC, Tailscale, `upstream.json`, แก้ปัญหา) อยู่ใน **[docs/server-24x7.md](docs/server-24x7.md)**

### แบบ 2A: Docker Compose (แนะนำ)

```bash
docker compose -f deploy/docker/docker-compose.yml up -d
```

จากนั้นเปิด SSH tunnel เพื่อเข้า noVNC (`http://127.0.0.1:6080/vnc.html`) สำหรับล็อกอิน AiPASS และ Pair ครั้งแรก:

```bash
ssh -t -L 6080:127.0.0.1:6080 user@server \
  docker compose -f /path/to/aipass-opencode-bridge/deploy/docker/docker-compose.yml exec aipass-bridge aipass-vnc
```

### แบบ 2B: Bare-metal Linux / Proxmox LXC (`systemd --user`)

```bash
bash deploy/systemd/install-server.sh --install-deps
loginctl enable-linger "$USER"
systemctl --user enable --now aipass-bridge-server aipass-chrome
```

ตั้งค่าไฟล์ `upstream.json` (`chmod 600`) บนเครื่องลูกจากเทมเพลต [client/upstream.example.json](client/upstream.example.json) เพื่อให้ทั้ง `opencode-aipass` และ `aipass-bridge` ใช้ Server 24/7 เป็นหลักและ Fallback มาที่เบราว์เซอร์เครื่องตัวเองอัตโนมัติ

👉 อ่านคู่มือฉบับเต็ม (Docker, systemd, Proxmox LXC + Tailscale Serve, `upstream.json` และวิธีแก้ปัญหา): **[docs/server-24x7.md](docs/server-24x7.md)**

---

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
   - Enter the **Pair code** printed in the terminal (`Pair code: …`, or `"pin"` in `aipass-bridge`'s JSON) into the extension's connect page; for T3 Code use server URL `http://127.0.0.1:4098` and the password in `~/.local/state/opencode-aipass-mobile/server-password`
   - T3 Code needs OpenCode `>= 2.0.18`
   - Full step-by-step guide (codes, T3 Code settings, troubleshooting): the Thai sections above
2. **Mode 2 (24/7 Server + Automatic Pre-send-only Local Fallback):**
   - **Docker Compose:** `docker compose -f deploy/docker/docker-compose.yml up -d`, tunnel `6080` over SSH and run `docker compose -f deploy/docker/docker-compose.yml exec aipass-bridge aipass-vnc` for one-time AiPASS login & pairing
   - **Linux / LXC `systemd`:** `bash deploy/systemd/install-server.sh --install-deps` + `systemctl --user enable --now aipass-bridge-server aipass-chrome`
   - Copy [client/upstream.example.json](client/upstream.example.json) to `${XDG_STATE_HOME:-$HOME/.local/state}/opencode-aipass-mobile/upstream.json` (`chmod 600`) for automatic remote primary + pre-send-only local browser fallback
   - See [docs/server-24x7.md](docs/server-24x7.md)
