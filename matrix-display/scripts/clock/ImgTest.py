#!/usr/bin/env python3
import os
import threading
import time
from luma.led_matrix.device import max7219
from luma.core.interface.serial import spi, noop
from luma.core.render import canvas
from luma.core.legacy import text, show_message
from luma.core.legacy.font import proportional, CP437_FONT, TINY_FONT
from PIL import Image

class ImageTest(threading.Thread):

    path = os.path.dirname(os.path.realpath(__file__))
    img = Image.open(path + "/pix/ytxl.png")

    def __GetColor(self, fg, inverted):
        color = 'white'
        if (not fg and not inverted) or (fg and inverted):
            color = 'black'
        return color

    def __DrawImage(self,  x, y, inverted):
        fg = self.__GetColor(True, inverted)
        bg = self.__GetColor(False, inverted)
        with canvas(self.device) as draw:
            draw.rectangle(self.device.bounding_box, fill = bg)
            draw.bitmap((x,y), self.img, fill = fg)

    def __init__(self):
        threading.Thread.__init__(self)
        serial = spi(port=0, device=0, gpio=noop())
        self.device = max7219(serial, width=32, height=32, block_orientation=-90)
        self.device.contrast(16)

    def run(self):
        self.__RunClock = True
        inverted = False
        while self.__RunClock == True:
            if self.img.height > self.device.height:
                for i in range(0, self.img.height):
                    self.__DrawImage(0, i, inverted)
                    time.sleep(0.1)
            else:
                self.__DrawImage(0, 0, inverted)
                time.sleep(5)
            inverted = not inverted

            
    def close(self):
        self.__RunClock = False
        
if __name__ == "__main__":
    drawer = ImageTest() 
    drawer.start()
    print("Drawer started")
    print("Press Ctrl-C to quit.")
    try:
        while True:
            time.sleep(20)
    except KeyboardInterrupt:
        pass    
    drawer.close()
    print("stopping")
    drawer.join()
    print("done")
