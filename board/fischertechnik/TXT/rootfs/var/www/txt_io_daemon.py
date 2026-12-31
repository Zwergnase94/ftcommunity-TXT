#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
On-demand TXT IO bridge daemon for the Web Cockpit.

Listens on a local UNIX socket (/tmp/txt_io_daemon.sock), keeps a single
ftrobopy direct connection alive at a gentle 20 Hz update rate, and
automatically stops all outputs & exits after IDLE_TIMEOUT_SEC of inactivity.
"""

import glob
import json
import os
import signal
import socket
import sys
import time

SOCK_PATH = "/tmp/txt_io_daemon.sock"
IDLE_TIMEOUT_SEC = 15.0

INPUT_MODE_MAP = {
    "switch": (1, 1),      # C_SWITCH / C_DIGITAL
    "resistor": (1, 0),    # C_RESISTOR / C_ANALOG
    "voltage": (0, 0),     # C_VOLTAGE / C_ANALOG
    "ultrasonic": (3, 0),  # C_ULTRASONIC / C_ANALOG
}


class TxtIoBridge:
    def __init__(self):
        import ftrobopy

        self.ft = ftrobopy
        self.txt = ftrobopy.ftrobopy("auto", update_interval=0.05)
        self.input_modes = ["switch"] * 8
        self.motor_mode = [True, True, True, True]  # True = M1..M4, False = O-pair
        self.pwm = [0] * 8
        self._apply_config()

    def _apply_config(self):
        M = [
            self.txt.C_MOTOR if is_m else self.txt.C_OUTPUT
            for is_m in self.motor_mode
        ]
        I = [INPUT_MODE_MAP.get(m, (1, 1)) for m in self.input_modes]
        self.txt.setConfig(M, I)
        self.txt.updateConfig()

    def stop_all(self):
        for i in range(8):
            self.pwm[i] = 0
            self.txt.setPwm(i, 0)

    def set_output_mode(self, use_motors):
        flag = bool(use_motors)
        if any(m != flag for m in self.motor_mode):
            self.stop_all()
            self.motor_mode = [flag, flag, flag, flag]
            self._apply_config()

    def set_motor(self, motor_num, speed):
        idx = int(motor_num) - 1
        if not (0 <= idx < 4):
            raise ValueError("motor must be 1..4")
        if not self.motor_mode[idx]:
            self.motor_mode[idx] = True
            self._apply_config()
        spd = max(-512, min(512, int(speed)))
        o_a = idx * 2
        o_b = idx * 2 + 1
        if spd > 0:
            self.pwm[o_a] = spd
            self.pwm[o_b] = 0
        elif spd < 0:
            self.pwm[o_a] = 0
            self.pwm[o_b] = -spd
        else:
            self.pwm[o_a] = 0
            self.pwm[o_b] = 0
        self.txt.setPwm(o_a, self.pwm[o_a])
        self.txt.setPwm(o_b, self.pwm[o_b])

    def set_output(self, out_num, value):
        idx = int(out_num) - 1
        if not (0 <= idx < 8):
            raise ValueError("output must be 1..8")
        m_idx = idx // 2
        if self.motor_mode[m_idx]:
            self.motor_mode[m_idx] = False
            self._apply_config()
        val = max(0, min(512, int(value)))
        self.pwm[idx] = val
        self.txt.setPwm(idx, val)

    def set_input_mode(self, inp_num, mode):
        idx = int(inp_num) - 1
        if not (0 <= idx < 8):
            raise ValueError("input must be 1..8")
        if mode not in INPUT_MODE_MAP:
            raise ValueError("invalid input mode")
        if self.input_modes[idx] != mode:
            self.input_modes[idx] = mode
            self._apply_config()

    def reset_counter(self, cnt_num):
        idx = int(cnt_num) - 1
        if not (0 <= idx < 4):
            raise ValueError("counter must be 1..4")
        self.txt.incrCounterCmdId(idx)

    def get_state(self):
        inputs = list(self.txt.getCurrentInput() or [0] * 8)[:8]
        counters = list(self.txt.getCurrentCounterValue() or [0] * 4)[:4]
        motors = []
        for i in range(4):
            a, b = self.pwm[i * 2], self.pwm[i * 2 + 1]
            motors.append(a if a > 0 else (-b if b > 0 else 0))
        return {
            "connected": True,
            "inputs": inputs,
            "input_modes": list(self.input_modes),
            "counters": counters,
            "pwm": list(self.pwm),
            "motors": motors,
            "motor_mode": all(self.motor_mode),
            "camera": bool(glob.glob("/dev/video*")),
        }

    def close(self):
        try:
            self.stop_all()
            time.sleep(0.06)
            self.txt.stopOnline()
        except Exception:
            pass


def main():
    if os.path.exists(SOCK_PATH):
        try:
            os.unlink(SOCK_PATH)
        except OSError:
            pass

    bridge = TxtIoBridge()
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(SOCK_PATH)
    os.chmod(SOCK_PATH, 0o660)
    srv.listen(8)
    srv.settimeout(1.0)

    running = True

    def _stop(_sig, _frame):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    last_activity = time.monotonic()

    try:
        while running:
            if time.monotonic() - last_activity > IDLE_TIMEOUT_SEC:
                break
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break

            last_activity = time.monotonic()
            try:
                conn.settimeout(2.0)
                data = b""
                while not data.endswith(b"\n"):
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    data += chunk
                    if len(data) > 65536:
                        break
                req = json.loads(data.decode("utf-8"))
                action = req.get("action", "state")
                resp = {"ok": True}

                if action == "state":
                    resp.update(bridge.get_state())
                elif action == "set_motor":
                    bridge.set_motor(req.get("motor", 1), req.get("speed", 0))
                    resp.update(bridge.get_state())
                elif action == "set_output":
                    bridge.set_output(req.get("output", 1), req.get("pwm", 0))
                    resp.update(bridge.get_state())
                elif action == "set_output_mode":
                    bridge.set_output_mode(req.get("motor_mode", True))
                    resp.update(bridge.get_state())
                elif action == "set_input_mode":
                    bridge.set_input_mode(req.get("input", 1), req.get("mode", "switch"))
                    resp.update(bridge.get_state())
                elif action == "reset_counter":
                    bridge.reset_counter(req.get("counter", 1))
                    resp.update(bridge.get_state())
                elif action == "stop_all":
                    bridge.stop_all()
                    resp.update(bridge.get_state())
                elif action == "disconnect":
                    bridge.stop_all()
                    resp["connected"] = False
                    running = False
                else:
                    resp = {"ok": False, "error": "unknown action"}

                conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))
            except Exception as exc:
                try:
                    conn.sendall(
                        (json.dumps({"ok": False, "error": str(exc)}) + "\n").encode("utf-8")
                    )
                except Exception:
                    pass
            finally:
                conn.close()
    finally:
        bridge.close()
        try:
            srv.close()
        except Exception:
            pass
        try:
            if os.path.exists(SOCK_PATH):
                os.unlink(SOCK_PATH)
        except OSError:
            pass


if __name__ == "__main__":
    main()
