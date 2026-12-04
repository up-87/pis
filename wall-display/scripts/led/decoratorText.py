#!/usr/bin/env python
from datetime import datetime
import os
from PIL import Image, ImageDraw, ImageFont

class DecoratorText:
    fontDir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pix") + os.sep
    sfont = ImageFont.truetype(fontDir + "FontDroidSansMonoBold.ttf", 15)

    weekdays = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
    months = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"]
    
    setupSteps = 20
    step = 0

    def __init__(self, text, sampleImg, colorBg = (255,255,255), colorFg = (0,0,0), literal=False, loop=False, size=15, barVisible=True):
        if not literal and text == "[date]":
            today = datetime.today()
            text = self.weekdays[today.weekday()] + ", der " + str(today.day) + ". " + self.months[today.month - 1] + " " + str(today.year)
        self.text = text
        self.loop = loop
        self.step = 0
        self.sfont = self.sfont if size == 15 else ImageFont.truetype(self.fontDir + "FontDroidSansMonoBold.ttf", size)
        self.barTop = 64 - (size + 3)
        self.setupSteps = size + 5
        draw = ImageDraw.Draw(sampleImg)
        self.textSize = draw.textlength(self.text, font=self.sfont)
        self.stepTotal = 2 * self.setupSteps + 127 + self.textSize
        self.colorBg = colorBg
        self.colorFg = colorFg
        self.barVisible = barVisible

    def decorate(self, img):
        draw = ImageDraw.Draw(img)
        if self.step < self.setupSteps:
            sy = self.step - self.setupSteps
            if self.barVisible:
                draw.rectangle([(0,self.barTop-sy), (127,63-sy)], fill=self.colorBg)
        elif self.step < self.stepTotal - self.setupSteps:
            if self.barVisible:
                draw.rectangle([(0,self.barTop), (127,63)], fill=self.colorBg)
            tx = 127 + self.setupSteps - self.step
            draw.text((tx,self.barTop-1), self.text, self.colorFg, font=self.sfont)
            if self.loop and self.step + 1 >= self.stepTotal - self.setupSteps:
                self.step = self.setupSteps - 1
        else:
            sy = self.setupSteps + self.step - self.stepTotal
            if self.barVisible:
                draw.rectangle([(0,self.barTop+sy), (127,63+sy)], fill=self.colorBg)
            if self.step >= self.stepTotal:
                return None
        self.step += 1
        return self

