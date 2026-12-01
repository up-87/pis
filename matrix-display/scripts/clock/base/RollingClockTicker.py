#!/usr/bin/env python3
# RollingClockTicker by joe703 / https://www.youtube.com/channel/UChMi8gAr52_jZXIpr9WXYQQ
import os
import time
from datetime import datetime
import json, urllib.request
from urllib.parse import urlencode
import feedparser
import RollingClock
def ReadYoutubeSubscriberCounter():
    try:
        api_key = os.environ.get("YOUTUBE_API_KEY")
        if not api_key:
            return "UP87: ??? Abonnenten"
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
    return "UP87: " + SubscriberText + " Abonnenten"
def ReadNews():
    try:
        NewsFeed = feedparser.parse("https://www.tagesschau.de/xml/rss2_https/")
        NewsText = NewsFeed.entries[0].title+": "+NewsFeed.entries[0].content[1].value
    except:
        NewsText = "Keine News ???"
    return NewsText 
if __name__ == "__main__":
    Wochentag=["Sonntag ", "Montag ", "Dienstag ", "Mittwoch ", "Donnerstag ", "Freitag ", "Samstag "]
    OldNewsText=""
    OldSubscriberText=""
    # Main for Test
    Uhr = RollingClock.RollingClock() 
    Uhr.start()
    
    print("Uhr gestartet")
    print("Press Ctrl-C to quit.")
    try:
        while True:
            datum = datetime.now().strftime('%d.%m.%Y')
            tag = datetime.now().strftime('%w')
            sekunden = datetime.now().strftime('%S')
            if sekunden=="05":
                # show Youtube Subscriber Counter if changed
                SubscriberText = ReadYoutubeSubscriberCounter()
                if SubscriberText != OldSubscriberText:
                    if Uhr.ShowText(SubscriberText):
                        OldSubscriberText=SubscriberText
                # show feed if changed
                NewsText = ReadNews()
                if NewsText != OldNewsText:
                    if Uhr.ShowText(NewsText):
                        OldNewsText=NewsText
                # show Date (if not busy with showing something else)
                Uhr.ShowText(Wochentag[int(tag)] + datum)
                    
            time.sleep(1)
    except KeyboardInterrupt:
        pass    
    Uhr.close()
    print("Stop der Uhr angefordert")
    Uhr.join()
    print("Uhr gestoppt")
