"""메인 서버: Flutter 앱(HTTP) <-> 서버 <-> 라즈베리파이(TCP 9000).

    python -m server.main
"""
import asyncio
import json
import logging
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


class Device:
    def __init__(self, device_id, writer):
        self.id, self.writer = device_id, writer
        self.heading = None
        self.rtt_ms = None
        self.cmd = "WAIT"
        self.last_seen = time.time()
        self.pdr = PDR()

    def send(self, kind, *args):
        self.writer.write(P.encode(kind, *args))

    def status(self):
        return {"device_id": self.id, "heading": self.heading, "command": self.cmd, "rtt_ms": self.rtt_ms,
                "last_seen": self.last_seen, "steps": self.pdr.steps,
                "pdr": {"x": round(self.pdr.x, 2), "y": round(self.pdr.y, 2)}}


devices: dict[str, Device] = {}


# ---------------------------------------------------------------- TCP (라즈베리파이)
async def _pinger(dev):
    while True:
        await asyncio.sleep(5)
        dev.send("PING", int(time.time() * 1000), dev.rtt_ms if dev.rtt_ms is not None else "")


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

    dev = Device(args[0], writer)
    if old := devices.get(dev.id):
        old.writer.close()  # 같은 ID 재접속이면 이전 연결 정리
    devices[dev.id] = dev
    log.info("✅ 라즈베리파이 연결: %s %s", dev.id, peer)
    pinger = asyncio.create_task(_pinger(dev))
    try:
        while line := await reader.readline():
            dev.last_seen = time.time()
            kind, args = P.decode(line)
            try:
                if kind == "HEADING":
                    dev.heading = int(args[0])
                elif kind == "STEP":
                    dev.heading = int(args[1])
                    dev.pdr.on_step(int(args[0]), dev.heading)
                elif kind == "PONG":
                    dev.rtt_ms = int(time.time() * 1000) - int(args[0])
            except (IndexError, ValueError):
                log.warning("잘못된 메시지 %s: %r", dev.id, line)
    except OSError as e:
        log.warning("연결 오류 %s: %s", dev.id, e)
    finally:
        pinger.cancel()
        if devices.get(dev.id) is dev:
            del devices[dev.id]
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


def _device(device_id) -> Device:
    if device_id not in devices:
        raise HTTPException(404, f"디바이스 {device_id} 미연결")
    return devices[device_id]


class Command(BaseModel):
    command: Literal[P.COMMANDS]


@app.get("/api/devices")
def list_devices():
    return {"devices": [d.status() for d in devices.values()]}


@app.get("/api/devices/{device_id}")
def device_status(device_id: str):
    return _device(device_id).status()


@app.post("/api/devices/{device_id}/command")
async def send_command(device_id: str, body: Command):
    dev = _device(device_id)
    dev.cmd = body.command
    dev.send("CMD", body.command)
    await dev.writer.drain()
    log.info("➡️  %s <- %s", device_id, body.command)
    return {"status": "success", "command": body.command}


@app.post("/api/devices/{device_id}/pdr/reset")
def reset_pdr(device_id: str):
    _device(device_id).pdr.reset()
    return {"status": "success"}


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
    uvicorn.run(app, host="0.0.0.0", port=8000)
