"""PDR(보행자 추측항법): 걸음 수 + 방위각 -> 시작점 기준 상대 위치(m). x=동쪽, y=북쪽."""
import math


class PDR:
    def __init__(self, step_length=0.7):
        self.step_length = step_length
        self.reset()

    def reset(self, x=0.0, y=0.0):
        self.x, self.y = x, y
        self.steps = 0
        self.last_count = None

    def on_step(self, count, heading_deg):
        """워치가 보낸 누적 걸음 수를 반영. 중간 메시지가 빠져도 차이만큼 한꺼번에 이동한다.
        초기화 직후나 워치 재부팅(카운터가 줄어듦)이면 그 값을 기준으로만 잡고 움직이지 않는다."""
        if self.last_count is None or count < self.last_count:
            self.last_count = count
            return self.x, self.y
        n = count - self.last_count
        self.last_count = count
        rad = math.radians(heading_deg)
        self.x += n * self.step_length * math.sin(rad)
        self.y += n * self.step_length * math.cos(rad)
        self.steps += n
        return self.x, self.y
