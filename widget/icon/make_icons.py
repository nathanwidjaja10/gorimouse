#!/usr/bin/env python3
"""Builds the widget icons from icon/source.webp (the colour pixel-art cat).

Outputs, next to this file:
  cat.png              the cat on a transparent background (white background removed)
  menubar.png          colour menu bar icon, 40 px = 20 pt @2x, with a thin light outline so it reads on a dark bar
  menubar-alarm.png    the same with a red dot, shown while a service is over its limit
  AppIcon.icns         the app icon: the cat on a dark rounded square (Finder, Spotlight, Launchpad)

Run `python3 make_icons.py [preview.png]` after replacing source.webp; build.sh copies the results into the app.
Needs Pillow and numpy.
"""

import os
import subprocess
import sys
import tempfile

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))


def border_connected(mask):
    """True for the pixels of `mask` that are connected (4-way) to the image border."""
    h, w = mask.shape
    seen = np.zeros_like(mask, dtype=bool)
    stack = [(y, x) for y in range(h) for x in (0, w - 1)] + [(y, x) for x in range(w) for y in (0, h - 1)]
    while stack:
        y, x = stack.pop()
        if seen[y, x] or not mask[y, x]:
            continue
        seen[y, x] = True
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            ny, nx = y + dy, x + dx
            if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not seen[ny, nx]:
                stack.append((ny, nx))
    return seen


def cut_background(im):
    """Makes the white background transparent without touching the light cat face (which is cream, not white)."""
    rgb = np.array(im.convert('RGB')).astype(int)
    background = border_connected(rgb.min(axis=2) >= 232)
    alpha = np.where(background, 0, 255).astype(np.uint8)
    # Compression leaves grey, light fringe pixels along the outline: drop those that touch the background.
    grey_light = ((rgb.max(axis=2) - rgb.min(axis=2)) < 22) & (rgb.mean(axis=2) > 110)
    for _ in range(2):
        touching = np.zeros_like(background)
        gone = alpha == 0
        touching[1:, :] |= gone[:-1, :]
        touching[:-1, :] |= gone[1:, :]
        touching[:, 1:] |= gone[:, :-1]
        touching[:, :-1] |= gone[:, 1:]
        alpha[touching & grey_light & (alpha == 255)] = 0
    out = np.dstack([rgb.astype(np.uint8), alpha])
    return Image.fromarray(out, 'RGBA')


def square_crop(im, margin=0.04):
    box = im.getchannel('A').point(lambda v: 255 if v > 0 else 0).getbbox()
    im = im.crop(box)
    side = int(max(im.size) * (1 + 2 * margin))
    canvas = Image.new('RGBA', (side, side), (0, 0, 0, 0))
    canvas.paste(im, ((side - im.width) // 2, (side - im.height) // 2))
    return canvas


def resize(im, size):
    """Resize with premultiplied alpha so transparent edges do not pick up a dark fringe."""
    return im.convert('RGBa').resize((size, size), Image.LANCZOS).convert('RGBA')


def with_outline(cat, size, outline_px, inner):
    """The cat scaled to `inner` px on a `size` px canvas, with a light outline `outline_px` thick around its silhouette."""
    small = resize(cat, inner)
    canvas = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    canvas.paste(small, ((size - inner) // 2, (size - inner) // 2))
    halo_alpha = canvas.getchannel('A').filter(ImageFilter.MaxFilter(2 * outline_px + 1))
    halo = Image.new('RGBA', (size, size), (255, 255, 255, 0))
    halo.putalpha(halo_alpha.point(lambda v: int(v * 0.92)))
    return Image.alpha_composite(halo, canvas)


def menubar_icons(cat):
    base = with_outline(cat, 40, 2, 36)
    alarm = base.copy()
    d = ImageDraw.Draw(alarm)
    d.ellipse((24, 0, 39, 15), fill=(255, 255, 255, 255))
    d.ellipse((26, 2, 37, 13), fill=(235, 52, 52, 255))
    return base, alarm


def app_icon(cat):
    canvas = Image.new('RGBA', (1024, 1024), (0, 0, 0, 0))
    plate = Image.new('RGBA', (824, 824), (0, 0, 0, 0))
    # vertical gradient on the plate, same navy family as the Office Board
    grad = np.zeros((824, 824, 4), dtype=np.uint8)
    for y in range(824):
        t = y / 823
        grad[y, :, :3] = (int(34 - 14 * t), int(34 - 14 * t), int(72 - 28 * t))
        grad[y, :, 3] = 255
    plate = Image.fromarray(grad, 'RGBA')
    mask = Image.new('L', (824, 824), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, 823, 823), radius=185, fill=255)
    plate.putalpha(mask)
    canvas.paste(plate, (100, 100))
    cat_big = resize(cat, 600)
    canvas.alpha_composite(cat_big, (212, 224))
    return canvas


def write_icns(icon, path):
    sizes = [(16, 1), (16, 2), (32, 1), (32, 2), (128, 1), (128, 2), (256, 1), (256, 2), (512, 1), (512, 2)]
    with tempfile.TemporaryDirectory() as tmp:
        iconset = os.path.join(tmp, 'AppIcon.iconset')
        os.mkdir(iconset)
        for base, scale in sizes:
            name = f'icon_{base}x{base}{"@2x" if scale == 2 else ""}.png'
            resize(icon, base * scale).save(os.path.join(iconset, name))
        subprocess.run(['iconutil', '-c', 'icns', iconset, '-o', path], check=True)


def preview(cat, base, alarm, icon, path):
    scale = 6
    strip = Image.new('RGBA', (2 * 40 * scale + 3 * 24, 2 * (40 * scale + 24) + 24 + 256), (120, 120, 120, 255))
    for row, bar in enumerate(((236, 236, 242, 255), (40, 40, 46, 255))):
        y = 12 + row * (40 * scale + 24)
        ImageDraw.Draw(strip).rectangle((6, y - 6, strip.width - 6, y + 40 * scale + 6), fill=bar)
        for i, im in enumerate((base, alarm)):
            big = im.resize((40 * scale, 40 * scale), Image.NEAREST)
            strip.alpha_composite(big, (24 + i * (40 * scale + 24), y))
    strip.alpha_composite(resize(icon, 256), (24, strip.height - 256 - 12))
    small = resize(base, 20)  # the real on-screen size at 1x for a sanity check
    strip.alpha_composite(small, (strip.width - 60, strip.height - 60))
    strip.save(path)


def main():
    cat = square_crop(cut_background(Image.open(os.path.join(HERE, 'source.webp'))))
    cat.save(os.path.join(HERE, 'cat.png'))
    base, alarm = menubar_icons(cat)
    base.save(os.path.join(HERE, 'menubar.png'))
    alarm.save(os.path.join(HERE, 'menubar-alarm.png'))
    icon = app_icon(cat)
    write_icns(icon, os.path.join(HERE, 'AppIcon.icns'))
    if len(sys.argv) > 1:
        preview(cat, base, alarm, icon, sys.argv[1])
    print('icons written to', HERE)


if __name__ == '__main__':
    main()
