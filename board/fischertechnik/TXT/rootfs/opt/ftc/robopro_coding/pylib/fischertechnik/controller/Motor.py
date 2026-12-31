# -*- coding: utf-8 -*-
"""
Motor & EncoderMotor classes matching the ROBO Pro Coding (TXT 4.0) API,
mapped onto ftrobopy for the original fischertechnik TXT controller.
"""


class Motor:
    CW = 1
    CCW = -1

    def __init__(self, controller, number):
        self._ctrl = controller
        self._num = int(number)  # 1..4
        self._speed = 0
        self._direction = Motor.CW
        self._ft_motor = None

    def _ensure_motor(self):
        if self._ft_motor is None:
            self._ft_motor = self._ctrl._txt.motor(self._num)
        return self._ft_motor

    def set_speed(self, speed, direction=None):
        spd = max(-512, min(512, int(speed)))
        if direction is not None:
            self._direction = Motor.CCW if int(direction) < 0 else Motor.CW
            signed = abs(spd) * self._direction
        else:
            if spd < 0:
                self._direction = Motor.CCW
            elif spd > 0:
                self._direction = Motor.CW
            signed = spd
        self._speed = abs(signed)
        m = self._ensure_motor()
        m.setSpeed(signed)

    def get_speed(self):
        return self._speed

    def stop(self):
        self._speed = 0
        m = self._ensure_motor()
        m.stop()

    def is_running(self):
        return self._speed != 0


class EncoderMotor(Motor):
    def __init__(self, controller, number):
        super().__init__(controller, number)
        self._distance = 0
        self._sync_others = []

    def set_distance(self, distance, *others):
        self._distance = max(0, int(distance))
        self._sync_others = list(others)
        m = self._ensure_motor()
        other_ft = [o._ensure_motor() for o in self._sync_others if hasattr(o, "_ensure_motor")]
        if other_ft:
            m.setDistance(self._distance, *other_ft)
        else:
            m.setDistance(self._distance)

    def start_sync(self, *others):
        targets = list(others) if others else list(self._sync_others)
        signed = self._speed * self._direction
        self._ensure_motor().setSpeed(signed)
        for o in targets:
            if hasattr(o, "_ensure_motor"):
                o._ensure_motor().setSpeed(o._speed * o._direction)

    def stop_sync(self, *others):
        targets = list(others) if others else list(self._sync_others)
        self.stop()
        for o in targets:
            if hasattr(o, "stop"):
                o.stop()

    def is_running(self):
        m = self._ensure_motor()
        try:
            return not m.finished()
        except Exception:
            return self._speed != 0

    def get_distance(self):
        try:
            return int(self._ensure_motor().getCurrentDistance())
        except Exception:
            return 0
