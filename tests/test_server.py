import math

import pytest
from fastapi.testclient import TestClient

from server.main import app, parse_app_command
from server.pdr import PDR


def test_pdr_square_walk_returns_home():
    p = PDR(step_length=1.0)
    n = 0
    for heading in (0, 90, 180, 270):
        for _ in range(5):
            n += 1
            p.on_step(n, heading)
    assert math.hypot(p.x, p.y) < 1e-9 and p.steps == 20


def test_pdr_handles_lost_messages_and_reboot():
    p = PDR(step_length=1.0)
    p.on_step(1, 90)
    p.on_step(4, 90)   # 2,3 유실 -> 3걸음 이동
    assert abs(p.x - 4) < 1e-9
    p.on_step(1, 0)    # 디바이스 재부팅 -> 1걸음
    assert abs(p.y - 1) < 1e-9 and p.steps == 5


def test_http_api(tmp_path, monkeypatch):
    monkeypatch.setattr("server.main.MAP_DIR", tmp_path)
    monkeypatch.setattr("common.protocol.TCP_PORT", 0)  # 실행 중인 서버와 포트 충돌 방지
    with TestClient(app) as c:
        assert c.post("/api/devices/nope/command", json={"command": "LEFT"}).status_code == 404
        assert c.post("/api/devices/nope/command", json={"command": "JUMP"}).status_code == 422
        assert c.post("/api/indoor_map", json={"map_id": "../evil", "a": 1}).status_code == 200
        assert (tmp_path / "evil.json").exists()
        assert c.get("/api/indoor_map", params={"map_id": "evil"}).json()["data"]["a"] == 1
        assert c.get("/api/indoor_map", params={"map_id": "none"}).status_code == 404
        assert c.post("/api/navi/direction", json={"command": "TARGET:-45"}).status_code == 404  # 워치 없음


@pytest.mark.parametrize("text, expected", [
    ("TARGET:-45", ("TARGET", -45)),
    ("TARGET:180", ("TARGET", 180)),
    ("도착", ("CMD", "ARRIVED")),
    ("이탈", ("CMD", "OFF_ROUTE")),
    ("복귀", ("CMD", "ON_ROUTE")),
    ("DIST:23", ("DIST", 23)),
])
def test_parse_app_command(text, expected):
    assert parse_app_command(text) == expected


@pytest.mark.parametrize("text", ["TARGET:abc", "TARGET:270", "DIST:-1", "왼쪽", ""])
def test_parse_app_command_rejects_bad_input(text):
    with pytest.raises(ValueError):
        parse_app_command(text)


class FakeWriter:
    def __init__(self):
        self.lines = []

    def write(self, data):
        self.lines.append(data.decode().strip())

    async def drain(self):
        pass

    def close(self):
        pass


def test_app_direction_is_relayed_to_watch(monkeypatch):
    from server import main as srv
    monkeypatch.setattr("common.protocol.TCP_PORT", 0)
    dev = srv.Device("pi-01")
    dev.writer = FakeWriter()
    monkeypatch.setitem(srv.devices, "pi-01", dev)
    with TestClient(app) as c:
        for cmd in ("TARGET:30", "DIST:23", "이탈", "도착"):
            assert c.post("/api/navi/direction", json={"command": cmd}).status_code == 200
        assert c.post("/api/navi/direction", json={"command": "TARGET:999"}).status_code == 400
    sent = dev.writer.lines
    assert sent[:2] == ["TARGET:30", "DIST:23"]
    assert sent[2].startswith("CMD:OFF_ROUTE:") and sent[3].startswith("CMD:ARRIVED:")
    assert dev.target is None and dev.remaining is None  # 도착하면 안내 상태 정리


def test_pdr_reset(monkeypatch):
    from server import main as srv
    monkeypatch.setattr("common.protocol.TCP_PORT", 0)
    monkeypatch.setitem(srv.devices, "d1", srv.Device("d1"))
    with TestClient(app) as c:
        assert c.post("/api/devices/d1/pdr/reset", json={"x": 3.5, "y": -2}).status_code == 200
        assert c.get("/api/devices/d1").json()["pdr"] == {"x": 3.5, "y": -2.0}
        assert c.post("/api/devices/d1/pdr/reset").json()["pdr"] == {"x": 0.0, "y": 0.0}  # 본문 없으면 원점
