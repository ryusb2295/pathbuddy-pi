"""라즈베리파이 워치 메인: 센서 -> 서버(PDR_DATA), 서버 명령 -> LCD 화살표, 진동, 부저.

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
from device.feedback import Feedback
from device.nav import WatchNav, angle_to_command
from device.sensing import HeadingFilter, StepDetector, tilt_heading
from device.ui import Screen

log = logging.getLogger("device")


class State:
    def __init__(self):
        self.heading = 0.0
        self.accel = (0.0, 0.0, 1.0)
        self.steps = 0
        self.connected = False
        self.rtt_ms = None
        self.nav = WatchNav()
        self.dirty = asyncio.Event()  # 화면 즉시 갱신 요청
        self.done_seq = None          # 화면에 반영되면 서버에 DONE 으로 알릴 명령 번호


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
    buzzer = PWMOutputDevice(config.PIN_BUZZER, initial_value=0, frequency=2000)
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
    last = sent = time.monotonic()
    while True:
        accel, gyro, mag = imu.read()
        now = time.monotonic()
        dt, last = now - last, now

        h = hf.update(gyro[2], tilt_heading(accel, mag), dt)
        st.heading = (h + config.HEADING_OFFSET + config.DECLINATION) % 360
        st.accel = accel
        if sd.update(math.sqrt(sum(v * v for v in accel)), now):
            st.steps += 1

        # 원래 졸작과 같은 PDR_DATA 형식에 누적 걸음 수만 덧붙임. 0.15초마다
        if st.connected and now - sent >= 0.15:
            ax, ay, az = accel
            enqueue(outbox, f"PDR_DATA|AX:{ax:.2f}|AY:{ay:.2f}|AZ:{az:.2f}|YAW:{st.heading:.1f}|STEP:{st.steps}\n".encode())
            sent = now
        await asyncio.sleep(max(0.0, period - (time.monotonic() - now)))


async def _sender(writer, outbox):
    while True:
        writer.write(await outbox.get())
        await writer.drain()


async def net_loop(st, outbox, on_command):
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
                head, fields = P.split_fields(line)
                if head.upper().startswith("PING:"):
                    ts, _, rtt = head[5:].partition(":")
                    writer.write(P.encode("PONG", ts))
                    if rtt.isdigit():  # 서버가 직전 RTT 를 같이 알려줌
                        st.rtt_ms = int(rtt)
                elif head:
                    seq = fields.get("SEQ")
                    on_command(head, seq)
                    if seq:  # 진동, 부저는 on_command 에서 이미 시작됨 -> 바로 수신 확인
                        writer.write(P.encode("ACK", seq))
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError) as e:
            log.warning("연결 끊김: %s", e)
        finally:
            sender.cancel()
            writer.close()
            st.connected = False
            st.dirty.set()


async def arrow_loop(st, feedback, imu, sim):
    """ROUTE 모드에서는 손목을 돌릴 때마다 화살표 각도가 바뀌므로 0.1초마다 확인.
    화살표는 계속 돌리지만 진동은 직진/왼쪽/오른쪽/뒤 분류가 바뀔 때만."""
    last_cmd, prev_view = None, None
    while True:
        angle = st.nav.angle(st.heading)
        view = st.nav.view()
        if angle is None or view != "ARROW":
            last_cmd = None
        else:
            cmd = angle_to_command(angle)
            if cmd != last_cmd:
                log.info("방향 안내: %s (%+.0f도)", cmd, angle)
                if prev_view != "OFF_ROUTE":  # 복귀음이 바로 끊기지 않게, 복귀 직후 방향 진동은 건너뜀
                    feedback.play(cmd)
                last_cmd = cmd
        prev_view = view
        if sim:
            # 시뮬레이션 사용자는 손목 방향에 따라 바뀌는 화살표(ROUTE, REL)를 보고만 돈다
            imu.steer(angle if st.nav.mode in ("ROUTE", "REL") else None, st.nav.mode not in ("WAIT", "ARRIVED"))
        await asyncio.sleep(0.1)


async def ui_loop(lcd, st, outbox):
    screen = Screen(config.LCD_W, config.LCD_H)
    shown, drawn_at = None, 0.0
    while True:
        try:
            await asyncio.wait_for(st.dirty.wait(), 0.15)
        except asyncio.TimeoutError:
            angle = st.nav.angle(st.heading)
            turned = angle is not None and (shown is None or abs(P.wrap180(angle - shown)) >= 2)
            # 명령이 없으면 화살표가 2도 넘게 돌았거나 1초가 지났을 때만 다시 그림 (SPI 전송을 아끼려고)
            if not turned and time.monotonic() - drawn_at < 1.0:
                continue
        st.dirty.clear()
        seq, st.done_seq = st.done_seq, None
        angle = st.nav.angle(st.heading)
        args = (st.nav.view(), st.heading, st.steps, st.connected, st.rtt_ms, st.nav.remaining, angle)
        try:
            # 그리기와 SPI 전송은 스레드에서. 이벤트 루프(센서 50Hz)를 막지 않도록
            await asyncio.to_thread(lambda: lcd.show(screen.render(*args)))
            shown, drawn_at = angle, time.monotonic()
        except Exception:  # 화면 오류로 기기 전체가 죽으면 진동, 부저 안내까지 끊기므로 로그만 남기고 계속
            log.exception("LCD 갱신 실패")
        if seq:
            enqueue(outbox, P.encode("DONE", seq))


async def run(sim):
    imu, lcd, buzzer, motor = build_hw(sim)
    st = State()
    feedback = Feedback(buzzer, motor)
    outbox = asyncio.Queue(maxsize=500)

    def on_command(line, seq=None):
        event = st.nav.apply(line, st.heading)
        if not line.upper().startswith("DIST:"):
            log.info("명령 수신: %s", line)
        st.done_seq = seq
        st.dirty.set()
        if event:
            feedback.play(event)  # 이탈 경고 반복, 복귀음, 도착음. WAIT 는 소리 끔

    lcd.show(Screen(config.LCD_W, config.LCD_H).render("WAIT", 0, 0, False))
    log.info("자이로 영점 보정 중... 기기를 움직이지 마세요")
    await asyncio.to_thread(imu.calibrate_gyro)
    try:
        await asyncio.gather(sensor_loop(imu, st, outbox), net_loop(st, outbox, on_command),
                             arrow_loop(st, feedback, imu, sim), ui_loop(lcd, st, outbox))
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
