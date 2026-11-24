"""길안내 데모: 서버와 시뮬레이션 기기를 띄우고 실내 경로를 따라 걷게 한 뒤 LCD 화면과 이동 경로를 GIF 로 저장한다.

    python scripts/demo.py                    # docs/demo.gif 생성
    python scripts/demo.py --heading 120      # 처음에 엉뚱한 방향을 보고 시작

실행 중인 서버와 겹치지 않게 HTTP 8200, TCP 9200 포트를 따로 쓴다.
"""
import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from PIL import Image

from figures import compose

ROOT = Path(__file__).resolve().parent.parent
HTTP, TCP = 8200, 9200
LABEL = {"WAIT": "대기", "STRAIGHT": "직진", "LEFT": "좌회전", "RIGHT": "우회전", "UTURN": "뒤돌기",
         "OFF_ROUTE": "경로 이탈", "ON_ROUTE": "경로 복귀", "ARRIVED": "도착"}
# IT관 복도처럼 짧은 구간이 이어진 실내 경로 (출발점 기준 m, x=동쪽 y=북쪽)
ROUTE = [[0, 0], [0, 8], [10, 8], [10, 16], [18, 16]]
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
        call("/api/devices/pi-01/route", {"mode": "pdr", "waypoints": ROUTE})
        t0, last_cmd = time.monotonic(), None
        while time.monotonic() - t0 < 60:
            st = call("/api/devices/pi-01")
            pos = (st["pdr"]["x"], st["pdr"]["y"])
            trail.append(pos)
            if st["command"] != last_cmd:
                last_cmd = st["command"]
                timeline.append(f"{time.monotonic() - t0:5.1f}s  {last_cmd:9s} 위치 ({pos[0]:5.1f}, {pos[1]:5.1f})m")
            try:
                with Image.open(ROOT / "out" / "demo_lcd.png") as im:
                    lcd = im.convert("RGB")
            except OSError:
                lcd = None
            if lcd:  # 그리기는 느려서 끝난 뒤에 함. 여기선 그 순간 데이터만 모음
                nav = st["navigation"] or {}
                snaps.append((time.monotonic() - t0, lcd, list(trail), pos, st["heading"], last_cmd,
                              nav.get("remaining_m") or 0, st["steps"]))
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
    frames = [compose(lcd, ROUTE, tr, pos, h, f"서버 판단: {LABEL.get(cmd, cmd)}",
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
