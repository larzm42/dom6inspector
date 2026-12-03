#!/usr/bin/env python3
"""Convert .tga sprite files to .png for web viewing.

Writes each .png next to its .tga source (the mod inspector requests
<same dir>/<same name>.png, which is how the .tga-to-.png URL rewrite works).
Existing .png files are left alone unless --force is given.

Per the mod manual, tgas have 24- or 32-bit color. Images without a useful
alpha channel use a color convention that this script applies: pure black
(0,0,0) becomes fully transparent and magenta becomes a shadow (black with
50% alpha). This covers 24-bit files, and 32-bit files whose alpha channel
is constant (a dummy channel carrying no information).
Magenta is also mapped to a 50% black shadow in images that do have a real
alpha channel. "Magenta" is matched loosely (r and b >= 240, g <= 10)
because files use shades such as (255,0,255) and (248,0,248); 32-bit files
with real per-pixel alpha keep that alpha everywhere else.

By default each png is trimmed to the bounding box of its visible pixels
(the base game's images/items/*.png are cropped the same way). With
--no-crop the original tga canvas is kept, so the art sits wherever the
mod author placed it on that canvas.

Usage:
    python3 tools/tga2png.py [root ...]        # default root: mods
    python3 tools/tga2png.py mods/DomEnhanced-clockwork_v2.171.dm ...
    python3 tools/tga2png.py --dry-run mods
    python3 tools/tga2png.py --force mods
    python3 tools/tga2png.py --no-crop mods

Requires Pillow:  pip install pillow
"""

import argparse
import collections
import os
import sys

from PIL import Image


def is_magenta(r, g, b):
    # the manual's "magenta" shadow color is not always pure (255,0,255);
    # files also use shades such as (248,0,248)
    return r >= 240 and b >= 240 and g <= 10


def add_convention_alpha(im):
    """Apply the mod manual's color convention to an image without alpha:
    pure black -> fully transparent, magenta -> 50% black shadow."""
    im = im.convert('RGBA')
    BLACK = (0, 0, 0, 0)
    SHADOW = (0, 0, 0, 128)
    OPAQUE = 255
    im.putdata([
        BLACK if (r, g, b) == (0, 0, 0) else
        SHADOW if is_magenta(r, g, b) else
        (r, g, b, OPAQUE)
        for (r, g, b, _) in im.getdata()
    ])
    return im


def apply_magenta_shadow(im):
    """Magenta pixels are a 50% black shadow even when the image has a real
    alpha channel; all other pixels are left untouched."""
    im = im.convert('RGBA')
    SHADOW = (0, 0, 0, 128)
    im.putdata([
        SHADOW if is_magenta(r, g, b) else (r, g, b, a)
        for (r, g, b, a) in im.getdata()
    ])
    return im


def convert_file(src, dst, force, crop):
    """Returns one of: 'converted', 'skipped', or raises."""
    if os.path.exists(dst) and not force:
        return 'skipped'
    with Image.open(src) as im:
        if im.format is not None and im.format != 'TGA':
            raise ValueError('not a TGA file (format=%s)' % im.format)
        im.load()
        # transparency: RGBA/LA images keep their alpha channel on save;
        # palette images carry it as a transparent color index, which the
        # PNG encoder would drop, so expand to RGBA explicitly
        if im.mode == 'P' and im.info.get('transparency') is not None:
            im = im.convert('RGBA')
        apply_convention = 'A' not in im.mode
        if not apply_convention:
            lo, hi = im.getchannel('A').getextrema()
            # a constant alpha channel (e.g. all 255) is a dummy; the
            # sprite's real transparency lives in the black/magenta colors
            apply_convention = lo == hi
        if apply_convention:
            im = add_convention_alpha(im)
        else:
            im = apply_magenta_shadow(im)
        if crop:
            # trim to the visible art (shadow pixels count: alpha > 0);
            # a fully transparent image has no bbox and is kept as-is
            bbox = im.getchannel('A').getbbox()
            if bbox is not None:
                im = im.crop(bbox)
        im.save(dst, 'PNG')
    return 'converted'


def main():
    ap = argparse.ArgumentParser(description='convert .tga files to .png, in place')
    ap.add_argument('roots', nargs='*', default=['mods'],
                    help='files or directories to scan (default: mods)')
    ap.add_argument('--force', action='store_true',
                    help='overwrite existing .png files')
    ap.add_argument('--dry-run', action='store_true',
                    help='report what would be done without writing')
    ap.add_argument('--no-crop', action='store_true',
                    help='keep the original tga canvas instead of trimming '
                         'each png to the bounding box of visible pixels')
    args = ap.parse_args()

    # collect .tga files (roots may be files or dirs)
    sources = []
    for root in args.roots:
        if os.path.isdir(root):
            for dirpath, dirnames, filenames in os.walk(root):
                for fn in sorted(filenames):
                    if fn.lower().endswith('.tga'):
                        sources.append(os.path.join(dirpath, fn))
        elif os.path.isfile(root) and root.lower().endswith('.tga'):
            sources.append(root)
        else:
            print('warning: skipping missing or non-tga argument: %s' % root)

    stats = collections.Counter()
    for src in sources:
        dst = os.path.splitext(src)[0] + '.png'
        try:
            if args.dry_run:
                stats['existing' if os.path.exists(dst) else 'would convert'] += 1
            else:
                stats[convert_file(src, dst, args.force, not args.no_crop)] += 1
        except Exception as e:
            stats['failed'] += 1
            print('ERROR: %s: %s' % (src, e))

    if args.dry_run:
        print('would convert: %d  existing: %d  (total %d)' % (
            stats['would convert'], stats['existing'], len(sources)))
    else:
        print('converted: %d  existing: %d  failed: %d  (total %d)' % (
            stats['converted'], stats['skipped'], stats['failed'], len(sources)))
    return 1 if stats['failed'] else 0


if __name__ == '__main__':
    sys.exit(main())
