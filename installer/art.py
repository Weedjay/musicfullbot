"""Installer decoration: code-native neon wave and white surfaces, never raster text."""
from functools import lru_cache
import math
from pathlib import Path
import sys

from PIL import Image, ImageChops, ImageDraw, ImageFilter

# Shared with MusicFull's white/neon light theme.
BG = '#F9FBF7'
PANEL = '#FFFFFF'
BORDER = '#DCE6D4'
ACCENT = '#B8FA45'
ACCENT_TEXT = '#2C6B1D'
ON_ACCENT = '#203217'
INPUT = '#FCFDFA'
HOVER = '#F0F7E8'
TEXT = '#1D2E22'
MUTED = '#5C6C55'
PURPLE = ACCENT_TEXT



def asset_path(name):
    root = Path(sys._MEIPASS) / 'installer' if getattr(sys, 'frozen', False) else Path(__file__).resolve().parent
    return root / 'assets' / name


@lru_cache(maxsize=8)
def original_logo(size=180):
    """Code-native five-bar MusicFull mark, matching the desktop neon wave."""
    size = max(1, round(size))
    edge = size * 3
    image = Image.new('RGBA', (edge, edge))
    halo = Image.new('RGBA', image.size)
    glow = ImageDraw.Draw(halo)
    glow.rounded_rectangle((edge*.09, edge*.09, edge*.91, edge*.91), radius=edge*.22,
                           fill=(164, 255, 65, 105))
    image = Image.alpha_composite(image, halo.filter(ImageFilter.GaussianBlur(edge*.055)))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((edge*.08, edge*.08, edge*.92, edge*.92), radius=edge*.22,
                           fill='#19321B', outline='#4D7132', width=max(1,round(edge*.007)))
    bars = Image.new('RGBA', image.size)
    pen = ImageDraw.Draw(bars)
    unit = edge / 32
    for x, height in ((8, 6), (12, 12), (16, 18), (20, 12), (24, 6)):
        pen.rounded_rectangle(((x-1.15)*unit, (16-height/2)*unit,
                               (x+1.15)*unit, (16+height/2)*unit),
                              radius=1.15*unit, fill='#B7FF45')
    image = Image.alpha_composite(image, bars.filter(ImageFilter.GaussianBlur(edge*.025)))
    image = Image.alpha_composite(image, bars)
    return image.resize((size, size), Image.Resampling.LANCZOS)


@lru_cache(maxsize=6)
def sidebar_background(width, height):
    """Quiet white/green surface and fine sound waves; no flattened UI text."""
    width, height = max(1, width), max(1, height)
    image = Image.new('RGBA', (width, height))
    draw = ImageDraw.Draw(image)
    for y in range(height):
        tint = math.exp(-((y / height - .34) / .42) ** 2)
        draw.line((0, y, width, y), fill=(round(249-4*tint), 252, round(245-9*tint), 255))
    waves = Image.new('RGBA', image.size)
    stroke = ImageDraw.Draw(waves)
    for line in range(11):
        points = []
        for x in range(-2, width+3, 2):
            phase = x / max(1,width) * 4.2 + line*.14
            y = height*.87 + math.sin(phase)*height*.027 + (line-5)*height*.004
            points.append((x,y))
        stroke.line(points, fill=(76, 145, 36, 80 if line in (3,6) else 35), width=1)
    return Image.alpha_composite(image, waves)


@lru_cache(maxsize=32)
def icon(kind, size=24, color=ACCENT_TEXT):
    scale = 4
    image = Image.new('RGBA', (size * scale, size * scale))
    d = ImageDraw.Draw(image)
    u = size * scale / 24
    def line(points, width=1.7):
        d.line([(x * u, y * u) for x, y in points], fill=color, width=max(1, round(width * u)), joint='curve')
    if kind == 'music':
        line([(8, 17), (8, 5), (19, 3), (19, 15), (19, 8), (8, 10)])
        d.ellipse((3*u, 15*u, 9*u, 21*u), fill=color)
        d.ellipse((14*u, 13*u, 20*u, 19*u), fill=color)
    elif kind == 'sliders':
        for y, knob in ((6, 15), (12, 8), (18, 14)):
            line([(3, y), (21, y)])
            d.ellipse(((knob-2)*u, (y-2)*u, (knob+2)*u, (y+2)*u), fill=PANEL, outline=color, width=max(1,round(u*1.5)))
    elif kind == 'download':
        line([(12, 3), (12, 16)])
        line([(7, 11), (12, 16), (17, 11)])
        line([(4, 16), (4, 21), (20, 21), (20, 16)])
    elif kind == 'folder':
        line([(2, 7), (2, 20), (22, 20), (22, 7), (12, 7), (9, 4), (2, 4), (2, 7)])
    elif kind == 'check':
        d.ellipse((2*u, 2*u, 22*u, 22*u), outline=color, width=max(1,round(1.3*u)))
        line([(6.5, 12), (10.5, 16), (17.5, 8)], 1.8)
    return image.resize((size, size), Image.Resampling.LANCZOS)
