#!/usr/bin/env python3
# Based on RollingClock by joe703 / https://www.youtube.com/channel/UChMi8gAr52_jZXIpr9WXYQQ
# which was inspired by luma.led_matrix/examples/silly_clock.py by ttsiodras
# https://github.com/rm-hull/luma.led_matrix/blob/master/examples/silly_clock.py
import os
import threading
import time
from PIL import Image, ImageOps, ImageFont
from luma.led_matrix.device import max7219
from luma.core.interface.serial import spi, noop
from luma.core.render import canvas

class PacMan(threading.Thread):

    path = os.path.dirname(os.path.abspath(__file__)) + '/pix/'

    def __DrawScene(self, state, t):
        with canvas(self.device) as draw:
            if t < 300:
                p = t - 100
                self.__DrawSprite(draw, 'pac', p - 8, 0, False, state)
                self.__DrawSprite(draw, 'ghost',  p - 24, 0, False, state)
                self.__DrawSprite(draw, 'ghost', p - 36, 0, False, state)
                self.__DrawSprite(draw, 'ghost', p - 48, 0, False, state)
                self.__DrawPallets(draw, p)
            elif t >= 300 and t < 500:
                p = t - 300
                self.__DrawSprite(draw, 'pac', 128 - p, 0, True, state)
                self.__DrawSprite(draw, 'ghost', 128 - p + 16, 0, True, state)
                self.__DrawSprite(draw, 'ghost', 128 - p + 28, 0, True, state)
                self.__DrawSprite(draw, 'ghost', 128 - p + 40, 0, True, state)
            elif t >= 500 and t < 633:
                p = t - 500
                self.__DrawSprite(draw, 'ghostx', (p - 16) // 2, 0, False, state)
                self.__DrawSprite(draw, 'ghostx', (p - 40) // 2, 0, False, state)
                self.__DrawSprite(draw, 'ghostx', (p - 64) // 2, 0, False, state)
                self.__DrawSprite(draw, 'pac', p - 100, 0, False, state)
            elif t >= 633 and t < 657:
                p = t - 500
                self.__DrawSprite(draw, 'ghostx', (p - 16) // 2, 0, False, state)
                self.__DrawSprite(draw, 'ghostx', (p - 40) // 2, 0, False, state)
                self.__DrawSprite(draw, 'ghosteyes', 633 + 33 - t, 0)
                self.__DrawSprite(draw, 'pac', p - 100, 0, False, state)
            elif t >= 657 and t < 682:
                p = t - 500
                self.__DrawSprite(draw, 'ghostx', (p - 16) // 2, 0, False, state)
                self.__DrawSprite(draw, 'ghosteyes', 657 + 57 - t, 0)
                self.__DrawSprite(draw, 'ghosteyes', 633 + 33 - t, 0)
                self.__DrawSprite(draw, 'pac', p - 100, 0, False, state)
            elif t >= 682 and t < 800:
                p = t - 500
                self.__DrawSprite(draw, 'ghosteyes', 682 + 82 - t, 0)
                self.__DrawSprite(draw, 'ghosteyes', 657 + 57 - t, 0)
                self.__DrawSprite(draw, 'ghosteyes', 633 + 33 - t, 0)
                self.__DrawSprite(draw, 'pac', p - 100, 0, False, state)
            

    def __DrawSprite(self, draw, sprite, x, y, flipped = False, state = None):
        if state is None:
            img = Image.open(self.path + sprite + '.png')
        else:
            if state < 5:
                img = Image.open(self.path + sprite + '1.png')
            else:
                img = Image.open(self.path + sprite + '2.png')
        if flipped:
            img = ImageOps.mirror(img)
        draw.bitmap((x, y), img, fill='white')

    def __DrawPallets(self, draw, t):
        img = Image.open(self.path + 'pallet.png')
        i = 0
        while i < self.device.width:
            if i > t-7:
                draw.bitmap((i,0), img, fill='white')
            i = i + 6

    def __init__(self, control=None):
        # Init Own Thread for Clock
        threading.Thread.__init__(self)
        # Init LED Matrix
        serial = spi(port=0, device=0, gpio=noop())
        self.device = max7219(serial, width=128, height=8, block_orientation=-90)
        self.device.contrast(16)
        self.control = control
        self.messageFont = ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf', 8)
        self.__Run = True
    
    def run(self):
        # Clock is running
        t = 0
        message = None
        x = 0
        looping = False
        inverted = False
        revision = 0
        generation = 0

        while self.__Run:
            if (message is not None and self.control is not None and
                    (self.control.message_stopped(generation) or
                     (looping and self.control.loop_interrupted(revision)))):
                message = None
            if self.control is not None and message is None:
                message, revision, generation = self.control.next_message_state()
                x = self.device.width
                looping = isinstance(message, dict) and message.get('loop', False)
                inverted = isinstance(message, dict) and message.get('invert', False)
                if isinstance(message, dict):
                    message = message['text']
            if message is not None:
                with canvas(self.device) as draw:
                    if inverted:
                        draw.rectangle((0, 0, self.device.width - 1, 7), fill='white')
                    draw.text((x, -1), message, fill='black' if inverted else 'white', font=self.messageFont)
                    width = draw.textlength(message, font=self.messageFont)
                x -= 1
                if x < -width:
                    if looping:
                        x = self.device.width
                    else:
                        message = None
            elif self.control is not None and not self.control.get_enabled():
                with canvas(self.device):
                    pass
            else:
                t = (t + 1) % 800
                state = t % 10
                self.__DrawScene(state, t)
            time.sleep(0.02)
            
    def close(self):
        self.__Run = False
        
if __name__ == "__main__":
    from matrix_control import MatrixControl, start_server

    control = MatrixControl('/var/lib/displays/matrix-mode.json')
    pacman = PacMan(control)
    server = start_server(control, '/etc/displays/control.json')
    pacman.start()
    print("Pac-Man started")
    print("Press Ctrl-C to quit.")
    interrupted = False
    try:
        while pacman.is_alive():
            pacman.join(timeout=1)
    except KeyboardInterrupt:
        interrupted = True
    finally:
        if server is not None:
            server.stop()
        pacman.close()
        print("stopping Pac-Man")
        pacman.join()
    print("done")
    if not interrupted:
        raise SystemExit(1)
