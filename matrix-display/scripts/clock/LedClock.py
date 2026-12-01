#!/usr/bin/env python3
# Based on RollingClock by joe703 / https://www.youtube.com/channel/UChMi8gAr52_jZXIpr9WXYQQ
# which was inspired by luma.led_matrix/examples/silly_clock.py by ttsiodras
# https://github.com/rm-hull/luma.led_matrix/blob/master/examples/silly_clock.py
import os
import threading
import time
import random
from PIL import Image
from datetime import datetime
from datetime import timedelta
from luma.led_matrix.device import max7219
from luma.core.interface.serial import spi, noop
from luma.core.render import canvas
from luma.core.legacy import text, show_message
from luma.core.legacy.font import proportional, CP437_FONT, TINY_FONT

class LedClock(threading.Thread):

    path = os.path.dirname(os.path.abspath(__file__))
    imgUP87 = Image.open(path + '/pix/up87.png')
    imgYT = Image.open(path + '/pix/yt.png')
    imgYTtxt = Image.open(path + '/pix/yttxt.png')
    clockYPos = 0
    clockHeight = 8

    def __NoEventsQueued(self):
        return self.__DisplayText == "" and self.__TimerTime is None and self.__LogoMode == 0 and self.__YTSubscriptions == "" and self.__BounceSteps == 0

    def __DrawNumber(self, draw, StringOld, StringNew, PosOld, PosNew, Iterator):
        # Draws and animates Number - Iterator has to be increased from 0 (old String) to 8 (NewString)
        if Iterator > self.clockHeight:
            Iterator = self.clockHeight
        if Iterator < self.clockHeight:
            text(draw, (PosOld, self.clockYPos + 1 - Iterator), StringOld, fill="white", font=proportional(CP437_FONT))
        if Iterator > 0:
            text(draw, (PosNew, self.clockYPos + 1 + self.clockHeight - Iterator), StringNew, fill="white", font=proportional(CP437_FONT))
            
    def __DrawColon(self, draw, StringOld, StringNew, Iterator):
        # Draws and animates colon - Iterator has to be increased from 0 (old String) to 8 (NewString)
        if StringOld == ":":
            text(draw, (15, self.clockYPos + 1 - Iterator), ":", fill="white", font=proportional(TINY_FONT))
        if StringNew == ":":
            text(draw, (15, self.clockYPos + 1 + self.clockHeight - Iterator), ":", fill="white", font=proportional(TINY_FONT))

    def __GetHourPos(self, hours):
        # Returns position for hours with CP437_FONT
        if hours == 0 or hours == 4:
            return 7
        elif hours < 10:
            return 8
        elif hours == 10 or hours == 14 or hours == 20:
            return 0
        else:
            return 1

    def __GetHourPosAlt(self, hours):
        if hours < 10:
            return 8
        firstDigit = int(hours / 10)
        if firstDigit == 4 or firstDigit == 0:
            return 0
        return 1

    def __DrawClockBoundary(self, draw):
        draw.rectangle((0, -1, self.device.width, self.clockYPos - 1), fill = 'black')
        draw.rectangle((0, self.clockYPos + self.clockHeight, self.device.width, self.device.height), fill = 'black')

    def __InvertScreenRandom(self, incoming, xSpeed, ySpeed):
            direction = random.randint(1, 4)
            if direction > 2:
                direction = direction - 5
            invSpeed = ySpeed
            if abs(direction) == 2:
                invSpeed = xSpeed
            self.__InvertScreen(incoming, direction, invSpeed)

    def __InvertScreen(self, incoming, direction, speed):
        # horizontal movement
        target = self.device.width
        hmove = int(direction / 2)
        vmove = 0
        # vertical movement
        if abs(direction) == 1:
            target = self.device.height
            hmove = 0
            vmove = direction
        offsetX = - incoming * target * hmove
        offsetY = - incoming * target * vmove
        for i in range(0, target):
            x = offsetX + i * hmove
            y = offsetY + i * vmove
            with canvas(self.device) as draw:
                draw.rectangle((x, y, x + self.device.width, y + self.device.height), fill="white")
            time.sleep(speed * abs(hmove) / self.device.width + speed * abs(vmove) / self.device.height)

    def __GetColor(self, fg, inverted):
        color = 'white'
        if (not fg and not inverted) or (fg and inverted):
            color = 'black'
        return color

    def __DrawLogo(self, x, y, inverted = False):
        with canvas(self.device) as draw:
            self.__DrawLogoOnCanvas(draw, x, y, inverted)

    def __DrawLogoOnCanvas(self, draw, x, y, inverted = False):
        bg = self.__GetColor(False, inverted)
        fg = self.__GetColor(True, inverted)
        draw.rectangle(self.device.bounding_box, fill=bg)
        draw.bitmap((x, y), self.imgUP87, fill=fg)

    def __DrawYTSubscriptions(self, channel, subscriptions, showYT = True):
        if self.device.height < 16:
            self.__DrawYTtext(0, self.clockYPos, subscriptions)
        else:
            with canvas(self.device) as draw:
                # self.__DrawLogoOnCanvas(draw, 0, 0)
                # text(draw, (19, 1), 'on', fill='white', font=proportional(TINY_FONT))
                draw.bitmap((0, 8), self.imgYTtxt, fill='white')
                text(draw, (0, 18), subscriptions + ' Abos', fill='white', font=proportional(TINY_FONT))

    def __DrawYTtext(self, x, y, subscriptions):
        with canvas(self.device) as draw:
            draw.bitmap((1, y), self.imgYT, fill='white')
            text(draw, (11, y+1), subscriptions, fill='white', font=proportional(TINY_FONT))

    def __BounceBall(self, ballSize, x, y, dx, dy, step, speed, inverted = False):
        bg = self.__GetColor(False, inverted)
        fg = self.__GetColor(True, inverted)
        nx = x + dx
        ny = y + dy
        if step > 0 and (x <= 0 and nx < x or x > self.device.width - 2 - ballSize and nx > x):
            dx = -dx
        if step > 0 and (y <= 0  and ny < y or y > self.device.height - 2 - ballSize and ny > y):
            dy = -dy
        x = x + dx
        y = y + dy
        with canvas(self.device) as draw:
            draw.rectangle(self.device.bounding_box, fill=bg)
            if ballSize < 3:
                draw.rectangle((x, y, x + ballSize, y + ballSize), fill=fg)
            else:
                draw.ellipse((x, y, x + ballSize, y + ballSize), fill=fg)
        step -= 1
        time.sleep(speed)
        if step > 0 or (x > - 1 - ballSize and x < self.device.width and y > - 1 - ballSize and y < self.device.height):
            self.__BounceBall(ballSize, x, y, dx, dy, step, speed, inverted)

    def __init__(self):
        # Init Own Thread for Clock
        threading.Thread.__init__(self)
        # Init LED Matrix
        serial = spi(port=0, device=0, gpio=noop())
        self.device = max7219(serial, width=128, height=8, block_orientation=-90)
        self.device.contrast(16)
    
    def run(self):
        # Clock is running
        self.__RunClock = True
        self.__ShowClock = True
        self.__DisplayText = ""
        self.__BounceSteps = 0
        self.__BounceInverted = 0
        self.__LogoMode = 0
        self.__LogoLoops = -1
        self.__LogoInverted = 0
        self.__YTChannel = ""
        self.__YTSubscriptions = ""
        self.__TimerTime = None
        # Toggle the second indicator every second
        toggle = False
        
        while self.__RunClock:
            # Init Time
            CurrentTime = datetime.now()
            MinutesStr = CurrentTime.strftime('%M')
            HoursStr = CurrentTime.strftime('%-H')
            HoursPos = self.__GetHourPos(CurrentTime.hour)
            MinutesStrOld = MinutesStr
            HoursStrOld = HoursStr

            if self.__ShowClock == True and self.__NoEventsQueued():
                # Scroll in Clock
                for i in range(0,9):
                    with canvas(self.device) as draw:
                        self.__DrawNumber(draw, "", HoursStr, HoursPos, HoursPos, i)
                        self.__DrawColon(draw, "", ":", i)
                        self.__DrawNumber(draw, "", MinutesStr, 17, 17, i)
                        self.__DrawClockBoundary(draw)
                    time.sleep(0.1)

                while self.__ShowClock == True and self.__NoEventsQueued():
                    # Get New Time
                    CurrentTime = datetime.now()
                    MinutesStr = CurrentTime.strftime('%M')
                    HoursStr = CurrentTime.strftime('%-H')
                    # Handle special cases for right alignemnt of hours in CP437_FONT
                    HoursPos = self.__GetHourPos(CurrentTime.hour)
                    if MinutesStr != MinutesStrOld or HoursStr != HoursStrOld:
                        # Time changed
                        for i in range(0,9):
                            if i == 5:
                                # toggle colon
                                toggle = not toggle
                            if HoursStr != HoursStrOld:
                                # Animate Hours and Minutes
                                with canvas(self.device) as draw:
                                    self.__DrawNumber(draw, HoursStrOld, HoursStr, HoursPosOld, HoursPos, i)
                                    self.__DrawColon(draw, ":" if toggle else " ", " ", 0)
                                    self.__DrawNumber(draw, MinutesStrOld, MinutesStr, 17, 17, i)
                                    self.__DrawClockBoundary(draw)
                            elif MinutesStr[0] != MinutesStrOld[0]:
                                # Animate 2 digit Minute Update
                                with canvas(self.device) as draw:
                                    self.__DrawNumber(draw, HoursStrOld, HoursStr, HoursPos, HoursPos, 0)
                                    self.__DrawColon(draw, ":" if toggle else " ", " ", 0)
                                    self.__DrawNumber(draw, MinutesStrOld, MinutesStr, 17, 17, i)
                                    self.__DrawClockBoundary(draw)
                            else:
                                # Animate 1 digit Minute Update
                                with canvas(self.device) as draw:
                                    self.__DrawNumber(draw, HoursStrOld, HoursStr, HoursPos, HoursPos, 0)
                                    self.__DrawColon(draw, ":" if toggle else " ", " ", 0)
                                    self.__DrawNumber(draw, MinutesStr[0],
                                                      MinutesStr[0], 17, 17, 0)
                                    # If we don't draw digit 1 we need to check it for the position
                                    if MinutesStr[0] == "0" or MinutesStr[0] == "4":
                                        self.__DrawNumber(draw, MinutesStrOld[1], MinutesStr[1], 25, 25, i)
                                    else:
                                        self.__DrawNumber(draw, MinutesStrOld[1], MinutesStr[1], 24, 24, i)
                                    self.__DrawClockBoundary(draw)
                            time.sleep(0.1)
                    else:
                        # Redraw Time to toggle colon
                        with canvas(self.device) as draw:
                            self.__DrawNumber(draw, HoursStr, HoursStr, HoursPos, HoursPos, 0)
                            self.__DrawColon(draw, ":" if toggle else " ", " ", 0)
                            self.__DrawNumber(draw, MinutesStr, MinutesStr, 17, 17, 0)
                            self.__DrawClockBoundary(draw)
                        time.sleep(0.5)
                    # Store Time
                    MinutesStrOld = MinutesStr
                    HoursStrOld = HoursStr
                    HoursPosOld = HoursPos
                    # toggle colon
                    toggle = not toggle

                    
                # Scroll out Clock
                for i in range(0,9):
                    with canvas(self.device) as draw:
                        self.__DrawNumber(draw, HoursStr, "", HoursPos, HoursPos, i)
                        self.__DrawColon(draw, ":", "", i)
                        self.__DrawNumber(draw, MinutesStr, "", 17, 17, i)
                        self.__DrawClockBoundary(draw)
                    time.sleep(0.1)
            
            # wait for events
            while self.__RunClock and self.__ShowClock == False and self.__NoEventsQueued():
                    time.sleep(0.5)

            # show text
            if self.__RunClock and self.__DisplayText != "":
                show_message(self.device, self.__DisplayText, self.clockYPos, fill="white", font=proportional(CP437_FONT))
                self.__DisplayText=""
            
            # Show a beautiful logo in different ways
            if self.__RunClock and self.__LogoMode != 0:
                logoWidth = self.imgUP87.width
                displayWidth = self.device.width
                displayHeight = self.device.height
                speed = 0.02
                loops = self.__LogoLoops
                mode = self.__LogoMode
                if self.__LogoMode < 0:
                    mode = random.randint(1, 5)
                inv = self.__LogoInverted
                if inv == 2:
                    inv = random.randint(0, 1)
                inverted = inv == 1
                if inverted:
                    self.__InvertScreenRandom(1, 0.1, 0.1)
                print("Logo Modus: " + str(mode) + ", Loops: " + str(loops) + ", Inverted: " + str(inverted))
                if mode == 1:
                    for i in range(0, int(displayWidth / 2 + logoWidth / 2)):
                        self.__DrawLogo(displayWidth - i, self.clockYPos, inverted)
                        time.sleep(speed)
                    if loops > 0:
                        time.sleep(loops)
                    for i in range(int(displayWidth / 2 + logoWidth / 2), displayWidth + logoWidth):
                        self.__DrawLogo(displayWidth - i, self.clockYPos, inverted)
                        time.sleep(speed)
                elif mode == 2:
                    for i in range(0, int(displayWidth / 2 + logoWidth / 2)):
                        self.__DrawLogo(-logoWidth + i, self.clockYPos, inverted)
                        time.sleep(speed)
                    if loops > 0:
                        time.sleep(loops)
                    for i in range(0, int(displayWidth / 2 + logoWidth / 2)):
                        self.__DrawLogo(-logoWidth + int(displayWidth / 2 + logoWidth / 2) + i, self.clockYPos, inverted)
                        time.sleep(speed)
                elif mode == 3:
                    for i in range(0, displayWidth):
                        self.__DrawLogo(displayWidth - i, self.clockYPos, inverted)
                        time.sleep(speed)
                    while self.__RunClock and self.__LogoMode != 0 and loops != 0:
                        for i in range(0, displayWidth - logoWidth):
                            self.__DrawLogo(i, self.clockYPos, inverted)
                            time.sleep(speed)
                        for i in range(0, displayWidth - logoWidth):
                            self.__DrawLogo(displayWidth - logoWidth - i, self.clockYPos, inverted)
                            time.sleep(speed)
                        if loops > 0:
                            loops -= 1
                    for i in range(0, displayWidth + logoWidth):
                        self.__DrawLogo(i, self.clockYPos, inverted)
                        time.sleep(speed)
                elif mode == 4 or mode == 5:
                    while self.__RunClock and self.__LogoMode != 0 and loops != 0:
                        x = random.randint(0, displayWidth - logoWidth)
                        for i in range(0, displayHeight * 3):
                            if mode == 4:
                                self.__DrawLogo(x, i - displayHeight, inverted)
                            else:
                                self.__DrawLogo(x, displayHeight - i, inverted)
                            time.sleep(speed)
                        if loops > 0:
                            loops -= 1
                if inverted:
                    self.__InvertScreenRandom(0, 0.1, 0.1)
                if self.__LogoMode >= -1:
                    self.__LogoMode = 0
            
            # Draw beautiful YT Subscriptions
            if self.__RunClock and self.__YTSubscriptions != "":
                self.__DrawYTSubscriptions(self.__YTChannel, self.__YTSubscriptions)
                time.sleep(5)
                if self.__ShowClock == True:
                    self.__YTSubscriptions = ""

            # Bounce a Ball
            if self.__RunClock and self.__BounceSteps > 0:
                print("Bounce a Ball with " + str(self.__BounceSteps) + " steps")
                inv = self.__BounceInverted
                if inv == 2:
                    inv = random.randint(0, 1)
                inverted = inv == 1
                if inverted:
                    self.__InvertScreenRandom(1, 0.1, 0.1)
                bounceX = random.randint(0, self.device.width)
                bounceY = random.randint(0, self.device.height)
                bounceOrigin = random.randint(1, 4)
                if bounceOrigin == 1:
                    bounceY = 0
                elif bounceOrigin == 2:
                    bounceX = self.device.width
                elif bounceOrigin == 3:
                    bounceY = self.device.height
                elif bounceOrigin == 4:
                    bounceX = 0
                ballSize = self.__BounceSize
                if ballSize == -1:
                    ballSize = random.randint(0,3)
                self.__BounceBall(ballSize, bounceX, bounceY, 1, 1, self.__BounceSteps, 0.05, inverted)
                self.__BounceSteps = 0
                if inverted:
                    self.__InvertScreenRandom(0, 0.1, 0.1)

            # Useless but good looking countdown timer
            if self.__RunClock and self.__TimerTime is not None:
                self.__ShowClock = False
                CurrentTime = datetime.now()
                delta = self.__TimerTime - CurrentTime
                diff = delta.total_seconds()
                diffmilli = delta.microseconds / 10000
                toggle = diffmilli > 50
                # less than a minute left
                if diff < 60:
                    HoursStr = str(int(diff))
                    HoursPos = self.__GetHourPosAlt(int(HoursStr))
                    MinutesStr = str(int(diffmilli))
                    if int(MinutesStr) < 10:
                        MinutesStr = "0" + MinutesStr
                    with canvas(self.device) as draw:
                        text(draw, (HoursPos, self.clockYPos), HoursStr, fill="white", font=proportional(CP437_FONT))
                        text(draw, (16, self.clockYPos), ":" if toggle else " ", fill="white", font=proportional(TINY_FONT))
                        text(draw, (18, self.clockYPos), MinutesStr, fill="white", font=proportional(CP437_FONT))
                    time.sleep(0.02)
                # less than one hour left
                elif diff < 3600:
                    HoursStr = str(int(diff / 60))
                    HoursPos = self.__GetHourPosAlt(int(HoursStr))
                    MinutesStr = str(int(diff % 60))
                    if int(MinutesStr) < 10:
                        MinutesStr = "0" + MinutesStr
                    with canvas(self.device) as draw:
                        text(draw, (HoursPos, self.clockYPos), HoursStr, fill="white", font=proportional(CP437_FONT))
                        text(draw, (16, self.clockYPos), ":" if toggle else " ", fill="white", font=proportional(TINY_FONT))
                        text(draw, (18, self.clockYPos), MinutesStr, fill="white", font=proportional(CP437_FONT))
                    time.sleep(0.1)
                # more than one hour left
                else:
                    HoursStr = str(int(diff / 3600))
                    HoursPos = self.__GetHourPosAlt(int(HoursStr))
                    MinutesStr = str(int((diff / 60) % 60))
                    if int(MinutesStr) < 10:
                        MinutesStr = "0" + MinutesStr
                    with canvas(self.device) as draw:
                        text(draw, (HoursPos, self.clockYPos), HoursStr, fill="white", font=proportional(CP437_FONT))
                        text(draw, (16, self.clockYPos), ":" if toggle else " ", fill="white", font=proportional(TINY_FONT))
                        text(draw, (18, self.clockYPos), MinutesStr, fill="white", font=proportional(CP437_FONT))
                    time.sleep(0.5)
                if diff < 0:
                    self.__ShowClock = True
                    self.__TimerTime = None
                    with canvas(self.device) as draw:
                        draw.rectangle(self.device.bounding_box, outline="white", fill="white")
                    time.sleep(0.5)
                    with canvas(self.device) as draw:
                        draw.rectangle(self.device.bounding_box, outline="white", fill="black")
                    time.sleep(0.5)
                    with canvas(self.device) as draw:
                        draw.rectangle(self.device.bounding_box, outline="white", fill="white")
                    time.sleep(0.5)
                    with canvas(self.device) as draw:
                        draw.rectangle(self.device.bounding_box, outline="white", fill="black")
                    time.sleep(0.5)
                    with canvas(self.device) as draw:
                        draw.rectangle(self.device.bounding_box, outline="white", fill="white")
                    time.sleep(2)
          
            
    def Show(self):
        self.__ShowClock = True
    def Hide(self):
        self.__ShowClock = False
        
    def ShowText(self, text):
        # Replace special characters, whch are not available in font
        chars = {'ö':'oe','ä':'ae','ü':'ue','Ö':'Oe','Ä':'Ae','Ü':'ue','ß':'ss'}
        for char in chars:
            text = text.replace(char,chars[char])
        # Check if text can be displayed and request output if not busy
        if self.__DisplayText=="":
            self.__DisplayText = text
            print("displaying text: " + text)
            return True
        else:
            print("text display busy: " + text)
            return False

    def StartLogo(self, mode = -1, loops = 3, inverted = 0):
        self.__LogoMode = mode
        self.__LogoLoops = loops
        self.__LogoInverted = inverted

    def StopLogo(self):
        self.__LogoMode = 0
        self.__LogoLoops = -1
        self.__LogoInverted = 0

    def ShowSubscriptions(self, channel, subscriptions):
        self.__YTChannel = channel
        self.__YTSubscriptions = subscriptions
        print("Printing subscriptions for " + channel + ": " + subscriptions)

    def StartBounceBall(self, size, steps, inverted = 0):
        self.__BounceSize = size
        self.__BounceSteps = steps
        self.__BounceInverted = inverted

    def StopBounceBall(self):
        self.__BounceSize = 0
        self.__BounceSteps = 0
        self.__BounceInverted = 0

    def StartTimer(self, minutes):
        print("Starting Timer. Length: " + str(minutes) + " minutes")
        self.__TimerTime = datetime.now() + timedelta(minutes = minutes)
        
    def StopTimer(self):
        print("Stopping Timer.")
        self.__TimerTime = None
        self.__ShowClock = True
            
    def close(self):
        self.__ShowClock = False
        self.__RunClock = False
        
if __name__ == "__main__":
    # Main for Test
    clock = LedClock() 
    clock.start()
    print("Clock started")
    print("Press Ctrl-C to quit.")
    try:
        while True:
            clock.StartBounceBall(-1, 100, 2)
            clock.StartLogo(-1, 3, 2)
            time.sleep(5)
            clock.ShowText("Clock started")
            time.sleep(5)
            for i in range(0,9):
                time.sleep(20)
                clock.ShowText("Interrupting")
    except KeyboardInterrupt:
        pass    
    clock.close()
    print("stopping clock")
    clock.join()
    print("done")
