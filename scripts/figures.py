"""README 용 그림 그리기 (demo.py, render_screens.py 에서 같이 씀). 2배로 그린 뒤 줄여서 테두리를 매끄럽게 한다."""
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

SS = 2
PAGE = (244, 246, 249)
CARD = (255, 255, 255)
LINE = (226, 230, 236)
INK = (31, 41, 55)
SUB = (107, 114, 128)
ROUTE = (209, 215, 224)
BLUE = (59, 130, 246)
GREEN = (16, 185, 129)
RED = (239, 68, 68)
BEZEL = (28, 32, 38)

_FONTS = ["/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf", "C:/Windows/Fonts/malgunbd.ttf"]
_FONT_PATH = next((f for f in _FONTS if Path(f).exists()), None)


def font(size):
    return ImageFont.truetype(_FONT_PATH, size * SS) if _FONT_PATH else ImageFont.load_default(size * SS)


def _s(v):
    return tuple(round(x * SS) for x in v)


def shadow_card(base, box, radius, fill, blur=10, offset=4, alpha=40):
    """살짝 그림자가 있는 둥근 카드."""
    x0, y0, x1, y1 = _s(box)
    sh = Image.new("L", base.size, 0)
    ImageDraw.Draw(sh).rounded_rectangle((x0, y0 + offset * SS, x1, y1 + offset * SS), radius * SS, fill=alpha)
    sh = sh.filter(ImageFilter.GaussianBlur(blur * SS))
    base.paste((0, 0, 0), mask=sh)
    ImageDraw.Draw(base).rounded_rectangle((x0, y0, x1, y1), radius * SS, fill=fill)


def device_frame(base, lcd, x, y):
    """LCD 화면을 기기 테두리 안에 넣어 base 의 (x, y) 에 붙임. 테두리 크기 268x356."""
    shadow_card(base, (x, y, x + 268, y + 356), 26, BEZEL, blur=12, offset=6, alpha=70)
    d = ImageDraw.Draw(base)
    d.rounded_rectangle(_s((x + 6, y + 6, x + 262, y + 350)), 21 * SS, outline=(48, 54, 63), width=SS)
    base.paste(lcd.resize((240 * SS, 320 * SS), Image.LANCZOS), _s((x + 14, y + 18)))


def map_card(base, box, route, trail, pos, heading, title):
    """경로 지도 카드: 계획 경로(회색), 걸어온 자취(파랑), 현재 위치와 바라보는 방향."""
    shadow_card(base, box, 18, CARD)
    d = ImageDraw.Draw(base, "RGBA")
    x0, y0, x1, y1 = box
    d.text(_s((x0 + 20, y0 + 22)), title, font=font(15), fill=INK, anchor="lm")
    d.text(_s((x0 + 20, y0 + 42)), "출발점 기준 PDR 위치, 위쪽이 북쪽", font=font(11), fill=SUB, anchor="lm")

    # 축척은 경로 기준으로 고정 (매 프레임 바뀌면 화면이 흔들림)
    xs, ys = [p[0] for p in route], [p[1] for p in route]
    pad, top = 34, 64
    w, h = x1 - x0 - 2 * pad, y1 - y0 - top - pad
    span = max(max(xs) - min(xs), max(ys) - min(ys)) + 4
    k = min(w, h) / span
    ox = x0 + pad + (w - (max(xs) - min(xs)) * k) / 2
    oy = y0 + top + h - (h - (max(ys) - min(ys)) * k) / 2

    def px(p):
        return (ox + (p[0] - min(xs)) * k) * SS, (oy - (p[1] - min(ys)) * k) * SS

    def dot(p, r, fill, outline=None, width=0):
        cx, cy = px(p)
        d.ellipse((cx - r * SS, cy - r * SS, cx + r * SS, cy + r * SS), fill=fill, outline=outline, width=width * SS)

    def poly(pts, color, width):
        pts = [px(p) for p in pts]
        d.line(pts, fill=color, width=width * SS, joint="curve")
        for cx, cy in (pts[0], pts[-1]):
            r = width * SS / 2
            d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=color)

    poly(route, ROUTE, 14)
    for p in route[1:-1]:
        dot(p, 3, CARD)
    if len(trail) > 1:
        poly(trail, BLUE, 5)
    dot(route[0], 9, CARD, GREEN, 4)
    dot(route[-1], 9, RED)
    dot(route[-1], 3.5, CARD)
    for p, text, color in ((route[0], "출발", GREEN), (route[-1], "도착", RED)):
        cx, cy = px(p)
        d.text((cx, cy + 22 * SS), text, font=font(11), fill=color, anchor="mm")

    if pos is not None:
        cx, cy = px(pos)
        if heading is not None:  # 바라보는 방향 부채꼴
            r = 34 * SS
            d.pieslice((cx - r, cy - r, cx + r, cy + r), heading - 90 - 28, heading - 90 + 28, fill=BLUE + (55,))
        dot(pos, 9, CARD)
        dot(pos, 6.5, BLUE)


def compose(lcd, route, trail, pos, heading, caption, sub):
    """데모 GIF 한 프레임: 왼쪽 기기 화면, 오른쪽 경로 지도, 위쪽 제목."""
    W, H = 720, 440
    base = Image.new("RGB", (W * SS, H * SS), PAGE)
    d = ImageDraw.Draw(base)
    d.text(_s((32, 34)), caption, font=font(19), fill=INK, anchor="lm")
    d.text(_s((W - 32, 34)), sub, font=font(13), fill=SUB, anchor="rm")
    device_frame(base, lcd, 32, 62)
    map_card(base, (324, 62, W - 32, 418), route, trail, pos, heading, "실내 경로")
    return base.resize((W, H), Image.LANCZOS)


def screens_sheet(screens, captions):
    """LCD 화면 모음 (README 알림 패턴 표 위에 들어가는 그림)."""
    cols, cw, ch = 4, 300, 420
    rows = math.ceil(len(screens) / cols)
    W, H = cols * cw + 40, rows * ch + 30
    base = Image.new("RGB", (W * SS, H * SS), PAGE)
    d = ImageDraw.Draw(base)
    for i, (lcd, cap) in enumerate(zip(screens, captions)):
        x, y = 20 + (i % cols) * cw + (cw - 268) / 2, 20 + (i // cols) * ch
        device_frame(base, lcd, x, y)
        d.text(_s((x + 134, y + 380)), cap, font=font(14), fill=SUB, anchor="mm")
    return base.resize((W, H), Image.LANCZOS)
