#!/usr/bin/env python
import time
import ledbase
from PIL import Image


class ImageScroller(ledbase.LedBase):

    def run(self):
        self.__run = True
        
        self.image = Image.open('pix/test.png').convert('RGB')
        img_width, img_height = self.image.size
        
        if img_height > self.matrix.height:
            scale = img_height // self.matrix.height
            img_height = self.matrix.height
            img_width = img_width // scale
            self.image = self.image.resize((img_width, img_height), Image.ANTIALIAS)

        xpos = 0
        max_images = self.matrix.width // img_width + 1
        
        canvas = self.matrix.CreateFrameCanvas()
        while self.__run:
            canvas.Clear()
            xpos += 1
            if (xpos > img_width):
                xpos = 0

            xoff = 0
            while xoff < max_images:
                canvas.SetImage(self.image, -xpos + xoff * img_width, 0, unsafe=False)
                xoff += 1

            canvas = self.matrix.SwapOnVSync(canvas)
            time.sleep(0.01)

    def stop(self):
        self.__run = False

if __name__ == "__main__":
    imageScroller = ImageScroller()
    ledbase.start(imageScroller)
