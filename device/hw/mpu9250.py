"""MPU-9250 드라이버 (smbus2). 가속도/자이로는 MPU6500 코어, 지자기는 내부 AK8963 을 bypass 모드로 직접 읽는다.

read() 반환 단위: accel [g], gyro [dps], mag [uT]  — 모두 가속도계 축 기준(x,y,z)으로 정렬됨.
"""
import struct
import time

from smbus2 import SMBus

# MPU6500 레지스터
SMPLRT_DIV, CONFIG, GYRO_CONFIG, ACCEL_CONFIG, ACCEL_CONFIG2 = 0x19, 0x1A, 0x1B, 0x1C, 0x1D
INT_PIN_CFG, ACCEL_XOUT_H, PWR_MGMT_1, WHO_AM_I = 0x37, 0x3B, 0x6B, 0x75
# AK8963 (자력계)
AK_ADDR = 0x0C
AK_WIA, AK_ST1, AK_HXL, AK_CNTL1, AK_ASAX = 0x00, 0x02, 0x03, 0x0A, 0x10

ACCEL_LSB = 16384.0     # ±2g
GYRO_LSB = 131.0        # ±250dps
MAG_UT_PER_LSB = 0.15   # 16bit 출력


class MPU9250:
    def __init__(self, bus=1, addr=0x68, mag_cal=None):
        self.bus = SMBus(bus)
        self.addr = addr
        self.gyro_bias = [0.0, 0.0, 0.0]
        self.mag_cal = mag_cal or {"offset": [0, 0, 0], "scale": [1, 1, 1]}
        self._last_mag = (0.0, 0.0, 0.0)

        who = self._r(WHO_AM_I)
        if who not in (0x71, 0x73):  # 0x70 은 MPU6500 (자력계 없음) 짝퉁 보드
            raise RuntimeError(f"MPU9250 아님: WHO_AM_I=0x{who:02X}. 배선/주소(0x68/0x69) 확인")

        self._w(PWR_MGMT_1, 0x80)        # 리셋
        time.sleep(0.1)
        self._w(PWR_MGMT_1, 0x01)        # PLL 클럭
        self._w(CONFIG, 0x03)            # DLPF 41Hz
        self._w(SMPLRT_DIV, 4)           # 200Hz
        self._w(GYRO_CONFIG, 0x00)
        self._w(ACCEL_CONFIG, 0x00)
        self._w(ACCEL_CONFIG2, 0x03)
        self._w(INT_PIN_CFG, 0x02)       # I2C bypass -> AK8963 가 버스에 직접 보임
        time.sleep(0.01)
        self._init_mag()

    # ---- low level --------------------------------------------------------
    def _r(self, reg, addr=None):
        return self.bus.read_byte_data(addr or self.addr, reg)

    def _w(self, reg, val, addr=None):
        self.bus.write_byte_data(addr or self.addr, reg, val)
        time.sleep(0.002)

    def _init_mag(self):
        if self._r(AK_WIA, AK_ADDR) != 0x48:
            raise RuntimeError("AK8963 응답 없음 (bypass 설정 실패 또는 MPU6500 보드)")
        self._w(AK_CNTL1, 0x00, AK_ADDR)
        self._w(AK_CNTL1, 0x0F, AK_ADDR)  # Fuse ROM 접근
        asa = self.bus.read_i2c_block_data(AK_ADDR, AK_ASAX, 3)
        self.mag_adj = [(a - 128) * 0.5 / 128 + 1 for a in asa]
        self._w(AK_CNTL1, 0x00, AK_ADDR)
        self._w(AK_CNTL1, 0x16, AK_ADDR)  # 16bit, 연속측정 100Hz

    # ---- public -----------------------------------------------------------
    def read_raw(self):
        d = bytes(self.bus.read_i2c_block_data(self.addr, ACCEL_XOUT_H, 14))
        ax, ay, az, _t, gx, gy, gz = struct.unpack(">7h", d)
        accel = (ax / ACCEL_LSB, ay / ACCEL_LSB, az / ACCEL_LSB)
        gyro = (gx / GYRO_LSB, gy / GYRO_LSB, gz / GYRO_LSB)

        if self._r(AK_ST1, AK_ADDR) & 0x01:  # 새 데이터 있음
            m = bytes(self.bus.read_i2c_block_data(AK_ADDR, AK_HXL, 7))  # ST2 까지 읽어야 다음 측정 진행
            if not m[6] & 0x08:  # 자기 포화(overflow) 샘플은 버림
                mx, my, mz = struct.unpack("<3h", m[:6])
                mx, my, mz = (v * adj * MAG_UT_PER_LSB for v, adj in zip((mx, my, mz), self.mag_adj))
                self._last_mag = (my, mx, -mz)  # AK8963 축 -> 가속도계 축 정렬
        return accel, gyro, self._last_mag

    def read(self):
        accel, gyro, mag = self.read_raw()
        gyro = tuple(g - b for g, b in zip(gyro, self.gyro_bias))
        off, sc = self.mag_cal["offset"], self.mag_cal["scale"]
        mag = tuple((m - o) * s for m, o, s in zip(mag, off, sc))
        return accel, gyro, mag

    def calibrate_gyro(self, seconds=2.0):
        """부팅 시 기기를 가만히 둔 상태에서 자이로 영점 측정."""
        n, acc = 0, [0.0, 0.0, 0.0]
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            _, g, _ = self.read_raw()
            acc = [a + v for a, v in zip(acc, g)]
            n += 1
            time.sleep(0.01)
        self.gyro_bias = [a / n for a in acc]

    def close(self):
        self.bus.close()
