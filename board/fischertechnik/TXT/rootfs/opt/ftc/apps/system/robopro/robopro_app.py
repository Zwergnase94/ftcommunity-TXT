#! /usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ROBO Pro Coding Settings & Control App for the TXT (1st Gen).
Lets the user start/stop the txtapi bridge server, view IP & API key,
and manually configure the reported TXT 4.0 firmware / API version.
"""

import json
import os
import signal
import socket
import subprocess
import sys

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QScroller,
    QScrollerProperties,
    QVBoxLayout,
    QWidget,
)

from TouchStyle import TouchApplication, TouchWindow

BASE_DIR = "/home/ftc/robopro_coding"
CONFIG_FILE = os.path.join(BASE_DIR, "config.json")
SERVER_SCRIPT = "/opt/ftc/robopro_coding/txtapi_server.py"

DEFAULT_CONFIG = {
    "name": "TXT4.0-TXT1",
    "serial_number": "TXT1-CFW",
    "firmware": "3.1.11",
    "version": "3.1.11",
    "api_version": "6.5.1",
    "controller_lib_version": "6.5.1",
    "api_key": "123456",
}


def get_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "keine IP"


def find_server_pids():
    pids = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            cmd = open(f"/proc/{entry}/cmdline", "rb").read()
            if b"txtapi_server.py" in cmd:
                pids.append(int(entry))
        except Exception:
            pass
    return pids


class RoboProApp(TouchWindow):
    def __init__(self):
        super().__init__("ROBO Pro")
        self.cfg = self._load_config()
        self._build_ui()
        self._refresh_status()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._refresh_status)
        self.timer.start(2000)

    def _load_config(self):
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
        return cfg

    def _save_config(self):
        os.makedirs(BASE_DIR, exist_ok=True)
        fw = self.fw_edit.text().strip() or "3.1.11"
        api_v = self.api_edit.text().strip() or "6.5.1"
        key = self.key_edit.text().strip() or "123456"
        self.cfg["firmware"] = fw
        self.cfg["version"] = fw
        self.cfg["api_version"] = api_v
        self.cfg["controller_lib_version"] = api_v
        self.cfg["api_key"] = key
        try:
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(self.cfg, f, indent=2)
            self.msg_lbl.setText(f"Gespeichert: FW {fw} / API {api_v}")
        except Exception as exc:
            self.msg_lbl.setText(f"Fehler: {exc}")

    def _build_ui(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        QScroller.grabGesture(scroll.viewport(), QScroller.LeftMouseButtonGesture)
        sc = QScroller.scroller(scroll.viewport())
        props = sc.scrollerProperties()
        props.setScrollMetric(QScrollerProperties.FrameRate, QScrollerProperties.Fps30)
        sc.setScrollerProperties(props)

        inner = QWidget()
        vbox = QVBoxLayout(inner)
        vbox.setContentsMargins(6, 4, 6, 8)
        vbox.setSpacing(6)

        # Status & IP
        self.status_lbl = QLabel("Server: prüfe…")
        self.status_lbl.setStyleSheet("QLabel { font-size: 13px; font-weight: bold; color: #fcce04; }")
        vbox.addWidget(self.status_lbl)

        ip_lbl = QLabel(f"IP: {get_ip()}")
        ip_lbl.setStyleSheet("QLabel { font-size: 12px; color: white; }")
        vbox.addWidget(ip_lbl)

        self.toggle_btn = QPushButton("Server starten")
        self.toggle_btn.clicked.connect(self._toggle_server)
        vbox.addWidget(self.toggle_btn)

        # Editable Firmware Version
        lbl_fw = QLabel("Firmware-Version (für App):")
        lbl_fw.setStyleSheet("QLabel { font-size: 11px; color: #d0ebff; }")
        vbox.addWidget(lbl_fw)

        self.fw_edit = QLineEdit(str(self.cfg.get("firmware", "3.1.11")))
        self.fw_edit.setFixedHeight(30)
        self.fw_edit.setStyleSheet("QLineEdit { background: white; color: #111; font-size: 14px; padding: 2px 5px; }")
        vbox.addWidget(self.fw_edit)

        # Quick presets
        pre_row = QHBoxLayout()
        pre_row.setSpacing(4)
        for fw_p, api_p in [("3.1.11", "6.5.1"), ("5.0.1", "6.5.4")]:
            b = QPushButton(fw_p)
            b.setStyleSheet("QPushButton { font-size: 11px; padding: 3px; }")
            b.clicked.connect(lambda _=False, f=fw_p, a=api_p: self._apply_preset(f, a))
            pre_row.addWidget(b)
        vbox.addLayout(pre_row)

        # Editable API Version
        lbl_api = QLabel("API-Version:")
        lbl_api.setStyleSheet("QLabel { font-size: 11px; color: #d0ebff; }")
        vbox.addWidget(lbl_api)

        self.api_edit = QLineEdit(str(self.cfg.get("api_version", "6.5.1")))
        self.api_edit.setFixedHeight(30)
        self.api_edit.setStyleSheet("QLineEdit { background: white; color: #111; font-size: 14px; padding: 2px 5px; }")
        vbox.addWidget(self.api_edit)

        # Editable API Key
        lbl_key = QLabel("API-Key:")
        lbl_key.setStyleSheet("QLabel { font-size: 11px; color: #d0ebff; }")
        vbox.addWidget(lbl_key)

        self.key_edit = QLineEdit(str(self.cfg.get("api_key", "123456")))
        self.key_edit.setFixedHeight(30)
        self.key_edit.setStyleSheet("QLineEdit { background: white; color: #111; font-size: 14px; padding: 2px 5px; }")
        vbox.addWidget(self.key_edit)

        save_btn = QPushButton("Speichern")
        save_btn.setStyleSheet(
            "QPushButton { background-color: #2b8a3e; color: white; font-weight: bold; font-size: 14px; padding: 6px; }"
        )
        save_btn.clicked.connect(self._save_config)
        vbox.addWidget(save_btn)

        self.msg_lbl = QLabel("Änderungen wirken sofort.")
        self.msg_lbl.setWordWrap(True)
        self.msg_lbl.setStyleSheet("QLabel { font-size: 11px; color: #b2f2bb; }")
        vbox.addWidget(self.msg_lbl)

        vbox.addStretch(1)
        scroll.setWidget(inner)
        self.setCentralWidget(scroll)

    def _apply_preset(self, fw, api):
        self.fw_edit.setText(fw)
        self.api_edit.setText(api)
        self._save_config()

    def _refresh_status(self):
        pids = find_server_pids()
        if pids:
            self.status_lbl.setText("Server: AKTIV (Port 80 /api/v1)")
            self.toggle_btn.setText("Server stoppen")
        else:
            self.status_lbl.setText("Server: GESTOPPT")
            self.toggle_btn.setText("Server starten")

    def _toggle_server(self):
        pids = find_server_pids()
        if pids:
            for pid in pids:
                try:
                    os.kill(pid, signal.SIGTERM)
                except Exception:
                    pass
            self.msg_lbl.setText("Server gestoppt.")
        else:
            if os.path.isfile(SERVER_SCRIPT):
                subprocess.Popen(
                    [sys.executable, SERVER_SCRIPT],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                    start_new_session=True,
                )
                self.msg_lbl.setText("Server gestartet.")
            else:
                self.msg_lbl.setText("txtapi_server.py nicht gefunden!")
        QTimer.singleShot(400, self._refresh_status)


def main():
    app = TouchApplication(sys.argv)
    win = RoboProApp()
    win.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
