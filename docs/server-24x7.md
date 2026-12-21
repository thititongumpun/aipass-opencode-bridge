# คู่มือ Deploy Mode 2: Server 24/7 + Automatic Local Fallback

คู่มือนี้อธิบายการตั้งค่า **AiPASS Bridge Server 24/7** เพื่อเปิดเบราว์เซอร์ AiPASS ทิ้งไว้บนเซิร์ฟเวอร์ตลอดเวลา (ผ่าน Docker Compose หรือ Linux/Proxmox LXC `systemd`) พร้อมเชื่อมเครื่องส่วนตัวเข้าหากันด้วย **Remote Primary + Automatic Pre-send-only Local Fallback**

---

## วิธี 2A: Deploy ด้วย Docker Compose (แนะนำ)

ไฟล์ทั้งหมดอยู่ใน [deploy/docker/](../deploy/docker/docker-compose.yml):
- รันด้วยผู้ใช้ `aipass` (non-root) พร้อม Playwright Chromium + Xvfb
- `/extension` (`47837`) อยู่เฉพาะ loopback ภายใน container และไม่เปิดพอร์ตออกนอก host
- `noVNC` (`6080`) bind เฉพาะ `127.0.0.1:6080` และปิดไว้ตลอดจนกว่าคุณจะสั่ง `aipass-vnc`

### ขั้นตอนที่ 1: Build และสั่งรัน Container

```bash
docker compose -f deploy/docker/docker-compose.yml up -d
```

ตรวจสอบสถานะและ healthcheck:

```bash
docker compose -f deploy/docker/docker-compose.yml ps
```

*(ก่อนล็อกอินและ Pair ครั้งแรก container จะยังรายงานสถานะ `healthy` เพื่อรอให้คุณเข้าไปจับคู่ส่วนขยายผ่าน noVNC)*

### ขั้นตอนที่ 2: อ่าน `pair-pin` และ `api-key` จาก volume `aipass-state`

```bash
docker compose -f deploy/docker/docker-compose.yml exec aipass-bridge \
  cat /data/state/opencode-aipass-server/pair-pin

docker compose -f deploy/docker/docker-compose.yml exec aipass-bridge \
  cat /data/state/opencode-aipass-server/api-key
```

> เก็บ `api-key` ไว้เป็นความลับ ห้ามนำไป commit หรือแชร์ในที่สาธารณะ (ส่วน `pair-pin` จะถูกลบอัตโนมัติทันทีหลัง Pair สำเร็จ)

### ขั้นตอนที่ 3: เปิด noVNC ผ่าน SSH Tunnel เพื่อล็อกอิน AiPASS และ Pair ครั้งแรก

รันคำสั่งนี้จากเครื่องส่วนตัวของคุณ (แทนที่ `user@server` และพาธให้ตรงกับเครื่องเซิร์ฟเวอร์):

```bash
ssh -t -L 6080:127.0.0.1:6080 user@server \
  docker compose -f /path/to/aipass-opencode-bridge/deploy/docker/docker-compose.yml exec aipass-bridge aipass-vnc
```

1. เปิดเบราว์เซอร์บนเครื่องส่วนตัวไปที่ `http://127.0.0.1:6080/vnc.html` แล้วกด **Connect**
2. ล็อกอินบัญชี AiPASS ในหน้า `https://de.aipass.net/chat`
3. กดไอคอนส่วนขยาย **AiPASS for OpenCode** (`connect.html#desktop`, พอร์ต `47837`) → กรอก `pair-pin` ที่อ่านได้ในขั้นตอนที่ 2 → ติ๊ก **Remember** → กด **Connect**
4. กด `Ctrl+C` ในเทอร์มินัล SSH เพื่อปิด `aipass-vnc` เมื่อเสร็จสิ้น

### ขั้นตอนที่ 4: ทดสอบ `/healthz` ด้วย Bearer Token

```bash
API_KEY="$(docker compose -f deploy/docker/docker-compose.yml exec -T aipass-bridge cat /data/state/opencode-aipass-server/api-key)"
printf 'header = "Authorization: Bearer %s"\n' "$API_KEY" | \
  curl -fsS -K - http://127.0.0.1:47838/healthz
```

ผลลัพธ์ควรแสดง `"connected": true` พร้อมจำนวนโมเดลและโมเดลที่เลือกอยู่ (หากต้องการ bind พอร์ต `47838` ออก LAN ที่เชื่อถือได้แทน `127.0.0.1` ให้ตั้ง `AIPASS_BIND_HOST=0.0.0.0` ก่อนรัน Compose หรือแนะนำให้เปิดผ่าน Tailscale Serve)

---

## วิธี 2B: Deploy บน Bare-metal Linux / Proxmox LXC (`systemd`)

เหมาะสำหรับเครื่องที่ไม่มี Docker หรือรันบน Proxmox LXC (Debian / Ubuntu)

