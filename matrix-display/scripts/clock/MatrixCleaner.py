#!/usr/bin/env python3
import os
import threading
import time
from luma.led_matrix.device import max7219
from luma.core.interface.serial import spi, noop
from luma.core.render import canvas

class ImageTest(threading.Thread):

    def __DrawImage(self, color):
        with canvas(self.device) as draw:
            draw.rectangle(self.device.bounding_box, fill = color)

    def __init__(self):
        threading.Thread.__init__(self)
        serial = spi(port=0, device=0, gpio=noop())
        self.device = max7219(serial, width=32, height=32, block_orientation=-90)
        self.device.contrast(16)

    def run(self):
        self.__RunClock = True
        while self.__RunClock == True:
            self.__DrawImage('white')
            time.sleep(0.1)
            self.__DrawImage('black')
            time.sleep(0.1)

            
    def close(self):
        self.__RunClock = False
        
if __name__ == "__main__":
    drawer = ImageTest() 
    drawer.start()
    print("Drawer started")
    time.sleep(1)
    drawer.close()
    print("stopping")
    drawer.join()
    print("done")
