#!/usr/bin/env python3
"""Import a mod (zip or folder) into the mod inspector.

Copies the mod's .dm file(s) and sprites (tga/png, possibly in subfolders)
from a source zip or folder into the destination (default: mods, i.e. the
root of the mods folder; a subfolder path under mods/ creates a subfolder
mod).  Only the converted pngs are written (the source images are not
copied):

  * tga -> png
  * png -> png (converted)

applying the mod manual's color convention: pure black -> fully transparent,
magenta -> 50% black shadow.  Images with real per-pixel alpha keep their
alpha (magenta is still mapped).  Cropping to the visible-pixel bounding box
is the default; --no-crop keeps the original canvas.

Each imported .dm file gets an entry in mods/index.html (or --index).
Existing files at the destination are left alone unless --force is given.

Usage:
    python3 tools/import_mod.py --source /path/to/Mod.zip
    python3 tools/import_mod.py --source ./MyMod --destination mods/MyMod
    python3 tools/import_mod.py --source ./MyMod --force
    python3 tools/import_mod.py --source /path/to/Mod.zip --dry-run

Requires Pillow:  pip install pillow
"""

import argparse
import collections
import os
import re
import shutil
import sys
import tempfile
import zipfile

from PIL import Image

import tga2png


def convert_sprite(src, dst, crop):
    """Convert one sprite (tga or png) for web display."""
    with Image.open(src) as im:
        if im.format not in ('TGA', 'PNG'):
            raise ValueError('unsupported sprite format: %s' % im.format)
        im.load()
        if im.mode == 'P' and im.info.get('transparency') is not None:
            im = im.convert('RGBA')
        apply_convention = 'A' not in im.mode
        if not apply_convention:
            lo, hi = im.getchannel('A').getextrema()
            # a constant alpha channel (e.g. all 255) is a dummy
            apply_convention = lo == hi
        if apply_convention:
            im = tga2png.add_convention_alpha(im)
        else:
            im = tga2png.apply_magenta_shadow(im)
        if crop:
            bbox = im.getchannel('A').getbbox()
            if bbox is not None:
                im = im.crop(bbox)
        final = im
    os.makedirs(os.path.dirname(dst) or '.', exist_ok=True)
    final.save(dst, 'PNG')


def extract_zip(src, dest_dir):
    """Extract a zip, skipping directory entries and unsafe paths."""
    with zipfile.ZipFile(src) as z:
        for info in z.infolist():
            name = info.filename
            if name.endswith('/'):
                continue
            if name.startswith('/') or '..' in name.split('/'):
                print('warning: skipping unsafe zip entry: %s' % name)
                continue
            target = os.path.join(dest_dir, name)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(info) as sf, open(target, 'wb') as df:
                shutil.copyfileobj(sf, df)


def single_top_level_dir(path):
    """Zips commonly wrap the mod in one top-level folder; if so, go inside."""
    entries = os.listdir(path)
    if len(entries) == 1 and os.path.isdir(os.path.join(path, entries[0])):
        return os.path.join(path, entries[0])
    return path


def write_file(src, dst, force, stats, label):
    """Copy src to dst unless it already exists (unless force)."""
    if os.path.exists(dst) and not force:
        stats['%s-kept' % label] += 1
        return
    os.makedirs(os.path.dirname(dst) or '.', exist_ok=True)
    shutil.copy2(src, dst)
    stats['%s-copied' % label] += 1


def update_index(index_path, destination, dms, dry):
    """Ensure the index file lists the imported .dm files, well-formed.

    Preserves existing entries and always writes a complete, well-structured
    file: <html><body> with a <ul> inside, each mod as an <li> within it.
    """
    hrefs = []
    for dm in dms:
        href = os.path.relpath(os.path.join(destination, dm), 'mods')
        if href.startswith('..'):
            print('warning: destination %s is not under mods/; '
                  'the index entry %s will not resolve' % (destination, href))
        hrefs.append((href, os.path.basename(dm)))
    if dry:
        for href, label in hrefs:
            print('  would add index entry: %s' % href)
        return
    html = open(index_path).read() if os.path.exists(index_path) else ''
    entries = re.findall(r'<li><a href="([^"]+)">([^<]*)</a></li>', html)
    added = 0
    for href, label in hrefs:
        if any(e[0] == href for e in entries):
            print('  index entry already present: %s' % href)
            continue
        entries.append((href, label))
        added += 1
    lines = ['<html>', '<body>', ' <ul>']
    for href, label in entries:
        lines.append('  <li><a href="%s">%s</a></li>' % (href, label))
    lines += [' </ul>', '</body></html>']
    open(index_path, 'w').write('\n'.join(lines) + '\n')
    print('  index entries added to %s: %d' % (index_path, added))