### ขั้นตอนที่ 1: ติดตั้งบริการและ Playwright Chromium

```bash
bash deploy/systemd/install-server.sh --install-deps
```

*(หากต้องการติดตั้งแพ็กเกจระบบเอง ให้รันโดยไม่ใส่ `--install-deps` สคริปต์จะพิมพ์คำสั่ง `sudo apt-get install` ให้แทนโดยไม่เรียก `sudo` เอง)*

### ขั้นตอนที่ 2: เปิด Linger และสั่งรัน `systemd --user`

```bash
loginctl enable-linger "$USER"
systemctl --user enable --now aipass-bridge-server aipass-chrome
systemctl --user status aipass-bridge-server aipass-chrome
```

### ขั้นตอนที่ 3: ล็อกอินและ Pair ครั้งแรกผ่าน SSH Tunnel

```bash
ssh -t -L 6080:127.0.0.1:6080 user@server ~/.local/bin/aipass-vnc
```

อ่าน `pair-pin` และ `api-key` บนเซิร์ฟเวอร์:

```bash
cat "${XDG_STATE_HOME:-$HOME/.local/state}/opencode-aipass-server/pair-pin"
cat "${XDG_STATE_HOME:-$HOME/.local/state}/opencode-aipass-server/api-key"
```

เปิด `http://127.0.0.1:6080/vnc.html` เพื่อล็อกอิน AiPASS จากนั้นกดไอคอนส่วนขยาย **AiPASS for OpenCode** (`connect.html#desktop`, พอร์ต `47837`) กรอก `pair-pin` ติ๊ก **Remember** กด **Connect** แล้วกด `Ctrl+C` เพื่อปิด `aipass-vnc`

### ขั้นตอนที่ 4: เปิด HTTPS ภายใน Tailnet ด้วย Tailscale Serve (แนะนำ)

```bash
tailscale serve --bg http://127.0.0.1:47838
tailscale serve status
```

> [!NOTE]
> **หมายเหตุสำหรับ Unprivileged Proxmox LXC Container และ Ubuntu 24.04:**
> - หาก Chromium เปิดไม่ขึ้นเพราะ sandbox/AppArmor userns ให้เอาคอมเมนต์หน้าบรรทัด `Environment=AIPASS_CHROME_ARGS=--no-sandbox` ใน `~/.config/systemd/user/aipass-chrome.service` ออก แล้วรัน `systemctl --user daemon-reload && systemctl --user restart aipass-chrome`
> - หาก LXC container ไม่ได้เปิด `/dev/net/tun` หรือรันแบบ unprivileged ให้รัน `tailscaled` ด้วยโหมด `--tun=userspace-networking` (หรือปรับตั้งค่าใน `/etc/default/tailscaled`) ก่อนสั่ง `tailscale serve --bg http://127.0.0.1:47838`

ตรวจสอบ `/healthz` ผ่าน loopback:

```bash
API_KEY="$(cat "${XDG_STATE_HOME:-$HOME/.local/state}/opencode-aipass-server/api-key")"
printf 'header = "Authorization: Bearer %s"\n' "$API_KEY" | \
  curl -fsS -K - http://127.0.0.1:47838/healthz
```

---

## ตั้งค่าเครื่องส่วนตัว (`upstream.json`) สำหรับ Remote Primary + Automatic Local Fallback

เมื่อ Server 24/7 พร้อมใช้งานแล้ว ให้สร้างไฟล์ `upstream.json` บนเครื่องส่วนตัวของคุณ (**macOS** / Linux / WSL) จากเทมเพลต [client/upstream.example.json](../client/upstream.example.json):

### บน macOS

1. เชื่อมต่อเครือข่ายด้วยแอป **Tailscale** บน macOS (หากใช้ URL แบบ `https://...ts.net`) หรืออยู่ใน LAN เดียวกับเซิร์ฟเวอร์
2. ตรวจสอบว่าติดตั้งเครื่องมือฝั่ง client บน Mac แล้ว (`./client/install-local.sh`, มี `export PATH="$HOME/.local/bin:$PATH"` ใน `~/.zshrc`)
3. สร้าง `~/.local/state/opencode-aipass-mobile/upstream.json` และตั้งสิทธิ์เป็น `0600`:

```bash
mkdir -p ~/.local/state/opencode-aipass-mobile
cp client/upstream.example.json ~/.local/state/opencode-aipass-mobile/upstream.json
chmod 600 ~/.local/state/opencode-aipass-mobile/upstream.json
```

### บน Linux / WSL

```bash
STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/opencode-aipass-mobile"
mkdir -p "$STATE_DIR"
cp client/upstream.example.json "$STATE_DIR/upstream.json"
chmod 0600 "$STATE_DIR/upstream.json"
```

