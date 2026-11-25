"""실내 길안내 데모: 서버와 시뮬레이션 워치를 띄우고 경로를 따라 걷게 한 뒤 LCD 화면과 이동 경로를 GIF 로 저장한다.

이 스크립트가 앱 역할을 한다. 앱의 실내 워치 안내와 같은 규칙으로 서버 PDR 위치를 읽고,
다음 노드의 절대 방위를 ROUTE 로 보낸다. 화살표 회전은 시뮬레이션 워치가 자기 방위각으로 한다.

    python scripts/demo.py                    # docs/demo.gif 생성
    python scripts/demo.py --heading 120      # 처음에 엉뚱한 방향을 보고 시작

실행 중인 서버와 겹치지 않게 HTTP 8200, TCP 9200 포트를 따로 쓴다.
"""
import argparse
import json
import math
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from PIL import Image

from figures import compose

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from device.nav import angle_to_command  # noqa: E402
from common.protocol import wrap180  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
HTTP, TCP = 8200, 9200
LABEL = {"WAIT": "대기", "STRAIGHT": "직진", "LEFT": "왼쪽으로", "RIGHT": "오른쪽으로", "UTURN": "뒤로 돌기",
         "OFF_ROUTE": "경로 이탈", "ON_ROUTE": "경로 복귀", "ARRIVED": "도착"}
# 짧은 복도가 이어진 경로 (출발점 기준 m, x=동쪽 y=북쪽)
ROUTE = [[0, 0], [0, 8], [10, 8], [10, 16], [18, 16]]


class AppNavigator:
    """앱의 실내 워치 안내 루프를 파이썬으로 옮긴 것 (indoor_map_screen.dart 의 _watchTick 과 같은 규칙).
    위치는 서버 PDR, 방향은 다음 노드의 절대 방위(ROUTE)로 보내고 화살표 회전은 워치가 자기 MPU로 한다."""

    def __init__(self, route, arrive_m=2.0, off_m=5.0, back_m=3.0):
        self.route = route
        self.seg, self.off = 1, False                  # 지금 향하는 노드 번호, 이탈 경고 중인지
        self.arrive_m, self.off_m, self.back_m = arrive_m, off_m, back_m
        self.last_bearing = self.last_dist = None

    def update(self, pos):
        out, r = [], self.route
        while self.seg < len(r) - 1 and math.dist(pos, r[self.seg]) < 2.5:  # 노드 근처면 다음 노드로
            self.seg += 1
        remaining = math.dist(pos, r[self.seg]) + sum(math.dist(a, b) for a, b in zip(r[self.seg:], r[self.seg + 1:]))
        if self.seg == len(r) - 1 and math.dist(pos, r[-1]) < self.arrive_m:
            return ["ARRIVED"]
        off_d = seg_dist(pos, r[self.seg - 1], r[self.seg])
        if not self.off and off_d > self.off_m:
            self.off = True
            out.append("OFF_ROUTE")
        elif self.off and off_d < self.back_m:
            self.off = False
            out.append("NORMAL")
        if self.last_dist is None or abs(round(remaining) - self.last_dist) >= 1:
            self.last_dist = round(remaining)
            out.append(f"DIST:{self.last_dist}")
        tgt = r[self.seg]
        bearing = round(math.degrees(math.atan2(tgt[0] - pos[0], tgt[1] - pos[1])) % 360)
        if self.last_bearing is None or abs((bearing - self.last_bearing + 180) % 360 - 180) >= 3:
            self.last_bearing = bearing
            out.append(f"ROUTE:{bearing}")
        return out


def seg_dist(p, a, b):
    ax, ay = b[0] - a[0], b[1] - a[1]
    t = max(0.0, min(1.0, ((p[0] - a[0]) * ax + (p[1] - a[1]) * ay) / (ax * ax + ay * ay or 1)))
    return math.dist(p, (a[0] + t * ax, a[1] + t * ay))


