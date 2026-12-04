import time
import sys
import os
from threading import Thread

sys.path.append(os.path.abspath(os.path.dirname(__file__) + '/..'))
from rgbmatrix import RGBMatrix, RGBMatrixOptions


# The same panel settings for video-viewer, which (unlike the Python binding)
# is not built with the Adafruit HAT PWM mapping as its default.
VIEWER_PANEL_FLAGS = [
    "--led-gpio-mapping=adafruit-hat-pwm", "--led-rows=64", "--led-cols=128",
    "--led-pwm-bits=11", "--led-pwm-lsb-nanoseconds=130", "--led-slowdown-gpio=2",
    "--led-rgb-sequence=RGB"]


def createMatrix(drop_privileges):
    options = RGBMatrixOptions()

    options.rows = 64
    options.cols = 128
    options.chain_length = 1
    options.parallel = 1
    options.row_address_type = 0
    options.multiplexing = 0
    options.pwm_bits = 11
    options.brightness = 20
    options.pwm_lsb_nanoseconds = 130
    options.led_rgb_sequence = "RGB"
    options.pixel_mapper_config = ""

    options.gpio_slowdown = 2
    options.drop_privileges = drop_privileges

    return RGBMatrix(options = options)


class LedBase(Thread):

    def __init__(self, drop_privileges=True):
        Thread.__init__(self)
        self.matrix = createMatrix(drop_privileges)

def start(matrixApp):
    matrixApp.start()
    print("Matrix App started")
    print("Press Ctrl-C to quit.")
    interrupted = False
    try:
        while matrixApp.is_alive():
            time.sleep(1)
    except KeyboardInterrupt:
        interrupted = True
    finally:
        matrixApp.stop()
        print("Stopping Matrix App")
        matrixApp.join()
    print("done")
    sys.exit(0 if interrupted else 1)
