# PathBuddy (라즈베리파이 + 메인 서버)

실내외 길안내 졸업작품에서 하드웨어와 서버를 맡은 레포입니다.
사용자가 허리나 손목에 차는 라즈베리파이 기기가 방향을 재고, 서버가 보내 준 안내를 LCD 화살표와 진동, 부저로 알려 줍니다.
앱(Flutter)은 [saessakzz](https://github.com/ryusb2295/saessakzz) 레포에 따로 있습니다.

## 팀

| 이름 | 맡은 부분 |
|---|---|
| 류승범 | MPU-9250 센서, LCD 디스플레이 제어 |
| 김남현 | 보행자 추측 항법(PDR), 알림 모듈 |
| 정시현 | 메인 서버, 도면 앱 |

## 전체 구조

```
Flutter 앱 ──HTTP──▶ 메인 서버 (FastAPI :8000) ◀──TCP :9000──▶ Raspberry Pi 3
GPS, 실내 경로        경로 안내 판단, PDR, 릴레이           MPU-9250, ST7789 LCD, 진동모터, 부저
```

1. 앱이 서버에 경로(웨이포인트 목록)를 올립니다.
2. 라즈베리파이는 방위각과 걸음 수를 계속 서버로 보냅니다.
3. 서버는 현재 위치(실외는 앱 GPS, 실내는 PDR)와 방위각을 경로와 비교해서 직진, 좌회전 같은 명령을 정합니다.
4. 명령을 받은 라즈베리파이가 LCD에 화살표를 띄우고 진동과 부저로 알려 줍니다.

## 기술 스택

| 구분 | 사용한 것 |
|---|---|
| 하드웨어 | Raspberry Pi 3, MPU-9250(9축 IMU), ST7789V 2인치 240x320 IPS LCD, 진동모터, 수동부저 |
| 디바이스 | Python 3, asyncio, smbus2(I2C), spidev(SPI), gpiozero(PWM), Pillow, NumPy |
| 서버 | Python 3, FastAPI, Uvicorn, asyncio TCP 서버 |
| 통신 | 앱과 서버는 HTTP(JSON), 서버와 기기는 TCP 줄 단위 텍스트 프로토콜 |
| 테스트 | pytest |

센서와 LCD 드라이버는 라이브러리를 따로 쓰지 않고 데이터시트의 레지스터 맵을 보고 직접 짰습니다.
Adafruit 라이브러리는 Blinka 같은 의존성이 줄줄이 따라와서, smbus2와 spidev만으로 처리하는 쪽이 라즈베리파이 3에서 더 가볍습니다.

## 폴더 구조

```
common/protocol.py     기기와 서버가 같이 쓰는 TCP 프로토콜 정의
device/
  main.py              기기 메인. 센서 루프, 통신 루프, 화면 루프를 asyncio로 같이 돌림
  sensing.py           기울기 보상 방위각, 상보필터, 걸음 검출
  feedback.py          명령별 진동, 부저 패턴
  ui.py                LCD 화면 그리기
  calibrate.py         지자기 보정
  config.py            핀 번호와 설정값
  hw/mpu9250.py        MPU-9250 + AK8963 I2C 드라이버
  hw/st7789.py         ST7789V SPI 드라이버
  hw/sim.py            PC에서 돌려 볼 때 쓰는 시뮬레이션 하드웨어
server/
  main.py              FastAPI 서버 + TCP 릴레이
  navigator.py         경로 안내 판단
  pdr.py               보행자 추측 항법
scripts/measure.py     성능 측정
deploy/pathbuddy.service   부팅할 때 자동 실행(systemd)
```

## 배선

BCM 번호 기준이고, 괄호 안은 물리 핀 번호입니다.

| 부품 | 핀 | Raspberry Pi 3 |
|---|---|---|
| MPU-9250 | VCC / GND | 3.3V (1) / GND (6) |
| | SDA / SCL | GPIO2 (3) / GPIO3 (5) |
| | AD0 | GND (주소 0x68) |
| ST7789V LCD | VCC / GND | 3.3V (17) / GND (20) |
| | DIN(SDA) / CLK(SCL) | GPIO10 MOSI (19) / GPIO11 SCLK (23) |
| | CS | GPIO8 CE0 (24) |
| | DC / RST / BL | GPIO25 (22) / GPIO27 (13) / GPIO24 (18) |
| 수동부저 | + / - | GPIO18 (12) / GND (14) |
| 진동모터 | 드라이버 IN | GPIO23 (16) |

주의할 점
- 진동모터는 GPIO에 바로 물리면 안 됩니다. GPIO 핀 하나가 흘릴 수 있는 전류가 16mA 정도라서 NPN 트랜지스터(2N2222, 베이스 저항 1kΩ, 다이오드 1N4148)나 진동모터 모듈을 거쳐야 합니다.
- LCD 모듈은 파는 곳마다 핀 이름이 조금씩 다릅니다(SDA=DIN, SCL=CLK, BLK=BL). 핀을 바꾸려면 `device/config.py`를 고치면 됩니다.
- MPU-9250이라고 팔면서 실제로는 지자기 센서가 없는 MPU6500 보드가 꽤 있습니다. 이런 보드면 실행할 때 `WHO_AM_I` 오류가 납니다.

## 라즈베리파이에서 실행

```bash
sudo raspi-config nonint do_i2c 0 && sudo raspi-config nonint do_spi 0
sudo apt install -y python3-smbus2 python3-spidev python3-gpiozero python3-lgpio \
                    python3-pil python3-numpy fonts-nanum i2c-tools
i2cdetect -y 1            # 68이 보이면 배선 정상

git clone https://github.com/ryusb2295/pathbuddy-pi.git ~/pathbuddy-pi && cd ~/pathbuddy-pi
python3 -m device.calibrate                    # 처음 한 번, 30초 동안 기기를 8자로 돌리기
PB_SERVER=<서버 IP> python3 -m device.main
```

부팅하자마자 켜지게 하려면 `deploy/pathbuddy.service`에서 `PB_SERVER`를 서버 IP로 바꾸고, 파일 맨 위 주석대로 등록하면 됩니다.

## PC에서 실행 (시뮬레이션 모드)

라즈베리파이가 없을 때 개발하려고 만든 모드입니다. 기기가 제자리에서 천천히 돌면서 0.5초에 한 걸음씩 걷는 것처럼 센서 값을 만들어 냅니다. LCD 화면은 `out/lcd.png`로 저장되고, 진동과 부저는 콘솔에 찍힙니다.

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt

python -m server.main             # 터미널 1
python -m device.main --sim       # 터미널 2
```

VS Code에서는 F5 메뉴의 `Server + Device (sim)`을 고르면 두 개가 같이 뜹니다.
명령은 브라우저에서 [localhost:8000/docs](http://localhost:8000/docs)를 열고 직접 보내 보면 됩니다.

테스트는 `pytest`로 돌립니다(방위각 계산, 걸음 검출, PDR, 경로 안내 판단, API).

## 경로 안내 판단

`server/navigator.py`에서 위치와 방위각이 들어올 때마다 아래 순서로 판단합니다.

1. 마지막 웨이포인트 3m 안이면 `ARRIVED`
2. 지금 따라가는 구간에서 8m 넘게 벗어나면 `OFF_ROUTE`. 다시 5m 안으로 들어오면 `ON_ROUTE`를 한 번 보내고 방향 안내로 돌아갑니다. 이탈 기준과 복귀 기준을 다르게 둬서, 경계에 서 있을 때 알림이 계속 바뀌지 않게 했습니다.
3. 다음 웨이포인트 방향과 지금 보는 방향의 차이가 135도 넘으면 `UTURN`, 오른쪽으로 45도 넘으면 `RIGHT`, 왼쪽으로 45도 넘으면 `LEFT`
4. 방향이 맞으면 `STRAIGHT`. 다만 회전 지점 5m 전부터는 미리 `LEFT`나 `RIGHT`로 안내합니다.

센서 값이 잠깐 튀어서 안내가 바뀌는 걸 막으려고, 같은 판단이 0.6초 이상 유지돼야 명령을 바꿉니다. 도착과 복귀는 바로 보냅니다.
실내는 PDR 좌표(미터)로, 실외는 GPS 위경도를 시작점 기준 미터 좌표로 바꿔서 같은 로직으로 처리합니다.

## 서버 API

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/api/devices` | 기기 목록과 상태(방위, 걸음 수, PDR 위치, 응답 시간, 안내 상태) |
| GET | `/api/devices/{id}` | 기기 하나 상태 |
| POST | `/api/devices/{id}/route` | 경로 설정. 아래 예시 참고 |
| DELETE | `/api/devices/{id}/route` | 안내 종료 |
| POST | `/api/devices/{id}/position` | GPS 위치 갱신 `{"lat": .., "lon": ..}` |
| POST | `/api/devices/{id}/command` | 명령 직접 보내기 `{"command": "LEFT"}`. `"wait": true`면 화면 반영까지 기다렸다가 지연시간을 돌려줌 |
| POST | `/api/devices/{id}/pdr/reset` | PDR 위치 초기화 |
| POST, GET | `/api/indoor_map` | 실내 지도 저장, 조회 (기존 앱 그대로 사용) |
| POST | `/api/location` | 앱 GPS 위치 수신. `device_id`를 같이 보내면 그 기기 안내에 바로 반영 |

경로 설정 예시

```json
// 실내: 시작점 기준 미터 좌표(x=동쪽, y=북쪽). 도면 좌표를 쓰면 scale로 1칸이 몇 m인지 지정
{"mode": "pdr", "waypoints": [[0, 0], [0, 20], [15, 20]], "scale": 1.0}

// 실외: 위도, 경도
{"mode": "gps", "waypoints": [[35.8307, 128.7533], [35.8310, 128.7533]]}
```

명령 종류는 `WAIT`, `STRAIGHT`, `LEFT`, `RIGHT`, `UTURN`, `OFF_ROUTE`, `ON_ROUTE`, `ARRIVED` 8가지입니다.

## 알림 패턴

![LCD 화면](docs/lcd_preview.png)

| 명령 | LCD | 진동, 부저 |
|---|---|---|
| STRAIGHT | 초록 위쪽 화살표 | 짧게 1번 |
| LEFT | 파란 왼쪽 화살표 | 짧게 2번 |
| RIGHT | 파란 오른쪽 화살표 | 길게 1번 |
| UTURN | 노란 아래쪽 화살표 | 진동이랑 삐 소리 3번 |
| OFF_ROUTE | 빨간 느낌표 | 복귀할 때까지 진동이랑 880Hz 경고음 반복 |
| ON_ROUTE | 초록 위쪽 화살표 | 진동 멈추고 높은 음 2번 |
| ARRIVED | 초록 체크 | 도, 미, 솔 |

좌회전과 우회전은 화면을 안 봐도 구분되도록 진동 횟수와 길이를 다르게 했습니다.

## 성능 측정

서버와 기기를 연결해 둔 상태에서 아래처럼 돌리면 명령을 N번 보내고 결과를 표로 보여 줍니다.

```bash
python scripts/measure.py -n 50 --csv result.csv
```

| 항목 | 기준 | 재는 방법 |
|---|---|---|
| 화살표 갱신 속도 | 평균 1초 이내 | 서버가 명령 보낸 시점부터 기기가 LCD에 그리고 `DONE`을 보낼 때까지 |
| 통신 지연 | 평균 300ms 이내 | 명령 보낸 시점부터 기기 `ACK`를 받을 때까지 |
| 알림 반응 속도 | 평균 0.5초 이내 | 기기는 진동, 부저를 켠 직후 `ACK`를 보내서 통신 지연과 같은 구간으로 잼 |
| 통신 성공률 | 95% 이상 | 2초 안에 `DONE`까지 받은 비율 |

`--csv`를 주면 회차별 데이터가 저장돼서 엑셀로 바로 열 수 있습니다.
참고로 최종 발표 때 실기로 잰 결과는 통신 지연 평균 220ms, 통신 성공률 97%(100회 중 97회), 화살표 갱신 평균 0.7초, 알림 반응 평균 0.4초였습니다.

## 튜닝할 때

- 방향이 틀리면 `python3 -m device.calibrate`를 다시 돌립니다. 기기를 다른 방향으로 달았으면 `device/config.py`의 `HEADING_OFFSET`을 맞춥니다.
- 걸음 수가 많거나 적게 잡히면 `device/sensing.py`의 `StepDetector(high, low)` 값을 조정합니다.
- 보폭은 `server/pdr.py`의 `PDR(step_length=0.7)`을 사용자에 맞게 바꿉니다.
- 이탈 판정이 너무 예민하면 `server/navigator.py`의 `off_route`, `back_on_route` 값을 늘립니다.
