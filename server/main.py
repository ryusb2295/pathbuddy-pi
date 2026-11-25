"""메인 서버: Flutter 앱(HTTP) <-> 서버 <-> 라즈베리파이(TCP 9000).

방향은 앱이 정한다(폰 GPS, 나침반, TMAP 경로). 서버는 앱이 보낸 안내를 라즈베리파이로 중계하고,
라즈베리파이가 보내는 방위각과 걸음 수로 이동 거리를 추정(PDR)해서 상태로 보여 준다.

    python -m server.main
"""
import asyncio
import itertools
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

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
CMD_TIMEOUT = 2.0  # 명령 응답(화면 반영) 대기 한도(초)


class Device:
    """디바이스 상태. 연결이 끊겨도 남겨둬서 재접속하면 마지막 안내와 PDR 위치를 이어간다."""

    _seq = itertools.count(1)

    def __init__(self, device_id):
        self.id = device_id
        self.writer = None
        self.heading = None
        self.rtt_ms = None
        self.cmd = "WAIT"
        self.last_seen = time.time()
        self.pdr = PDR()
        self.target = None          # 앱이 보낸 목표 방향 각도 (+ 왼쪽, - 오른쪽)
        self.remaining = None       # 앱이 보낸 남은 거리(m)
        self.pending = {}           # seq -> {"sent", "ack", "done", "event"}

    @property
    def connected(self):
        return self.writer is not None

    def send_command(self, cmd):
        seq = next(self._seq)
        self.pending[seq] = {"sent": time.perf_counter(), "ack": None, "done": None, "event": asyncio.Event()}
        if len(self.pending) > 200:  # 응답 못 받은 오래된 기록 정리
            del self.pending[min(self.pending)]
        self.cmd = cmd
        self.writer.write(P.encode("CMD", cmd, seq))
        log.info("➡️  %s <- %s (#%d)", self.id, cmd, seq)
        return seq

    def mark(self, kind, seq):
        if p := self.pending.get(seq):
            p[kind] = time.perf_counter()
            if kind == "done":
                p["event"].set()

    def send_target(self, angle):
        self.cmd, self.target = "TARGET", angle
        self.writer.write(P.encode("TARGET", angle))

    def send_dist(self, meters):
        self.remaining = meters
        self.writer.write(P.encode("DIST", meters))

    def status(self):
        return {"device_id": self.id, "connected": self.connected, "heading": self.heading, "command": self.cmd,
                "target": self.target, "remaining_m": self.remaining, "rtt_ms": self.rtt_ms,
                "last_seen": self.last_seen, "steps": self.pdr.steps,
                "pdr": {"x": round(self.pdr.x, 2), "y": round(self.pdr.y, 2)}}


devices: dict[str, Device] = {}


# ---------------------------------------------------------------- TCP (라즈베리파이)
async def _pinger(dev, writer):
    while True:
        await asyncio.sleep(5)
        writer.write(P.encode("PING", int(time.time() * 1000), dev.rtt_ms if dev.rtt_ms is not None else ""))


def _handle_line(dev, kind, args):
    if kind == "HEADING":
        dev.heading = int(args[0])
    elif kind == "STEP":
        dev.heading = int(args[1])
        dev.pdr.on_step(int(args[0]), dev.heading)
    elif kind == "PONG":
        dev.rtt_ms = int(time.time() * 1000) - int(args[0])
    elif kind in ("ACK", "DONE"):
        dev.mark(kind.lower(), int(args[0]))


async def handle_device(reader, writer):
    peer = writer.get_extra_info("peername")
    try:
        kind, args = P.decode(await asyncio.wait_for(reader.readline(), 5))
    except (asyncio.TimeoutError, OSError):
        writer.close()
        return
    if kind != "HELLO" or not args or not args[0]:
        log.warning("HELLO 없이 접속 시도 %s", peer)
        writer.close()
        return

    dev = devices.setdefault(args[0], Device(args[0]))
    if dev.writer:
        dev.writer.close()  # 같은 ID 재접속이면 이전 연결 정리
    dev.writer = writer
    log.info("✅ 라즈베리파이 연결: %s %s", dev.id, peer)
    # 재접속하면 마지막 안내를 다시 보여줌
    if dev.cmd == "TARGET":
        dev.send_target(dev.target)
    elif dev.cmd != "WAIT":
        dev.send_command(dev.cmd)
    if dev.remaining is not None:
        dev.send_dist(dev.remaining)
    pinger = asyncio.create_task(_pinger(dev, writer))
    try:
        while line := await reader.readline():
            dev.last_seen = time.time()
            kind, args = P.decode(line)
            try:
                _handle_line(dev, kind, args)
            except (IndexError, ValueError):
                log.warning("잘못된 메시지 %s: %r", dev.id, line)
    except OSError as e:
        log.warning("연결 오류 %s: %s", dev.id, e)
    finally:
        pinger.cancel()
        if dev.writer is writer:
            dev.writer = None
        writer.close()
        log.info("❌ 라즈베리파이 연결 종료: %s", dev.id)


