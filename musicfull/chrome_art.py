"""Code-drawn decoration used exclusively by the desktop title bar."""
import math

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

CHROME_BG = '#07111D'
BAR_HEIGHT = 44
BUTTON_WIDTH = 50
BUTTON_HEIGHT = 34
BUTTON_GAP = 10
RIGHT_INSET = 14


def _bezier(start, first, second, end, steps=48):
    return [tuple((1 - t) ** 3 * start[j] + 3 * (1 - t) ** 2 * t * first[j]
                  + 3 * (1 - t) * t ** 2 * second[j] + t ** 3 * end[j] for j in (0, 1))
            for t in (i / steps for i in range(steps + 1))]


def render_surface(width, height, scale=1.0):
    """Antialiased navy frame, fine cyan waves and subtle control halos."""
    factor = 2
    w, h = max(2, width) * factor, max(2, height) * factor
    unit = scale * factor
    image = Image.new('RGBA', (w, h), CHROME_BG)
    ribbons = Image.new('RGBA', image.size)
    draw = ImageDraw.Draw(ribbons)
    left = max(245 * unit, w * 0.27)
    right = w - 206 * unit
    span = right - left
    if span > 80 * unit:
        for index in range(17):
            offset = (index - 8) * 0.9 * unit
            start = (left, h * 0.39 + offset * 0.4)
            low = (left + span * 0.28, h * 0.94 + offset * 0.23)
            peak = (left + span * 0.60, h * 0.26 + offset * 0.62)
            dip = (left + span * 0.83, h * 0.71 + offset * 0.27)
            end = (right, -h * 0.07 + offset)
            points = _bezier(start, (left + span * 0.08, h * 0.62 + offset),
                             (left + span * 0.15, h + offset * 0.6), low)
            points += _bezier(low, (left + span * 0.41, h * 0.92 + offset),
                              (left + span * 0.47, h * 0.02 + offset), peak)[1:]
            points += _bezier(peak, (left + span * 0.72, h * 0.32 + offset),
                              (left + span * 0.72, h * 0.85 + offset), dip)[1:]
            points += _bezier(dip, (left + span * 0.90, h * 0.65 + offset),
                              (left + span * 0.95, h * 0.10 + offset), end)[1:]
            color = (17, 135, 174, 75 if index % 4 else 110)
            if index == 8:
                color = (35, 213, 202, 150)
            draw.line(points, fill=color, width=max(1, round(unit * 0.55)))
        # Feather the start; there is no hard vertical edge beside the name.
        fade = Image.new('L', image.size, 0)
        fade_draw = ImageDraw.Draw(fade)
        for x in range(round(left), max(round(left), round(right))):
            opacity = min(1.0, (x - left) / max(1, span * 0.18))
            fade_draw.line((x, 0, x, h), fill=round(255 * opacity))
        ribbons.putalpha(ImageChops.multiply(ribbons.getchannel('A'), fade))
        image = Image.alpha_composite(image, ribbons.filter(ImageFilter.GaussianBlur(unit * 1.5)))
        image = Image.alpha_composite(image, ribbons)

    # A slim separator and soft blue / mint / rose halos echo the reference.
    halos = Image.new('RGBA', image.size)
    halo_draw = ImageDraw.Draw(halos)
    for index, color in enumerate(((37, 151, 213, 55), (21, 201, 171, 52), (224, 71, 112, 52))):
        x = w - (RIGHT_INSET + BUTTON_WIDTH + (2 - index) * (BUTTON_WIDTH + BUTTON_GAP)) * unit
        y = (h - BUTTON_HEIGHT * unit) / 2
        halo_draw.rounded_rectangle((x, y, x + BUTTON_WIDTH * unit, y + BUTTON_HEIGHT * unit),
                                    radius=11 * unit, outline=color, width=max(1, round(2 * unit)))
    image = Image.alpha_composite(image, halos.filter(ImageFilter.GaussianBlur(3 * unit)))
    draw = ImageDraw.Draw(image)
    divider = w - 200 * unit
    draw.line((divider, h * 0.26, divider, h * 0.74), fill=(36, 82, 102, 150), width=max(1, round(unit * 0.7)))

    radius = 13 * unit
    edge = Image.new('L', image.size)
    edge_draw = ImageDraw.Draw(edge)
    edge_draw.rounded_rectangle((0, 0, w - 1, h - 1), radius=radius, outline=205, width=max(1, round(unit)))
    colors = Image.new('RGBA', image.size)
    color_draw = ImageDraw.Draw(colors)
    for x in range(w):
        progress = x / max(1, w - 1)
        color = tuple(round(a + (b - a) * progress) for a, b in zip((24, 169, 157), (45, 65, 91)))
        color_draw.line((x, 0, x, h), fill=(*color, 255))
    colors.putalpha(edge)
    image = Image.alpha_composite(image, colors.filter(ImageFilter.GaussianBlur(unit * 2)))
    image = Image.alpha_composite(image, colors)
    mask = Image.new('L', image.size)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius=radius, fill=255)
    image.putalpha(mask)
    return image.resize((max(2, width), max(2, height)), Image.Resampling.LANCZOS)


def control_icon(kind, color, size=18):
    """Keep window glyphs aligned independently of the installed symbol font."""
    unit = 3
    image = Image.new('RGBA', (size * unit, size * unit))
    draw = ImageDraw.Draw(image)
    stroke = 2 * unit
    if kind == 'minimize':
        draw.line((3 * unit, 9 * unit, 15 * unit, 9 * unit), fill=color, width=stroke)
    elif kind == 'close':
        draw.line((4 * unit, 4 * unit, 14 * unit, 14 * unit), fill=color, width=stroke)
        draw.line((14 * unit, 4 * unit, 4 * unit, 14 * unit), fill=color, width=stroke)
    elif kind == 'restore':
        draw.line((7 * unit, 3 * unit, 15 * unit, 3 * unit, 15 * unit, 11 * unit), fill=color, width=stroke)
        draw.rectangle((3 * unit, 7 * unit, 11 * unit, 15 * unit), outline=color, width=stroke)
    else:
        draw.rectangle((3 * unit, 4 * unit, 15 * unit, 14 * unit), outline=color, width=stroke)
    return image


def logo_frames(source, size=38, count=32):
    """Precompute a quiet breathing glow in the supplied logo's own colors."""
    if source is None:
        return ()
    unit = 3
    dimension = size * unit
    art = ImageOps.contain(source.convert('RGBA'), (28 * unit, 28 * unit), Image.Resampling.LANCZOS)
    # Isolate the existing colored light from its navy rectangular background.
    alpha = Image.new('L', art.size)
    alpha.putdata([round(a * min(1.0, max(0.0, (max(r, g, b) - 62) / 115)))
                   for r, g, b, a in art.getdata()])
    art.putalpha(alpha)
    emitter = Image.new('RGBA', (dimension, dimension))
    emitter.alpha_composite(art, ((dimension - art.width) // 2, (dimension - art.height) // 2))
    halo = emitter.filter(ImageFilter.GaussianBlur(3 * unit))
    frames = []
    for index in range(count):
        pulse = (1 - math.cos(2 * math.pi * index / count)) / 2
        light = halo.copy()
        light.putalpha(halo.getchannel('A').point(lambda value: round(value * (0.45 + pulse * 0.65))))
        core = emitter.copy()
        core.putalpha(emitter.getchannel('A').point(lambda value: round(value * (0.80 + pulse * 0.20))))
        frames.append(Image.alpha_composite(light, core))
    return tuple(frames)
