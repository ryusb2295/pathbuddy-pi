import math

import pytest
from fastapi.testclient import TestClient

from common import protocol as P
from server import main as srv
from server.main import app
from server.pdr import PDR


def test_pdr_square_walk_returns_home():
    p = PDR(step_length=1.0)
    p.on_step(0, 0)  # 첫 값은 기준만 잡음
    n = 0
    for heading in (0, 90, 180, 270):
        for _ in range(5):
            n += 1
            p.on_step(n, heading)
    assert math.hypot(p.x, p.y) < 1e-9 and p.steps == 20


def test_pdr_baseline_lost_messages_and_reboot():
    p = PDR(step_length=1.0)
    p.on_step(37, 90)   # 연결 직후 누적값 37 -> 움직이지 않음
    assert (p.x, p.y) == (0, 0)
    p.on_step(40, 90)   # 38, 39 유실 -> 3걸음 한꺼번에
    assert abs(p.x - 3) < 1e-9
    p.on_step(40, 90)   # 같은 값이 반복돼도 (0.15초마다 보냄) 그대로
    p.on_step(2, 0)     # 워치 재부팅 -> 기준만 다시 잡음
    assert abs(p.x - 3) < 1e-9 and abs(p.y) < 1e-9 and p.steps == 3


@pytest.mark.parametrize("cmd", ["ROUTE:123.4", "REL:-45", "ARROW:90", "TARGET:30", "STRAIGHT", "back", "OFF_ROUTE",
                                 "DEVIATED", "NORMAL", "ARRIVED", "NAV_STOP", "DIST:23", "LEFT|SEQ:3"])
def test_valid_commands(cmd):
    assert P.is_valid_command(cmd)


@pytest.mark.parametrize("cmd", ["ROUTE:abc", "JUMP", "", "왼쪽"])
def test_invalid_commands(cmd):
    assert not P.is_valid_command(cmd)


class FakeWriter:
    def __init__(self):
        self.lines = []

    def write(self, data):
        self.lines.append(data.decode().strip())

    async def drain(self):
        pass

    def close(self):
        pass


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr("server.main.MAP_DIR", tmp_path)
    monkeypatch.setattr("common.protocol.TCP_PORT", 0)  # 실행 중인 서버와 포트 충돌 방지
    monkeypatch.setattr(srv, "devices", {})
    with TestClient(app) as c:
        yield c


def test_http_api(client, tmp_path):
    assert client.post("/api/devices/nope/command", json={"command": "LEFT"}).status_code == 404
    assert client.post("/api/devices/nope/command", json={"command": "JUMP"}).status_code == 422
    assert client.post("/api/indoor_map", json={"map_id": "../evil", "pins": [1, 2]}).json()["pin_count"] == 2
    assert (tmp_path / "evil.json").exists()
    assert client.get("/api/indoor_map", params={"map_id": "evil"}).json()["data"]["pins"] == [1, 2]
    assert client.get("/api/indoor_map", params={"map_id": "none"}).status_code == 404
    # 워치가 없을 때 원래 서버처럼 200 + no_pi
    r = client.post("/api/navi/direction", json={"command": "ROUTE:90"})
    assert r.status_code == 200 and r.json()["status"] == "no_pi"
    assert client.post("/api/navi/direction", json={"command": "JUMP"}).status_code == 400
    assert client.get("/api/health").json() == {"status": "ok", "pi_connected": 0}


def test_relay_and_pdr_from_watch(client):
    dev = srv.Device("pi-01")
    dev.writer = FakeWriter()
    srv.devices["pi-01"] = dev
    for cmd in ("ROUTE:90", "DIST:23", "OFF_ROUTE"):
        assert client.post("/api/navi/direction", json={"command": cmd}).json()["status"] == "success"
    assert dev.writer.lines == ["ROUTE:90", "DIST:23", "OFF_ROUTE"]
    assert dev.alert and dev.last_nav == "ROUTE:90" and dev.remaining == 23

    # 워치가 보내는 원래 형식의 PDR_DATA 로 위치 추정
    srv.handle_line(dev, b"PDR_DATA|AX:0.01|AY:0.02|AZ:1.00|YAW:90.0|STEP:10\n")
    srv.handle_line(dev, b"PDR_DATA|AX:0.01|AY:0.02|AZ:1.30|YAW:90.0|STEP:14\n")
    st = client.get("/api/pdr").json()
    assert st["heading"] == 90 and st["steps"] == 4 and abs(st["pdr"]["x"] - 2.8) < 1e-6

    assert client.post("/api/pdr/reset", json={"x": 5, "y": 1}).json()["pdr"] == {"x": 5.0, "y": 1.0}
    assert client.post("/api/navi/direction", json={"command": "ARRIVED"}).status_code == 200
    assert not dev.alert and dev.remaining is None


def test_original_pi_without_hello_is_accepted():
    """원래 파이 코드처럼 HELLO 없이 PDR_DATA 부터 보내도 기본 ID 로 연결."""
    import asyncio

    async def go():
        server = await asyncio.start_server(srv.handle_device, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"PDR_DATA|AX:0|AY:0|AZ:1|YAW:45\n")
        await writer.drain()
        await asyncio.sleep(0.1)
        dev = srv.devices[srv.DEFAULT_ID]
        assert dev.connected and dev.heading == 45
        srv.forward("LEFT")
        assert (await reader.readline()).strip() == b"LEFT"
        writer.close()
        server.close()

    old = dict(srv.devices)
    srv.devices.clear()
    try:
        asyncio.run(go())
    finally:
        srv.devices.clear()
        srv.devices.update(old)
