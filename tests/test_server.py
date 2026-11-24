import math

from fastapi.testclient import TestClient

from server.main import app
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
        assert c.post("/api/devices/nope/route", json={"mode": "pdr", "waypoints": [[0, 0]]}).status_code == 422
        assert c.post("/api/devices/nope/position", json={"lat": 1, "lon": 2}).status_code == 404


def test_pdr_reset_moves_position_for_ocr_correction(monkeypatch):
    from server import main as srv
    monkeypatch.setattr("common.protocol.TCP_PORT", 0)
    monkeypatch.setitem(srv.devices, "d1", srv.Device("d1"))  # 연결 안 된 기기여도 위치 보정은 됨
    with TestClient(app) as c:
        assert c.post("/api/devices/d1/pdr/reset", json={"x": 3.5, "y": -2}).status_code == 200
        assert c.get("/api/devices/d1").json()["pdr"] == {"x": 3.5, "y": -2.0}
        assert c.post("/api/devices/d1/pdr/reset").json()["pdr"] == {"x": 0.0, "y": 0.0}  # 본문 없으면 원점