def call(path, body=None):
    req = urllib.request.Request(f"http://127.0.0.1:{HTTP}{path}", json.dumps(body).encode() if body else None,
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=3) as r:
        return json.loads(r.read())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--heading", type=float, default=0, help="시작할 때 바라보는 방향(도)")
    ap.add_argument("--out", default=str(ROOT / "docs" / "demo.gif"))
    args = ap.parse_args()

    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PB_HTTP_PORT": str(HTTP), "PB_TCP_PORT": str(TCP),
           "PB_SERVER_PORT": str(TCP), "PB_SIM_HEADING": str(args.heading),
           "PB_SIM_LCD": "out/demo_lcd.png"}
    log = open(ROOT / "out" / "demo_server.log", "w", encoding="utf-8")
    srv = subprocess.Popen([sys.executable, "-m", "server.main"], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    dev = subprocess.Popen([sys.executable, "-m", "device.main", "--sim"], cwd=ROOT, env=env,
                           stdout=open(ROOT / "out" / "demo_device.log", "w", encoding="utf-8"), stderr=subprocess.STDOUT)
    snaps, trail, timeline = [], [], []
    try:
        for _ in range(100):  # 서버가 뜨고 기기가 붙을 때까지 대기 (최대 20초)
            time.sleep(0.2)
            try:
                if any(d["connected"] for d in call("/api/devices")["devices"]):
                    break
            except OSError:
                pass  # 서버가 아직 안 뜸
        else:
            raise SystemExit("서버나 기기가 20초 안에 준비되지 않았습니다. out/demo_*.log 를 확인하세요.")
        app, t0, last_cmd = AppNavigator(ROUTE), time.monotonic(), None
        call("/api/pdr/reset", {"x": ROUTE[0][0], "y": ROUTE[0][1]})  # 출발 노드에서 PDR 시작
        while time.monotonic() - t0 < 60:
            st = call("/api/pdr")
            pos = (st["pdr"]["x"], st["pdr"]["y"])
            trail.append(pos)
            for cmd in app.update(pos):
                call("/api/navi/direction", {"command": cmd})
            st = call("/api/pdr")
            if st["alert"]:
                shown = "OFF_ROUTE"
            elif st["command"] and st["command"].startswith("ROUTE:") and st["heading"] is not None:
                shown = angle_to_command(wrap180(float(st["command"][6:]) - st["heading"]))
            else:
                shown = st["command"]
            if shown != last_cmd:
                last_cmd = shown
                timeline.append(f"{time.monotonic() - t0:5.1f}s  {last_cmd:9s} 위치 ({pos[0]:5.1f}, {pos[1]:5.1f})m")
            try:
                with Image.open(ROOT / "out" / "demo_lcd.png") as im:
                    lcd = im.convert("RGB")
            except OSError:
                lcd = None
            if lcd:  # 그리기는 느려서 끝난 뒤에 함. 여기선 그 순간 데이터만 모음
                snaps.append((time.monotonic() - t0, lcd, list(trail), pos, st["heading"], last_cmd,
                              st["remaining_m"] or 0, st["steps"]))
            if st["command"] == "ARRIVED":
                break
            time.sleep(0.2)
    finally:
        dev.terminate()
        srv.terminate()
        dev.wait()
        srv.wait()
        log.close()

    print("\n".join(timeline))
    if not snaps:
        return
    frames = [compose(lcd, ROUTE, tr, pos, h, f"워치 화살표: {LABEL.get(cmd, cmd)}",
                      f"{t:4.1f}초  |  남은 거리 {dist:.0f} m  |  {steps}걸음")
              for t, lcd, tr, pos, h, cmd, dist, steps in snaps]
    # 실제 걸린 시간대로 재생되게 프레임마다 길이를 다르게 줌. 마지막 도착 화면은 2.5초 유지
    times = [sn[0] for sn in snaps]
    durations = [max(40, round((b - a) * 1000)) for a, b in zip(times, times[1:])] + [2500]
    Path(args.out).parent.mkdir(exist_ok=True)
    frames[0].save(args.out, save_all=True, append_images=frames[1:], duration=durations, loop=0, optimize=True)
    print(f"\nGIF 저장: {args.out} ({len(frames)}프레임, {sum(durations) / 1000:.1f}초)")


if __name__ == "__main__":
    main()