แก้ไขไฟล์ `upstream.json` ให้ตรงกับ URL และ `api-key` ของเซิร์ฟเวอร์คุณ:

```json
{
  "urls": [
    "https://aipass-bridge.example.ts.net",
    "http://198.51.100.10:47838"
  ],
  "key": "<วาง api-key จากเซิร์ฟเวอร์>",
  "connect_timeout": 2.5
}
```

### พฤติกรรมการทำงาน (ทั้ง `opencode-aipass` และ `aipass-bridge`)

1. **เมื่อติดต่อ Server ได้:** คำขอทั้งหมดจะถูกส่งตรงไปที่ Server 24/7 ทันทีโดยไม่จำเป็นต้องเปิดแท็บ AiPASS บนเครื่องส่วนตัว (ทั้งบน Mac, Linux และ Windows/WSL)
2. **Pre-send-only Automatic Local Fallback:** หาก Server ปลายทางติดต่อไม่ได้, `connect_timeout` หมดเวลา, หรือปฏิเสธคำขอก่อนเริ่มส่งพรอมต์ (เช่น header `X-AiPASS-Not-Submitted`) ตัว bridge ในเครื่อง (รวมถึงบน Mac ที่เปิด Chrome/Dia/Arc/Brave/Edge คู่กับส่วนขยายไว้) จะสลับไปใช้ส่วนขยายเบราว์เซอร์ในเครื่องโดยอัตโนมัติ (ถ้าเชื่อมต่ออยู่: พอร์ต `47837` สำหรับ `aipass-bridge` โดยติ๊ก **Remember**, หรือพอร์ต `47836` สำหรับ `opencode-aipass` ผ่านลิงก์ **"เปิดหน้าเชื่อมต่อแบบ Terminal"**) **และจะไม่ส่งซ้ำหากเกิดปัญหาหลังเริ่มส่งพรอมต์เข้าแชท AiPASS แล้ว** เพื่อป้องกันการเสียเครดิตซ้ำซ้อน
3. **ความปลอดภัยของไฟล์:** `load_upstream()` จะตรวจสิทธิ์ไฟล์และตั้งเป็น `0600` ให้อัตโนมัติเฉพาะไฟล์ปกติ (จะปฏิเสธ symlink หรือ directory)

---

## การแก้ไขปัญหา (Troubleshooting)

### 1. เซสชัน AiPASS หมดอายุ (Session Expiry)
- **อาการ:** API ตอบกลับมาว่าเบราว์เซอร์ยังไม่ล็อกอิน (session หมดอายุ) หรือไม่ได้เชื่อมต่อ
- **วิธีแก้:** เปิด SSH tunnel + `aipass-vnc` อีกครั้ง (`docker compose -f deploy/docker/docker-compose.yml exec aipass-bridge aipass-vnc` หรือ `~/.local/bin/aipass-vnc`) แล้วล็อกอินใน `http://127.0.0.1:6080/vnc.html` ใหม่ โดยข้อมูลโปรไฟล์จะถูกเก็บไว้ใน volume `aipass-chrome-profile` / `chrome-profile`

### 2. แท็บ Chromium ค้างหรือหลับ (Frozen Tab)
- **อาการ:** ส่งคำขอแล้วรอนานผิดปกติแม้ `healthz` ยังทำงาน
- **วิธีแก้:**
  - เปิด `aipass-vnc` ผ่าน SSH tunnel แล้วรีเฟรชแท็บ `https://de.aipass.net/chat` หรือเปิดแท็บ `connect.html` ขึ้นมาหน้าหลัก
  - สำหรับ Docker: ตรวจสอบว่า `shm_size: "1gb"` ยังตั้งค่าอยู่ และสามารถรีสตาร์ทเฉพาะบริการได้ด้วย `docker compose -f deploy/docker/docker-compose.yml restart`
  - สำหรับ `systemd`: รีสตาร์ทเฉพาะเบราว์เซอร์ด้วย `systemctl --user restart aipass-chrome`

### 3. วางข้อความภาษาไทยหรือรหัสผ่านใน noVNC ไม่ได้ (noVNC Clipboard Tip)
- แถบเครื่องมือด้านซ้ายของหน้าจอ `noVNC` มีปุ่ม **Clipboard** (ช่อง clipboard ของ noVNC) — ให้วางข้อความ/รหัสผ่านลงในกล่อง clipboard ของ noVNC ก่อน แล้วค่อยกด `Ctrl+V` ภายในหน้าต่างเบราว์เซอร์ใน VNC

---

## อ่านต่อ

- ใช้งานบนเครื่องส่วนตัว / ตั้งค่า T3 Code และ OpenCode: [README.md — วิธีที่ 1](../README.md#วิธีที่-1-ติดตั้งบนเครื่องตัวเอง-local-pc--คู่มือฉบับเต็ม)
- กลับไปหน้าหลัก: [README.md](../README.md)
