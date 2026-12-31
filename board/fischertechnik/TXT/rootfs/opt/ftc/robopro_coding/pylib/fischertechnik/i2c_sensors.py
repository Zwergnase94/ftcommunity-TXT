# -*- coding: utf-8 -*-
"""
Direct Linux /dev/i2c-1 (smbus2) drivers for the 4 official fischertechnik
I2C sensors on the TXT EXT port:
  1. CombinedSensor    (Bosch BMX055: Acc 0x18, Gyro 0x68, Mag 0x10)
  2. EnvironmentSensor (Bosch BME680: 0x76 / 0x77)
  3. GestureSensor     (APDS-9960: 0x39)
  4. RgbColorSensor    (TCS34725: 0x29 or VEML6040: 0x10)
"""

import colorsys
import math
import time

I2C_BUS = 1


def _open_bus():
    try:
        from smbus2 import SMBus
        return SMBus(I2C_BUS)
    except Exception:
        try:
            import smbus
            return smbus.SMBus(I2C_BUS)
        except Exception:
            return None


def _rgb_to_hsv_ft(r, g, b):
    h, s, v = colorsys.rgb_to_hsv(
        max(0.0, min(1.0, r / 255.0)),
        max(0.0, min(1.0, g / 255.0)),
        max(0.0, min(1.0, b / 255.0)),
    )
    return [int(round(h * 360)), int(round(s * 100)), int(round(v * 100))]


def _s16(lo, hi):
    v = (hi << 8) | lo
    return v - 65536 if v >= 32768 else v


def _s12(lo, hi):
    v = ((hi << 4) | (lo >> 4)) & 0xFFF
    return v - 4096 if v >= 2048 else v


# ---------------------------------------------------------------------------
# 1. Combined Sensor (Bosch BMX055: Acc 0x18, Gyro 0x68, Mag 0x10)
# ---------------------------------------------------------------------------
class CombinedSensor:
    ACC_ADDR = 0x18
    GYR_ADDR = 0x68
    MAG_ADDR = 0x10

    def __init__(self, ctrl=None, number=1):
        self._bus = _open_bus()
        self._acc_scale = 2.0 / 2048.0 * 9.80665  # default +-2g -> m/s^2
        self._gyr_scale = 2000.0 / 32768.0        # deg/s
        self.init_accelerometer()
        self.init_gyrometer()
        self.init_magnetometer()

    def init_accelerometer(self, range_g=2, bw=0x0B):
        if not self._bus:
            return
        try:
            range_reg = {2: 0x03, 4: 0x05, 8: 0x08, 16: 0x0C}.get(range_g, 0x03)
            self._acc_scale = (float(range_g) / 2048.0) * 9.80665
            self._bus.write_byte_data(self.ACC_ADDR, 0x0F, range_reg)
            self._bus.write_byte_data(self.ACC_ADDR, 0x10, bw)
            self._bus.write_byte_data(self.ACC_ADDR, 0x11, 0x00)  # normal mode
        except Exception:
            pass

    def init_gyrometer(self, range_dps=2000, bw=0x02):
        if not self._bus:
            return
        try:
            range_reg = {2000: 0x00, 1000: 0x01, 500: 0x02, 250: 0x03, 125: 0x04}.get(range_dps, 0x00)
            self._gyr_scale = float(range_dps) / 32768.0
            self._bus.write_byte_data(self.GYR_ADDR, 0x0F, range_reg)
            self._bus.write_byte_data(self.GYR_ADDR, 0x10, bw)
            self._bus.write_byte_data(self.GYR_ADDR, 0x11, 0x00)  # normal mode
        except Exception:
            pass

    def init_magnetometer(self):
        if not self._bus:
            return
        try:
            self._bus.write_byte_data(self.MAG_ADDR, 0x4B, 0x01)  # power on
            time.sleep(0.005)
            self._bus.write_byte_data(self.MAG_ADDR, 0x4C, 0x00)  # normal mode, 10 Hz
        except Exception:
            pass

    def _read_acc(self):
        if not self._bus:
            return (0.0, 0.0, 0.0)
        try:
            d = self._bus.read_i2c_block_data(self.ACC_ADDR, 0x02, 6)
            return (
                round(_s12(d[0], d[1]) * self._acc_scale, 3),
                round(_s12(d[2], d[3]) * self._acc_scale, 3),
                round(_s12(d[4], d[5]) * self._acc_scale, 3),
            )
        except Exception:
            return (0.0, 0.0, 0.0)

    def _read_gyr(self):
        if not self._bus:
            return (0.0, 0.0, 0.0)
        try:
            d = self._bus.read_i2c_block_data(self.GYR_ADDR, 0x02, 6)
            return (
                round(_s16(d[0], d[1]) * self._gyr_scale, 3),
                round(_s16(d[2], d[3]) * self._gyr_scale, 3),
                round(_s16(d[4], d[5]) * self._gyr_scale, 3),
            )
        except Exception:
            return (0.0, 0.0, 0.0)

    def _read_mag(self):
        if not self._bus:
            return (0.0, 0.0, 0.0)
        try:
            d = self._bus.read_i2c_block_data(self.MAG_ADDR, 0x42, 6)
            mx = ((d[1] << 5) | (d[0] >> 3))
            mx = mx - 8192 if mx >= 4096 else mx
            my = ((d[3] << 5) | (d[2] >> 3))
            my = my - 8192 if my >= 4096 else my
            mz = ((d[5] << 7) | (d[4] >> 1))
            mz = mz - 32768 if mz >= 16384 else mz
            # Approximate microtesla conversion
            return (round(mx * 0.3, 2), round(my * 0.3, 2), round(mz * 0.3, 2))
        except Exception:
            return (0.0, 0.0, 0.0)

    def get_acceleration_x(self): return self._read_acc()[0]
    def get_acceleration_y(self): return self._read_acc()[1]
    def get_acceleration_z(self): return self._read_acc()[2]
    def get_gyro_x(self): return self._read_gyr()[0]
    def get_gyro_y(self): return self._read_gyr()[1]
    def get_gyro_z(self): return self._read_gyr()[2]
    def get_magnetic_field_x(self): return self._read_mag()[0]
    def get_magnetic_field_y(self): return self._read_mag()[1]
    def get_magnetic_field_z(self): return self._read_mag()[2]

    def read_dict(self):
        ax, ay, az = self._read_acc()
        gx, gy, gz = self._read_gyr()
        mx, my, mz = self._read_mag()
        return {
            "acc_x": ax, "acc_y": ay, "acc_z": az,
            "gyr_x": gx, "gyr_y": gy, "gyr_z": gz,
            "mag_x": mx, "mag_y": my, "mag_z": mz,
        }


