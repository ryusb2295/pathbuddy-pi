"""지자기 하드/소프트아이언 보정. 실행 후 30초 동안 기기를 8자로 크게 돌리면서 모든 방향을 향하게 한다.

    python -m device.calibrate
결과는 device/mag_cal.json 에 저장되고 device.main 이 자동으로 읽는다.
"""
import json
import time

from device import config
from device.hw.mpu9250 import MPU9250


def compute(samples):
    lo = [min(s[i] for s in samples) for i in range(3)]
    hi = [max(s[i] for s in samples) for i in range(3)]
    offset = [(h + l) / 2 for h, l in zip(hi, lo)]
    radii = [(h - l) / 2 for h, l in zip(hi, lo)]
    if min(radii) < 5:  # 지구자기장 ~25-65uT, 반경이 너무 작으면 충분히 안 돌린 것
        raise SystemExit(f"회전이 부족합니다 (축별 반경 {radii} uT). 다시 시도하세요.")
    avg = sum(radii) / 3
    return {"offset": offset, "scale": [avg / r for r in radii]}


def main(seconds=30):
    imu = MPU9250(config.I2C_BUS, config.MPU_ADDR)
    print(f"{seconds}초 동안 기기를 8자로 돌리세요...")
    samples, end = [], time.monotonic() + seconds
    while time.monotonic() < end:
        samples.append(imu.read_raw()[2])
        time.sleep(0.02)
    cal = compute(samples)
    config.MAG_CAL_FILE.write_text(json.dumps(cal, indent=2))
    print("저장:", config.MAG_CAL_FILE, cal)


if __name__ == "__main__":
    main()
