#!/bin/sh
echo starting RollingClockPiper
nohup /home/pi/scripts/clock/RollingClockPiper.py > /dev/null 2>&1 &
