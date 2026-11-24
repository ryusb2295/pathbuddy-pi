import math

import pytest

from server.navigator import Navigator, bearing, cross_track, to_local

# 북쪽으로 20m 간 뒤 동쪽으로 20m (오른쪽으로 꺾는 ㄱ자 경로)
ROUTE = [(0, 0), (0, 20), (20, 20)]


def run(nav, steps):
    """(pos, heading) 를 0.2초 간격으로 넣고 나온 명령 목록."""
    out, t = [], 0.0
    for pos, h in steps:
        if (c := nav.update(pos, h, t)) is not None:
            out.append(c)
        t += 0.2
    return out


def test_geometry_helpers():
    assert bearing((0, 0), (0, 1)) == 0 and bearing((0, 0), (1, 0)) == 90
    assert cross_track((3, 5), (0, 0), (0, 10)) == 3
    x, y = to_local(35.8307, 128.7543, 35.8307, 128.7533)  # 경도 0.001 차이 ~ 90m
    assert 85 < x < 95 and abs(y) < 1e-6


def test_walk_route_turn_notice_and_arrive():
    walk = [((0, y), 0) for y in range(0, 15)]              # 북쪽으로 직진
    walk += [((0, 15 + i * 0.5), 0) for i in range(8)]      # 회전 지점 5m 전부터 -> 우회전 예고
    walk += [((x, 20), 90) for x in range(1, 19)]           # 동쪽으로 직진
    walk += [((19, 20), 90)]                                 # 도착
    assert run(Navigator(ROUTE), walk) == ["STRAIGHT", "RIGHT", "STRAIGHT", "ARRIVED"]


def test_wrong_direction_gives_uturn_and_side_turns():
    assert run(Navigator(ROUTE), [((0, 2), 180)]) == ["UTURN"]
    assert run(Navigator(ROUTE), [((0, 2), 270)]) == ["RIGHT"]   # 서쪽을 보고 있으면 오른쪽으로 돌아야 북쪽
    assert run(Navigator(ROUTE), [((0, 2), 90)]) == ["LEFT"]


def test_off_route_then_back_on_route():
    steps = [((0, 5), 0)] + [((10, 8), 0)] * 5 + [((6, 9), 0)] * 3 + [((2, 10), 0)] * 5
    # 10m 벗어남 -> 이탈. 6m 는 아직 복귀 기준(5m) 밖이라 유지. 2m 로 들어오면 복귀 알림 후 다시 방향 안내.
    assert run(Navigator(ROUTE), steps) == ["STRAIGHT", "OFF_ROUTE", "ON_ROUTE", "STRAIGHT"]


def test_dwell_ignores_short_heading_jitter():
    steps = [((0, 2), 0)] * 3 + [((0, 2), 60)] + [((0, 2), 0)] * 3   # 한 번 튄 방위각은 무시
    assert run(Navigator(ROUTE), steps) == ["STRAIGHT"]


def test_needs_two_waypoints():
    with pytest.raises(ValueError):
        Navigator([(0, 0)])


def walk_with_user(route, heading, speed=1.4, turn_dps=60, dt=0.1, limit=60):
    """안내대로 움직이는 사용자 모델: 좌/우회전 안내 동안 돌고, 안내 중엔 계속 걷는다."""
    nav, (x, y), cmds, cmd = Navigator(route), route[0], [], None
    for i in range(int(limit / dt)):
        if (c := nav.update((x, y), heading, i * dt)) is not None:
            cmd = c
            cmds.append(c)
        heading += {"LEFT": -turn_dps, "RIGHT": turn_dps, "UTURN": turn_dps}.get(cmd, 0) * dt
        if cmd == "ARRIVED":
            break
        x += speed * dt * math.sin(math.radians(heading))
        y += speed * dt * math.cos(math.radians(heading))
    return cmds


def test_early_turn_on_short_corridors_does_not_zigzag():
    # 6m 짜리 짧은 복도가 계단처럼 이어진 경로. 회전 예고를 듣고 미리 돌아도 반대 안내가 나오면 안 됨
    route = [(0, 0), (0, 6), (6, 6), (6, 12), (12, 12)]
    assert walk_with_user(route, 0) == ["STRAIGHT", "RIGHT", "STRAIGHT", "LEFT", "STRAIGHT", "RIGHT", "STRAIGHT", "ARRIVED"]


def test_user_facing_wrong_way_turns_once_then_arrives():
    assert walk_with_user(ROUTE, 120) == ["LEFT", "STRAIGHT", "RIGHT", "STRAIGHT", "ARRIVED"]
