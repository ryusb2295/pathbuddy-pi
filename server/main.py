"""메인 서버: Flutter 앱(HTTP 8000) <-> 서버 <-> 라즈베리파이 워치(TCP 9999).

원래 졸작 서버처럼 앱이 /api/navi/direction 으로 보낸 명령을 워치로 그대로 전달하고,
워치가 보내는 PDR_DATA(방위각, 걸음 수)로 보행 위치를 추정한다(PDR). 앱은 실내 안내 때 이 위치를 받아 간다.

    python -m server.main
"""
import asyncio
import itertools
import json
import logging
import os
import sys
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from common import protocol as P
from server.pdr import PDR

log = logging.getLogger("server")
BASE = Path(__file__).resolve().parent.parent
MAP_DIR = BASE / "data" / "indoor_maps"
UPLOAD_DIR = BASE / "data" / "uploads"
CMD_TIMEOUT = 2.0  # 측정용 명령 응답(화면 반영) 대기 한도(초)
DEFAULT_ID = "pi-01"


class Device:
    """워치 상태. 연결이 끊겨도 남겨둬서 재접속하면 마지막 안내와 PDR 위치를 이어간다."""

    _seq = itertools.count(1)

    def __init__(self, device_id):
        self.id = device_id
        self.writer = None
        self.heading = None
        self.rtt_ms = None
        self.last_nav = None        # 마지막 방향 명령 (재접속하면 다시 보냄)
        self.alert = False          # 경로 이탈 경고 중
        self.remaining = None
        self.last_seen = time.time()
        self.pdr = PDR()
        self.pending = {}           # seq -> {"sent", "ack", "done", "event"}

    @property
    def connected(self):
        return self.writer is not None

    def send(self, cmd, seq=None):
        line = f"{cmd}|SEQ:{seq}" if seq else cmd
        self.writer.write((line + "\n").encode())

    def remember(self, cmd):
        key = P.split_fields(cmd)[0].upper()
        if key in P.ALERT_ON:
            self.alert = True
        elif key in P.ALERT_OFF:
            self.alert = False
        elif key.startswith("DIST:"):
            self.remaining = round(float(key[5:]))
        elif key in ("NAV_STOP", "WAIT", "ARRIVED"):
            self.last_nav, self.alert, self.remaining = key, False, None
        else:
            self.last_nav = cmd

    def send_measured(self, cmd):
        seq = next(self._seq)
        self.pending[seq] = {"sent": time.perf_counter(), "ack": None, "done": None, "event": asyncio.Event()}
        if len(self.pending) > 200:  # 응답 못 받은 오래된 기록 정리
            del self.pending[min(self.pending)]
        self.remember(cmd)
        self.send(cmd, seq)
        return seq

    def mark(self, kind, seq):
        if p := self.pending.get(seq):
            p[kind] = time.perf_counter()
            if kind == "done":
                p["event"].set()

    def status(self):
        return {"device_id": self.id, "connected": self.connected, "heading": self.heading,
                "command": self.last_nav, "alert": self.alert, "remaining_m": self.remaining,
                "rtt_ms": self.rtt_ms, "last_seen": self.last_seen, "steps": self.pdr.steps,
                "pdr": {"x": round(self.pdr.x, 2), "y": round(self.pdr.y, 2)}}


devices: dict[str, Device] = {}


def forward(cmd):
    """연결된 워치 전부에 명령 전달. 전달한 대수를 돌려줌."""
    online = [d for d in devices.values() if d.connected]
    for dev in online:
        dev.remember(cmd)
        dev.send(cmd)
    return len(online)


# ---------------------------------------------------------------- TCP (라즈베리파이)
async def _pinger(dev, writer):
    while True:
        await asyncio.sleep(5)
        writer.write(P.encode("PING", int(time.time() * 1000), dev.rtt_ms if dev.rtt_ms is not None else ""))


def handle_line(dev, line):
    head, f = P.split_fields(line)
    kind, args = P.decode(head)
    if kind == "PDR_DATA":
        if "YAW" in f:
            dev.heading = round(float(f["YAW"])) % 360
        if "STEP" in f and dev.heading is not None:
            dev.pdr.on_step(int(f["STEP"]), dev.heading)
    elif kind == "PONG":
        dev.rtt_ms = int(time.time() * 1000) - int(args[0])
    elif kind in ("ACK", "DONE"):
        dev.mark(kind.lower(), int(args[0]))


