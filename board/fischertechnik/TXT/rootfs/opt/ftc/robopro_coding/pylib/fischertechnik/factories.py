# -*- coding: utf-8 -*-
"""
fischertechnik.factories compatibility layer for ROBO Pro Coding programs
running on the original fischertechnik TXT controller via ftrobopy.
"""

import atexit
import math
import time

from fischertechnik.controller.Motor import EncoderMotor, Motor
from fischertechnik.i2c_sensors import (
    CombinedSensor,
    EnvironmentSensor,
    GestureSensor,
    RgbColorSensor,
)


class _TxtControllerProxy:
    def __init__(self, txt):
        self._txt = txt
        self._input_modes = [(1, 1)] * 8  # default: digital switch
        self._motor_modes = [1, 1, 1, 1]  # default: M1..M4

    def _set_input_cfg(self, num, mode, digital):
        idx = int(num) - 1
        if 0 <= idx < 8:
            self._input_modes[idx] = (mode, digital)

    def _set_output_pair_mode(self, out_num, is_motor):
        m_idx = (int(out_num) - 1) // 2
        if 0 <= m_idx < 4:
            self._motor_modes[m_idx] = 1 if is_motor else 0

    def apply_config(self):
        M = [
            self._txt.C_MOTOR if m else self._txt.C_OUTPUT
            for m in self._motor_modes
        ]
        self._txt.setConfig(M, list(self._input_modes))
        self._txt.updateConfig()


# ---------------------------------------------------------------------------
# Outputs (Lamp, LED, generic Output)
# ---------------------------------------------------------------------------
class _OutputDevice:
    def __init__(self, ctrl, number):
        self._ctrl = ctrl
        self._num = int(number)  # 1..8
        self._ctrl._set_output_pair_mode(self._num, is_motor=False)
        self._brightness = 0

    def set_brightness(self, brightness):
        val = max(0, min(512, int(brightness)))
        self._brightness = val
        self._ctrl._txt.setPwm(self._num - 1, val)

    def get_brightness(self):
        return self._brightness

    def on(self):
        self.set_brightness(512)

    def off(self):
        self.set_brightness(0)

    def is_on(self):
        return self._brightness > 0


# ---------------------------------------------------------------------------
# Inputs (MiniSwitch, PhotoTransistor, PhotoResistor, NTC, Color, Ultrasonic)
# ---------------------------------------------------------------------------
class _BaseInput:
    def __init__(self, ctrl, number, mode, digital):
        self._ctrl = ctrl
        self._num = int(number)  # 1..8
        self._idx = self._num - 1
        self._ctrl._set_input_cfg(self._num, mode, digital)

    def _raw(self):
        try:
            vals = self._ctrl._txt.getCurrentInput()
            return int(vals[self._idx]) if vals and len(vals) > self._idx else 0
        except Exception:
            return 0


class MiniSwitch(_BaseInput):
    def __init__(self, ctrl, number):
        super().__init__(ctrl, number, ctrl._txt.C_SWITCH, ctrl._txt.C_DIGITAL)

    def is_closed(self):
        return self._raw() != 0

    def is_open(self):
        return self._raw() == 0

    def get_state(self):
        return 1 if self._raw() != 0 else 0


class PhotoTransistor(MiniSwitch):
    def is_bright(self):
        return self.is_closed()

    def is_dark(self):
        return self.is_open()


class TrailFollower(MiniSwitch):
    pass


class PhotoResistor(_BaseInput):
    def __init__(self, ctrl, number):
        super().__init__(ctrl, number, ctrl._txt.C_RESISTOR, ctrl._txt.C_ANALOG)

    def get_resistance(self):
        return self._raw()


class NtcResistor(_BaseInput):
    def __init__(self, ctrl, number):
        super().__init__(ctrl, number, ctrl._txt.C_RESISTOR, ctrl._txt.C_ANALOG)

    def get_resistance(self):
        return self._raw()

    def get_temperature(self):
        # Standard fischertechnik 1.5k NTC approximation (Beta ~ 3900K)
        r = max(1.0, float(self._raw()))
        try:
            t_k = 1.0 / ((1.0 / 298.15) + (1.0 / 3900.0) * math.log(r / 1500.0))
            return round(t_k - 273.15, 1)
        except Exception:
            return 0.0


class ColorSensor(_BaseInput):
    def __init__(self, ctrl, number):
        super().__init__(ctrl, number, ctrl._txt.C_VOLTAGE, ctrl._txt.C_ANALOG)

    def get_voltage(self):
        return self._raw()


class UltrasonicDistanceMeter(_BaseInput):
    def __init__(self, ctrl, number):
        super().__init__(ctrl, number, ctrl._txt.C_ULTRASONIC, ctrl._txt.C_ANALOG)

    def get_distance(self):
        return self._raw()


