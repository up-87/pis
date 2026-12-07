#!/usr/bin/env python
import gc
import signal
import subprocess
import time
import ledbase
import queue
from PIL import Image
from drawerUP87 import DrawerUP87
from drawerYouTube import DrawerYouTube
from drawerClock import DrawerClock
from decoratorText import DecoratorText
from pictureEffect import createEffect

VIEWER = "/home/pi/rpi-rgb-led-matrix/utils/video-viewer"
popen = subprocess.Popen

class MatrixElement:
    def __init__(self, names, drawer, stepCount):
        self.names = names
        self.drawer = drawer
        self.stepCount = stepCount

    def isOn(self, drawers):
        return any(drawers.get(name, True) for name in self.names)

class UP87Matrix(ledbase.LedBase):
    # Names match wall_control.DRAWERS, which the control page switches on and off;
    # the YouTube drawer has one per channel and stays in rotation while any is on.
    me = [
            MatrixElement(["up87"], DrawerUP87(), 300),
            MatrixElement(["youtube_up87", "youtube_freizeitparks"], DrawerYouTube(), 1000),
            MatrixElement(["clock"], DrawerClock(), 6000)
            ]

    def __init__(self, control=None):
        super().__init__(drop_privileges=control is None)
        self.control = control
        self.textQueue = queue.Queue()
        self.textDecorator = None
        self.textLoop = False
        self.textRevision = 0
        self.textGeneration = None
        self.pictureRaw = None
        self.pictureEffectName = None
        self.pictureEffect = None
        self.pictureStep = 0
        self.brightness = None
        self.__run = True

    def decorate(self, img):
        if (self.textDecorator is not None and self.control is not None and
                ((self.textGeneration is not None and self.control.message_stopped(self.textGeneration)) or
                 (self.textLoop and self.control.loop_interrupted(self.textRevision)))):
            self.textDecorator = None
            self.textLoop = False
            self.textGeneration = None
        if self.textDecorator is None:
            message, revision, generation = (self.control.next_message_state() if self.control is not None
                                             else (None, 0, None))
            if message is not None:
                self.textGeneration = generation
                if isinstance(message, dict):
                    def color(value):
                        return tuple(int(value[i:i + 2], 16) for i in (1, 3, 5))
                    self.textLoop = message.get("loop", False)
                    self.textRevision = revision
                    self.textDecorator = DecoratorText(message["text"], img, literal=True,
                        loop=self.textLoop, size=message.get("size", 15),
                        colorFg=color(message.get("text_color", "#000000")),
                        colorBg=color(message.get("bar_color", "#ffffff")),
                        barVisible=message.get("bar_visible", True))
                else:
                    self.textDecorator = DecoratorText(message, img, literal=True)
            elif not self.textQueue.empty():
                textConfig = self.textQueue.get()
                self.textGeneration = None
                self.textDecorator = DecoratorText(textConfig, img)
        if self.textDecorator is not None:
            self.textDecorator = self.textDecorator.decorate(img)

    def applyBrightness(self):
        if self.control is None:
            return
        brightness = self.control.get_brightness()
        if brightness != self.brightness:
            self.matrix.brightness = brightness
            self.brightness = brightness

    def picture(self):
        raw, effect = self.control.current_picture_state() if self.control is not None else (None, None)
        if raw is None:
            self.pictureRaw = None
            return None
        if raw is not self.pictureRaw or effect != self.pictureEffectName:
            self.pictureEffect = createEffect(effect, Image.frombytes("RGB", (128, 64), raw))
            self.pictureRaw = raw
            self.pictureEffectName = effect
            self.pictureStep = 0
        img = self.pictureEffect.frame(self.pictureStep)
        self.pictureStep += 1
        return img

    def nextElement(self, element, drawers):
        for offset in range(1, len(self.me) + 1):
            candidate = (element + offset) % len(self.me)
            if self.me[candidate].isOn(drawers):
                return candidate
        return element

    def viewerArgs(self, request, brightness):
        args = [VIEWER, "-C"]
        if request.forced_format:
            args.append("-M" + request.forced_format)
        if request.loop:
            args.append("-f")
        return args + ledbase.VIEWER_PANEL_FLAGS + ["--led-brightness=%d" % brightness, request.target]

    def playVideo(self, request):
        # video-viewer needs the panel: release ours, run it, take the panel back.
        args = self.viewerArgs(request, self.control.get_brightness())
        self.matrix.Clear()
        self.matrix = None
        gc.collect()
        error = None
        try:
            child = popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, cwd="/", close_fds=True,
                          env={"PATH": "/usr/bin:/bin"})
        except OSError:
            child = None
            error = "Video player missing"
        while child is not None and child.poll() is None:
            if not self.__run or self.control.video_should_stop(request.token):
                child.send_signal(signal.SIGINT)
                try:
                    child.wait(5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
                child = None
            else:
                time.sleep(0.1)
        if child is not None and child.returncode != 0:
            error = "Video could not be played"
        self.matrix = ledbase.createMatrix(False)
        self.brightness = None
        self.control.video_ended(request.token, error)

    def run(self):
        step = 0
        element = 0

        canvas = self.matrix.CreateFrameCanvas()
        while self.__run:
            video = self.control.current_video() if self.control is not None else None
            if video is not None:
                canvas = None
                self.playVideo(video)
                canvas = self.matrix.CreateFrameCanvas()
                continue

            canvas.Clear()

            self.applyBrightness()
            picture = self.picture()
            enabled = picture is None and (self.control is None or self.control.get_enabled())
            if picture is not None:
                img = picture
            elif enabled:
                drawers = self.control.get_drawers() if self.control is not None else {}
                if not self.me[element].isOn(drawers):
                    element = self.nextElement(element, drawers)
                    step = 0
                m = self.me[element]
                if hasattr(m.drawer, "selectChannels"):
                    m.drawer.selectChannels(drawers)
                img = m.drawer.draw(step)
                if img is False:
                    step = m.stepCount + 1
                    img = Image.new("RGB", (128, 64))
            else:
                img = Image.new("RGB", (128, 64))
            
            self.decorate(img)

            canvas.SetImage(img, 0, 0, unsafe=False)
            
            canvas = self.matrix.SwapOnVSync(canvas)
            if enabled:
                if step > m.stepCount:
                    element = self.nextElement(element, drawers)
                    step = 0
                else:
                    step += 1

            time.sleep(0.01)

    def stop(self):
        self.__run = False

if __name__ == "__main__":
    from wall_control import WallControl, start_server

    control = WallControl('/var/lib/displays/wall-mode.json',
                          clip_dir='/var/lib/displays-video/clips',
                          temp_dir='/run/displays-video')
    control.clean_temp()
    up87 = UP87Matrix(control)
    server = start_server(control, '/etc/displays/control.json')
    try:
        ledbase.start(up87)
    finally:
        if server is not None:
            server.stop()
