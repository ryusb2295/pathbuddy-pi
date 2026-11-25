"""라즈베리파이 메인: 센서 -> 서버 전송, 서버 명령 -> LCD/진동/부저.

    PB_SERVER=<서버 IP> python3 -m device.main     # 라즈베리파이 실제 하드웨어
    python -m device.main --sim                      # PC 시뮬레이션 (LCD 화면은 out/lcd.png)
"""
import argparse
import asyncio
import logging
import math
import socket
import time

from common import protocol as P
from device import config
from device.feedback import Feedback, target_to_command
from device.sensing import HeadingFilter, StepDetector, ang_diff, tilt_heading
from device.ui import Screen

log = logging.getLogger("device")


class State:
    def __init__(self):
        self.cmd = "WAIT"
        self.heading = 0.0
        self.steps = 0
        self.connected = False
        self.rtt_ms = None
        self.dirty = asyncio.Event()  # 화면 즉시 갱신 요청
        self.done_seq = None          # 화면에 반영되면 서버에 DONE 으로 알릴 명령 번호
        self.remaining = None         # 목적지까지 남은 거리(m), 길안내 중일 때만
        self.target = None            # 앱이 보낸 목표 방향 각도 (+ 왼쪽, - 오른쪽)
        self.target_cmd = None        # 그 각도의 분류 (직진/좌/우/뒤돌기). 바뀔 때만 진동


def build_hw(sim):
    if sim:
        from device.hw.sim import SimIMU, SimLCD, SimPWM
        return SimIMU(), SimLCD(config.LCD_W, config.LCD_H), SimPWM("buzzer"), SimPWM("motor")

    # 하드웨어 라이브러리는 라즈베리파이에만 있으므로 여기서 import
    from gpiozero import PWMOutputDevice
    from device.hw.mpu9250 import MPU9250
    from device.hw.st7789 import ST7789
    imu = MPU9250(config.I2C_BUS, config.MPU_ADDR, config.load_mag_cal())
    lcd = ST7789(config.LCD_SPI_PORT, config.LCD_SPI_CS, config.PIN_LCD_DC, config.PIN_LCD_RST,
                 config.PIN_LCD_BL, config.LCD_W, config.LCD_H, config.LCD_SPI_HZ)
    buzzer = PWMOutputDevice(config.PIN_BUZZER, initial_value=0, frequency=880)
    motor = PWMOutputDevice(config.PIN_MOTOR, initial_value=0, frequency=200)
    return imu, lcd, buzzer, motor


def enqueue(outbox, msg):
    try:
        outbox.put_nowait(msg)
    except asyncio.QueueFull:
        pass  # 오래 끊겨 있으면 최신이 아닌 데이터는 버린다


async def sensor_loop(imu, st, outbox):
    hf, sd = HeadingFilter(config.HEADING_ALPHA), StepDetector()
    period = 1 / config.IMU_HZ
    last = time.monotonic()
    sent_h, sent_t = None, 0.0
    while True:
        accel, gyro, mag = imu.read()
        now = time.monotonic()
        dt, last = now - last, now

        h = hf.update(gyro[2], tilt_heading(accel, mag), dt)
        st.heading = (h + config.HEADING_OFFSET + config.DECLINATION) % 360

        if sd.update(math.sqrt(sum(v * v for v in accel)), now):
            st.steps += 1
            enqueue(outbox, P.encode("STEP", st.steps, round(st.heading) % 360))

        changed = sent_h is None or abs(ang_diff(st.heading, sent_h)) >= 1
        if st.connected and ((changed and now - sent_t >= 0.2) or now - sent_t >= 1.0):
            enqueue(outbox, P.encode("HEADING", round(st.heading) % 360))
            sent_h, sent_t = st.heading, now

        await asyncio.sleep(max(0.0, period - (time.monotonic() - now)))


async def _sender(writer, outbox):
    while True:
        writer.write(await outbox.get())
        await writer.drain()