class CounterDevice:
    def __init__(self, ctrl, number):
        self._ctrl = ctrl
        self._num = int(number)  # 1..4
        self._idx = self._num - 1

    def get_count(self):
        try:
            vals = self._ctrl._txt.getCurrentCounterValue()
            return int(vals[self._idx]) if vals and len(vals) > self._idx else 0
        except Exception:
            return 0

    def reset(self):
        try:
            self._ctrl._txt.incrCounterCmdId(self._idx)
        except Exception:
            pass

    def get_state(self):
        try:
            vals = self._ctrl._txt.getCurrentCounterInput()
            return int(vals[self._idx]) if vals and len(vals) > self._idx else 0
        except Exception:
            return 0


# ---------------------------------------------------------------------------
# Factory Singletons (matching fischertechnik.factories API)
# ---------------------------------------------------------------------------
class _ControllerFactory:
    def __init__(self):
        self._controller = None

    def create_graphical_controller(self):
        if self._controller is None:
            import ftrobopy
            txt = ftrobopy.ftrobopy("auto", update_interval=0.02)
            self._controller = _TxtControllerProxy(txt)
            atexit.register(_cleanup_controller)
        return self._controller


class _MotorFactory:
    def create_motor(self, ctrl, number):
        ctrl._set_output_pair_mode((int(number) - 1) * 2 + 1, is_motor=True)
        return Motor(ctrl, number)

    def create_encodermotor(self, ctrl, number):
        ctrl._set_output_pair_mode((int(number) - 1) * 2 + 1, is_motor=True)
        return EncoderMotor(ctrl, number)


class _OutputFactory:
    def create_lamp(self, ctrl, number):
        return _OutputDevice(ctrl, number)

    def create_led(self, ctrl, number):
        return _OutputDevice(ctrl, number)

    def create_output(self, ctrl, number):
        return _OutputDevice(ctrl, number)


class _InputFactory:
    def create_mini_switch(self, ctrl, number):
        return MiniSwitch(ctrl, number)

    def create_photo_transistor(self, ctrl, number):
        return PhotoTransistor(ctrl, number)

    def create_photo_resistor(self, ctrl, number):
        return PhotoResistor(ctrl, number)

    def create_ntc_resistor(self, ctrl, number):
        return NtcResistor(ctrl, number)

    def create_color_sensor(self, ctrl, number):
        return ColorSensor(ctrl, number)

    def create_trail_follower(self, ctrl, number):
        return TrailFollower(ctrl, number)

    def create_ultrasonic_distance_meter(self, ctrl, number):
        return UltrasonicDistanceMeter(ctrl, number)


class _CounterFactory:
    def create_mini_switch_counter(self, ctrl, number):
        return CounterDevice(ctrl, number)

    def create_counter(self, ctrl, number):
        return CounterDevice(ctrl, number)


class _I2cFactory:
    def create_combined_sensor(self, ctrl, number=1):
        return CombinedSensor(ctrl, number)

    def create_environment_sensor(self, ctrl, number=1):
        return EnvironmentSensor(ctrl, number)

    def create_gesture_sensor(self, ctrl, number=1):
        return GestureSensor(ctrl, number)

    def create_rgb_color_sensor(self, ctrl, number=1):
        return RgbColorSensor(ctrl, number)


controller_factory = None
motor_factory = None
output_factory = None
input_factory = None
counter_factory = None
i2c_factory = None


def _cleanup_controller():
    global controller_factory
    if controller_factory and controller_factory._controller is not None:
        try:
            txt = controller_factory._controller._txt
            for i in range(8):
                txt.setPwm(i, 0)
            time.sleep(0.05)
            txt.stopOnline()
        except Exception:
            pass
        controller_factory._controller = None


def init():
    init_controller_factory()
    init_motor_factory()
    init_output_factory()
    init_input_factory()
    init_counter_factory()
    init_i2c_factory()


def init_controller_factory():
    global controller_factory
    controller_factory = _ControllerFactory()


def init_motor_factory():
    global motor_factory
    motor_factory = _MotorFactory()


def init_output_factory():
    global output_factory
    output_factory = _OutputFactory()


def init_input_factory():
    global input_factory
    input_factory = _InputFactory()


def init_counter_factory():
    global counter_factory
    counter_factory = _CounterFactory()


def init_i2c_factory():
    global i2c_factory
    i2c_factory = _I2cFactory()


def init_servomotor_factory():
    pass


def init_camera_factory():
    pass


def initialized():
    if controller_factory and controller_factory._controller is not None:
        controller_factory._controller.apply_config()
        time.sleep(0.05)
