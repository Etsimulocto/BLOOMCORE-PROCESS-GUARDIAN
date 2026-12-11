# =============================================================================
# BLOOMCORE PROCESS GUARDIAN
# File: tools/build_icon.py
# Purpose: Create multi-resolution Windows .ico, using an original spiral emblem.
# =============================================================================
from pathlib import Path
import math
from PIL import Image, ImageDraw

root = Path(__file__).resolve().parents[1]
folder = root / "assets"
folder.mkdir(exist_ok=True)
size = 512
im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
draw = ImageDraw.Draw(im)
draw.rounded_rectangle((12, 12, 500, 500), radius=120,
                       fill=(16, 23, 36, 255),
                       outline=(64, 213, 181, 255), width=13)
cx, cy = 255, 250
points = []
for i in range(620):
    t = i / 619 * 5.3 * math.pi
    radius = 12 + 12.8 * t
    points.append((cx + radius * math.cos(t), cy + radius * math.sin(t)))
draw.line(points, fill=(72, 229, 192, 255), width=22, joint="curve")
draw.ellipse((cx-13, cy-13, cx+13, cy+13), fill=(228, 249, 238, 255))
for x, y in [(130, 377), (246, 432), (370, 378)]:
    draw.ellipse((x-10, y-10, x+10, y+10), fill=(236, 187, 95, 255))
im.save(folder / "guardian.ico", format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48),
               (64, 64), (128, 128), (256, 256)])
print("Generated:", folder / "guardian.ico")
