#!/usr/bin/env python
from PIL import Image, ImageFilter

class DrawerUP87:
    logo = Image.open('/home/pi/scripts/led/pix/up87b.png').convert('RGB')
    logoBlur = logo.resize((148,74)).crop((10,5,138,69)).filter(ImageFilter.BLUR)
    
    def draw(self, step):
        img = Image.new("RGB", (128,64))
        img.paste(self.logo, (0,0))
        blurh = 5
        blury = step % 100
        crop = self.logoBlur.crop((0, blury - blurh, 128, blury))
        img.paste(crop, (0, blury-blurh))
        return img
