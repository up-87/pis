#!/usr/bin/env python3
import sys
import zmq

if len(sys.argv) == 2:
    request = sys.argv[1]
    context = zmq.Context()
    socket = context.socket(zmq.REQ)
    socket.connect("tcp://localhost:5555")
    print("Sending message %s..." % request)
    socket.send_string(request)
else:
    print("no message to send")
