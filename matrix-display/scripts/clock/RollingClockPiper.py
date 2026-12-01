#!/usr/bin/env python3
# based on RollingClockTicker by joe703 / https://www.youtube.com/channel/UChMi8gAr52_jZXIpr9WXYQQ
import sys, os
import time
from datetime import datetime
import json, urllib.request
from urllib.parse import urlencode
import feedparser
import LedClock

# news or subscriber are active on startup when the old values are not None
oldNewsText = None
oldSubscriberText = None
showDate = False

def ReadYoutubeSubscriberCounter():
    try:
        api_key = os.environ.get("YOUTUBE_API_KEY")
        if not api_key:
            return "???"
        query = urlencode({
            "part": "statistics",
            "id": "UCO0iV8aI5-GPv_j2vI7q73g",
            "key": api_key,
        })
        url = "https://www.googleapis.com/youtube/v3/channels?" + query
        res = urllib.request.urlopen(url).read().decode('utf-8')
        data = json.loads(res)   
        SubscriberText = data['items'][0]['statistics']['subscriberCount']
    except:
        SubscriberText = "???"
    return SubscriberText

def ReadNews():
    try:
        NewsFeed = feedparser.parse("https://www.tagesschau.de/xml/rss2_https/")
        NewsText = NewsFeed.entries[0].title+": "+NewsFeed.entries[0].content[1].value
    except:
        NewsText = "Keine News ???"
    return NewsText

def Date():
    dayOfWeek = ["Sonntag ", "Montag ", "Dienstag ", "Mittwoch ", "Donnerstag ", "Freitag ", "Samstag "]
    date = datetime.now().strftime('%d.%m.%Y')
    day = datetime.now().strftime('%w')
    return dayOfWeek[int(day)] + date

def Stop():
    raise KeyboardInterrupt

def StartSubscribers():
    global oldSubscriberText
    oldSubscriberText = ReadYoutubeSubscriberCounter()
    return oldSubscriberText

def StopSubscribers():
    global oldSubscriberText
    oldSubscriberText = None
    return "Abos aus"

def StartNews():
    global oldNewsText
    oldNewsText = ReadNews()
    return oldNewsText

def StopNews():
    global oldNewsText
    oldNewsText = None
    return "News aus"

def StartDate():
    global showDate
    showDate = True
    return Date()

def StopDate():
    global showDate
    showDate = False
    return "Datum aus"

def methods(message):
    switcher={
            "subscribers": StartSubscribers,
            "stopSubscribers": StopSubscribers,
            "news": StartNews,
            "stopNews": StopNews,
            "date": StartDate,
            "stopDate": StopDate,
            "stop": Stop
            }
    func = switcher.get(message, lambda: message)
    return func()

if __name__ == "__main__":
    clock = LedClock.LedClock() 
    clock.start()
    
    print("Clock started")
    print("Press Ctrl-C to quit.")
    
    logoMode = 0
    logoLoops = -1
    logoInverted = 0

    pipe_path = "/home/pi/scripts/clock/pipe"
    if not os.path.exists(pipe_path):
        os.mkfifo(pipe_path)
    # Open the fifo. We need to open in non-blocking mode or it will stall until someone opens it for writing
    pipe_fd = os.open(pipe_path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        with os.fdopen(pipe_fd) as pipe:
            logoMode = 0
            logoLoops = -1
            logoInverted = 0
            bounceSize = 0
            bounceSteps = 0
            bounceInverted = 0
            while True:
                message = pipe.read().strip()
                if message:
                    print("Received: '%s'" % message)
                    if message.startswith("timer"):
                        try:
                            value = int(message[len("timer"):])
                            clock.StartTimer(value)
                        except ValueError:
                            clock.StopTimer()
                            clock.ShowText("Timer aus")
                    elif message.startswith("logo"):
                        try:
                            variables = message[len("logo"):].split(",")
                            logoMode = int(variables[0])
                            logoLoops = int(variables[1])
                            logoInverted = int(variables[2])
                            clock.StartLogo(logoMode, logoLoops, logoInverted)
                            onlyOnce = int(variables[3])
                            if onlyOnce == 1:
                                logoMode = 0
                        except ValueError:
                            logoMode = 0
                            clock.StopLogo()
                            clock.ShowText("Logo aus")
                    elif message.startswith("ball"):
                        try:
                            variables = message[len("ball"):].split(",")
                            bounceSize = int(variables[0])
                            bounceSteps = int(variables[1])
                            bounceInverted = int(variables[2])
                            clock.StartBounceBall(bounceSize, bounceSteps, bounceInverted)
                            onlyOnce = int(variables[3])
                            if onlyOnce == 1:
                                bounceSteps = 0
                        except ValueError:
                            bounceSteps = 0
                            clock.StopBounceBall()
                            clock.ShowText("Ball aus")
                    elif message == "subscribers":
                        clock.ShowSubscriptions('UP87', StartSubscribers())
                    elif message == "hide":
                        clock.Hide()
                    elif message == "show":
                        clock.Show()
                    else:
                        clock.ShowText(methods(message))
                elif datetime.now().strftime('%S') == "05":
                    # show Youtube subscriber counter if changed
                    if oldSubscriberText is not None:
                        subscriberText = ReadYoutubeSubscriberCounter()
                        if subscriberText != oldSubscriberText:
                            if clock.ShowSubscriptions('UP87', subscriberText):
                                oldSubscriberText = subscriberText
                    # show news if changed
                    if oldNewsText is not None:
                        newsText = ReadNews()
                        if newsText != oldNewsText:
                            if clock.ShowText(newsText):
                                oldNewsText = newsText
                    # show logo
                    if logoMode != 0:
                        clock.StartLogo(logoMode, logoLoops, logoInverted)
                    # bounce ball
                    if bounceSteps != 0:
                        clock.StartBounceBall(bounceSize, bounceSteps, bounceInverted)
                    # show date if not busy showing something else
                    if showDate:
                        clock.ShowText(Date())

                time.sleep(1)
    except KeyboardInterrupt:
        pass    
    clock.close()
    print("stopping clock")
    clock.join()
    print("done")
