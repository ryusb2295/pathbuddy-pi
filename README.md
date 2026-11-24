# PathBuddy — 웨어러블 디바이스 + 메인 서버

실내외 길안내 졸업작품의 **라즈베리파이 하드웨어 파트**와 **메인 서버**입니다. Flutter 앱은 [saessakzz](https://github.com/ryusb2295/saessakzz) 레포를 씁니다.

```
Flutter 앱 ──HTTP──▶ 메인 서버 (FastAPI :8000) ◀──TCP :9000──▶ Raspberry Pi 3
 실내/실외 길찾기       API 게이트웨이, PDR, 소켓 릴레이         MPU-9250, ST7789 LCD, 진동모터, 수동부저
```

## 구조

```
common/protocol.py     Pi <-> 서버 TCP 프로토콜 (줄 단위 텍스트)
device/
  main.py              Pi 메인 (센서 루프 / 통신 루프 / 화면 루프, asyncio)
  sensing.py           기울기 보상 방위각, 상보필터, 걸음 검출
  feedback.py          진동, 부저 알림 패턴
  ui.py                LCD 화면 렌더링 (PIL)
  calibrate.py         지자기 보정
  config.py            핀 배치, 설정
  hw/mpu9250.py        MPU-9250 + AK8963 I2C 드라이버
  hw/st7789.py         ST7789V SPI 드라이버
  hw/sim.py            PC 시뮬레이션용 하드웨어
server/
  main.py              FastAPI + TCP 릴레이
  pdr.py               보행자 추측항법
deploy/pathbuddy.service   부팅 시 자동 실행 (systemd)
```

## 배선 (BCM 번호 / 물리 핀)

| 부품 | 핀 | Raspberry Pi 3 |
|---|---|---|
| **MPU-9250** | VCC / GND | 3.3V (1) / GND (6) |
| | SDA / SCL | GPIO2 (3) / GPIO3 (5) |
| | AD0 | GND → 주소 0x68 |
| **ST7789V 2" 240×320** | VCC / GND | 3.3V (17) / GND (20) |
| | DIN(SDA) / CLK(SCL) | GPIO10 MOSI (19) / GPIO11 SCLK (23) |
| | CS | GPIO8 CE0 (24) |
| | DC / RST / BL | GPIO25 (22) / GPIO27 (13) / GPIO24 (18) |
| **수동부저** | + / − | GPIO18 (12) / GND (14) |
| **진동모터** | 모터 드라이버 IN | GPIO23 (16) |

> 진동모터를 GPIO 에 직접 연결하면 안 됩니다. GPIO 는 최대 16mA까지만 흘릴 수 있습니다. NPN 트랜지스터(2N2222 + 1kΩ 베이스 저항 + 플라이백 다이오드 1N4148)나 진동모터 모듈을 거쳐 연결하세요.
> LCD 모듈의 핀 이름은 판매처마다 조금씩 다릅니다(SDA=DIN, SCL=CLK, BLK=BL). 핀은 `device/config.py`에서 바꿀 수 있습니다.

## 라즈베리파이 설정

```bash
sudo raspi-config nonint do_i2c 0 && sudo raspi-config nonint do_spi 0
sudo apt install -y python3-smbus2 python3-spidev python3-gpiozero python3-lgpio \
                    python3-pil python3-numpy fonts-nanum i2c-tools
i2cdetect -y 1            # 0x68 이 보여야 정상

git clone <이 레포> ~/pathbuddy-pi && cd ~/pathbuddy-pi
python3 -m device.calibrate                        # 처음 1회: 30초 동안 8자로 돌리기
PB_SERVER=<서버 IP> python3 -m device.main         # 실행
```

부팅할 때 자동으로 실행하려면 `deploy/pathbuddy.service`에서 `PB_SERVER`를 바꾼 뒤 파일 상단 주석에 적힌 대로 등록합니다.

## PC에서 실행 (시뮬레이션 모드)

라즈베리파이가 없어도 PC에서 서버와 디바이스를 함께 띄워 전체 흐름을 확인할 수 있습니다. 시뮬레이션 모드에서는 디바이스가 제자리에서 천천히 돌며 0.5초마다 한 걸음씩 걷는 것처럼 센서 값을 만들어 냅니다. LCD 화면은 `out/lcd.png`로 저장되고, 진동과 부저는 콘솔에 출력됩니다.

```bash
pip install -r requirements-dev.txt
python -m server.main             # 터미널 1: HTTP :8000, 디바이스 TCP :9000
python -m device.main --sim       # 터미널 2
curl -X POST localhost:8000/api/devices/pi-01/command -H "Content-Type: application/json" -d '{"command":"LEFT"}'
curl localhost:8000/api/devices   # 방위, 걸음 수, PDR 위치, 응답시간 확인
pytest                            # 단위 테스트
```

VS Code에서는 실행 및 디버그(F5) 메뉴의 **Server + Device (sim)** 구성으로 두 프로세스를 함께 띄울 수 있습니다.

## 서버 API

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/api/devices` | 연결된 디바이스 목록 (방위, 걸음 수, PDR 위치, RTT) |
| GET | `/api/devices/{id}` | 디바이스 하나의 상태 |
| POST | `/api/devices/{id}/command` | `{"command": "STRAIGHT\|LEFT\|RIGHT\|UTURN\|OFF_ROUTE\|ON_ROUTE\|ARRIVED\|WAIT"}` |
| POST | `/api/devices/{id}/pdr/reset` | PDR 원점 초기화 |
| POST/GET | `/api/indoor_map` | 실내 지도 저장/조회 (기존 앱 호환) |
| POST | `/api/location` | 앱 GPS 위치 수신 (기존 앱 호환) |

## 알림 패턴

![LCD 화면](docs/lcd_preview.png)

| 명령 | LCD | 진동 / 부저 |
|---|---|---|
| STRAIGHT | ↑ 초록 | 짧게 1번 |
| LEFT | ← 파랑 | 짧게 2번 |
| RIGHT | → 파랑 | 길게 1번 |
| UTURN | ↓ 노랑 | 진동과 삐 소리 3번 |
| OFF_ROUTE | ! 빨강 | **복귀 명령이 올 때까지** 진동과 880Hz 경고음 반복 |
| ON_ROUTE | ↑ 초록 | 진동 정지, 높은 음 2번 |
| ARRIVED | ✓ 초록 | 도-미-솔 |

## 튜닝 포인트

- 방위가 틀어지면 `device/calibrate.py`를 다시 실행합니다. 보드를 장착한 방향이 다르면 `HEADING_OFFSET`을 조정합니다.
- 걸음 수가 과하거나 부족하면 `StepDetector(high, low)` 임계값을 조정합니다.
- 보폭은 `server/pdr.py`의 `PDR(step_length=0.7)`에서 사용자에 맞게 바꿉니다.
