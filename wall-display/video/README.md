# Patched `video-viewer` for the wall display

`video-viewer.cc` is hzeller's `rpi-rgb-led-matrix/utils/video-viewer.cc`
(GPL-2.0, see the library's `COPYING`; upstream md5
`05bf3a2ebc85124681cb47350a1a4381`) with two additions used by `up87.py`:

- `-C` centre-crops the source to the panel's aspect ratio (2:1) before
  scaling, so 16:9 video fills the panel without black bars or stretching.
- `-M<format>` forces the input demuxer (`-Mmatroska` for uploaded clips), so
  uploaded files are never content-probed.

The vendored `wall-display/rpi-rgb-led-matrix` tree stays unmodified.
Deployment never builds or copies this program; build it on the wall Pi by
hand (needs `libavcodec-dev libavformat-dev libswscale-dev libavutil-dev`,
installed 2026-12-04, and the already built `/home/pi/rpi-rgb-led-matrix/lib`):

```sh
mkdir -p /home/pi/video-viewer-src
# copy video-viewer.cc to /home/pi/video-viewer-src/, then:
cd /home/pi/video-viewer-src
g++ -O3 -W -Wall -Wextra -Wno-unused-parameter -D_FILE_OFFSET_BITS=64 \
  -I/home/pi/rpi-rgb-led-matrix/include video-viewer.cc -o video-viewer \
  -L/home/pi/rpi-rgb-led-matrix/lib -lrgbmatrix -lrt -lm -lpthread \
  $(pkg-config --cflags --libs libavcodec libavformat libswscale libavutil)
sudo install -o root -g root -m 0755 video-viewer /home/pi/rpi-rgb-led-matrix/utils/video-viewer
```

The panel is wired through an Adafruit HAT in PWM mode, so the viewer always
needs `--led-gpio-mapping=adafruit-hat-pwm` (the Python binding has it
compiled in as its default; this library build does not).
