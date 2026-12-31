#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Live MJPEG USB camera stream (/dev/video0) for the TXT Web Cockpit.
Opens the camera only while a browser client is connected and releases it
immediately on disconnect.
"""

import glob
import os
import sys
import time
import urllib.parse

BOUNDARY = "txtcamframe"


def _parse_fps():
    qs = os.environ.get("QUERY_STRING", "")
    params = urllib.parse.parse_qs(qs)
    try:
        fps = float(params.get("fps", ["6"])[0])
    except ValueError:
        fps = 6.0
    return max(1.0, min(12.0, fps))


def main():
    out = sys.stdout.buffer
    devs = sorted(glob.glob("/dev/video*"))
    if not devs:
        out.write(b"Status: 404 Not Found\r\nContent-Type: text/plain\r\n\r\nNo USB camera found\n")
        out.flush()
        return

    try:
        import cv2
    except Exception as exc:
        out.write(f"Status: 500 Internal Server Error\r\nContent-Type: text/plain\r\n\r\n{exc}\n".encode())
        out.flush()
        return

    cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        out.write(b"Status: 503 Service Unavailable\r\nContent-Type: text/plain\r\n\r\nCannot open /dev/video0\n")
        out.flush()
        return

    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 320)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 240)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

    interval = 1.0 / _parse_fps()
    headers = (
        f"Content-Type: multipart/x-mixed-replace; boundary={BOUNDARY}\r\n"
        "Cache-Control: no-store, no-cache, must-revalidate\r\n"
        "Pragma: no-cache\r\n"
        "X-Accel-Buffering: no\r\n"
        "\r\n"
    )
    out.write(headers.encode("ascii"))
    out.flush()

    encode_params = [int(cv2.IMWRITE_JPEG_QUALITY), 75]

    try:
        while True:
            t0 = time.monotonic()
            ok, frame = cap.read()
            if not ok or frame is None:
                time.sleep(0.1)
                continue

            ok, jpg = cv2.imencode(".jpg", frame, encode_params)
            if not ok:
                continue

            data = jpg.tobytes()
            part = (
                f"--{BOUNDARY}\r\n"
                "Content-Type: image/jpeg\r\n"
                f"Content-Length: {len(data)}\r\n\r\n"
            ).encode("ascii")
            out.write(part)
            out.write(data)
            out.write(b"\r\n")
            out.flush()

            sleep_for = interval - (time.monotonic() - t0)
            if sleep_for > 0.005:
                time.sleep(sleep_for)
    except (BrokenPipeError, ConnectionResetError, OSError):
        pass
    finally:
        cap.release()


if __name__ == "__main__":
    main()
