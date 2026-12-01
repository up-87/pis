#!/usr/bin/env python
import time
import socket
import ledbase
from rgbmatrix import graphics

fontdir = "/home/pi/rpi-rgb-led-matrix/fonts/"
mfont = graphics.Font()
mfont.LoadFont(fontdir + "7x13B.bdf")

class MatrixApp(ledbase.LedBase):

    def run(self):
        self.__run = True
        while self.__run:
            print("running")
            time.sleep(0.5)

    def stop(self):
        self.__run = False

if __name__ == "__main__":
    matrixApp = MatrixApp()
    ledbase.start(matrixApp)
