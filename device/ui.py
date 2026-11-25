"""LCD 화면 렌더링 (PIL). 상태 -> 240x320 이미지.

PIL 도형은 테두리가 계단처럼 보여서 2배 크기로 그린 뒤 줄여서(안티에일리어싱) 내보낸다.
"""
import math
import sys

from PIL import Image, ImageDraw, ImageFont

from device.nav import angle_to_command

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",  # sudo apt install fonts-nanum
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    "C:/Windows/Fonts/malgunbd.ttf",  # PC 시뮬레이션용
]

SS = 2  # 슈퍼샘플링 배율

BG = (11, 15, 20)
PANEL = (24, 30, 39)
TEXT = (236, 240, 244)
MUTED = (128, 139, 153)
GREEN = (52, 211, 153)
BLUE = (96, 165, 250)
AMBER = (251, 191, 36)
RED = (248, 113, 113)
GRAY = (148, 163, 184)

# 명령 -> (화면 문구, 색, 아이콘)
STYLES = {
    "WAIT": ("대기 중", GRAY, "wait"),
    "STRAIGHT": ("직진", GREEN, "straight"),
    "LEFT": ("좌회전", BLUE, "left"),
    "RIGHT": ("우회전", BLUE, "right"),
    "UTURN": ("뒤돌기", AMBER, "uturn"),
    "OFF_ROUTE": ("경로 이탈", RED, "warn"),
    "ON_ROUTE": ("경로 복귀", GREEN, "straight"),
    "ARRIVED": ("도착", GREEN, "check"),
}


def _font(size):
    for path in FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size * SS)
        except OSError:
            pass
    print("한글 폰트 없음 - 기본 폰트 사용 (sudo apt install fonts-nanum)", file=sys.stderr)
    return ImageFont.load_default(size * SS)


def _mix(c, bg, a):
    """색 c 를 배경 bg 위에 투명도 a 로 얹은 색."""
    return tuple(round(bg[i] + (c[i] - bg[i]) * a) for i in range(3))


def _arc(cx, cy, r, a0, a1, n=24):
    """중심 (cx, cy), 반지름 r 인 원호 위 점들. 각도는 화면 기준(0=오른쪽, 시계방향)."""
    return [(cx + r * math.cos(math.radians(a0 + (a1 - a0) * i / n)),
             cy + r * math.sin(math.radians(a0 + (a1 - a0) * i / n))) for i in range(n + 1)]


