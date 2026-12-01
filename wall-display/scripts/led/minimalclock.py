#!/usr/bin/env python
import time
import ledbase
from datetime import datetime
from rgbmatrix import graphics

fontdir = "/home/pi/rpi-rgb-led-matrix/fonts/"
font = graphics.Font()
font.LoadFont(fontdir + "10x20.bdf")

class MinimalClock(ledbase.LedBase):

    def run(self):
        self.__run = True
        colonToggle = True
        canvas = self.matrix.CreateFrameCanvas()
        while self.__run:
            canvas.Clear()
            currentTime = datetime.now()
            hours = currentTime.strftime('%-H')
            minutes = currentTime.strftime('%M')
            colon = ":" if colonToggle else " "
            graphics.DrawText(canvas, font, 8, 40, graphics.Color(255,0,0), hours + colon + minutes)
            canvas = self.matrix.SwapOnVSync(canvas)
            colonToggle = not colonToggle
            time.sleep(0.5)

    def stop(self):
        self.__run = False

if __name__ == "__main__":
    minimalClock = MinimalClock()
    ledbase.start(minimalClock)
