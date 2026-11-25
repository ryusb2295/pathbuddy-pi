"""시뮬레이션 하드웨어. `python -m device.main --sim` 으로 라즈베리파이 없이 PC에서 전체 흐름을 돌려본다."""
import math
import os
import time
from pathlib import Path

from device import config


class SimIMU:
    """안내를 보고 움직이는 사용자를 흉내낸다.
    안내가 오면 0.5초에 한 걸음씩 걷고, 화살표가 옆을 가리키는 동안은 그쪽으로 초당 60도씩 돈다.
    처음 바라보는 방향은 PB_SIM_HEADING(도, 기본 0=북쪽)으로 정한다."""

    TURN_DPS = 60.0
    STEP_SEC = 0.5

    def __init__(self):
        self.heading = float(os.getenv("PB_SIM_HEADING", "0"))
        self.rate = 0.0
        self.walking = False
        self.walk_t = 0.0
        self.last = time.monotonic()

    def on_command(self, cmd):
        self.rate = {"LEFT": -self.TURN_DPS, "RIGHT": self.TURN_DPS, "UTURN": self.TURN_DPS}.get(cmd, 0.0)
        self.walking = cmd not in ("WAIT", "ARRIVED")

    def on_target(self, angle):
        """화살표가 왼쪽(+)을 가리키면 왼쪽으로, 오른쪽(-)이면 오른쪽으로 돌면서 걷는다."""
        self.rate = -self.TURN_DPS if angle > 12 else self.TURN_DPS if angle < -12 else 0.0
        self.walking = True

    def read(self):
        now = time.monotonic()
        dt, self.last = now - self.last, now
        self.heading += self.rate * dt
        if self.walking:
            self.walk_t += dt
        stepping = self.walking and (self.walk_t % self.STEP_SEC) / self.STEP_SEC < 0.1
        az = 1.35 if stepping else 1.0
        # 기기가 자기편각을 더해서 진북 방위로 바꾸므로, 센서에는 자북 기준 각도로 넣어 줌
        yaw = math.radians(self.heading - config.DECLINATION)
        # 북쪽 수평성분 25uT, 아래쪽 성분 40uT 인 지구자기장을 센서 좌표(x=전방, y=왼쪽, z=위)로
        mag = (25 * math.cos(yaw), 25 * math.sin(yaw), -40.0)
        return (0.0, 0.0, az), (0.0, 0.0, -self.rate), mag  # z 위쪽 기준이라 시계방향 회전은 gz 음수

    def calibrate_gyro(self, seconds=0):
        pass

    def close(self):
        pass


class SimLCD:
    def __init__(self, width, height):
        self.width, self.height = width, height
        self.path = Path(os.getenv("PB_SIM_LCD", "out/lcd.png"))
        self.path.parent.mkdir(exist_ok=True)

    def show(self, img):
        tmp = self.path.with_suffix(".tmp.png")
        img.save(tmp)
        try:
            os.replace(tmp, self.path)  # 다른 프로그램이 읽는 중에 반쯤 쓴 파일을 보지 않도록
        except PermissionError:
            pass  # 윈도우에서 다른 프로그램이 파일을 열고 있으면 교체가 막힘 -> 이번 프레임만 건너뜀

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