def main():
    ap = argparse.ArgumentParser(description='import a mod (zip or folder) into the mod inspector')
    ap.add_argument('--source', required=True,
                    help='zip file or folder containing the .dm file(s) and sprites')
    ap.add_argument('--destination', default='mods',
                    help="where to import (default: mods, i.e. the root of the mods folder)")
    ap.add_argument('--force', action='store_true',
                    help='replace existing files at the destination with the imported ones')
    ap.add_argument('--no-crop', action='store_true',
                    help='keep the original sprite canvas instead of trimming '
                         'to the bounding box of visible pixels')
    ap.add_argument('--index', default='mods/index.html',
                    help='the mod index file to update (default: mods/index.html)')
    ap.add_argument('--dry-run', action='store_true',
                    help='report what would be done without writing')
    args = ap.parse_args()

    if not os.path.exists(args.source):
        print('error: source not found: %s' % args.source)
        return 1

    # materialize the source tree
    tmpdir = None
    if zipfile.is_zipfile(args.source):
        tmpdir = tempfile.mkdtemp(prefix='importmod.')
        extract_zip(args.source, tmpdir)
        root = single_top_level_dir(tmpdir)
        kind = 'zip'
    else:
        root = args.source
        kind = 'folder'
    print('source: %s (%s), mod root: %s' % (args.source, kind, root))

    # inventory
    dms, sprites = [], []
    other = collections.Counter()
    for dirpath, dirnames, filenames in os.walk(root):
        for fn in sorted(filenames):
            ext = os.path.splitext(fn)[1].lower()
            rel = os.path.relpath(os.path.join(dirpath, fn), root)
            if ext == '.dm':
                dms.append(rel)
            elif ext in ('.tga', '.png'):
                sprites.append(rel)
            else:
                other[ext or '(none)'] += 1
    if not dms:
        print('error: no .dm files found in source')
        return 1
    print('found: %d .dm file(s), %d sprites (%d tga, %d png), %d other file(s) skipped' % (
        len(dms), len(sprites),
        sum(1 for s in sprites if s.lower().endswith('.tga')),
        sum(1 for s in sprites if s.lower().endswith('.png')),
        sum(other.values())))
    if other:
        print('  skipped types: %s' % dict(other))

    # process tgas before pngs: when a mod ships both, the tga is the
    # authoritative in-game sprite, so its converted png wins
    sprites.sort(key=lambda r: r.lower().endswith('.png'))

    stats = collections.Counter()
    failed = []
    crop = not args.no_crop
    dry = args.dry_run
    for rel in dms:
        dst = os.path.join(args.destination, rel)
        if dry:
            stats['dm-kept' if os.path.exists(dst) else 'dm-would'] += 1
        elif os.path.exists(dst) and not args.force:
            stats['dm-kept'] += 1
        else:
            write_file(os.path.join(root, rel), dst, args.force, stats, 'dm')
    for rel in sprites:
        is_tga = rel.lower().endswith('.tga')
        png_rel = os.path.splitext(rel)[0] + '.png'
        src = os.path.join(root, rel)
        png_dst = os.path.join(args.destination, png_rel)
        if os.path.exists(png_dst) and not args.force:
            stats['png-kept'] += 1
            continue
        if dry:
            stats['png-would'] += 1
            continue
        try:
            convert_sprite(src, png_dst, crop)
            stats['png-converted'] += 1
            if is_tga:
                stats['png-from-tga'] += 1
        except Exception as e:
            stats['failed'] += 1
            failed.append((rel, str(e)))
    for rel, err in failed:
        print('ERROR: %s: %s' % (rel, err))

    if dry:
        print('destination: %s  (dry run, nothing written)' % args.destination)
        print('  dm:  %d would copy, %d already present' % (stats['dm-would'], stats['dm-kept']))
        print('  png: %d would convert, %d already present' % (stats['png-would'], stats['png-kept']))
    else:
        print('destination: %s' % args.destination)
        print('  dm:  %d written, %d kept existing' % (stats['dm-copied'], stats['dm-kept']))
        print('  png: %d converted (from tga: %d, from png: %d), %d kept existing' % (
            stats['png-converted'], stats['png-from-tga'],
            stats['png-converted'] - stats['png-from-tga'], stats['png-kept']))
    if failed:
        print('  %d FAILED' % len(failed))

    update_index(args.index, args.destination, dms, dry)

    if tmpdir:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return 1 if stats['failed'] else 0


if __name__ == '__main__':
    sys.exit(main())
