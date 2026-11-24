"""IMU 신호처리: 기울기 보상 방위각, 자이로+지자기 상보필터, 걸음 검출.

좌표계: 가속도계 축 기준 x=기기 전방, y=왼쪽, z=위 (평평하게 두면 accel=(0,0,+1g)).
방위각: 북=0°, 시계방향 증가 (동=90°).
"""
import math


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def tilt_heading(accel, mag):
    """중력(위쪽)과 자기장 벡터로 동/북 벡터를 만들어 기기 x축의 방위각을 구한다. 기울어져도 동작.
    자기장이 0이거나 중력과 평행하면 None."""
    an = math.sqrt(sum(v * v for v in accel))
    if an < 0.3:  # 자유낙하/큰 충격 중엔 중력 방향을 믿을 수 없음
        return None
    up = tuple(v / an for v in accel)
    east = _cross(mag, up)
    if math.sqrt(sum(v * v for v in east)) < 1e-6:
        return None
    north = _cross(up, east)
    return math.degrees(math.atan2(east[0], north[0])) % 360


def ang_diff(a, b):
    """a-b 를 -180~180 으로."""
    return (a - b + 180) % 360 - 180


class HeadingFilter:
    """자이로 적분(빠르고 부드러움) + 지자기(드리프트 없음) 상보필터."""

    def __init__(self, alpha=0.98):
        self.alpha = alpha
        self.heading = None

    def update(self, gyro_z_dps, mag_heading, dt):
        if self.heading is None:
            self.heading = mag_heading
            return self.heading
        pred = (self.heading - gyro_z_dps * dt) % 360  # z 위쪽 기준 반시계(+) 회전 = 방위각 감소
        if mag_heading is None:
            self.heading = pred
        else:
            self.heading = (pred + (1 - self.alpha) * ang_diff(mag_heading, pred)) % 360
        return self.heading


class StepDetector:
    """가속도 크기(g)의 피크 검출. 저역통과 후 상한 임계를 넘었다가 하한 아래로 내려오면 1걸음."""

    def __init__(self, high=1.12, low=1.03, min_interval=0.25, lpf=0.5):
        self.high, self.low, self.min_interval, self.lpf = high, low, min_interval, lpf
        self.filtered = 1.0
        self.armed = False
        self.last_step = -1e9

    def update(self, accel_norm_g, t):
        self.filtered += self.lpf * (accel_norm_g - self.filtered)
        if not self.armed and self.filtered > self.high:
            self.armed = True
        elif self.armed and self.filtered < self.low:
            self.armed = False
            if t - self.last_step >= self.min_interval:
                self.last_step = t
                return True
        return False
