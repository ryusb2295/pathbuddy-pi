"""README 에 넣는 LCD 화면 모음 그림(docs/lcd_screens.png) 생성.

    python scripts/render_screens.py
"""
from pathlib import Path

from figures import screens_sheet

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from device.ui import Screen  # noqa: E402

CASES = [  # (명령, 목표 각도, 남은 거리, 아래 설명). 방향은 앱이 보낸 TARGET 각도로 화살표를 돌려서 보여 줌
    ("TARGET", 0, 42, "직진 (30도 이내): 짧은 진동 1번"),
    ("TARGET", 60, 18, "왼쪽 60도: 짧은 진동 2번"),
    ("TARGET", -90, 18, "오른쪽 90도: 긴 진동 1번"),
    ("TARGET", 175, 30, "뒤로 돌기: 진동, 삐 소리 3번"),
    ("OFF_ROUTE", None, 25, "경로 이탈: 복귀까지 경고 반복"),
    ("ON_ROUTE", None, 21, "경로 복귀: 높은 음 2번"),
    ("ARRIVED", None, None, "도착: 도, 미, 솔"),
    ("WAIT", None, None, "대기: 길안내 전"),
]

if __name__ == "__main__":
    s = Screen()
    out = Path(__file__).resolve().parent.parent / "docs" / "lcd_screens.png"
    screens = [s.render(cmd, 87, 128, True, 24, dist, angle) for cmd, angle, dist, _ in CASES]
    screens_sheet(screens, [c for *_, c in CASES]).save(out)
    print("저장:", out)