async def net_loop(st, outbox, on_command, on_target):
    backoff = 1
    while True:
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(config.SERVER_HOST, config.SERVER_PORT), 5)
        except (OSError, asyncio.TimeoutError) as e:
            log.warning("서버 연결 실패 %s:%s (%s), %ds 후 재시도", config.SERVER_HOST, config.SERVER_PORT, e, backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30)
            continue

        backoff = 1
        sock = writer.get_extra_info("socket")
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)  # 짧은 메시지 지연(Nagle) 제거
        writer.write(P.encode("HELLO", config.DEVICE_ID))
        st.connected = True
        st.dirty.set()
        log.info("서버 연결됨 %s:%s", config.SERVER_HOST, config.SERVER_PORT)
        sender = asyncio.create_task(_sender(writer, outbox))
        try:
            while True:
                # 서버는 5초마다 PING 을 보낸다. 15초 동안 아무것도 없으면 죽은 연결로 본다.
                line = await asyncio.wait_for(reader.readline(), 15)
                if not line:
                    break
                kind, args = P.decode(line)
                if kind == "CMD" and args and args[0] in P.COMMANDS:
                    seq = args[1] if len(args) > 1 else None
                    on_command(args[0], seq)
                    if seq:  # 진동/부저는 on_command 에서 이미 시작됨 -> 바로 수신 확인
                        writer.write(P.encode("ACK", seq))
                elif kind == "TARGET" and args and args[0].lstrip("-").isdigit():
                    on_target(int(args[0]))
                elif kind == "DIST" and args and args[0].isdigit():
                    st.remaining = int(args[0])
                    st.dirty.set()
                elif kind == "PING" and args:
                    writer.write(P.encode("PONG", *args))
                    if len(args) > 1 and args[1].isdigit():  # 서버가 직전 RTT 를 같이 알려줌 (첫 PING 은 빈 값)
                        st.rtt_ms = int(args[1])
                else:
                    log.debug("알 수 없는 메시지: %r", line)
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError) as e:
            log.warning("연결 끊김: %s", e)
        finally:
            sender.cancel()
            writer.close()
            st.connected = False
            st.dirty.set()


async def ui_loop(lcd, st, outbox):
    screen = Screen(config.LCD_W, config.LCD_H)
    while True:
        try:
            await asyncio.wait_for(st.dirty.wait(), 0.5)  # 명령이 오면 즉시, 아니면 0.5초마다 (방위 표시)
        except asyncio.TimeoutError:
            pass
        st.dirty.clear()
        seq, st.done_seq = st.done_seq, None
        try:
            args = (st.cmd, st.heading, st.steps, st.connected, st.rtt_ms, st.remaining, st.target)
            # 그리기와 SPI 전송은 스레드에서. 이벤트 루프(센서 50Hz)를 막지 않도록
            await asyncio.to_thread(lambda: lcd.show(screen.render(*args)))
        except Exception:  # 화면 오류로 기기 전체가 죽으면 진동, 부저 안내까지 끊기므로 로그만 남기고 계속
            log.exception("LCD 갱신 실패")
        if seq:
            enqueue(outbox, P.encode("DONE", seq))


async def run(sim):
    imu, lcd, buzzer, motor = build_hw(sim)
    st = State()
    feedback = Feedback(buzzer, motor)
    outbox = asyncio.Queue(maxsize=500)

    def on_command(cmd, seq=None):
        log.info("명령 수신: %s", cmd)
        st.cmd = cmd
        st.done_seq = seq
        if cmd in ("WAIT", "ARRIVED"):
            st.remaining = st.target = st.target_cmd = None
        if cmd == "ON_ROUTE":
            st.target_cmd = None  # 복귀 후 첫 방향 안내는 다시 진동으로 알림
        if sim:
            imu.on_command(cmd)  # 시뮬레이션 사용자가 안내대로 돌고 걷게 함
        st.dirty.set()
        feedback.play(cmd)

    def on_target(angle):
        st.target = angle
        if st.cmd == "OFF_ROUTE":
            return  # 이탈 경고는 앱이 복귀를 보낼 때까지 유지
        st.cmd = "TARGET"
        if sim:
            imu.on_target(angle)
        cmd = target_to_command(angle)
        if cmd != st.target_cmd:  # 화살표는 매번 돌리지만 진동은 방향 분류가 바뀔 때만
            log.info("방향 안내: %s (%+d도)", cmd, angle)
            st.target_cmd = cmd
            feedback.play(cmd)
        st.dirty.set()

    lcd.show(Screen(config.LCD_W, config.LCD_H).render("WAIT", 0, 0, False))
    log.info("자이로 영점 보정 중... 기기를 움직이지 마세요")
    await asyncio.to_thread(imu.calibrate_gyro)
    try:
        await asyncio.gather(sensor_loop(imu, st, outbox), net_loop(st, outbox, on_command, on_target), ui_loop(lcd, st, outbox))
    finally:
        for dev in (buzzer, motor, lcd, imu):
            dev.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sim", action="store_true", help="라즈베리파이 없이 PC에서 시뮬레이션으로 실행")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    try:
        asyncio.run(run(args.sim))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
