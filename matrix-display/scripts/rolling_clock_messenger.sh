#!/bin/sh
echo sending message $1 to clock
echo $1 > /home/pi/scripts/clock/pipe
