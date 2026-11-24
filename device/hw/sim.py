"""시뮬레이션 하드웨어. `python -m device.main --sim` 으로 라즈베리파이 없이 PC에서 전체 흐름을 돌려본다."""
import math
import time
from pathlib import Path


class SimIMU:
    """제자리에서 천천히 회전하며 0.5초마다 한 걸음 걷는 사용자를 흉내낸다."""

    YAW_DPS = 10.0

    def __init__(self):
        self.t0 = time.monotonic()

    def read(self):
        t = time.monotonic() - self.t0
        yaw = math.radians(t * self.YAW_DPS)  # 시계방향(북->동) 회전
        step_phase = (t % 0.5) / 0.5
        az = 1.0 + (0.35 if step_phase < 0.1 else 0.0)
        # 북쪽 수평성분 25uT, 아래쪽 성분 40uT 인 지구자기장을 센서 좌표(x=전방, y=왼쪽, z=위)로
        mag = (25 * math.cos(yaw), 25 * math.sin(yaw), -40.0)
        return (0.0, 0.0, az), (0.0, 0.0, -self.YAW_DPS), mag

    def calibrate_gyro(self, seconds=0):
        pass

    def close(self):
        pass


class SimLCD:
    def __init__(self, width, height, path="out/lcd.png"):
        self.width, self.height = width, height
        self.path = Path(path)
        self.path.parent.mkdir(exist_ok=True)

    def show(self, img):
        img.save(self.path)

    def close(self):
        pass


class SimPWM:
    """gpiozero.PWMOutputDevice 와 같은 value/frequency 인터페이스."""

    def __init__(self, name):
        self.name, self.frequency, self._value = name, 0, 0.0

    @property
    def value(self):
        return self._value

    @value.setter
    def value(self, v):
        if v != self._value:
            print(f"  [{self.name}] {'ON ' if v else 'off'}" + (f" {self.frequency}Hz" if v and self.name == "buzzer" else ""))
        self._value = v

    def close(self):
        pass
