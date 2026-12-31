#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ft-controller-api (txtapi v1.0.0) compatible server for the original
fischertechnik TXT (1st Gen), allowing ROBO Pro Coding on a tablet/PC to
connect, upload projects, run Python code, and use the Interface Test.

Listens on 127.0.0.1:8090 (proxied by lighttpd from /api/v1/*).
"""

import email.parser
import email.policy
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = "/home/ftc/robopro_coding"
WORKSPACES_DIR = os.path.join(BASE_DIR, "workspaces")
PYLIB_DIR = "/opt/ftc/robopro_coding/pylib"
if PYLIB_DIR not in sys.path:
    sys.path.insert(0, PYLIB_DIR)
CONFIG_FILE = os.path.join(BASE_DIR, "config.json")
API_KEY_FILE = os.path.join(BASE_DIR, "api_key.txt")
LOG_FILE = "/tmp/txtapi_debug.log"
LISTEN_HOST = "127.0.0.1"
LISTEN_PORT = 8090

DEFAULT_CONFIG = {
    "name": "TXT4.0-TXT1",
    "serial_number": "TXT1-CFW",
    "firmware": "3.1.11",
    "version": "3.1.11",
    "api_version": "6.5.1",
    "controller_lib_version": "6.5.1",
    "api_key": "123456",
}

INPUT_DEVICE_MAP = {
    "MINI_SWITCH": (1, 1),
    "PHOTO_TRANSISTOR": (1, 1),
    "TRAIL_FOLLOWER": (1, 1),
    "PHOTO_RESISTOR": (1, 0),
    "NTC_RESISTOR": (1, 0),
    "COLOR_SENSOR": (0, 0),
    "ULTRASONIC_DISTANCE_METER": (3, 0),
}


def _log(msg):
    ts = time.strftime("%H:%M:%S")
    line = f"[{ts}] {msg}\n"
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass


def load_config():
    os.makedirs(BASE_DIR, exist_ok=True)
    cfg = dict(DEFAULT_CONFIG)
    if os.path.isfile(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                cfg.update(data)
        except Exception:
            pass
    else:
        try:
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2)
        except Exception:
            pass
    return cfg


def load_api_key():
    return str(load_config().get("api_key") or "123456")


def _safe_name(name):
    name = (name or "").strip().replace("\\", "/")
    if not name or ".." in name.split("/") or name.startswith("/"):
        return None
    return name


def _workspace_uuid(name):
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, "txt1.workspace." + name))


# ---------------------------------------------------------------------------
# SSE Broadcaster for /controller/message-stream
# ---------------------------------------------------------------------------
class EventBroker:
    def __init__(self):
        self._lock = threading.Lock()
        self._subs = []

    def subscribe(self):
        q = queue.Queue(maxsize=100)
        with self._lock:
            self._subs.append(q)
        return q

    def unsubscribe(self, q):
        with self._lock:
            if q in self._subs:
                self._subs.remove(q)

    def publish(self, event_type, data_obj):
        payload = json.dumps(data_obj, separators=(",", ":"))
        msg = f"event: {event_type}\ndata: {payload}\n\n".encode("utf-8")
        with self._lock:
            for q in list(self._subs):
                try:
                    q.put_nowait(msg)
                except queue.Full:
                    pass


# ---------------------------------------------------------------------------
# Application Runner (starts/stops uploaded ROBO Pro Coding Python projects)
# ---------------------------------------------------------------------------
class AppRunner:
    def __init__(self, broker):
        self.broker = broker
        self._lock = threading.Lock()
        self._proc = None
        self._workspace = None

    def _find_entrypoint(self, ws_dir, ws_name):
        candidates = [
            os.path.join(ws_dir, ws_name + ".py"),
            os.path.join(ws_dir, "main.py"),
        ]
        for c in candidates:
            if os.path.isfile(c):
                return c
        for entry in sorted(os.listdir(ws_dir)):
            if entry.endswith(".py") and os.path.isfile(os.path.join(ws_dir, entry)):
                return os.path.join(ws_dir, entry)
        return None

    def start(self, ws_name):
        self.stop()
        ws_dir = os.path.join(WORKSPACES_DIR, ws_name)
        if not os.path.isdir(ws_dir):
            return False, "Workspace not found"
        entry = self._find_entrypoint(ws_dir, ws_name)
        if not entry:
            return False, "No Python file found in workspace"

        env = os.environ.copy()
        prev_pp = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{PYLIB_DIR}:{ws_dir}" + (f":{prev_pp}" if prev_pp else "")
        env["PYTHONUNBUFFERED"] = "1"

        _log(f"START app workspace={ws_name} entry={entry}")
        proc = subprocess.Popen(
            [sys.executable, "-u", entry],
            cwd=ws_dir,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            start_new_session=True,
        )
        with self._lock:
            self._proc = proc
            self._workspace = ws_name

        self.broker.publish("application", {"state": "STARTED", "workspace": ws_name})
        threading.Thread(target=self._pump_output, args=(proc, ws_name), daemon=True).start()
        return True, "started"

    def _pump_output(self, proc, ws_name):
        try:
            for line in proc.stdout:
                txt = line.rstrip("\r\n")
                _log(f"APP[{ws_name}]: {txt}")
                self.broker.publish("console", {"message": txt, "workspace": ws_name})
        except Exception:
            pass
        rc = proc.wait()
        _log(f"STOP app workspace={ws_name} rc={rc}")
        with self._lock:
            if self._proc is proc:
                self._proc = None
                self._workspace = None
        self.broker.publish("application", {"state": "STOPPED", "workspace": ws_name, "exit_code": rc})

    def stop(self):
        with self._lock:
            proc = self._proc
            ws = self._workspace
            self._proc = None
            self._workspace = None
        if proc is not None and proc.poll() is None:
            _log(f"KILL app workspace={ws} pid={proc.pid}")
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            self.broker.publish("application", {"state": "STOPPED", "workspace": ws or ""})


# ---------------------------------------------------------------------------
# Interface Test Manager (ftrobopy on demand)
# ---------------------------------------------------------------------------
class InterfaceTestManager:
    def __init__(self):
        self._lock = threading.Lock()
        self._txt = None
        self._input_devices = ["MINI_SWITCH"] * 8
        self._motor_modes = [1, 1, 1, 1]

    def start(self):
        with self._lock:
            if self._txt is None:
                import ftrobopy
                self._txt = ftrobopy.ftrobopy("auto", update_interval=0.04)
                self._apply_config_locked()

    def stop(self):
        with self._lock:
            if self._txt is not None:
                try:
                    for i in range(8):
                        self._txt.setPwm(i, 0)
                    time.sleep(0.05)
                    self._txt.stopOnline()
                except Exception:
                    pass
                self._txt = None

    def _ensure_locked(self):
        if self._txt is None:
            import ftrobopy
            self._txt = ftrobopy.ftrobopy("auto", update_interval=0.04)
            self._apply_config_locked()

    def _apply_config_locked(self):
        M = [
            self._txt.C_MOTOR if m else self._txt.C_OUTPUT
            for m in self._motor_modes
        ]
        I = [INPUT_DEVICE_MAP.get(dev, (1, 1)) for dev in self._input_devices]
        self._txt.setConfig(M, I)
        self._txt.updateConfig()

    def set_motor(self, motor_id, data):
        idx = int(motor_id) - 1
        if not (0 <= idx < 4):
            return
        with self._lock:
            self._ensure_locked()
            if not self._motor_modes[idx]:
                self._motor_modes[idx] = 1
                self._apply_config_locked()
            vals = data.get("values") or [0]
            spd = max(0, min(512, abs(int(vals[0]))))
            enabled = data.get("enabled", True)
            if not enabled:
                spd = 0
            direction = str(data.get("direction", "CW")).upper()
            if direction == "CCW":
                self._txt.setPwm(idx * 2, 0)
                self._txt.setPwm(idx * 2 + 1, spd)
            else:
                self._txt.setPwm(idx * 2, spd)
                self._txt.setPwm(idx * 2 + 1, 0)

    def set_output(self, out_id, data):
        idx = int(out_id) - 1
        if not (0 <= idx < 8):
            return
        with self._lock:
            self._ensure_locked()
            m_idx = idx // 2
            if self._motor_modes[m_idx]:
                self._motor_modes[m_idx] = 0
                self._apply_config_locked()
            vals = data.get("values") or [0]
            val = max(0, min(512, int(vals[0])))
            if not data.get("enabled", True):
                val = 0
            self._txt.setPwm(idx, val)

    def configure_inputs(self, items):
        with self._lock:
            self._ensure_locked()
            for idx, item in enumerate(items[:8]):
                dev = str(item.get("device", "MINI_SWITCH"))
                if dev in INPUT_DEVICE_MAP:
                    self._input_devices[idx] = dev
            self._apply_config_locked()

    def get_inputs(self):
        with self._lock:
            self._ensure_locked()
            vals = list(self._txt.getCurrentInput() or [0] * 8)[:8]
            return [
                {
                    "name": f"I{i + 1}",
                    "device": self._input_devices[i],
                    "enabled": True,
                    "value": int(vals[i]),
                }
                for i in range(8)
            ]

    def get_counters(self):
        with self._lock:
            self._ensure_locked()
            cnts = list(self._txt.getCurrentCounterValue() or [0] * 4)[:4]
            states = list(self._txt.getCurrentCounterInput() or [0] * 4)[:4]
            return [
                {
                    "name": f"C{i + 1}",
                    "digital": True,
                    "enabled": True,
                    "count": int(cnts[i]),
                    "state": int(states[i]),
                }
                for i in range(4)
            ]

    def reset_counter(self, cnt_id):
        idx = int(cnt_id) - 1
        if not (0 <= idx < 4):
            return
        with self._lock:
            self._ensure_locked()
            self._txt.incrCounterCmdId(idx)


# ---------------------------------------------------------------------------
# Multipart Upload Parser (stdlib email.parser, works on Python 3.14!)
# ---------------------------------------------------------------------------
def parse_multipart_files(content_type, body_bytes):
    """Return list of (filename, content_bytes) from a multipart/form-data body."""
    header = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8")
    msg = email.parser.BytesParser(policy=email.policy.default).parsebytes(header + body_bytes)
    files = []
    if msg.is_multipart():
        for part in msg.iter_parts():
            fname = part.get_filename()
            if fname:
                payload = part.get_payload(decode=True) or b""
                files.append((fname, payload))
    return files


# ---------------------------------------------------------------------------
# HTTP Server
# ---------------------------------------------------------------------------
class ReusableHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def main():
    os.makedirs(WORKSPACES_DIR, exist_ok=True)
    api_key = load_api_key()
    broker = EventBroker()
    runner = AppRunner(broker)
    iftest = InterfaceTestManager()
    i2c_cache = {}

    def get_i2c_sensor(kind):
        if kind not in i2c_cache:
            from fischertechnik.i2c_sensors import (
                CombinedSensor,
                EnvironmentSensor,
                GestureSensor,
                RgbColorSensor,
            )
            cls_map = {
                "combined-sensor": CombinedSensor,
                "environment-sensor": EnvironmentSensor,
                "gesture-sensor": GestureSensor,
                "rgb-color-sensor": RgbColorSensor,
            }
            i2c_cache[kind] = cls_map[kind]()
        return i2c_cache[kind]

    try:
        fw_ver = open("/etc/fw-ver.txt", "r", encoding="utf-8").read().strip()
    except Exception:
        fw_ver = "1.2.0"

    _log(f"txtapi_server starting on {LISTEN_HOST}:{LISTEN_PORT} (fw={fw_ver})")

    class TxtApiHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):
            pass

        def _cors(self):
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-API-KEY")
            self.send_header("Cache-Control", "no-store")

        def _send_json(self, code, obj):
            body = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self._cors()
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_empty(self, code=200):
            self.send_response(code)
            self._cors()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _send_error_problem(self, code, title, detail):
            body = json.dumps({
                "detail": detail,
                "status": code,
                "title": title,
                "type": "about:blank",
            }).encode("utf-8")
            self.send_response(code)
            self._cors()
            self.send_header("Content-Type", "application/problem+json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _check_auth(self, query):
            cur_key = load_api_key()
            provided = self.headers.get("X-API-KEY") or (query.get("X-API-KEY", [None])[0])
            if not provided:
                self._send_error_problem(401, "Unauthorized", "No authorization token provided")
                return False
            if provided != cur_key:
                self._send_error_problem(401, "Unauthorized", "Invalid API key")
                return False
            return True

        def _strip_prefix(self, path):
            if path.startswith("/api/v1"):
                path = path[len("/api/v1"):]
            return path or "/"

        def _read_body(self):
            try:
                length = int(self.headers.get("Content-Length", "0") or "0")
            except ValueError:
                length = 0
            return self.rfile.read(length) if length > 0 else b""

        def _read_json(self):
            raw = self._read_body()
            if not raw:
                return {}
            return json.loads(raw.decode("utf-8"))

        def do_OPTIONS(self):
            self.send_response(204)
            self._cors()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            path = self._strip_prefix(parsed.path)
            query = urllib.parse.parse_qs(parsed.query)
            _log(f"GET {path} qs={parsed.query}")

            if not self._check_auth(query):
                return

            if path == "/ping":
                self._send_json(200, "pong")
                return

            if path == "/controller/discovery":
                cfg = load_config()
                self._send_json(200, [{
                    "name": str(cfg.get("name", "TXT4.0-TXT1")),
                    "serial_number": str(cfg.get("serial_number", "TXT1-CFW")),
                    "firmware": str(cfg.get("firmware", "3.1.11")),
                    "version": str(cfg.get("version", "3.1.11")),
                    "api_version": str(cfg.get("api_version", "6.5.1")),
                    "controller_lib_version": str(cfg.get("controller_lib_version", "6.5.1")),
                }])
                return

            if path == "/controller/message-stream":
                self.send_response(200)
                self._cors()
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                q = broker.subscribe()
                try:
                    self.wfile.write(b": connected\n\n")
                    self.wfile.flush()
                    while True:
                        try:
                            msg = q.get(timeout=5.0)
                            self.wfile.write(msg)
                            self.wfile.flush()
                        except queue.Empty:
                            self.wfile.write(b": ping\n\n")
                            self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    broker.unsubscribe(q)
                return

            if path == "/workspaces":
                res = []
                for entry in sorted(os.listdir(WORKSPACES_DIR)):
                    full = os.path.join(WORKSPACES_DIR, entry)
                    if os.path.isdir(full):
                        res.append({
                            "name": entry,
                            "path": full,
                            "uuid": _workspace_uuid(entry),
                        })
                self._send_json(200, res)
                return

            m = re.fullmatch(r"/workspaces/([^/]+)", path)
            if m:
                ws = _safe_name(urllib.parse.unquote(m.group(1)))
                full = os.path.join(WORKSPACES_DIR, ws) if ws else ""
                if not ws or not os.path.isdir(full):
                    self._send_error_problem(404, "Not Found", "Workspace not found")
                    return
                self._send_json(200, {"name": ws, "path": full, "uuid": _workspace_uuid(ws)})
                return

            m = re.fullmatch(r"/workspaces/([^/]+)/files", path)
            if m:
                ws = _safe_name(urllib.parse.unquote(m.group(1)))
                full = os.path.join(WORKSPACES_DIR, ws) if ws else ""
                if not ws or not os.path.isdir(full):
                    self._send_error_problem(404, "Not Found", "Workspace not found")
                    return
                files = []
                for root, _, fnames in os.walk(full):
                    for fn in sorted(fnames):
                        abs_p = os.path.join(root, fn)
                        rel_p = os.path.relpath(abs_p, full).replace("\\", "/")
                        files.append({"name": rel_p, "path": abs_p, "file_content": ""})
                self._send_json(200, files)
                return

            m = re.fullmatch(r"/workspaces/([^/]+)/files/(.+)", path)
            if m:
                ws = _safe_name(urllib.parse.unquote(m.group(1)))
                fn = _safe_name(urllib.parse.unquote(m.group(2)))
                if not ws or not fn:
                    self._send_error_problem(400, "Bad Request", "Invalid path")
                    return
                abs_p = os.path.join(WORKSPACES_DIR, ws, fn)
                if not os.path.isfile(abs_p):
                    self._send_error_problem(404, "Not Found", "File not found")
                    return
                content = open(abs_p, "r", encoding="utf-8", errors="replace").read()
                self._send_json(200, {"name": fn, "path": abs_p, "file_content": content})
                return

            m = re.fullmatch(r"/controller/([^/]+)/inputs", path)
            if m:
                self._send_json(200, iftest.get_inputs())
                return

            m = re.fullmatch(r"/controller/([^/]+)/inputs/(\d+)", path)
            if m:
                idx = int(m.group(2)) - 1
                inps = iftest.get_inputs()
                if 0 <= idx < len(inps):
                    self._send_json(200, inps[idx])
                else:
                    self._send_error_problem(404, "Not Found", "Input not found")
                return

            m = re.fullmatch(r"/controller/([^/]+)/inputs/message-stream", path)
            if m:
                self.send_response(200)
                self._cors()
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                try:
                    while True:
                        payload = json.dumps(iftest.get_inputs(), separators=(",", ":"))
                        self.wfile.write(f"data: {payload}\n\n".encode("utf-8"))
                        self.wfile.flush()
                        time.sleep(0.15)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                return

            m = re.fullmatch(r"/controller/([^/]+)/counters", path)
            if m:
                self._send_json(200, iftest.get_counters())
                return

            m = re.fullmatch(r"/controller/([^/]+)/counters/(\d+)", path)
            if m:
                idx = int(m.group(2)) - 1
                cnts = iftest.get_counters()
                if 0 <= idx < len(cnts):
                    self._send_json(200, cnts[idx])
                else:
                    self._send_error_problem(404, "Not Found", "Counter not found")
                return

            m = re.fullmatch(r"/controller/([^/]+)/counters/message-stream", path)
            if m:
                self.send_response(200)
                self._cors()
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                try:
                    while True:
                        payload = json.dumps(iftest.get_counters(), separators=(",", ":"))
                        self.wfile.write(f"data: {payload}\n\n".encode("utf-8"))
                        self.wfile.flush()
                        time.sleep(0.15)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                return

            m = re.fullmatch(r"/controller/([^/]+)/i2c/(combined-sensor|environment-sensor|gesture-sensor|rgb-color-sensor)", path)
            if m:
                sensor = get_i2c_sensor(m.group(2))
                self._send_json(200, sensor.read_dict())
                return

            if path.startswith("/debugger/"):
                if path.endswith("/breakpoints") or path.endswith("/callstack") or path.endswith("/expressions"):
                    self._send_json(200, [])
                else:
                    self._send_json(200, {})
                return

            self._send_error_problem(404, "Not Found", f"Unsupported GET {path}")

        def do_POST(self):
            parsed = urllib.parse.urlparse(self.path)
            path = self._strip_prefix(parsed.path)
            query = urllib.parse.parse_qs(parsed.query)
            _log(f"POST {path} qs={parsed.query}")

            if not self._check_auth(query):
                return

            if path == "/workspaces":
                ws = _safe_name((query.get("workspace_name") or [""])[0])
                if not ws:
                    body = self._read_json()
                    ws = _safe_name(body.get("name", ""))
                if not ws:
                    self._send_error_problem(400, "Bad Request", "Missing workspace_name")
                    return
                full = os.path.join(WORKSPACES_DIR, ws)
                os.makedirs(full, exist_ok=True)
                self._send_json(201, {"name": ws, "path": full, "uuid": _workspace_uuid(ws)})
                return

            m = re.fullmatch(r"/workspaces/([^/]+)/files", path)
            if m:
                ws = _safe_name(urllib.parse.unquote(m.group(1)))
                if not ws:
                    self._send_error_problem(400, "Bad Request", "Invalid workspace")
                    return
                ws_dir = os.path.join(WORKSPACES_DIR, ws)
                os.makedirs(ws_dir, exist_ok=True)
                ctype = self.headers.get("Content-Type", "")
                raw = self._read_body()
                saved = []
                if "multipart/form-data" in ctype:
                    for fname, content in parse_multipart_files(ctype, raw):
                        safe_fn = _safe_name(fname)
                        if not safe_fn:
                            continue
                        dst = os.path.join(ws_dir, safe_fn)
                        os.makedirs(os.path.dirname(dst), exist_ok=True)
                        with open(dst, "wb") as f:
                            f.write(content)
                        saved.append(safe_fn)
                _log(f"UPLOAD workspace={ws} files={saved}")
                self._send_empty(201)
                return

            m = re.fullmatch(r"/application/([^/]+)/start", path)
            if m:
                ws = _safe_name(urllib.parse.unquote(m.group(1)))
                if not ws:
                    self._send_error_problem(400, "Bad Request", "Invalid workspace")
                    return
                iftest.stop()
                ok, msg = runner.start(ws)
                if ok:
                    self._send_empty(200)
                else:
                    self._send_error_problem(404, "Not Found", msg)
                return

            if path == "/controller/interface-test/start":
                runner.stop()
                iftest.start()
                self._send_empty(200)
                return

            if path == "/controller/interface-test/stop":
                iftest.stop()
                self._send_empty(200)
                return

            m = re.fullmatch(r"/controller/([^/]+)/motors/(\d+)", path)
            if m:
                iftest.set_motor(m.group(2), self._read_json())
                self._send_empty(200)
                return

            m = re.fullmatch(r"/controller/([^/]+)/outputs/(\d+)", path)
            if m:
                iftest.set_output(m.group(2), self._read_json())
                self._send_empty(200)
                return

            m = re.fullmatch(r"/controller/([^/]+)/inputs", path)
            if m:
                data = self._read_json()
                if isinstance(data, list):
                    iftest.configure_inputs(data)
                self._send_empty(200)
                return

            m = re.fullmatch(r"/controller/([^/]+)/inputs/(\d+)", path)
            if m:
                idx = int(m.group(2)) - 1
                data = self._read_json()
                if 0 <= idx < 8 and isinstance(data, dict):
                    dev = str(data.get("device", "MINI_SWITCH"))
                    if dev in INPUT_DEVICE_MAP:
                        with iftest._lock:
                            iftest._ensure_locked()
                            iftest._input_devices[idx] = dev
                            iftest._apply_config_locked()
                self._send_empty(200)
                return

            m = re.fullmatch(r"/controller/([^/]+)/counters", path)
            if m:
                self._read_body()
                self._send_empty(200)
                return

            m = re.fullmatch(r"/controller/([^/]+)/servomotors/(\d+)", path)
            if m:
                # TXT 1 has no dedicated servo ports; acknowledge cleanly
                self._read_body()
                self._send_empty(200)
                return

            m = re.fullmatch(r"/debugger/([^/]+)/start", path)
            if m:
                ws = _safe_name(urllib.parse.unquote(m.group(1)))
                if not ws:
                    self._send_error_problem(400, "Bad Request", "Invalid workspace")
                    return
                iftest.stop()
                ok, msg = runner.start(ws)
                if ok:
                    self._send_empty(200)
                else:
                    _log(f"DEBUGGER START fallback (no py yet?): {msg}")
                    self._send_empty(200)
                return

            m = re.fullmatch(r"/debugger/([^/]+)/restart", path)
            if m:
                ws = _safe_name(urllib.parse.unquote(m.group(1)))
                if ws:
                    iftest.stop()
                    runner.start(ws)
                self._send_empty(200)
                return

            m = re.fullmatch(r"/controller/([^/]+)/i2c/(combined-sensor|environment-sensor|gesture-sensor|rgb-color-sensor)", path)
            if m:
                sensor = get_i2c_sensor(m.group(2))
                self._send_json(200, sensor.read_dict())
                return

            if path.startswith("/debugger/"):
                self._send_empty(200)
                return

            m = re.fullmatch(r"/controller/([^/]+)", path)
            if m:
                # Controller configuration payload from interface test
                self._read_body()
                self._send_empty(200)
                return

            if path in ("/controller/camera/start",):
                self._send_empty(200)
                return

            self._send_error_problem(404, "Not Found", f"Unsupported POST {path}")

        def do_PATCH(self):
            parsed = urllib.parse.urlparse(self.path)
            path = self._strip_prefix(parsed.path)
            query = urllib.parse.parse_qs(parsed.query)
            _log(f"PATCH {path}")

            if not self._check_auth(query):
                return

            m = re.fullmatch(r"/controller/([^/]+)/counters/(\d+)", path)
            if m:
                iftest.reset_counter(m.group(2))
                self._send_empty(200)
                return

            self._send_empty(200)

        def do_DELETE(self):
            parsed = urllib.parse.urlparse(self.path)
            path = self._strip_prefix(parsed.path)
            query = urllib.parse.parse_qs(parsed.query)
            _log(f"DELETE {path}")

            if not self._check_auth(query):
                return

            if path in ("/stop", "/application/stop", "/debugger/stop") or \
               re.fullmatch(r"/application/([^/]+)/stop", path) or \
               re.fullmatch(r"/debugger/([^/]+)/stop", path):
                runner.stop()
                iftest.stop()
                self._send_empty(200)
                return

            m = re.fullmatch(r"/controller/([^/]+)/i2c/(combined-sensor|environment-sensor|gesture-sensor|rgb-color-sensor)", path)
            if m:
                sensor = get_i2c_sensor(m.group(2))
                self._send_json(200, sensor.read_dict())
                return

            if path.startswith("/debugger/"):
                self._send_empty(200)
                return

            if path == "/controller/camera/stop":
                self._send_empty(200)
                return

            m = re.fullmatch(r"/workspaces/([^/]+)", path)
            if m:
                ws = _safe_name(urllib.parse.unquote(m.group(1)))
                full = os.path.join(WORKSPACES_DIR, ws) if ws else ""
                if ws and os.path.isdir(full):
                    shutil.rmtree(full, ignore_errors=True)
                self._send_empty(200)
                return

            m = re.fullmatch(r"/workspaces/([^/]+)/files", path)
            if m:
                ws = _safe_name(urllib.parse.unquote(m.group(1)))
                full = os.path.join(WORKSPACES_DIR, ws) if ws else ""
                if ws and os.path.isdir(full):
                    for entry in os.listdir(full):
                        p = os.path.join(full, entry)
                        if os.path.isdir(p):
                            shutil.rmtree(p, ignore_errors=True)
                        else:
                            os.unlink(p)
                self._send_empty(200)
                return

            m = re.fullmatch(r"/workspaces/([^/]+)/files/(.+)", path)
            if m:
                ws = _safe_name(urllib.parse.unquote(m.group(1)))
                fn = _safe_name(urllib.parse.unquote(m.group(2)))
                if ws and fn:
                    p = os.path.join(WORKSPACES_DIR, ws, fn)
                    if os.path.isfile(p):
                        os.unlink(p)
                self._send_empty(200)
                return

            self._send_empty(200)

    srv = ReusableHTTPServer((LISTEN_HOST, LISTEN_PORT), TxtApiHandler)

    def _shutdown(_sig, _frame):
        runner.stop()
        iftest.stop()
        threading.Thread(target=srv.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    try:
        srv.serve_forever()
    finally:
        runner.stop()
        iftest.stop()
        srv.server_close()


if __name__ == "__main__":
    main()
