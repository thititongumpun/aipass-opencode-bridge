# คู่มือติดตั้ง Mode 1: ใช้บนเครื่องตัวเอง (macOS / Linux / Windows+WSL)

คู่มือนี้อธิบายการติดตั้งและใช้งาน `aipass-opencode-bridge` บนเครื่องส่วนตัวเพื่อเชื่อมต่อ **AiPASS** (`https://de.aipass.net/chat`) เข้ากับ **OpenCode** (CLI / Web / Serve) และ **T3 Code**

---

## 1. ความต้องการเบื้องต้นและติดตั้งตัว Bridge (`client/install-local.sh`)

### สำหรับ macOS

1. ตรวจสอบเวอร์ชัน Python (`python3 --version` ต้องเป็น `3.11` ขึ้นไป) หากต่ำกว่าให้ติดตั้งผ่าน Homebrew:

```bash
brew install python@3.12
```

2. ติดตั้ง **OpenCode** ตามคู่มือทางการของ OpenCode (เช่น `brew install anomalyco/tap/opencode` หรือติดตั้งให้คำสั่ง `opencode` อยู่ใน `PATH`)
3. เพิ่ม `~/.local/bin` เข้า `PATH` ใน `~/.zshrc` แล้วโหลดใหม่:

```bash
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zshrc
source ~/.zshrc
```

### สำหรับ Linux / Windows + WSL2

- ใช้ `python3` เวอร์ชัน `3.11` ขึ้นไป (พร้อม `python3 -m venv`) และติดตั้ง OpenCode
- สำหรับผู้ใช้ **Windows** ให้ติดตั้งและรันคำสั่งทั้งหมดนี้ภายใน **WSL2** (เช่น Ubuntu)

### รันตัวติดตั้ง

```bash
./client/install-local.sh
```

สคริปต์ [client/install-local.sh](../client/install-local.sh) จะดำเนินการดังนี้:

- คัดลอกซอร์สโค้ดและ `extension/` ไปไว้ที่ `${AIPASS_INSTALL_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/aipass-opencode-bridge}`
- สร้าง virtual environment (`.venv`) และติดตั้งแพ็กเกจจาก [requirements.txt](../requirements.txt)
- สร้างคำสั่งใช้งานใน `~/.local/bin` (ตรวจสอบให้ `$HOME/.local/bin` อยู่ใน `PATH` ของคุณ):
  - `opencode-aipass` → รัน [bridge.py](../bridge.py) สำหรับ OpenCode CLI / Web / Serve (`127.0.0.1:47836`)
  - `aipass-bridge` → รัน [mobile.py](../mobile.py) สำหรับ T3 Code (`127.0.0.1:4098` + local router `127.0.0.1:47837`)
  - `aipass-credit` → รัน [credit.py](../credit.py) สำหรับดูเครดิต AiPASS ในเทอร์มินัล

> หมายเหตุ: หากต้องการกำหนดตำแหน่ง OpenCode binary เอง ให้ตั้งตัวแปรสภาพแวดล้อม `OPENCODE_BIN=/path/to/opencode` (ระบบค้นหาตามลำดับ `OPENCODE_BIN` → `~/.local/share/opencode-aipass/v2/bin/opencode` → `PATH`)

---

## 2. โหลดส่วนขยาย Chromium (Chrome / Dia / Arc / Brave / Edge)

ส่วนขยายรองรับเบราว์เซอร์ตระกูล Chromium ทุกตัว (Chrome, Dia, Arc, Brave, Edge):

1. เปิดหน้าส่วนขยายของเบราว์เซอร์:
   - Chrome / Dia / Arc: `chrome://extensions`
   - Edge: `edge://extensions`
   - Brave: `brave://extensions`
2. เปิดสวิตช์ **Developer mode** (โหมดนักพัฒนาซอฟต์แวร์)
3. กด **Load unpacked** (โหลดส่วนขยายที่คลายการบีบอัดแล้ว)
4. เลือกโฟลเดอร์ `extension/` ในคลังโค้ดนี้ หรือโฟลเดอร์ `~/.local/share/aipass-opencode-bridge/extension`
   - *สำหรับผู้ใช้ WSL:* สามารถโหลดโฟลเดอร์ผ่าน path เช่น `\\wsl$\Ubuntu\home\<user>\.local\share\aipass-opencode-bridge\extension` หรือคัดลอกโฟลเดอร์ `extension/` ไปไว้ใน Windows ก็ได้
5. เปิดแท็บ `https://de.aipass.net/chat` และล็อกอินบัญชี AiPASS ของคุณให้เรียบร้อย

---

## 3. การใช้งานกับ OpenCode (CLI / Web / Serve)

1. รันคำสั่งในเทอร์มินัล:

```bash
opencode-aipass
```

หรือส่งต่อคำสั่งของ OpenCode เช่นเปิด Web UI หรือ Serve:

```bash
opencode-aipass -- web
opencode-aipass -- serve
```