async def handle_device(reader, writer):
    peer = writer.get_extra_info("peername")
    try:
        first = await asyncio.wait_for(reader.readline(), 5)
    except (asyncio.TimeoutError, OSError):
        first = b""
    kind, args = P.decode(first)
    # 원래 졸작 파이 코드는 HELLO 없이 바로 PDR_DATA 를 보냄 -> 기본 ID 로 받아 줌
    device_id = args[0] if kind == "HELLO" and args and args[0] else DEFAULT_ID

    dev = devices.setdefault(device_id, Device(device_id))
    if dev.writer:
        dev.writer.close()  # 같은 ID 재접속이면 이전 연결 정리
    dev.writer = writer
    dev.pdr.last_count = None  # 워치가 재시작했을 수 있으니 걸음 수 기준을 다시 잡음
    log.info("✅ 워치 연결: %s %s", dev.id, peer)
    if dev.last_nav and dev.last_nav not in ("NAV_STOP", "WAIT"):
        dev.send(dev.last_nav)  # 재접속하면 마지막 안내를 다시 보여줌
    if dev.alert:
        dev.send("OFF_ROUTE")
    pinger = asyncio.create_task(_pinger(dev, writer))
    try:
        line = await reader.readline() if kind == "HELLO" else first
        while line:
            dev.last_seen = time.time()
            try:
                handle_line(dev, line)
            except (IndexError, ValueError):
                log.warning("잘못된 메시지 %s: %r", dev.id, line)
            line = await reader.readline()
    except OSError as e:
        log.warning("연결 오류 %s: %s", dev.id, e)
    finally:
        pinger.cancel()
        if dev.writer is writer:
            dev.writer = None
        writer.close()
        log.info("❌ 워치 연결 종료: %s", dev.id)


# ---------------------------------------------------------------- 시연 모드 (서버 키보드로 워치 조작)
DEMO_KEYS = {"w": "STRAIGHT", "a": "LEFT", "d": "RIGHT", "s": "BACK", "o": "OFF_ROUTE", "n": "NORMAL",
             "r": "ARRIVED", "x": "NAV_STOP"}
demo = {"on": False, "loop": None, "thread": None}


def _demo_keyboard():
    """서버 콘솔에 w/a/d/s/o/n/r/x 를 치고 엔터를 누르면 워치에 바로 전달."""
    for key in sys.stdin:
        cmd = DEMO_KEYS.get(key.strip().lower())
        if demo["on"] and cmd:
            demo["loop"].call_soon_threadsafe(lambda c=cmd: log.info("🎮 시연 %s -> 워치 %d대", c, forward(c)))


@asynccontextmanager
async def lifespan(app):
    MAP_DIR.mkdir(parents=True, exist_ok=True)
    demo["loop"] = asyncio.get_running_loop()
    srv = await asyncio.start_server(handle_device, "0.0.0.0", P.TCP_PORT)
    log.info("🔌 워치 TCP 대기: 0.0.0.0:%d", P.TCP_PORT)
    async with srv:
        yield
        srv.close()


