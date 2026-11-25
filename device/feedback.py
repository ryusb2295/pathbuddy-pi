"""진동모터 + 수동부저 알림 패턴. 새 명령이 오면 이전 패턴은 즉시 끊고 바꾼다."""
import asyncio

# (부저 Hz 또는 0, 모터 세기 0~1, 지속초)
PATTERNS = {
    "STRAIGHT":  ([(0, 1.0, 0.15)], False),
    "LEFT":      ([(0, 1.0, 0.15), (0, 0, 0.12), (0, 1.0, 0.15)], False),       # 짧게 2번
    "RIGHT":     ([(0, 1.0, 0.5)], False),                                      # 길게 1번
    "UTURN":     ([(660, 1.0, 0.12), (0, 0, 0.1)] * 3, False),
    "OFF_ROUTE": ([(2000, 1.0, 0.5), (0, 0, 0.3)], True),                       # 복귀할 때까지 반복 (원래 졸작: 0.5초 켜고 0.3초 끔, 2kHz)
    "ON_ROUTE":  ([(1320, 0, 0.08), (1760, 0, 0.12)], False),
    "ARRIVED":   ([(523, 0.6, 0.15), (659, 0.6, 0.15), (784, 0.6, 0.3)], False),  # 도-미-솔
}


class Feedback:
    def __init__(self, buzzer, motor):
        self.buzzer, self.motor = buzzer, motor
        self._task = None

    def play(self, cmd):
        if self._task:
            self._task.cancel()
        self._off()
        if cmd in PATTERNS:
            self._task = asyncio.create_task(self._run(*PATTERNS[cmd]))

    async def _run(self, steps, repeat):
        try:
            while True:
                for hz, power, dur in steps:
                    if hz:
                        self.buzzer.frequency = hz
                        self.buzzer.value = 0.5  # 수동부저는 50% 듀티 구형파일 때 가장 크다
                    else:
                        self.buzzer.value = 0
                    self.motor.value = power
                    await asyncio.sleep(dur)
                if not repeat:
                    break
        finally:
            self._off()

    def _off(self):
        self.buzzer.value = 0
        self.motor.value = 0
