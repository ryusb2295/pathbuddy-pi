"""디바이스 설정. 환경변수로 덮어쓸 수 있는 값은 PB_* 로 표시."""
import json
import os
from pathlib import Path

DEVICE_ID = os.getenv("PB_DEVICE_ID", "pi-01")
SERVER_HOST = os.getenv("PB_SERVER", "127.0.0.1")
SERVER_PORT = int(os.getenv("PB_SERVER_PORT", "9999"))  # 원래 졸작 서버 포트

# ---- 핀 배치 (BCM 번호). 원래 졸작 배선(final_test.py, Seengreat 예제 main.py)과 같음 --------
# MPU-9250 : I2C1  SDA=GPIO2(물리3), SCL=GPIO3(물리5), VCC=3.3V(물리1)
I2C_BUS = 1
MPU_ADDR = 0x68             # AD0=GND. AD0=3.3V 이면 0x69

# ST7789V 2" 240x320 : SPI0  DIN=GPIO10(19), CLK=GPIO11(23), CS=CE0 GPIO8(24)
LCD_SPI_PORT, LCD_SPI_CS = 0, 0
PIN_LCD_DC = 25             # 물리 22 (wiringPi 6번)
PIN_LCD_RST = 22            # 물리 15 (Seengreat 예제의 wiringPi 3번)
PIN_LCD_BL = 24             # 물리 18 (wiringPi 5번)
LCD_W, LCD_H = 240, 320
LCD_SPI_HZ = 16_000_000     # 화면이 깨지면 4MHz(제조사 예제 값)로 낮출 것

PIN_BUZZER = 27             # 물리 13, 수동부저(+) -> GPIO, (-) -> GND
PIN_MOTOR = 17              # 물리 11, 트랜지스터나 진동모터 모듈 IN 핀 (모터를 GPIO에 직결 금지)

# ---- 센서 처리 ----------------------------------------------------------
IMU_HZ = 50
HEADING_ALPHA = 0.98        # 상보필터: 자이로 비중
DECLINATION = -8.5          # 자기편각(도). 경산/대구 기준 약 -8.5°
HEADING_OFFSET = 0.0        # 보드 장착 방향 보정(도)

MAG_CAL_FILE = Path(__file__).with_name("mag_cal.json")


def load_mag_cal() -> dict:
    """python -m device.calibrate 로 만든 하드/소프트아이언 보정값. 없으면 무보정."""
    if MAG_CAL_FILE.exists():
        return json.loads(MAG_CAL_FILE.read_text())
    return {"offset": [0.0, 0.0, 0.0], "scale": [1.0, 1.0, 1.0]}
