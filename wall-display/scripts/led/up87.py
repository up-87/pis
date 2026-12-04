#!/usr/bin/env python
import time
import ledbase
import queue
from PIL import Image
from drawerUP87 import DrawerUP87
from drawerYouTube import DrawerYouTube
from drawerClock import DrawerClock
from decoratorText import DecoratorText

class MatrixElement:
    def __init__(self, drawer, stepCount):
        self.drawer = drawer
        self.stepCount = stepCount

class UP87Matrix(ledbase.LedBase):
    me = [
            MatrixElement(DrawerUP87(), 300),
            MatrixElement(DrawerYouTube(), 1000),
            MatrixElement(DrawerClock(), 6000)
            ]

    def __init__(self, control=None):
        super().__init__(drop_privileges=control is None)
        self.control = control
        self.textQueue = queue.Queue()
        self.textDecorator = None
        self.pictureRaw = None
        self.pictureImg = None
        self.brightness = None
        self.__run = True

    def decorate(self, img):
        if self.textDecorator is None:
            message = self.control.next_message() if self.control is not None else None
            if message is not None:
                self.textDecorator = DecoratorText(message, img, literal=True)
            elif not self.textQueue.empty():
                textConfig = self.textQueue.get()
                self.textDecorator = DecoratorText(textConfig, img)
        if self.textDecorator is not None:
            self.textDecorator = self.textDecorator.decorate(img)

    def applyBrightness(self):
        if self.control is None:
            return
        brightness = self.control.get_brightness()
        if brightness != self.brightness:
            self.matrix.brightness = brightness
            self.brightness = brightness

    def picture(self):
        raw = self.control.current_picture() if self.control is not None else None
        if raw is None:
            return None
        if raw is not self.pictureRaw:
            self.pictureImg = Image.frombytes("RGB", (128, 64), raw)
            self.pictureRaw = raw
        return self.pictureImg.copy()

    def run(self):
        step = 0
        element = 0

        canvas = self.matrix.CreateFrameCanvas()
        while self.__run:
            canvas.Clear()

            self.applyBrightness()
            picture = self.picture()
            enabled = picture is None and (self.control is None or self.control.get_enabled())
            if picture is not None:
                img = picture
            elif enabled:
                m = self.me[element]
                img = m.drawer.draw(step)
                if img is False:
                    step = m.stepCount + 1
                    img = Image.new("RGB", (128, 64))
            else:
                img = Image.new("RGB", (128, 64))
            
            self.decorate(img)

            canvas.SetImage(img, 0, 0, unsafe=False)
            
            canvas = self.matrix.SwapOnVSync(canvas)
            if enabled:
                if step > m.stepCount:
                    element = (element + 1) % len(self.me)
                    step = 0
                else:
                    step += 1

            time.sleep(0.01)

    def stop(self):
        self.__run = False

if __name__ == "__main__":
    from wall_control import WallControl, start_server

    control = WallControl('/var/lib/displays/wall-mode.json')
    up87 = UP87Matrix(control)
    server = start_server(control, '/etc/displays/control.json')
    try:
        ledbase.start(up87)
    finally:
        if server is not None:
            server.stop()
