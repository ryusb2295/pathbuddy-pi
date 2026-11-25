"""길안내 데모: 서버와 시뮬레이션 기기를 띄우고 경로를 따라 걷게 한 뒤 LCD 화면과 이동 경로를 GIF 로 저장한다.

이 스크립트가 앱 역할을 한다. 앱(map_screen.dart)과 같은 규칙으로 다음 경로점 방향을 TARGET 각도로 보내고,
3도 이상 바뀔 때만 다시 보낸다. 폰 GPS 대신 서버의 PDR 위치를, 폰 나침반 대신 기기 방위각을 쓴다.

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
from device.feedback import target_to_command  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
HTTP, TCP = 8200, 9200
LABEL = {"WAIT": "대기", "STRAIGHT": "직진", "LEFT": "왼쪽으로", "RIGHT": "오른쪽으로", "UTURN": "뒤로 돌기",
         "OFF_ROUTE": "경로 이탈", "ON_ROUTE": "경로 복귀", "ARRIVED": "도착"}
# 짧은 복도가 이어진 경로 (출발점 기준 m, x=동쪽 y=북쪽)
ROUTE = [[0, 0], [0, 8], [10, 8], [10, 16], [18, 16]]


class AppNavigator:
    """앱의 길안내 루프(startNavigation 타이머)를 파이썬으로 옮긴 것."""

    def __init__(self, route, spacing=2.0, arrive_m=2.0):
        self.pts = [route[0]]  # TMAP 경로처럼 촘촘한 점으로 나눔
        for a, b in zip(route, route[1:]):
            n = max(1, round(math.dist(a, b) / spacing))
            self.pts += [[a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n] for i in range(1, n + 1)]
        self.idx, self.last_target, self.last_dist, self.off = 0, None, None, False
        self.arrive_m = arrive_m  # 앱은 GPS 오차 때문에 10m, 실내 데모는 2m

    def update(self, pos, heading):
        """이번에 앱이 서버로 보낼 명령 목록."""
        out = []
        near = range(self.idx, min(self.idx + 20, len(self.pts)))  # 앱처럼 앞쪽 20개 점에서 가장 가까운 점
        self.idx = min(near, key=lambda i: math.dist(pos, self.pts[i]))
        min_d = math.dist(pos, self.pts[self.idx])
        remaining = min_d + sum(math.dist(a, b) for a, b in zip(self.pts[self.idx:], self.pts[self.idx + 1:]))
        if remaining < self.arrive_m:
            return ["도착"]
        if not self.off and min_d > 25:
            self.off = True
            out.append("이탈")
        elif self.off and min_d < 15:
            self.off = False
            out.append("복귀")
        if round(remaining) != self.last_dist and (self.last_dist is None or abs(round(remaining) - self.last_dist) >= 2):
            self.last_dist = round(remaining)
            out.append(f"DIST:{self.last_dist}")
        tgt = self.pts[min(self.idx + 1, len(self.pts) - 1)]
        bearing = math.degrees(math.atan2(tgt[0] - pos[0], tgt[1] - pos[1]))
        angle = -round((bearing - heading + 540) % 360 - 180)  # 원래 앱처럼 부호를 뒤집어 + 가 왼쪽
        if self.last_target is None or abs(angle - self.last_target) >= 3:
            self.last_target = angle
            out.append(f"TARGET:{angle}")
        return out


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
        while time.monotonic() - t0 < 60:
            st = call("/api/devices/pi-01")
            pos = (st["pdr"]["x"], st["pdr"]["y"])
            trail.append(pos)
            for cmd in app.update(pos, st["heading"] or 0):
                call("/api/navi/direction", {"command": cmd})
            st = call("/api/devices/pi-01")
            shown = target_to_command(st["target"]) if st["command"] == "TARGET" else st["command"]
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
            if last_cmd == "ARRIVED":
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
    frames = [compose(lcd, ROUTE, tr, pos, h, f"앱 안내: {LABEL.get(cmd, cmd)}",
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
