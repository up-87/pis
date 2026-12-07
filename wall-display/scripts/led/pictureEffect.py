#!/usr/bin/env python
import random
from PIL import Image, ImageChops, ImageDraw, ImageFilter

# Names match wall_control.PICTURE_EFFECTS, which the control page offers.
EFFECTS = ("none", "scan", "shine", "glitch")

class PictureEffect:
    def __init__(self, img):
        self.img = img

    def frame(self, step):
        return self.img.copy()

class EffectScan(PictureEffect):
    # The blurred band of the UP87 logo (drawerUP87), moving down the picture.
    def __init__(self, img):
        super().__init__(img)
        self.blur = img.resize((148, 74)).crop((10, 5, 138, 69)).filter(ImageFilter.BLUR)

    def frame(self, step):
        img = self.img.copy()
        blurh = 5
        blury = step % 100
        img.paste(self.blur.crop((0, blury - blurh, 128, blury)), (0, blury - blurh))
        return img

class EffectShine(PictureEffect):
    # A soft diagonal band of light sweeps left to right, then rests.
    period = 160
    speed = 4
    bandX = 160

    def __init__(self, img):
        super().__init__(img)
        self.bright = Image.blend(img, Image.new("RGB", img.size, (255, 255, 255)), 0.6)
        self.mask = Image.new("L", (2 * self.bandX + 48, 64))
        x = self.bandX
        ImageDraw.Draw(self.mask).polygon([(x, 63), (x + 16, 63), (x + 48, 0), (x + 32, 0)], fill=255)
        self.mask = self.mask.filter(ImageFilter.GaussianBlur(4))
        self.maxOffset = self.mask.width - 128

    def frame(self, step):
        offset = self.maxOffset - min((step % self.period) * self.speed, self.maxOffset)
        window = self.mask.crop((offset, 0, offset + 128, 64))
        return Image.composite(self.bright, self.img, window)

class EffectGlitch(PictureEffect):
    # Steady most of the time, then a short burst of shifted slices and split colours.
    period = 150
    burst = 10

    def __init__(self, img, rng=None):
        super().__init__(img)
        self.random = rng or random.Random()

    def frame(self, step):
        if step % self.period < self.period - self.burst:
            return self.img.copy()
        img = self.img.copy()
        for _ in range(self.random.randint(2, 5)):
            y = self.random.randrange(64)
            h = self.random.randint(1, 8)
            img.paste(self.img.crop((0, y, 128, min(64, y + h))), (self.random.randint(-16, 16), y))
        r, g, b = img.split()
        shift = self.random.randint(1, 3)
        return Image.merge("RGB", (ImageChops.offset(r, shift, 0), g, ImageChops.offset(b, -shift, 0)))

def createEffect(name, img, **options):
    effects = {"none": PictureEffect, "scan": EffectScan, "shine": EffectShine, "glitch": EffectGlitch}
    if name not in effects:
        raise ValueError("unknown picture effect")
    return effects[name](img, **options)