2. เทอร์มินัลจะแสดง **Pair code** และเส้นทางโฟลเดอร์ `extension`
3. กดไอคอนส่วนขยาย **AiPASS for OpenCode** บนเบราว์เซอร์ → กด **"เปิดหน้าเชื่อมต่อแบบ Terminal"** (หน้า `connect.html` แบบไม่มี `#desktop`) → กรอก **Pair code** → กด **Connect** (หมายเหตุ: ตัวเลือก **Remember** ใช้สำหรับ `aipass-bridge` บนพอร์ต `47837` ส่วน `opencode-aipass` ใช้พอร์ต `47836`)
4. เมื่อ Pair สำเร็จ OpenCode จะเริ่มทำงานและใช้โมเดล `aipass/extension` (ตามโมเดลที่เลือกไว้ในส่วนขยาย) หรือระบุโมเดลเจาะจงด้วย `opencode-aipass --model <model-id>`

> หากมีไฟล์ `upstream.json` บนเครื่องแต่ต้องการบังคับใช้เบราว์เซอร์เครื่องตัวเองอย่างเดียวในรอบนี้ ให้รัน `opencode-aipass --no-upstream`

---

## 4. การใช้งานกับ T3 Code (`aipass-bridge` บน `127.0.0.1:4098`)

`aipass-bridge` เปิด local router บน `127.0.0.1:47837` และ headless OpenCode V2 `serve` บน `127.0.0.1:4098` สำหรับเชื่อมต่อกับ T3 Code (บน macOS, Linux, และ WSL):

1. รันในเทอร์มินัล:

```bash
aipass-bridge
```

2. หน้าต่าง/เอาต์พุต JSON จะแสดง `pin` (Pair code) — กดไอคอนส่วนขยาย **AiPASS for OpenCode** (`connect.html#desktop`, พอร์ต `47837`) กรอก Pair code ติ๊ก **Remember** แล้วกด **Connect** ในครั้งแรก
3. คัดลอกรหัสผ่านของเซิร์ฟเวอร์ (ถ้าแอป T3 Code ถามหา Server Password):
   - **บน macOS:**
     ```bash
     tr -d '\r\n' < ~/.local/state/opencode-aipass-mobile/server-password | pbcopy
     ```
   - **บน Linux / WSL:**
     ```bash
     cat "${XDG_STATE_HOME:-$HOME/.local/state}/opencode-aipass-mobile/server-password"
     ```
4. ตั้งค่าใน **T3 Code** ให้ชี้มาที่ `http://127.0.0.1:4098` (Provider: `AiPASS` / OpenCode server) และใช้งานได้ทันที

---

## 5. ตัวช่วยเสริมสำหรับ Windows + WSL (ไม่บังคับ)

ในโฟลเดอร์ [client/windows/](../client/windows/mobile.ps1) มีสคริปต์ PowerShell 5.1 สำหรับเปิดใช้งานจากฝั่ง Windows ได้สะดวกขึ้น:

### 5.1 Launcher หน้าต่างย่อ (`mobile.ps1`)

คัดลอก `client/windows/mobile.ps1` ไปยัง `%LOCALAPPDATA%\OpenCode-AiPASS\mobile.ps1` แล้วรัน:

```powershell
powershell.exe -NoProfile -WindowStyle Hidden -STA -File "$env:LOCALAPPDATA\OpenCode-AiPASS\mobile.ps1"
```

- สคริปต์จะเรียก `wsl.exe` ไปรัน `~/.local/bin/aipass-bridge` ให้อัตโนมัติ (รองรับ `-Distro`, `-Browser` เช่นพาธของ Chrome/Edge/Brave/Dia; ถ้าไม่ระบุ `-Browser` จะค้นหา Dia, Chrome, Edge ให้อัตโนมัติ)
- เมื่อใช้คู่กับ Server 24/7 (`upstream.json`) จะไม่เปิดแท็บเบราว์เซอร์บน Windows เว้นแต่เซิร์ฟเวอร์ปลายทางติดต่อไม่ได้

### 5.2 Native Messaging Host (`install-native.ps1`)

ใช้เมื่อต้องการให้ส่วนขยายบน Windows สั่งเปิด/แสดงหน้าต่าง launcher อัตโนมัติ (จำกัดสิทธิ์เฉพาะผู้ใช้ปัจจุบัน `HKCU` เท่านั้น ไม่ต้องใช้ Admin และต้องสร้าง Windows Desktop shortcut ชื่อ `AiPASS Bridge.lnk` ไว้ที่หน้า Desktop ด้วย):

```powershell
cd client\windows
powershell.exe -NoProfile -File .\install-native.ps1 -ExtensionId <32-char-id-from-chrome://extensions> -Browser Chrome
```

ค่า `-Browser` ที่รองรับคือ `Chromium` (ค่าเริ่มต้น, ใช้ได้กับ Dia/Chromium), `Chrome`, `Edge`, และ `Brave`

---

## 6. การตรวจสอบเครดิต AiPASS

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

## อ่านต่อ

- ต้องการรัน AiPASS ทิ้งไว้ตลอด 24 ชั่วโมงและสลับใช้งานจากหลายเครื่อง? ดูที่ [docs/server-24x7.md](server-24x7.md)
- กลับไปหน้าหลัก: [README.md](../README.md)
