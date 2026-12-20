#!/usr/bin/env python3
"""Live AiPASS credit balance in the terminal. Read-only: connects to the Desktop V2 launcher's local Unix socket
(${XDG_STATE_HOME:-~/.local/state}/opencode-aipass-mobile/credit.sock), reads one JSON line, prints it in Thai.
No chat, credentials, clipboard or files are touched; nothing is cached, so an unreachable source never shows an old value.

  credit.py                 show once
  credit.py --watch         refresh in place every 60s (Ctrl+C to quit); --interval N (min 15)
"""
import argparse
import json
import math
import os
import socket
import stat
import sys
import time
import unicodedata
from datetime import datetime

MAX_LINE = 4096  # the reply is ~100 bytes; anything larger is not ours
TIMEOUT = 5.0
MIN_INTERVAL = 15
BAR = 20
LIMIT_MAX = 1e12

MSG_OFFLINE = "ออฟไลน์: ยังไม่พบ AiPASS Bridge — เปิดตัวเปิด AiPASS Bridge แล้วลองใหม่"
MSG_UNAVAILABLE = "ยังอ่านเครดิตไม่ได้: เปิดแท็บ AiPASS ที่ล็อกอินไว้ในเบราว์เซอร์ แล้วรอสักครู่"
MSG_INVALID = "ข้อมูลที่ได้รับไม่ถูกต้อง จึงไม่แสดงค่า"
ERRORS = {"offline": MSG_OFFLINE, "unavailable": MSG_UNAVAILABLE}


def default_socket():
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(base, "opencode-aipass-mobile", "credit.sock")


def _number(v):
    ok = isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= LIMIT_MAX and math.isfinite(v)
    return float(v) if ok else None


def parse(raw):
    """One reply line -> ("ok", available, limit) or ("error", message). Never raises; unknown text is never echoed."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError):
        return ("error", MSG_INVALID)
    if not isinstance(data, dict):
        return ("error", MSG_INVALID)
    credits = data.get("credits")
    if isinstance(credits, dict):
        available, limit = _number(credits.get("available")), _number(credits.get("limit"))
        if available is not None and limit is not None:
            return ("ok", available, limit)
        return ("error", MSG_INVALID)
    err = data.get("error")
    return ("error", ERRORS[err] if isinstance(err, str) and err in ERRORS else MSG_INVALID)


def fetch(path, timeout=TIMEOUT):
    try:
        st = os.stat(path)
        # only a socket we own: a planted path of another user must not feed us numbers
        if not stat.S_ISSOCK(st.st_mode) or st.st_uid != os.getuid():
            return ("error", MSG_OFFLINE)
        deadline = time.monotonic() + timeout
        buf = b""
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(path)
            while b"\n" not in buf and len(buf) <= MAX_LINE:
                left = deadline - time.monotonic()
                if left <= 0:
                    return ("error", MSG_OFFLINE)
                s.settimeout(left)
                chunk = s.recv(1024)
                if not chunk:
                    break
                buf += chunk
    except (OSError, ValueError):  # missing, refused, timed out, reset
        return ("error", MSG_OFFLINE)
    line = buf.split(b"\n", 1)[0]
    if len(line) > MAX_LINE or not line.strip():
        return ("error", MSG_INVALID)
    return parse(line)


def _width(s):  # Thai combining marks take no column
    return sum(1 for c in s if unicodedata.category(c) != "Mn")


def _row(label, value, pad=9):
    return f"  {label}{' ' * max(pad - _width(label), 1)}{value}"


def money(v):
    whole, digits = f"{v:,.5f}".split(".")
    return whole + "." + digits.rstrip("0").ljust(2, "0")


def render(result, now):
    lines = ["เครดิต AiPASS", ""]
    if result[0] == "ok":
        _, available, limit = result
        used = max(limit - available, 0.0)
        lines += [_row("คงเหลือ", money(available)), _row("วงเงิน", money(limit)), _row("ใช้ไป", money(used))]
        if limit > 0:
            pct = min(max(available / limit * 100, 0.0), 100.0)
            filled = round(pct / 100 * BAR)
            lines.append(_row("เหลือ", f"{pct:.1f}%  [{'#' * filled}{'-' * (BAR - filled)}]"))
    else:
        lines.append("  " + result[1])
    lines += ["", _row("เวลา", now.strftime("%Y-%m-%d %H:%M:%S"))]
    return "\n".join(lines) + "\n"


def interval_arg(v):
    n = int(v)
    if n < MIN_INTERVAL:
        raise argparse.ArgumentTypeError(f"ต้องไม่น้อยกว่า {MIN_INTERVAL} วินาที")
    return n


def main(argv=None, out=None, sleep=time.sleep, now=datetime.now):
    out = out or sys.stdout
    p = argparse.ArgumentParser(description="แสดงเครดิต AiPASS คงเหลือ (อ่านอย่างเดียว)")
    p.add_argument("--watch", action="store_true", help="อัปเดตในที่เดิมเป็นระยะ จนกด Ctrl+C")
    p.add_argument("--interval", type=interval_arg, default=60, help=f"วินาทีระหว่างรอบ (ขั้นต่ำ {MIN_INTERVAL}, ค่าเริ่มต้น 60)")
    p.add_argument("--socket", default=None, help="เส้นทาง socket (ค่าเริ่มต้นตาม XDG_STATE_HOME)")
    args = p.parse_args(argv)
    path = args.socket or default_socket()
    tty = out.isatty()
    try:
        while True:
            result = fetch(path)  # fresh every round; the previous value is never reused
            if tty and args.watch:
                out.write("\x1b[H\x1b[J")  # redraw in place
            out.write(render(result, now()))
            if args.watch:
                out.write(f"\n  อัปเดตทุก {args.interval} วินาที — กด Ctrl+C เพื่อออก\n")
            if not tty and args.watch:
                out.write("\n")
            out.flush()
            if not args.watch:
                return 0 if result[0] == "ok" else 1
            sleep(args.interval)
    except KeyboardInterrupt:
        out.write("\n")
        return 0


if __name__ == "__main__":
    sys.exit(main())
