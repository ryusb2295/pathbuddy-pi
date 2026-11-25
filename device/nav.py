"""서버 명령 -> 워치 화면 상태와 화살표 각도. 각도는 + 가 오른쪽."""
from common.protocol import ALERT_OFF, ALERT_ON, FIXED_ANGLES, split_fields, wrap180


def angle_to_command(angle):
    """화살표 각도 -> 직진/왼쪽/오른쪽/뒤. 앱이 30도 넘게 꺾일 때 회전으로 보는 기준과 맞춤."""
    if abs(angle) <= 30:
        return "STRAIGHT"
    if abs(angle) >= 150:
        return "UTURN"
    return "RIGHT" if angle > 0 else "LEFT"


class WatchNav:
    def __init__(self):
        self.mode = "WAIT"       # WAIT | FIXED | ROUTE | REL | ARRIVED
        self.fixed = 0.0         # FIXED: 고정 각도
        self.route = 0.0         # ROUTE: 경로 절대 방위
        self.rel = 0.0           # REL: 받은 순간의 상대 각도
        self.ref = 0.0           # REL: 받은 순간의 내 방위각
        self.alert = False       # 경로 이탈 경고 중
        self.remaining = None    # 남은 거리(m)

    def apply(self, line, heading):
        """명령 한 줄 적용. 알림을 울려야 하면 그 이름(OFF_ROUTE, ON_ROUTE, ARRIVED, WAIT)을 돌려줌."""
        head, _ = split_fields(line)
        key = head.upper()
        kind, _, value = key.partition(":")
        if key in ALERT_ON:
            self.alert = True
            return "OFF_ROUTE"
        if key in ALERT_OFF:
            if self.alert:
                self.alert = False
                return "ON_ROUTE"
            return None
        if key == "ARRIVED":
            self.mode, self.alert, self.remaining = "ARRIVED", False, None
            return "ARRIVED"
        if key in ("NAV_STOP", "WAIT"):
            self.mode, self.alert, self.remaining = "WAIT", False, None
            return "WAIT"
        if key in FIXED_ANGLES:
            self.mode, self.fixed = "FIXED", FIXED_ANGLES[key]
            return None
        try:
            v = float(value)
        except ValueError:
            return None
        if kind in ("ROUTE", "BEARING"):
            self.mode, self.route = "ROUTE", v % 360
        elif kind == "REL":
            self.mode, self.rel, self.ref = "REL", v, heading
        elif kind == "TARGET":  # 5월 앱 형식은 + 가 왼쪽이라 부호를 뒤집음
            self.mode, self.rel, self.ref = "REL", -v, heading
        elif kind == "ARROW":
            self.mode, self.fixed = "FIXED", v
        elif kind == "DIST":
            self.remaining = max(0, round(v))
        return None

    def angle(self, heading):
        """지금 화살표가 가리킬 각도. 안내 중이 아니면 None."""
        if self.mode == "FIXED":
            return wrap180(self.fixed)
        if self.mode == "ROUTE":
            return wrap180(self.route - heading)  # 손목을 돌리면 화살표가 바로 따라 돎
        if self.mode == "REL":
            return wrap180(self.rel - wrap180(heading - self.ref))
        return None

    def view(self):
        if self.alert:
            return "OFF_ROUTE"
        if self.mode in ("WAIT", "ARRIVED"):
            return self.mode
        return "ARROW"