class Screen:
    def __init__(self, width=240, height=320):
        self.w, self.h = width, height
        self.f_label = _font(30)
        self.f_value = _font(20)
        self.f_small = _font(12)

    # ---- 2배 캔버스에 그리는 도우미 (좌표는 1배 기준으로 받음) -----------------
    def _stroke(self, d, pts, color, width):
        """끝과 꺾이는 곳이 둥근 굵은 선."""
        pts = [(x * SS, y * SS) for x, y in pts]
        r = width * SS / 2
        if len(pts) > 1:
            d.line(pts, fill=color, width=round(width * SS))
        for x, y in pts:
            d.ellipse((x - r, y - r, x + r, y + r), fill=color)

    def _poly(self, d, pts, color):
        d.polygon([(x * SS, y * SS) for x, y in pts], fill=color)

    def _icon(self, d, kind, cx, cy, c):
        W = 14
        if kind == "straight":
            self._stroke(d, [(cx, cy + 42), (cx, cy - 18)], c, W)
            self._poly(d, [(cx, cy - 50), (cx - 30, cy - 14), (cx + 30, cy - 14)], c)
        elif kind in ("right", "left"):
            s = 1 if kind == "right" else -1
            path = [(cx - 16 * s, cy + 44), (cx - 16 * s, cy + 4)]
            # 위로 올라가다 오른쪽(왼쪽)으로 꺾이는 곡선
            path += [(cx + (x + 10) * s, cy + 4 + y) for x, y in _arc(0, 0, 26, 180, 270)]
            path.append((cx + 18 * s, cy - 22))
            self._stroke(d, path, c, W)
            self._poly(d, [(cx + 48 * s, cy - 22), (cx + 16 * s, cy - 52), (cx + 16 * s, cy + 8)], c)
        elif kind == "uturn":
            path = [(cx + 20, cy + 44), (cx + 20, cy - 8)] + _arc(cx, cy - 8, 20, 0, -180) + [(cx - 20, cy + 6)]
            self._stroke(d, path, c, W)
            self._poly(d, [(cx - 20, cy + 40), (cx - 48, cy + 8), (cx + 8, cy + 8)], c)
        elif kind == "warn":
            tri = [(cx, cy - 46), (cx + 50, cy + 38), (cx - 50, cy + 38)]
            self._stroke(d, tri + [tri[0]], c, 14)
            self._poly(d, tri, c)
            self._stroke(d, [(cx, cy - 14), (cx, cy + 10)], BG, 10)
            self._stroke(d, [(cx, cy + 25)], BG, 11)
        elif kind == "check":
            self._stroke(d, [(cx - 34, cy + 2), (cx - 10, cy + 26), (cx + 36, cy - 24)], c, 15)
        else:  # wait: 점 세 개
            for dx in (-26, 0, 26):
                self._stroke(d, [(cx + dx, cy)], c, 14)

    @staticmethod
    def _target_style(angle):
        kind = angle_to_command(angle)
        label = {"STRAIGHT": "직진", "LEFT": f"왼쪽 {-angle:.0f}°", "RIGHT": f"오른쪽 {angle:.0f}°", "UTURN": "뒤로 돌기"}[kind]
        return label, STYLES[kind][1], "target"

    def _target_arrow(self, d, angle, cx, cy, c):
        """목표 쪽으로 돌린 화살표. angle 이 + 면 시계방향(오른쪽)으로 돌림."""
        t = math.radians(angle)
        rot = lambda x, y: (cx + x * math.cos(t) - y * math.sin(t), cy + x * math.sin(t) + y * math.cos(t))
        self._stroke(d, [rot(0, 42), rot(0, -18)], c, 14)
        self._poly(d, [rot(0, -50), rot(-30, -14), rot(30, -14)], c)

    def render(self, cmd, heading, steps, connected, rtt_ms=None, remaining=None, target=None):
        """cmd: WAIT | ARROW | OFF_ROUTE | ON_ROUTE | ARRIVED. target: ARROW 일 때 화살표 각도(+ 오른쪽)."""
        img = Image.new("RGB", (self.w * SS, self.h * SS), BG)
        d = ImageDraw.Draw(img)
        if cmd == "ARROW" and target is not None:
            label, color, icon = self._target_style(target)
        else:
            label, color, icon = STYLES.get(cmd, (cmd, TEXT, "wait"))
        cx = self.w / 2

        # 상단 상태줄: 서버 연결, 응답 시간
        self._stroke(d, [(16, 16)], GREEN if connected else RED, 8)
        d.text((26 * SS, 16 * SS), "연결됨" if connected else "연결 끊김", font=self.f_small, fill=MUTED, anchor="lm")
        if connected and rtt_ms is not None:
            d.text(((self.w - 14) * SS, 16 * SS), f"{rtt_ms} ms", font=self.f_small, fill=MUTED, anchor="rm")

        # 가운데 아이콘: 은은한 원 배경 위에
        cy, r = 128, 80
        box = ((cx - r) * SS, (cy - r) * SS, (cx + r) * SS, (cy + r) * SS)
        d.ellipse(box, fill=_mix(color, BG, 0.13), outline=_mix(color, BG, 0.35), width=2 * SS)
        if icon == "target":
            self._target_arrow(d, target, cx, cy, color)
        else:
            self._icon(d, icon, cx, cy, color)

        d.text((cx * SS, 232 * SS), label, font=self.f_label, fill=color, anchor="mm")

        # 하단 정보 패널: 길안내 중이면 남은 거리, 아니면 걸음 수
        d.rounded_rectangle((12 * SS, 262 * SS, (self.w - 12) * SS, 310 * SS), radius=12 * SS, fill=PANEL)
        left = ("남은 거리", f"{remaining} m") if remaining is not None else ("걸음", f"{steps}")
        for x, (name, value) in ((26, left), (cx + 14, ("방위", f"{heading:.0f}°"))):
            d.text((x * SS, 276 * SS), name, font=self.f_small, fill=MUTED, anchor="lm")
            d.text((x * SS, 295 * SS), value, font=self.f_value, fill=TEXT, anchor="lm")
        d.line((cx * SS, 272 * SS, cx * SS, 300 * SS), fill=_mix(MUTED, PANEL, 0.4), width=SS)

        return img.resize((self.w, self.h), Image.LANCZOS)
