#!/usr/bin/env python
from PIL import Image, ImageDraw, ImageFont
from datetime import datetime

class DrawerClock:
    fontDir = "/home/pi/scripts/led/pix/"
    font = ImageFont.truetype(fontDir + "FontSevenSegment.ttf", 33)
    sfont = ImageFont.truetype(fontDir + "FontDroidSansMonoBold.ttf", 15)

    weekdays = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
    months = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"]

    text = None
    textSize = None
    textStartStep = None

    def __init__(self, color = (255, 10, 10), color2 = (255,255,255), color3 = (0,0,0)):
        self.color = color
        self.color2 = color2
        self.color3 = color3

    def getClockPos(self, amount, parts, size, sa = None, sp = None):
        f = amount % parts / parts
        if f < 1/6:
            p = 1 + f * 6
            x = size/2 + p * (127/2 - size/2)
            y = size/2
        elif f < 2/6:
            p = (f - 1/6) * 6
            x = 127 - size/2
            y = size/2 + p * (63 - size)
        elif f < 4/6:
            p = 2 - (f - 2/6) * 6
            x = size/2 + p * (127/2 - size/2)
            y = 63 - size/2
        elif f < 5/6:
            p = 1 - (f - 4/6) * 6
            x = size/2
            y = size/2 + p * (63 - size)
        else:
            p = (f - 5/6) * 6
            x = size/2 + p * (127/2 - size/2)
            y = size/2
        if sa and sp:
            if f < 1/6 or f >= 5/6:
                x = x + (128-size)/parts*3 * sa / sp
            elif f < 2/6:
                y = y + (64-size)/parts*6 * sa / sp
            elif f < 4/6:
                x = x - (128-size)/parts*3 * sa / sp
            elif f < 5/6:
                y = y - (64-size)/parts*6 * sa / sp
        return (round(x),round(y))
    
    def getDate(self):
        today = datetime.today()
        return self.weekdays[today.weekday()] + ", der " + str(today.day) + ". " + self.months[today.month - 1] + " " + str(today.year)

    def drawText(self, step, draw):
        sx = step - self.textStartStep
        if self.text is not None:
            if sx < 20:
                sxy = sx - 20
                draw.rectangle([(0,46-sxy), (127,63-sxy)], fill=self.color2)
            else:
                tx = sx - 30
                draw.rectangle([(0,46), (127,63)], fill=self.color2)
                draw.text((127-tx,45), self.text, self.color3, font=self.sfont)
                if tx > self.textSize + 140:
                    self.text = None
                    self.textSize = None
                    self.textStartStep = step
        else:
            draw.rectangle([(0,46+sx), (127,63+sx)], fill=self.color2)
            if sx == 20:
                self.textStartStep = None


    def setText(self, text, step, draw):
        self.text = text
        self.textSize = draw.textlength(text, font=self.sfont)
        self.textStartStep = step

    def draw(self, step):
        now = datetime.now()
        img = Image.new("RGB", (128, 64))
        draw = ImageDraw.Draw(img)
        colon = ":" if now.second % 2 == 0 else " "
        clockText = (now.strftime("%H") + colon + now.strftime("%M")).replace("7", "`")
        draw.text((6,14), clockText, self.color, font=self.font)
        ss, ms, hs = (2, 4, 6)
        sx, sy = self.getClockPos(now.second, 60, hs, now.microsecond // 1000, 1000)
        draw.rectangle([(sx-ss/2, sy-ss/2), (sx+ss/2, sy+ss/2)], fill=self.color2, outline=self.color2, width=1)
        mx, my = self.getClockPos(now.minute, 60, hs, now.second, 60)
        draw.rectangle([(mx-ms/2, my-ms/2), (mx+ms/2, my+ms/2)], outline=self.color2, width=1)
        hx, hy = self.getClockPos(now.hour, 12, hs, now.minute, 60)
        draw.rectangle([(hx-hs/2, hy-hs/2), (hx+hs/2, hy+hs/2)], outline=self.color2, width=1)
        
        #if self.textStartStep is None:
        #    self.setText(self.getDate(), step, draw)
        #else:
        #    self.drawText(step, draw)
        
        return img