# ---------------------------------------------------------------- HTTP (Flutter 앱)
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
app = FastAPI(title="PathBuddy Main Server", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")


def _device(device_id, online=True) -> Device:
    dev = devices.get(device_id)
    if not dev or (online and not dev.connected):
        raise HTTPException(404, f"워치 {device_id} 미연결")
    return dev


@app.post("/api/navi/direction")
async def navi_direction(request: Request):
    """앱 -> 서버 -> 워치. 응답 형식은 원래 졸작 서버와 같게 (앱이 status 를 봄)."""
    data = await request.json()
    cmd = str(data.get("command") or "").strip()
    if not cmd:
        return {"status": "error", "message": "empty command"}
    if not P.is_valid_command(cmd):
        raise HTTPException(400, f"모르는 명령: {cmd}")
    if demo["on"] and P.split_fields(cmd)[0].upper() not in P.ALERT_ON | P.ALERT_OFF:
        return {"status": "demo", "command": cmd}  # 시연 모드에서는 방향을 키보드로만 바꿈
    n = forward(cmd)
    for dev in devices.values():
        if dev.connected:
            await dev.writer.drain()
    if not cmd.upper().startswith("DIST:"):
        log.info("📡 [NAV %s] %s (워치 %d대)", "→Pi" if n else "NO_PI", cmd, n)
    return {"status": "success" if n else "no_pi", "command": cmd, "pi_connected": n > 0, "pi_count": n}


@app.post("/api/navi/demo/start")
async def demo_start():
    demo["on"] = True
    if not demo["thread"]:
        demo["thread"] = threading.Thread(target=_demo_keyboard, daemon=True)
        demo["thread"].start()
    log.info("🎮 시연 모드 시작: 서버 콘솔에 %s 입력 후 엔터", ", ".join(f"{k}={v}" for k, v in DEMO_KEYS.items()))
    return {"status": "success", "keys": DEMO_KEYS}


@app.post("/api/navi/demo/stop")
async def demo_stop():
    demo["on"] = False
    return {"status": "success"}


@app.get("/api/health")
def health():
    return {"status": "ok", "pi_connected": sum(d.connected for d in devices.values())}


class PdrPosition(BaseModel):
    x: float = 0.0
    y: float = 0.0


@app.get("/api/pdr")
def current_pdr():
    """실내 안내용: 연결된 워치(없으면 마지막 워치)의 PDR 위치와 방위각."""
    if not devices:
        raise HTTPException(404, "워치가 한 번도 연결되지 않았습니다")
    dev = next((d for d in devices.values() if d.connected), next(iter(devices.values())))
    return dev.status()


@app.post("/api/pdr/reset")
def reset_current_pdr(body: PdrPosition | None = None):
    """실내 안내용: 연결된 워치의 PDR 위치를 출발점이나 인식한 호실 좌표(m)로 맞춤."""
    dev = current_pdr()["device_id"]
    return reset_pdr(dev, body)


@app.get("/api/devices")
def list_devices():
    return {"devices": [d.status() for d in devices.values()]}


@app.get("/api/devices/{device_id}")
def device_status(device_id: str):
    return _device(device_id, online=False).status()


class Command(BaseModel):
    command: str
    wait: bool = False  # True 면 워치 화면 반영까지 기다렸다가 지연시간을 돌려줌 (성능 측정용)


@app.post("/api/devices/{device_id}/command")
async def send_command(device_id: str, body: Command):
    if not P.is_valid_command(body.command):
        raise HTTPException(422, f"모르는 명령: {body.command}")
    dev = _device(device_id)
    seq = dev.send_measured(body.command)
    await dev.writer.drain()
    if not body.wait:
        return {"status": "success", "command": body.command, "seq": seq}
    p = dev.pending[seq]
    try:
        await asyncio.wait_for(p["event"].wait(), CMD_TIMEOUT)
    except asyncio.TimeoutError:
        raise HTTPException(504, f"{CMD_TIMEOUT}초 안에 워치 응답 없음")
    ms = lambda t: round((t - p["sent"]) * 1000, 1) if t else None
    return {"status": "success", "command": body.command, "seq": seq, "ack_ms": ms(p["ack"]), "display_ms": ms(p["done"])}


@app.post("/api/devices/{device_id}/pdr/reset")
def reset_pdr(device_id: str, body: PdrPosition | None = None):
    """PDR 위치 초기화. 앱이 실내 안내를 시작하거나 호실 표지판을 인식하면 그 지점 좌표(m)로 맞춤."""
    dev = _device(device_id, online=False)
    body = body or PdrPosition()
    dev.pdr.reset(body.x, body.y)
    log.info("📍 %s PDR 위치 -> (%.1f, %.1f)", device_id, body.x, body.y)
    return {"status": "success", "pdr": {"x": body.x, "y": body.y}}


# ---- 기존 앱 호환 엔드포인트 ----
@app.post("/api/indoor_map")
@app.post("/api/indoor_map/")
async def save_indoor_map(request: Request):
    data = await request.json()
    map_id = Path(str(data.get("map_id", "default_map"))).name  # 경로 조작(../) 차단
    (MAP_DIR / f"{map_id}.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    pin_count = len(data.get("pins") or [])
    log.info("✅ [실내지도 저장] %s, pins=%d", map_id, pin_count)
    return {"status": "success", "message": f"Map {map_id} saved.", "pin_count": pin_count}


@app.get("/api/indoor_map")
def load_indoor_map(map_id: str):
    path = MAP_DIR / f"{Path(map_id).name}.json"
    if not path.exists():
        raise HTTPException(404, "Map not found")
    return {"status": "success", "data": json.loads(path.read_text(encoding="utf-8"))}


@app.post("/api/location")
async def save_location(request: Request):
    data = await request.json()
    log.info("📍 [위치] user=%s (%s, %s)", data.get("user_id"), data.get("latitude"), data.get("longitude"))
    return {"status": "success"}


@app.get("/api/nodes")
def get_nodes():
    return {"nodes": []}  # 원래 서버와 같음. 앱은 도면 그래프를 /api/indoor_map 으로 씀


@app.post("/api/route")
def find_route():
    return {"status": "error", "message": "use TMAP or OSRM from app"}


if __name__ == "__main__":
    import uvicorn
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PB_HTTP_PORT", "8000")))