# ---------------------------------------------------------------------------
# 2. Environment Sensor (Bosch BME680 on 0x76 or 0x77)
# ---------------------------------------------------------------------------
class EnvironmentSensor:
    def __init__(self, ctrl=None, number=1):
        self._bus = _open_bus()
        self._addr = None
        self._cal = None
        self._probe()

    def _probe(self):
        if not self._bus:
            return
        for addr in (0x76, 0x77):
            try:
                chip_id = self._bus.read_byte_data(addr, 0xD0)
                if chip_id == 0x61:
                    self._addr = addr
                    self._read_calibration()
                    return
            except Exception:
                continue

    def _read_calibration(self):
        c1 = self._bus.read_i2c_block_data(self._addr, 0x89, 25)
        c2 = self._bus.read_i2c_block_data(self._addr, 0xE1, 16)
        cal = {}
        cal["t1"] = (c2[9] << 8) | c2[8]
        cal["t2"] = _s16(c1[1], c1[2])
        cal["t3"] = c1[3] - 256 if c1[3] > 127 else c1[3]
        cal["p1"] = (c1[6] << 8) | c1[5]
        cal["p2"] = _s16(c1[7], c1[8])
        cal["p3"] = c1[9] - 256 if c1[9] > 127 else c1[9]
        cal["p4"] = _s16(c1[11], c1[12])
        cal["p5"] = _s16(c1[13], c1[14])
        cal["p6"] = c1[16] - 256 if c1[16] > 127 else c1[16]
        cal["p7"] = c1[15] - 256 if c1[15] > 127 else c1[15]
        cal["p8"] = _s16(c1[19], c1[20])
        cal["p9"] = _s16(c1[21], c1[22])
        cal["p10"] = c1[23]
        cal["h1"] = (c2[2] << 4) | (c2[1] & 0x0F)
        cal["h2"] = (c2[0] << 4) | (c2[1] >> 4)
        cal["h3"] = c2[3] - 256 if c2[3] > 127 else c2[3]
        cal["h4"] = c2[4] - 256 if c2[4] > 127 else c2[4]
        cal["h5"] = c2[5] - 256 if c2[5] > 127 else c2[5]
        cal["h6"] = c2[6]
        cal["h7"] = c2[7] - 256 if c2[7] > 127 else c2[7]
        self._cal = cal

    def _measure(self):
        if not self._bus or self._addr is None or self._cal is None:
            self._probe()
        if not self._bus or self._addr is None or self._cal is None:
            return (0.0, 0.0, 0.0, 0.0, 0)
        try:
            # Trigger forced measurement: hum osrs=1x, temp osrs=2x, press osrs=4x
            self._bus.write_byte_data(self._addr, 0x72, 0x01)
            self._bus.write_byte_data(self._addr, 0x74, (2 << 5) | (3 << 2) | 1)
            time.sleep(0.05)
            d = self._bus.read_i2c_block_data(self._addr, 0x1F, 8)
            adc_p = (d[0] << 12) | (d[1] << 4) | (d[2] >> 4)
            adc_t = (d[3] << 12) | (d[4] << 4) | (d[5] >> 4)
            adc_h = (d[6] << 8) | d[7]
            c = self._cal

            # Bosch BME680 floating-point compensation
            var1 = ((adc_t / 16384.0) - (c["t1"] / 1024.0)) * c["t2"]
            var2 = (((adc_t / 131072.0) - (c["t1"] / 8192.0)) ** 2) * (c["t3"] * 16.0)
            t_fine = var1 + var2
            temp = t_fine / 5120.0

            var1 = (t_fine / 2.0) - 64000.0
            var2 = var1 * var1 * (c["p6"] / 131072.0)
            var2 = var2 + (var1 * c["p5"] * 2.0)
            var2 = (var2 / 4.0) + (c["p4"] * 65536.0)
            var1 = (((c["p3"] * var1 * var1) / 16384.0) + (c["p2"] * var1)) / 524288.0
            var1 = (1.0 + (var1 / 32768.0)) * c["p1"]
            if var1 != 0:
                press = 1048576.0 - adc_p
                press = ((press - (var2 / 4096.0)) * 6250.0) / var1
                var1 = (c["p9"] * press * press) / 2147483648.0
                var2 = press * (c["p8"] / 32768.0)
                var3 = ((press / 256.0) ** 3) * (c["p10"] / 131072.0)
                press = (press + (var1 + var2 + var3 + (c["p7"] * 128.0)) / 16.0) / 100.0
            else:
                press = 0.0

            temp_comp = t_fine / 5120.0
            var1 = adc_h - ((c["h1"] * 16.0) + ((c["h3"] / 2.0) * temp_comp))
            var2 = var1 * (
                (c["h2"] / 262144.0)
                * (1.0 + ((c["h4"] / 16384.0) * temp_comp) + ((c["h5"] / 1048576.0) * temp_comp * temp_comp))
            )
            var3 = c["h6"] / 16384.0
            var4 = c["h7"] / 2097152.0
            hum = max(0.0, min(100.0, var2 + ((var3 + (var4 * temp_comp)) * var2 * var2)))
            return (round(temp, 2), round(hum, 2), round(press, 2), 50.0, 1)
        except Exception:
            return (0.0, 0.0, 0.0, 0.0, 0)

    def get_temperature(self): return self._measure()[0]
    def get_humidity(self): return self._measure()[1]
    def get_pressure(self): return self._measure()[2]
    def get_indoor_air_quality_as_number(self): return self._measure()[3]
    def get_indoor_air_quality_as_text(self): return "good"
    def needs_calibration(self): return False
    def calibrate(self): pass

    def read_dict(self):
        tmp, hum, pre, iaq, acc = self._measure()
        return {"tmp": tmp, "hum": hum, "pre": pre, "iaq": iaq, "acc": acc}


