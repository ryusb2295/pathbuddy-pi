import asyncio
import math

import pytest

from common import protocol as P
from device.feedback import Feedback, target_to_command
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
    assert P.decode(P.encode("STEP", 12, 270)) == ("STEP", ["12", "270"])
    assert P.decode(b"cmd:LEFT\r\n") == ("CMD", ["LEFT"])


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


@pytest.mark.parametrize("cmd", P.COMMANDS)
def test_screen_renders_every_command(cmd):
    img = Screen().render(cmd, 123.4, 5, True, 42)
    assert img.size == (240, 320)


@pytest.mark.parametrize("angle, cmd", [(0, "STRAIGHT"), (30, "STRAIGHT"), (-31, "RIGHT"), (90, "LEFT"),
                                        (149, "LEFT"), (150, "UTURN"), (-180, "UTURN")])
def test_target_angle_to_direction(angle, cmd):
    assert target_to_command(angle) == cmd  # + 는 왼쪽 (원래 앱의 TARGET 각도 규칙)


@pytest.mark.parametrize("angle", [0, 45, -90, 170])
def test_screen_renders_target_arrow(angle):
    assert Screen().render("TARGET", 87, 5, True, 20, 23, angle).size == (240, 320)
