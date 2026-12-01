#!/usr/bin/env python3
from luma.led_matrix.device import max7219
from luma.core.interface.serial import spi, noop
serial = spi(port=0, device=0, gpio=noop())
device = max7219(serial, width=32, height=32, block_orientation=-90)
device.contrast(16)
