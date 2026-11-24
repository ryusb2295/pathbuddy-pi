"""ST7789V 2인치 240x320 IPS SPI LCD 드라이버 (spidev + gpiozero). show(PIL.Image) 로 전체 화면 전송."""
import time

import numpy as np
import spidev
from gpiozero import DigitalOutputDevice

SWRESET, SLPOUT, NORON, INVON, DISPON = 0x01, 0x11, 0x13, 0x21, 0x29
CASET, RASET, RAMWR, MADCTL, COLMOD = 0x2A, 0x2B, 0x2C, 0x36, 0x3A


class ST7789:
    # shortcut: 세로(portrait) 고정. 가로 화면이 필요하면 MADCTL=0x60 + width/height 교환.
    def __init__(self, port=0, cs=0, dc=25, rst=27, bl=24, width=240, height=320, speed_hz=40_000_000):
        self.width, self.height = width, height
        self.spi = spidev.SpiDev()
        self.spi.open(port, cs)
        self.spi.max_speed_hz = speed_hz
        self.spi.mode = 0
        self.dc = DigitalOutputDevice(dc)
        self.rst = DigitalOutputDevice(rst, initial_value=True)
        self.bl = DigitalOutputDevice(bl)
        self._init()
        self.bl.on()

    def _cmd(self, c, *data):
        self.dc.off()
        self.spi.writebytes([c])
        if data:
            self.dc.on()
            self.spi.writebytes(list(data))

    def _init(self):
        self.rst.off(); time.sleep(0.05)
        self.rst.on(); time.sleep(0.15)
        self._cmd(SWRESET); time.sleep(0.15)
        self._cmd(SLPOUT); time.sleep(0.5)
        self._cmd(COLMOD, 0x55)   # RGB565
        self._cmd(MADCTL, 0x00)   # RGB 순서, 세로
        self._cmd(INVON)          # IPS 패널은 반전 켜야 색이 정상
        self._cmd(NORON)
        self._cmd(DISPON); time.sleep(0.05)

    def show(self, img):
        if img.size != (self.width, self.height):
            img = img.resize((self.width, self.height))
        a = np.asarray(img.convert("RGB"), dtype=np.uint16)
        rgb565 = ((a[..., 0] & 0xF8) << 8) | ((a[..., 1] & 0xFC) << 3) | (a[..., 2] >> 3)
        buf = rgb565.astype(">u2").tobytes()
        x1, y1 = self.width - 1, self.height - 1
        self._cmd(CASET, 0, 0, x1 >> 8, x1 & 0xFF)
        self._cmd(RASET, 0, 0, y1 >> 8, y1 & 0xFF)
        self._cmd(RAMWR)
        self.dc.on()
        self.spi.writebytes2(buf)  # writebytes2 는 4096B 제한 없이 내부에서 분할 전송

    def close(self):
        self.bl.off()
        self.spi.close()
