"""메인 서버: Flutter 앱(HTTP) <-> 서버 <-> 라즈베리파이(TCP 9000).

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
from pydantic import BaseModel, Field

from common import protocol as P
from server.navigator import Navigator, to_local
from server.pdr import PDR

log = logging.getLogger("server")
BASE = Path(__file__).resolve().parent.parent
MAP_DIR = BASE / "data" / "indoor_maps"
UPLOAD_DIR = BASE / "data" / "uploads"
CMD_TIMEOUT = 2.0  # 명령 응답(화면 반영) 대기 한도(초)


class Device:
    """디바이스 상태. 연결이 끊겨도 남겨둬서 재접속하면 경로 안내와 PDR 위치를 이어간다."""

    _seq = itertools.count(1)

    def __init__(self, device_id):
        self.id = device_id
        self.writer = None
        self.heading = None
        self.rtt_ms = None
        self.cmd = "WAIT"
        self.last_seen = time.time()
        self.pdr = PDR()
        self.nav = None
        self.nav_mode = None        # "pdr" 또는 "gps"
        self.gps_origin = None
        self.gps_pos = None
        self.pending = {}           # seq -> {"sent", "ack", "done", "event"}
        self.sent_dist = None       # 마지막으로 기기에 보낸 남은 거리(m)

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

    def position(self):
        if self.nav_mode == "gps":
            return self.gps_pos
        return (self.pdr.x, self.pdr.y)

    def navigate(self):
        """위치나 방위가 바뀔 때마다 호출. 판단이 바뀌면 명령 전송."""
        pos = self.position()
        if not (self.nav and self.connected and pos and self.heading is not None):
            return
        if cmd := self.nav.update(pos, self.heading, time.monotonic()):
            self.send_command(cmd)
            if cmd == "ARRIVED":
                log.info("🏁 %s 목적지 도착", self.id)
        # LCD 에 남은 거리 표시. 1m 이상 바뀔 때만 보냄
        dist = round(self.nav.remaining(pos))
        if self.nav.cmd != "ARRIVED" and (self.sent_dist is None or abs(dist - self.sent_dist) >= 1):
            self.writer.write(P.encode("DIST", dist))
            self.sent_dist = dist

    def status(self):
        pos = self.position()
        nav = None
        if self.nav:
            nav = {"mode": self.nav_mode, "target_index": self.nav.idx, "waypoints": len(self.nav.wp),
                   "remaining_m": round(self.nav.remaining(pos), 1) if pos else None}
        return {"device_id": self.id, "connected": self.connected, "heading": self.heading, "command": self.cmd,
                "rtt_ms": self.rtt_ms, "last_seen": self.last_seen, "steps": self.pdr.steps,
                "pdr": {"x": round(self.pdr.x, 2), "y": round(self.pdr.y, 2)}, "navigation": nav}


devices: dict[str, Device] = {}


# ---------------------------------------------------------------- TCP (라즈베리파이)
async def _pinger(dev, writer):
    while True:
        await asyncio.sleep(5)
        writer.write(P.encode("PING", int(time.time() * 1000), dev.rtt_ms if dev.rtt_ms is not None else ""))


def _handle_line(dev, kind, args):
    if kind == "HEADING":
        dev.heading = int(args[0])
        dev.navigate()
    elif kind == "STEP":
        dev.heading = int(args[1])
        dev.pdr.on_step(int(args[0]), dev.heading)
        dev.navigate()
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
    dev.writer, dev.sent_dist = writer, None
    log.info("✅ 라즈베리파이 연결: %s %s", dev.id, peer)
    if dev.cmd != "WAIT":
        dev.send_command(dev.cmd)  # 재접속하면 마지막 안내를 다시 보여줌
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


class Route(BaseModel):
    mode: Literal["pdr", "gps"]
    # pdr: [[x, y], ...] 미터(시작점 기준, x=동 y=북) / gps: [[lat, lon], ...]
    waypoints: list[tuple[float, float]] = Field(min_length=2)
    scale: float = Field(1.0, gt=0)  # pdr 모드에서 도면 좌표 1칸이 몇 m 인지


class Position(BaseModel):
    lat: float
    lon: float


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


@app.post("/api/devices/{device_id}/route")
async def set_route(device_id: str, body: Route):
    dev = _device(device_id, online=False)
    if body.mode == "gps":
        lat0, lon0 = body.waypoints[0]
        dev.gps_origin = (lat0, lon0)
        wps = [to_local(lat, lon, lat0, lon0) for lat, lon in body.waypoints]
        dev.gps_pos = None
    else:
        wps = [(x * body.scale, y * body.scale) for x, y in body.waypoints]
        dev.pdr.reset(*wps[0])  # 출발점에서 PDR 시작
    dev.nav, dev.nav_mode, dev.sent_dist = Navigator(wps), body.mode, None
    log.info("🧭 %s 경로 설정 (%s, 웨이포인트 %d개)", device_id, body.mode, len(wps))
    dev.navigate()
    return {"status": "success", "navigation": dev.status()["navigation"]}


@app.delete("/api/devices/{device_id}/route")
async def clear_route(device_id: str):
    dev = _device(device_id, online=False)
    dev.nav = dev.nav_mode = None
    if dev.connected:
        dev.send_command("WAIT")
    return {"status": "success"}


@app.post("/api/devices/{device_id}/position")
def update_position(device_id: str, body: Position):
    dev = _device(device_id, online=False)
    if dev.nav_mode != "gps":
        raise HTTPException(409, "GPS 경로 안내 중이 아님")
    dev.gps_pos = to_local(body.lat, body.lon, *dev.gps_origin)
    dev.navigate()
    return {"status": "success", "navigation": dev.status()["navigation"]}


class PdrPosition(BaseModel):
    x: float = 0.0
    y: float = 0.0


@app.post("/api/devices/{device_id}/pdr/reset")
def reset_pdr(device_id: str, body: PdrPosition | None = None):
    """PDR 위치 초기화. 앱이 OCR 로 호실을 인식하면 그 호실 좌표(경로 출발점 기준 m)를 보내서 누적 오차를 보정함"""
    dev = _device(device_id, online=False)
    body = body or PdrPosition()
    dev.pdr.reset(body.x, body.y)
    log.info("📍 %s PDR 위치 보정 -> (%.1f, %.1f)", device_id, body.x, body.y)
    dev.navigate()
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
    # 앱이 device_id 를 같이 보내면 그 디바이스의 GPS 길안내에 바로 반영
    dev = devices.get(str(data.get("device_id")))
    if dev and dev.nav_mode == "gps":
        try:
            dev.gps_pos = to_local(float(data["latitude"]), float(data["longitude"]), *dev.gps_origin)
            dev.navigate()
        except (KeyError, TypeError, ValueError):
            log.warning("위치 형식 오류: %r", data)
    return {"status": "success"}


if __name__ == "__main__":
    import uvicorn
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PB_HTTP_PORT", "8000")))
