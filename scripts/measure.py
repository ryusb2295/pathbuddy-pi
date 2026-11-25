"""성능 측정: 서버와 디바이스가 연결된 상태에서 명령을 N번 보내고 발표자료 기준표 항목을 계산한다.

    python scripts/measure.py                       # 로컬 서버, pi-01, 50회
    python scripts/measure.py --host 192.168.0.10 -n 100 --csv result.csv

측정 항목 (서버 시각 기준, HTTP 왕복 시간은 제외)
    통신 지연   : 서버가 명령 전송 -> 디바이스 ACK 수신 (명령 왕복)
    알림 반응   : 위와 같은 구간. 디바이스는 진동/부저를 켠 직후 ACK 를 보낸다
    화살표 갱신 : 서버가 명령 전송 -> 디바이스가 LCD 에 그린 뒤 보낸 DONE 수신
    성공률      : 2초 안에 DONE 까지 받은 비율
"""
import argparse
import csv
import json
import statistics
import time
import urllib.error
import urllib.request

COMMANDS = ["STRAIGHT", "LEFT", "RIGHT", "BACK", "OFF_ROUTE", "NORMAL"]  # 최종 앱이 보내는 명령


def post(url, body):
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--device", default="pi-01")
    ap.add_argument("-n", type=int, default=50, help="명령 전송 횟수")
    ap.add_argument("--interval", type=float, default=0.3, help="명령 사이 간격(초)")
    ap.add_argument("--csv", help="회차별 원시 데이터 저장 경로")
    args = ap.parse_args()

    url = f"http://{args.host}:{args.port}/api/devices/{args.device}/command"
    rows = []
    for i in range(args.n):
        cmd = COMMANDS[i % len(COMMANDS)]
        try:
            r = post(url, {"command": cmd, "wait": True})
            rows.append({"no": i + 1, "command": cmd, "ok": True, "ack_ms": r["ack_ms"], "display_ms": r["display_ms"]})
        except (urllib.error.URLError, TimeoutError) as e:
            rows.append({"no": i + 1, "command": cmd, "ok": False, "ack_ms": None, "display_ms": None})
            print(f"  {i + 1:3d} {cmd:10s} 실패: {e}")
        print(f"\r진행 {i + 1}/{args.n}", end="", flush=True)
        time.sleep(args.interval)
    print()
    try:
        post(url, {"command": "NAV_STOP"})
    except urllib.error.URLError:
        pass

    ok = [r for r in rows if r["ok"]]
    ack = [r["ack_ms"] for r in ok if r["ack_ms"] is not None]
    disp = [r["display_ms"] for r in ok]
    n = len(rows)

    def line(name, goal, values, limit):
        if not values:
            print(f"{name:12s} {goal:16s} 측정값 없음")
            return
        met = sum(v <= limit for v in values)
        print(f"{name:12s} {goal:16s} 평균 {statistics.mean(values):7.1f}ms  최대 {max(values):7.1f}ms  "
              f"{len(values)}회 중 {met}회 기준 충족")

    print(f"\n[{args.device}] 명령 {n}회 측정 결과")
    print("-" * 78)
    line("화살표 갱신", "평균 1초 이내", disp, 1000)
    line("통신 지연", "평균 300ms 이내", ack, 300)
    line("알림 반응", "평균 0.5초 이내", ack, 500)
    print(f"{'통신 성공률':12s} {'95% 이상':16s} {len(ok)}/{n}회  {len(ok) / n * 100:.1f}%")

    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8-sig") as f:  # 엑셀에서 한글 안 깨지게 BOM
            w = csv.DictWriter(f, fieldnames=rows[0].keys())
            w.writeheader()
            w.writerows(rows)
        print(f"\n원시 데이터 저장: {args.csv}")


if __name__ == "__main__":
    main()