# ---------------------------------------------------------------------------
# 3. Gesture Sensor (APDS-9960 on 0x39)
# ---------------------------------------------------------------------------
class GestureSensor:
    ADDR = 0x39

    def __init__(self, ctrl=None, number=1):
        self._bus = _open_bus()
        self._inited = False
        self._init_chip()

    def _init_chip(self):
        if not self._bus:
            return
        try:
            dev_id = self._bus.read_byte_data(self.ADDR, 0x92)
            if dev_id in (0xAB, 0x9C, 0xA8):
                # Power ON + ALS + Proximity enable
                self._bus.write_byte_data(self.ADDR, 0x80, 0x07)
                self._bus.write_byte_data(self.ADDR, 0x81, 0xDB)  # ATIME ~103ms
                self._bus.write_byte_data(self.ADDR, 0x8F, 0x01)  # 4x gain
                self._inited = True
        except Exception:
            self._inited = False

    def enable_light(self): self._init_chip()
    def enable_proximity(self): self._init_chip()
    def enable_gesture(self): self._init_chip()

    def _read_all(self):
        if not self._inited:
            self._init_chip()
        if not self._bus or not self._inited:
            return (0.0, 0.0, 0, [0, 0, 0], [0, 0, 0])
        try:
            prox = float(self._bus.read_byte_data(self.ADDR, 0x9C))
            d = self._bus.read_i2c_block_data(self.ADDR, 0x94, 8)
            c = max(1, (d[1] << 8) | d[0])
            r = min(255, int(((d[3] << 8) | d[2]) * 255 / c))
            g = min(255, int(((d[5] << 8) | d[4]) * 255 / c))
            b = min(255, int(((d[7] << 8) | d[6]) * 255 / c))
            amb = round(min(100.0, c / 10.0), 1)
            return (amb, prox, 0, [r, g, b], _rgb_to_hsv_ft(r, g, b))
        except Exception:
            return (0.0, 0.0, 0, [0, 0, 0], [0, 0, 0])

    def get_ambient(self): return self._read_all()[0]
    def get_proximity(self): return self._read_all()[1]
    def get_gesture(self): return self._read_all()[2]
    def get_rgb(self): return self._read_all()[3]
    def get_hsv(self): return self._read_all()[4]
    def get_hex(self):
        r, g, b = self.get_rgb()
        return f"#{r:02x}{g:02x}{b:02x}"

    def read_dict(self):
        amb, prox, direction, rgb, hsv = self._read_all()
        return {"amb": amb, "prox": prox, "dir": direction, "rgb": rgb, "hsv": hsv}


