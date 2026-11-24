"""PDR(보행자 추측항법): 걸음 수 + 방위각 -> 시작점 기준 상대 위치(m). x=동쪽, y=북쪽."""
import math


class PDR:
    def __init__(self, step_length=0.7):
        self.step_length = step_length
        self.reset()

    def reset(self, x=0.0, y=0.0):
        self.x, self.y = x, y
        self.steps = 0
        self._last_count = None

    def on_step(self, count, heading_deg):
        # 누적값을 받으므로 중간 메시지가 유실돼도 걸음 수는 맞는다. 디바이스 재부팅(카운터 리셋)이면 1걸음으로 처리.
        n = 1 if self._last_count is None or count <= self._last_count else count - self._last_count
        self._last_count = count
        rad = math.radians(heading_deg)
        self.x += n * self.step_length * math.sin(rad)
        self.y += n * self.step_length * math.cos(rad)
        self.steps += n
        return self.x, self.y
