import asyncio
import math

import pytest

from common import protocol as P
from device.feedback import Feedback
from device.nav import WatchNav, angle_to_command
from device.sensing import HeadingFilter, StepDetector, ang_diff, tilt_heading
from device.ui import Screen


def field(heading_deg, H=25, V=40):
    """기기가 heading 방향을 향할 때 평평한 상태에서 읽히는 자기장 (x=전방, y=왼쪽, z=위)."""
    r = math.radians(heading_deg)
    return (H * math.cos(r), H * math.sin(r), -V)


@pytest.mark.parametrize("h", [0, 45, 90, 180, 270, 359])
def test_tilt_heading_flat(h):
    assert abs(ang_diff(tilt_heading((0, 0, 1), field(h)), h)) < 0.01


def test_tilt_heading_compensates_pitch():
    # 북쪽을 보며 앞으로 30° 숙임: 중력/자기장 둘 다 y축 기준으로 회전시킨다
    p = math.radians(30)
    rot = lambda v: (v[0] * math.cos(p) - v[2] * math.sin(p), v[1], v[0] * math.sin(p) + v[2] * math.cos(p))
    assert abs(ang_diff(tilt_heading(rot((0, 0, 1)), rot(field(0))), 0)) < 0.01


def test_tilt_heading_freefall_is_none():
    assert tilt_heading((0, 0, 0.1), field(0)) is None


def test_heading_filter_wraps_and_follows_gyro():
    hf = HeadingFilter(alpha=1.0)  # 자이로만
    hf.update(0, 350, 0.02)
    for _ in range(50):  # -20dps(시계방향) 1초
        h = hf.update(-20, None, 0.02)
    assert abs(ang_diff(h, 10)) < 0.01


def test_heading_filter_converges_to_mag():
    hf = HeadingFilter(alpha=0.9)
    hf.update(0, 0, 0.02)
    for _ in range(200):
        h = hf.update(0, 90, 0.02)
    assert abs(ang_diff(h, 90)) < 0.5


def test_step_detector_counts_peaks_and_ignores_noise():
    sd, t, steps = StepDetector(), 0.0, 0
    for i in range(250):  # 5초, 50Hz, 0.5초마다 피크
        t = i * 0.02
        a = 1.3 if (t % 0.5) < 0.06 else 1.0 + 0.01 * math.sin(i)
        steps += sd.update(a, t)
    assert steps == 10


def test_protocol_roundtrip():
    assert P.decode(P.encode("PONG", 12)) == ("PONG", ["12"])
    assert P.split_fields(b"PDR_DATA|AX:0.01|YAW:87.5|STEP:3\r\n") == ("PDR_DATA", {"AX": "0.01", "YAW": "87.5", "STEP": "3"})
    assert P.split_fields("LEFT|SEQ:7") == ("LEFT", {"SEQ": "7"})


class FakePWM:  # gpiozero.PWMOutputDevice 의 value/frequency 만 흉내
    value, frequency = 0, 0


def test_feedback_off_route_repeats_until_next_command():
    async def go():
        buz, mot = FakePWM(), FakePWM()
        fb = Feedback(buz, mot)
        fb.play("OFF_ROUTE")
        await asyncio.sleep(1.0)  # 0.6초 주기 -> 반복 중이어야 함
        assert not fb._task.done()
        fb.play("ON_ROUTE")
        await asyncio.sleep(0.5)
        assert fb._task.done() and buz.value == 0 and mot.value == 0
    asyncio.run(go())


@pytest.mark.parametrize("view", ["WAIT", "ARROW", "OFF_ROUTE", "ON_ROUTE", "ARRIVED"])
def test_screen_renders_every_view(view):
    assert Screen().render(view, 123.4, 5, True, 42, 23, 30).size == (240, 320)


@pytest.mark.parametrize("angle", [0, 45, -90, 170, -179])
def test_screen_renders_arrow_angles(angle):
    assert Screen().render("ARROW", 87, 5, True, 20, 23, angle).size == (240, 320)


@pytest.mark.parametrize("angle, cmd", [(0, "STRAIGHT"), (30, "STRAIGHT"), (-31, "LEFT"), (90, "RIGHT"),
                                        (149, "RIGHT"), (150, "UTURN"), (-180, "UTURN")])
def test_angle_to_direction(angle, cmd):
    assert angle_to_command(angle) == cmd  # + 가 오른쪽


def test_route_arrow_follows_wrist_heading():
    """ROUTE 는 경로 절대 방위. 손목(MPU) 방향이 바뀌면 화살표가 바로 따라 돌아야 함."""
    nav = WatchNav()
    nav.apply("ROUTE:90", heading=0)
    assert nav.view() == "ARROW" and nav.angle(0) == 90      # 북쪽 보는 중 -> 오른쪽 90
    assert nav.angle(90) == 0                                  # 동쪽으로 돌면 -> 직진
    assert nav.angle(180) == -90                               # 남쪽 보면 -> 왼쪽 90


def test_rel_is_corrected_by_turning_and_target_sign_is_flipped():
    nav = WatchNav()
    nav.apply("REL:90", heading=10)        # 받은 순간 오른쪽 90
    assert nav.angle(10) == 90 and nav.angle(100) == 0   # 오른쪽으로 90 돌면 직진
    nav.apply("TARGET:30", heading=0)      # 5월 앱 형식: + 가 왼쪽
    assert nav.angle(0) == -30


def test_fixed_commands_alert_and_arrival():
    nav = WatchNav()
    assert nav.apply("LEFT", 0) is None and nav.angle(123) == -90   # 고정 방향은 몸을 돌려도 그대로
    assert nav.apply("OFF_ROUTE", 0) == "OFF_ROUTE" and nav.view() == "OFF_ROUTE"
    assert nav.apply("ROUTE:0", 0) is None and nav.view() == "OFF_ROUTE"   # 경고 중엔 경고 화면 유지
    assert nav.apply("NORMAL", 0) == "ON_ROUTE" and nav.view() == "ARROW"
    assert nav.apply("NORMAL", 0) is None                                  # 이미 정상이면 아무 일 없음
    nav.apply("DIST:23.6", 0)
    assert nav.remaining == 24
    assert nav.apply("ARRIVED", 0) == "ARRIVED" and nav.view() == "ARRIVED" and nav.remaining is None
    assert nav.apply("NAV_STOP", 0) == "WAIT" and nav.angle(0) is None
    assert nav.apply("ROUTE:abc", 0) is None  # 형식이 틀리면 무시
