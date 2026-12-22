#!/usr/bin/env python3
"""Gridded, labelled zoom crop of the ORIGINAL portrait for measuring the config coordinates by eye.
Usage: measure_grid.py art.jpg x0 y0 x1 y1 scale step out.png   (e.g. 560 360 730 420 8 10 mouth_grid.png)"""
import sys
from PIL import Image, ImageDraw
im = Image.open(sys.argv[1]).convert('RGB')
x0, y0, x1, y1, s, step = map(int, sys.argv[2:8])
c = im.crop((x0, y0, x1, y1)).resize(((x1 - x0) * s, (y1 - y0) * s), Image.NEAREST)
d = ImageDraw.Draw(c)
for x in range((x0 // step + 1) * step, x1, step):
    d.line([((x - x0) * s, 0), ((x - x0) * s, c.height)], fill=(0, 255, 255) if x % (step * 2) == 0 else (255, 0, 255)); d.text(((x - x0) * s + 2, 2), str(x), fill=(0, 0, 255))
for y in range((y0 // step + 1) * step, y1, step):
    d.line([(0, (y - y0) * s), (c.width, (y - y0) * s)], fill=(0, 255, 255) if y % (step * 2) == 0 else (255, 0, 255)); d.text((2, (y - y0) * s + 2), str(y), fill=(0, 0, 255))
c.save(sys.argv[8])