@asynccontextmanager
async def lifespan(app):
    MAP_DIR.mkdir(parents=True, exist_ok=True)
    srv = await asyncio.start_server(handle_device, "0.0.0.0", P.TCP_PORT)
    log.info("TCP 릴레이 대기: 0.0.0.0:%d", P.TCP_PORT)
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
        raise HTTPException(404, f"디바이스 {device_id} 미연결")
    return dev


class Command(BaseModel):
    command: Literal[P.COMMANDS]
    wait: bool = False  # True 면 디바이스 화면 반영까지 기다렸다가 지연시간을 돌려줌 (성능 측정용)


class AppDirection(BaseModel):
    command: str  # "TARGET:-45", "도착", "이탈", "복귀", "DIST:23"


# 앱이 보내는 한글 명령 -> 기기 명령
APP_COMMANDS = {"도착": "ARRIVED", "이탈": "OFF_ROUTE", "복귀": "ON_ROUTE", "대기": "WAIT"}


def parse_app_command(text):
    """앱 명령 문자열 -> (종류, 값). 형식이 틀리면 ValueError."""
    text = text.strip()
    if text in APP_COMMANDS:
        return "CMD", APP_COMMANDS[text]
    kind, _, value = text.partition(":")
    if kind == "TARGET":
        angle = int(value)
        if not -180 <= angle <= 180:
            raise ValueError("TARGET 각도는 -180~180")
        return "TARGET", angle
    if kind == "DIST":
        meters = int(value)
        if meters < 0:
            raise ValueError("DIST 는 0 이상")
        return "DIST", meters
    raise ValueError(f"모르는 명령: {text}")


@app.get("/api/devices")
def list_devices():
    return {"devices": [d.status() for d in devices.values()]}


@app.get("/api/devices/{device_id}")
def device_status(device_id: str):
    return _device(device_id, online=False).status()


@app.post("/api/devices/{device_id}/command")
async def send_command(device_id: str, body: Command):
    dev = _device(device_id)
    seq = dev.send_command(body.command)
    await dev.writer.drain()
    if not body.wait:
        return {"status": "success", "command": body.command, "seq": seq}
    p = dev.pending[seq]
    try:
        await asyncio.wait_for(p["event"].wait(), CMD_TIMEOUT)
    except asyncio.TimeoutError:
        raise HTTPException(504, f"{CMD_TIMEOUT}초 안에 디바이스 응답 없음")
    ms = lambda t: round((t - p["sent"]) * 1000, 1) if t else None
    return {"status": "success", "command": body.command, "seq": seq, "ack_ms": ms(p["ack"]), "display_ms": ms(p["done"])}


@app.post("/api/navi/direction")
async def navi_direction(body: AppDirection):
    """앱의 길안내 명령을 연결된 라즈베리파이로 중계 (원래 앱의 sendDirectionToServer 가 호출)."""
    try:
        kind, value = parse_app_command(body.command)
    except ValueError as e:
        raise HTTPException(400, str(e))
    online = [d for d in devices.values() if d.connected]
    if not online:
        raise HTTPException(404, "연결된 워치가 없습니다")
    for dev in online:
        if kind == "TARGET":
            dev.send_target(value)
        elif kind == "DIST":
            dev.send_dist(value)
        else:
            dev.send_command(value)
            if value in ("ARRIVED", "WAIT"):
                dev.target = dev.remaining = None
        await dev.writer.drain()
    if kind != "DIST":
        log.info("➡️  앱 안내 %s -> 워치 %d대", body.command, len(online))
    return {"status": "success", "delivered": len(online)}


class PdrPosition(BaseModel):
    x: float = 0.0
    y: float = 0.0


@app.post("/api/devices/{device_id}/pdr/reset")
def reset_pdr(device_id: str, body: PdrPosition | None = None):
    """PDR 위치 초기화 (기본은 원점, 좌표를 주면 그 위치로)."""
    dev = _device(device_id, online=False)
    body = body or PdrPosition()
    dev.pdr.reset(body.x, body.y)
    log.info("📍 %s PDR 위치 초기화 -> (%.1f, %.1f)", device_id, body.x, body.y)
    return {"status": "success", "pdr": {"x": body.x, "y": body.y}}


# ---- 기존 앱(saessakzz) 호환 엔드포인트 ----
@app.post("/api/indoor_map")
@app.post("/api/indoor_map/")
async def save_indoor_map(request: Request):
    data = await request.json()
    map_id = Path(str(data.get("map_id", "default_map"))).name  # 경로 조작(../) 차단
    (MAP_DIR / f"{map_id}.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    log.info("[실내지도 저장] %s", map_id)
    return {"status": "success", "message": f"Map {map_id} saved."}


@app.get("/api/indoor_map")
def load_indoor_map(map_id: str):
    path = MAP_DIR / f"{Path(map_id).name}.json"
    if not path.exists():
        raise HTTPException(404, "Map not found")
    return {"status": "success", "data": json.loads(path.read_text(encoding="utf-8"))}


@app.post("/api/location")
async def save_location(request: Request):
    data = await request.json()
    log.info("[위치 수신] %s -> (%s, %s)", data.get("user_id"), data.get("latitude"), data.get("longitude"))
    return {"status": "success"}


if __name__ == "__main__":
    import uvicorn
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PB_HTTP_PORT", "8000")))
