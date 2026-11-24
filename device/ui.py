"""LCD 화면 렌더링 (PIL). 상태 -> 240x320 이미지."""
import math
import sys

from PIL import Image, ImageDraw, ImageFont

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",  # sudo apt install fonts-nanum
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    "C:/Windows/Fonts/malgunbd.ttf",  # PC 시뮬레이션용
]

LABELS = {
    "WAIT": ("대기 중", (150, 150, 150)),
    "STRAIGHT": ("직진", (60, 220, 90)),
    "LEFT": ("좌회전", (70, 160, 255)),
    "RIGHT": ("우회전", (70, 160, 255)),
    "UTURN": ("뒤돌기", (255, 200, 40)),
    "OFF_ROUTE": ("경로 이탈!", (255, 60, 60)),
    "ON_ROUTE": ("경로 복귀", (60, 220, 90)),
    "ARRIVED": ("도착", (60, 220, 90)),
}
ARROW_ANGLE = {"STRAIGHT": 0, "ON_ROUTE": 0, "RIGHT": 90, "UTURN": 180, "LEFT": 270}
# 위쪽을 가리키는 화살표 (중심 기준 좌표)
ARROW = [(0, -80), (60, -10), (22, -10), (22, 70), (-22, 70), (-22, -10), (-60, -10)]


def _font(size):
    for path in FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass
    print("한글 폰트 없음 - 기본 폰트 사용 (sudo apt install fonts-nanum)", file=sys.stderr)
    return ImageFont.load_default(size)


class Screen:
    def __init__(self, width=240, height=320):
        self.w, self.h = width, height
        self.f_big, self.f_small, self.f_huge = _font(34), _font(18), _font(110)

    def render(self, cmd, heading, steps, connected, rtt_ms=None):
        img = Image.new("RGB", (self.w, self.h), "black")
        d = ImageDraw.Draw(img)
        label, color = LABELS.get(cmd, (cmd, (255, 255, 255)))

        # 상단바: 연결 상태
        d.ellipse((10, 12, 22, 24), fill=(60, 220, 90) if connected else (255, 60, 60))
        d.text((30, 8), "서버 연결" if connected else "연결 끊김", font=self.f_small, fill="white")
        if connected and rtt_ms is not None:
            d.text((self.w - 10, 8), f"{rtt_ms}ms", font=self.f_small, fill=(150, 150, 150), anchor="ra")

        cx, cy = self.w // 2, 145
        if cmd in ARROW_ANGLE:
            a = math.radians(ARROW_ANGLE[cmd])
            pts = [(cx + x * math.cos(a) - y * math.sin(a), cy + x * math.sin(a) + y * math.cos(a)) for x, y in ARROW]
            d.polygon(pts, fill=color)
        elif cmd == "OFF_ROUTE":
            d.ellipse((cx - 75, cy - 75, cx + 75, cy + 75), outline=color, width=10)
            d.text((cx, cy), "!", font=self.f_huge, fill=color, anchor="mm")
        elif cmd == "ARRIVED":
            d.line([(cx - 55, cy), (cx - 15, cy + 40), (cx + 60, cy - 45)], fill=color, width=16, joint="curve")

        d.text((cx, 255), label, font=self.f_big, fill=color, anchor="mm")
        d.text((cx, 300), f"방위 {heading:3.0f}°  |  {steps}걸음", font=self.f_small, fill=(180, 180, 180), anchor="mm")
        return img