# ---------------------------------------------------------------------------
# 4. RGB Color Sensor (TCS34725 on 0x29 or VEML6040 on 0x10)
# ---------------------------------------------------------------------------
class RgbColorSensor:
    TCS_ADDR = 0x29
    VEML_ADDR = 0x10

    def __init__(self, ctrl=None, number=1):
        self._bus = _open_bus()
        self._kind = None
        self._probe()

    def _probe(self):
        if not self._bus:
            return
        try:
            cid = self._bus.read_byte_data(self.TCS_ADDR, 0x80 | 0x12)
            if cid in (0x44, 0x4D, 0x10):
                self._bus.write_byte_data(self.TCS_ADDR, 0x80 | 0x00, 0x03)  # PON + AEN
                self._bus.write_byte_data(self.TCS_ADDR, 0x80 | 0x01, 0xEB)  # 50ms
                self._kind = "tcs"
                return
        except Exception:
            pass
        try:
            # VEML6040 config write (IT=80ms, auto)
            self._bus.write_word_data(self.VEML_ADDR, 0x00, 0x0010)
            self._kind = "veml"
        except Exception:
            self._kind = None

    def _read_raw(self):
        if not self._kind:
            self._probe()
        if not self._bus or not self._kind:
            return ([0, 0, 0], [0, 0, 0], 0)
        try:
            if self._kind == "tcs":
                d = self._bus.read_i2c_block_data(self.TCS_ADDR, 0x80 | 0x14, 8)
                c = max(1, (d[1] << 8) | d[0])
                r = min(255, int(((d[3] << 8) | d[2]) * 255 / c))
                g = min(255, int(((d[5] << 8) | d[4]) * 255 / c))
                b = min(255, int(((d[7] << 8) | d[6]) * 255 / c))
                return ([r, g, b], _rgb_to_hsv_ft(r, g, b), int(c))
            else:
                r_raw = self._bus.read_word_data(self.VEML_ADDR, 0x08)
                g_raw = self._bus.read_word_data(self.VEML_ADDR, 0x09)
                b_raw = self._bus.read_word_data(self.VEML_ADDR, 0x0A)
                w_raw = max(1, self._bus.read_word_data(self.VEML_ADDR, 0x0B))
                r = min(255, int(r_raw * 255 / w_raw))
                g = min(255, int(g_raw * 255 / w_raw))
                b = min(255, int(b_raw * 255 / w_raw))
                return ([r, g, b], _rgb_to_hsv_ft(r, g, b), int(w_raw))
        except Exception:
            return ([0, 0, 0], [0, 0, 0], 0)

    def get_rgb(self): return self._read_raw()[0]
    def get_hsv(self): return self._read_raw()[1]
    def get_white(self): return self._read_raw()[2]
    def get_hex(self):
        r, g, b = self.get_rgb()
        return f"#{r:02x}{g:02x}{b:02x}"

    def read_dict(self):
        rgb, hsv, white = self._read_raw()
        return {"items": [{"rgb": rgb, "hsv": hsv, "white": white}]}
