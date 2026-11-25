"""라즈베리파이 <-> 메인 서버 TCP 프로토콜 (줄 단위 텍스트, UTF-8, '\n' 종료).

원래 졸작(pathbuddy 앱, final_test.py)이 쓰던 명령을 그대로 받는다. 각도는 모두 "+ 가 오른쪽".

Server -> Pi (앱이 /api/navi/direction 으로 보낸 문자열을 서버가 그대로 전달)
    ROUTE:<0~360>      다음 경로점의 절대 방위. Pi 가 자기 MPU 방위각을 빼서 화살표를 계속 돌림 (주 방식)
    REL:<각도>         받은 순간 기준 상대 각도. 그 뒤 몸을 돌린 만큼 Pi 가 보정
    ARROW:<각도>       고정 화살표 각도 (0 직진, 90 오른쪽, -90 왼쪽, 180 뒤)
    STRAIGHT | LEFT | RIGHT | BACK          고정 방향 (최종 앱의 발표용 명령)
    TARGET:<각도>      5월 앱 형식. 이것만 + 가 왼쪽
    OFF_ROUTE | DEVIATED    경로 이탈 -> 진동, 부저 반복
    NORMAL | ON_ROUTE       방향이 맞음 -> 알람 끔
    ARRIVED            도착
    NAV_STOP           안내 종료
    DIST:<m>           남은 거리 (화면 표시)
    PING:<ts_ms>       5초마다, 연결 확인과 응답 시간 측정
    명령 뒤에 |SEQ:<n> 이 붙으면 Pi 가 ACK, DONE 으로 응답 (성능 측정용)

Pi -> Server
    HELLO:<device_id>                              접속 직후 1회 (없어도 서버는 받아줌)
    PDR_DATA|AX:..|AY:..|AZ:..|YAW:..|STEP:<n>     0.15초마다 센서값, 방위각, 누적 걸음 수
    PONG:<ts_ms>, ACK:<n>, DONE:<n>
"""
import os

TCP_PORT = int(os.getenv("PB_TCP_PORT", "9999"))

FIXED_ANGLES = {"STRAIGHT": 0, "RIGHT": 90, "LEFT": -90, "BACK": 180}
ALERT_ON = {"OFF_ROUTE", "DEVIATED", "ALERT:DEVIATED"}
ALERT_OFF = {"NORMAL", "ON_ROUTE", "ALERT:NORMAL"}


def encode(kind: str, *args) -> bytes:
    return (":".join([kind, *map(str, args)]) + "\n").encode()


def decode(line: str | bytes) -> tuple[str, list[str]]:
    if isinstance(line, bytes):
        line = line.decode("utf-8", errors="ignore")
    kind, *args = line.strip().split(":")
    return kind.upper(), args


def split_fields(line: str | bytes) -> tuple[str, dict[str, str]]:
    """'PDR_DATA|AX:0.01|YAW:87' 또는 'LEFT|SEQ:3' -> ('PDR_DATA', {'AX': '0.01', 'YAW': '87'})."""
    if isinstance(line, bytes):
        line = line.decode("utf-8", errors="ignore")
    head, *rest = line.strip().split("|")
    fields = {}
    for part in rest:
        k, _, v = part.partition(":")
        fields[k.strip().upper()] = v.strip()
    return head.strip(), fields


def wrap180(a: float) -> float:
    return (a + 180) % 360 - 180


def is_valid_command(cmd: str) -> bool:
    """앱이 보낸 명령이 Pi 가 아는 형식인지. 이상한 문자열이 Pi 로 가지 않게 서버에서 거름."""
    head, _ = split_fields(cmd)
    key = head.upper()
    if key in FIXED_ANGLES or key in ALERT_ON or key in ALERT_OFF or key in ("ARRIVED", "NAV_STOP", "WAIT"):
        return True
    kind, _, value = key.partition(":")
    if kind in ("ROUTE", "BEARING", "REL", "ARROW", "TARGET", "DIST"):
        try:
            float(value)
            return True
        except ValueError:
            return False
    return False
