"""라즈베리파이 <-> 메인 서버 TCP 프로토콜 (줄 단위 텍스트, UTF-8, '\n' 종료).

Pi -> Server
    HELLO:<device_id>            접속 직후 1회
    HEADING:<0~359>              방위각(도), 변화가 있을 때 최대 5Hz / 최소 1Hz
    STEP:<누적걸음수>:<방위각>     걸음 감지 시
    PONG:<ts_ms>                 PING 응답 (지연시간 측정)
    ACK:<seq>                    명령 수신 즉시 (진동/부저 시작 시점)
    DONE:<seq>                   명령이 LCD 화면에 반영된 직후

Server -> Pi
    TARGET:<-180~180>            앱이 정한 목표 방향(도). + 왼쪽, - 오른쪽. 앱이 3도 이상 바뀔 때 보냄
    CMD:<COMMAND>:<seq>          COMMANDS 중 하나, seq 는 응답 추적용 번호
    PING:<ts_ms>                 5초마다 (연결 생존 확인 겸 RTT 측정)
    DIST:<m>                     목적지까지 남은 거리(앱이 계산)
"""

import os

COMMANDS = ("WAIT", "STRAIGHT", "LEFT", "RIGHT", "UTURN", "OFF_ROUTE", "ON_ROUTE", "ARRIVED")

TCP_PORT = int(os.getenv("PB_TCP_PORT", "9000"))


def encode(kind: str, *args) -> bytes:
    return (":".join([kind, *map(str, args)]) + "\n").encode()


def decode(line: str | bytes) -> tuple[str, list[str]]:
    if isinstance(line, bytes):
        line = line.decode("utf-8", errors="ignore")
    kind, *args = line.strip().split(":")
    return kind.upper(), args
