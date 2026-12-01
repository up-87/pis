#!/usr/bin/env python
from datetime import datetime
from PIL import Image, ImageDraw, ImageFont

class DecoratorText:
    fontDir = "/home/pi/scripts/led/pix/"
    sfont = ImageFont.truetype(fontDir + "FontDroidSansMonoBold.ttf", 15)

    weekdays = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
    months = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"]
    
    setupSteps = 20
    step = 0

    def __init__(self, text, sampleImg, colorBg = (255,255,255), colorFg = (0,0,0), literal=False):
        if not literal and text == "[date]":
            today = datetime.today()
            text = self.weekdays[today.weekday()] + ", der " + str(today.day) + ". " + self.months[today.month - 1] + " " + str(today.year)
        self.text = text
        draw = ImageDraw.Draw(sampleImg)
        self.textSize = draw.textlength(self.text, font=self.sfont)
        self.stepTotal = 2 * self.setupSteps + 127 + self.textSize
        self.colorBg = colorBg
        self.colorFg = colorFg

    def decorate(self, img):
        draw = ImageDraw.Draw(img)
        if self.step < self.setupSteps:
            sy = self.step - self.setupSteps
            draw.rectangle([(0,46-sy), (127,63-sy)], fill=self.colorBg)
        elif self.step < self.stepTotal - self.setupSteps:
            draw.rectangle([(0,46), (127,63)], fill=self.colorBg)
            tx = 127 + self.setupSteps - self.step
            draw.text((tx,45), self.text, self.colorFg, font=self.sfont)
        else:
            sy = self.setupSteps + self.step - self.stepTotal
            draw.rectangle([(0,46+sy), (127,63+sy)], fill=self.colorBg)
            if self.step >= self.stepTotal:
                return None
        self.step += 1
        return self

