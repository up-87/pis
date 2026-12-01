#!/usr/bin/env python
from PIL import Image, ImageFilter, ImageEnhance, ImageDraw, ImageFont
import os
import time
import ledbase
import json, urllib.request
from urllib.parse import urlencode

# 0: UP87
# 1: UP87 Freizeitparks
channelNo = 1

updateSubCountMs = 30000

class YouTubeChannel:
    def __init__(self, channelName, channelId, image, subscribers):
        self.channelName = channelName
        self.channelId = channelId
        self.image = image
        self.subscribers = subscribers

    def setSubscribers(self, subscribers):
        self.subscribers = subscribers

class DrawerYouTube:
    def __init__(self, channelNumber):
        self.channelNumber = channelNumber

    fontDir = "/home/pi/scripts/led/pix/"
    font = ImageFont.truetype(fontDir + "FontDroidSansMonoBold.ttf", 20)
    channels = [
            YouTubeChannel("UP87", "UCO0iV8aI5-GPv_j2vI7q73g", "UP87White.png", 0),
            YouTubeChannel("UP87 Freizeitparks", "UC_eWRdnRxw7IKYNKo6e7UNg", "UP87FWhite.png", 0)
            ]
    ytLogo = Image.open("pix/ytWhite.png").convert("RGB")

    def fetchSubCount(self):
        try:
            self.currentChannel = self.channels[self.channelNumber]
            self.channelLogo = Image.open("pix/" + self.currentChannel.image).convert("RGB")
            api_key = os.environ.get("YOUTUBE_API_KEY")
            if not api_key:
                return False
            query = urlencode({
                "part": "statistics",
                "id": self.currentChannel.channelId,
                "key": api_key,
            })
            url = "https://www.googleapis.com/youtube/v3/channels?" + query
            res = urllib.request.urlopen(url).read().decode("utf-8")
            subscribers = json.loads(res)["items"][0]["statistics"]["subscriberCount"]
            self.currentChannel.subscribers = subscribers
            return True
        except:
            return False

    def draw(self, step):
        if step == 0:
            self.fetchSubCount()
        img = Image.new("RGB", (128, 64))
        draw = ImageDraw.Draw(img)
        img.paste(self.ytLogo, (0,0))
        img.paste(self.channelLogo, (0, 29))
        
        text = str(self.currentChannel.subscribers)
        draw.text((124,36), text, font=self.font, anchor="rt", fill=(0,0,0))
        return img

class YTMatrix(ledbase.LedBase):
    global channelNo, updateSubCountMs
    def run(self):
        self.__run = True
        step = 0
        canvas = self.matrix.CreateFrameCanvas()
        ytDrawer = DrawerYouTube(channelNo)
        while self.__run:
            canvas.Clear()
            img = ytDrawer.draw(step)
            canvas.SetImage(img, 0, 0, unsafe=False)
            canvas = self.matrix.SwapOnVSync(canvas)
            step = (step + 1) % updateSubCountMs
            time.sleep(0.01)

    def stop(self):
        self.__run = False

if __name__ == "__main__":
    ytStats = YTMatrix()
    ledbase.start(ytStats)

