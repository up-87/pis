#!/usr/bin/env python
from PIL import Image, ImageFilter, ImageEnhance, ImageDraw, ImageFont
import os
import json, urllib.request
from urllib.parse import urlencode

class YouTubeChannel:
    def __init__(self, channelName, channelId, subscribers, key):
        self.channelName = channelName
        self.channelId = channelId
        self.subscribers = subscribers
        self.key = key

    def setSubscribers(subscribers):
        self.subscribers = subscribers

class DrawerYouTube:
    fontDir = "/home/pi/scripts/led/pix/"
    font = ImageFont.truetype(fontDir + "FontDroidSansMonoBold.ttf", 20)
    sfont = ImageFont.truetype(fontDir + "FontDroidSansMonoBold.ttf", 12)
    # Keys match wall_control.DRAWERS, which the control page switches on and off.
    channels = [
            YouTubeChannel("UP87", "UCO0iV8aI5-GPv_j2vI7q73g", 0, "youtube_up87"),
            YouTubeChannel("UP87 Freizeitparks", "UC_eWRdnRxw7IKYNKo6e7UNg", 0, "youtube_freizeitparks")
            ]
    channelNumber = 0
    fetchCount = 0
    enabled = {}
    ytLogo = Image.open("/home/pi/scripts/led/pix/yt.png").convert("RGB")

    def selectChannels(self, drawers):
        self.enabled = drawers

    def channelOn(self, channel):
        return self.enabled.get(channel.key, True)

    def fetchSubCount(self):
        try:
            api_key = os.environ.get("YOUTUBE_API_KEY")
            if not api_key:
                return False
            for offset in range(len(self.channels)):
                number = (self.channelNumber + offset) % len(self.channels)
                if self.channelOn(self.channels[number]):
                    break
            else:
                return False
            self.fetchCount = (self.fetchCount + 1) % (5 * len(self.channels))
            self.currentChannel = self.channels[number]
            self.channelNumber = (number + 1) % len(self.channels)
            query = urlencode({
                "part": "statistics",
                "id": self.currentChannel.channelId,
                "key": api_key,
            })
            url = "https://www.googleapis.com/youtube/v3/channels?" + query
            with urllib.request.urlopen(url, timeout=5) as response:
                res = response.read().decode("utf-8")
            subscribers = json.loads(res)["items"][0]["statistics"]["subscriberCount"]
            # to show all channels even if the subscribers don't change we have to let fetch count grow bigger than the number of channels
            if self.currentChannel.subscribers == subscribers and self.fetchCount >= len(self.channels):
                return False
            else:
                self.currentChannel.subscribers = subscribers
                return True
        except Exception:
            return False
    
    def draw(self, step):
        delay = 100
        if step == 0:
            if self.fetchSubCount() is False:
                return False
        elif not self.channelOn(self.currentChannel):
            return False
        img = Image.new("RGB", (128, 64))
        draw = ImageDraw.Draw(img)
        if step < delay:
            self.ytLogoB = ImageEnhance.Brightness(self.ytLogo).enhance(step/delay)
            img.paste(self.ytLogoB, (0,34-step//2))
        else:
            img.paste(self.ytLogo, (0,-16))
        if step > delay:
            dstep = int((step - delay) // 15)
            text1 = self.currentChannel.channelName
            t1w = draw.textlength(text1, font=self.sfont)
            text2 = str(self.currentChannel.subscribers) + " Abos"
            t2w = draw.textlength(text2, font=self.font)
            dstep2 = dstep - len(text1)
            if dstep < len(text1):
                text1 = text1[0:dstep]
                text2 = ""
            elif dstep2 < len(text2):
                text2 = text2[0:dstep2]
            draw.text(((128-t1w)/2,30), text1, (255,255,255), font=self.sfont)
            draw.text(((128-t2w)/2,42), text2, (255,255,255), font=self.font)
        return img

