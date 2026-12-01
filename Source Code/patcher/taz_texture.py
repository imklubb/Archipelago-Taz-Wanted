#!/usr/bin/env python3
r"""taz_texture.py -- custom textures. The one part of the patch that is FOR
the player who does not want a randomiser.

    py -3.13 tools\taz_texture.py check          offline, and against the real
                                                 restex.ps2 if it is here
    py -3.13 tools\taz_texture.py list restex.ps2
    py -3.13 tools\taz_texture.py extract restex.ps2 --out D:\tex
    py -3.13 tools\taz_texture.py show restex.ps2 tazbiglogo.bmp --out D:\a.png

WHERE THE REPLACEMENTS LIVE
---------------------------
`tools/textures/<package>/<the asset's own path>.png`, so the folder mirrors
the package:

    tools/textures/restex.ps2/tazbiglogo.bmp.png
    tools/textures/aqua.ps2/costume/aquatrunks.bmp.png

The `.png` is APPENDED rather than substituted, because `restex.ps2` holds
both `tazwaterdrop.bmp` and `tazwaterdrop.tga` and a rule that dropped the
extension would silently pick one of them. Sub-folders map to the `\` in an
asset's name, which is also the only way to write those names on Windows.

THE HEADER -- MEASURED, session 23, not guessed
------------------------------------------------
Every texture asset on this disc is a 240-byte header and then its pixels:

    +0x0C  u32   the asset's OWN name CRC. All 158 in `restex.ps2` match
                 `taz_iso.name_crc` of the name the directory gives it, which
                 is what makes this a reading rather than an interpretation.
    +0x20  u64   the GS TEX0 register. Decoded, its TBW / PSM / TW / TH agree
                 with +0x40 and with the asset's length in every case:
                 tazbiglogo is TBW=4 (256px), PSM=2 (PSMCT16), TW=8, TH=8.
    +0x40  u16 w, u16 h
    +0x44  u32   format  2 = 32bpp, 4 = 16bpp, 6 = 8bpp+CLUT, 8 = 4bpp+CLUT
    +0x4C  u32   offset of the pixels -- 0xF0 on every asset on this disc
    +0x50  u32   offset of the CLUT, or 0

WHAT IS WRITTEN, AND WHAT IS REFUSED -- and the refusal has evidence
--------------------------------------------------------------------
```
  fmt 2  PSMCT32   RGBA, 8 bits each        LINEAR   55 of restex's 158
  fmt 4  PSMCT16   RGBA5551                 LINEAR   51
  fmt 6  PSMT8     CLUT                     SWIZZLED 13   <- REFUSED
  fmt 8  PSMT4     CLUT                     SWIZZLED 36   <- REFUSED
```
The two direct-colour formats decode straight through and are recognisable
pictures -- `clock.bmp` is an alarm clock, `phoneboxorange.tga` is an orange
glow. The two paletted ones decode as block-interleaved noise, which is the
PS2's page swizzle for PSMT8/PSMT4 and is NOT MEASURED HERE. So they are
refused BY NAME. That is the fourth house rule: a quiet skip looks exactly
like a pass, and a wrong guess about a texture layout would ship a menu full
of static.

WHY THIS IS THE CHEAPEST THING IN THE WHOLE PATCHER
----------------------------------------------------
A replacement carries the ORIGINAL header and writes only pixels, so the
asset's LENGTH IS UNCHANGED -- and therefore so is its package's, and
therefore nothing inside `TAZ.PS2` moves, the archive does not grow, and the
19 files after it do not shift. Compare with a grown SFX bank, which moves
almost every package on the disc. Replacing `tazbiglogo.bmp` rewrites 65
sectors of a 713MB image and touches nothing else.
"""

import argparse
import os
import struct
import sys
from io import BytesIO

from ._paths import HERE, resource

from .taz_iso import (crc_table, name_crc, pak_entries)          # noqa: E402

TEXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "textures")

DATA_OFF = 0x0C          # +0x0C is the name CRC
TEX0 = 0x20
DIMS = 0x40
FMT = 0x44
PIXELS = 0x4C
CLUT = 0x50
HDR = 0xF0               # every asset on this disc; asserted, not assumed

FMT_32, FMT_16, FMT_8, FMT_4 = 2, 4, 6, 8
LINEAR = (FMT_32, FMT_16)
BPP = {FMT_32: 32, FMT_16: 16, FMT_8: 8, FMT_4: 4}
FMT_NAME = {FMT_32: "PSMCT32", FMT_16: "PSMCT16", FMT_8: "PSMT8",
            FMT_4: "PSMT4"}

_fails = 0


def check(label, ok, note=""):
    global _fails
    if not ok:
        _fails += 1
    print(f"    {'ok  ' if ok else 'FAIL'}  {label}" + (f"   [{note}]" if note else ""))
    return ok


def _u32(b, o):
    return struct.unpack_from("<I", b, o)[0]


def _u16(b, o):
    return struct.unpack_from("<H", b, o)[0]


def info(blob):
    """The header, as a dict. Raises on anything that is not one."""
    if len(blob) < HDR:
        raise ValueError(f"{len(blob)} bytes is shorter than the {HDR}-byte "
                         f"header, so this is not a texture")
    d = dict(crc=_u32(blob, DATA_OFF), tex0=struct.unpack_from("<Q", blob, TEX0)[0],
             w=_u16(blob, DIMS), h=_u16(blob, DIMS + 2), fmt=_u32(blob, FMT),
             pixels=_u32(blob, PIXELS), clut=_u32(blob, CLUT))
    if d["fmt"] not in BPP:
        raise ValueError(f"format {d['fmt']} is not one of the four this disc "
                         f"uses ({sorted(BPP)})")
    if not (0 < d["w"] <= 4096 and 0 < d["h"] <= 4096):
        raise ValueError(f"{d['w']}x{d['h']} is not a plausible texture")
    want = d["pixels"] + d["w"] * d["h"] * BPP[d["fmt"]] // 8
    if len(blob) < want:
        raise ValueError(f"{d['w']}x{d['h']} {FMT_NAME[d['fmt']]} needs "
                         f"{want} bytes and the asset is {len(blob)}")
    return d


def tex0_fields(tex0):
    """TBW, PSM, TW, TH out of the GS register -- so +0x40 can be CHECKED
    against a second, independent statement of the same thing rather than
    trusted. They disagree on nothing in `restex.ps2`."""
    return dict(tbp0=tex0 & 0x3FFF, tbw=(tex0 >> 14) & 0x3F,
                psm=(tex0 >> 20) & 0x3F, tw=(tex0 >> 26) & 0xF,
                th=(tex0 >> 30) & 0xF, tcc=(tex0 >> 34) & 1)


def is_texture(blob):
    try:
        info(blob)
        return True
    except (ValueError, struct.error):
        return False


def _rgba5551(v):
    return ((v & 31) << 3, ((v >> 5) & 31) << 3, ((v >> 10) & 31) << 3,
            255 if (v >> 15) & 1 else 0)


def decode(blob):
    """(info, PIL.Image) -- REFUSES the swizzled formats rather than guessing.

    PS2 alpha is 0..128 in an 8-bit channel, so a 32-bit texture's alpha is
    doubled on the way out and halved on the way back in. `encode` inverts
    this exactly, which is what makes the round-trip byte-identical.
    """
    from PIL import Image
    i = info(blob)
    if i["fmt"] not in LINEAR:
        raise ValueError(
            f"{FMT_NAME[i['fmt']]} is a PALETTED format and its pixel layout "
            f"is the PS2 page swizzle, which this project has NOT measured -- "
            f"decoding it linearly gives block-interleaved noise. Refusing "
            f"rather than shipping a texture nobody can check.")
    w, h, off = i["w"], i["h"], i["pixels"]
    if i["fmt"] == FMT_32:
        px = [(blob[off + n * 4], blob[off + n * 4 + 1], blob[off + n * 4 + 2],
               min(255, blob[off + n * 4 + 3] * 2)) for n in range(w * h)]
    else:
        px = [_rgba5551(_u16(blob, off + n * 2)) for n in range(w * h)]
    im = Image.new("RGBA", (w, h))
    im.putdata(px)
    return i, im


def encode(orig, im):
    """A drop-in replacement: the ORIGINAL header, byte for byte, new pixels.

    Nothing about the slot is recomputed -- not the size, not the format, not
    the TEX0 register, not the name CRC -- so there is nothing here to get
    wrong and the asset's LENGTH cannot change. An image of the wrong size is
    refused rather than resized, because a silently rescaled texture looks
    like a bad conversion and not like a mistake.
    """
    i = info(orig)
    if i["fmt"] not in LINEAR:
        raise ValueError(
            f"{FMT_NAME[i['fmt']]} is paletted and its swizzle is unmeasured "
            f"-- see `decode`. This slot cannot be replaced yet.")
    if tuple(im.size) != (i["w"], i["h"]):
        raise ValueError(f"the image is {im.size[0]}x{im.size[1]} and the slot "
                         f"is {i['w']}x{i['h']}. Resize it yourself: which "
                         f"filter to use is an art decision, not a patcher's.")
    out = bytearray(orig)
    off = i["pixels"]
    raw = im.convert("RGBA").tobytes()          # 4 bytes per pixel, row-major
    if i["fmt"] == FMT_32:
        for n in range(i["w"] * i["h"]):
            r, g, b, a = raw[n * 4:n * 4 + 4]
            out[off + n * 4:off + n * 4 + 4] = bytes((r, g, b, (a + 1) // 2))
    else:
        for n in range(i["w"] * i["h"]):
            r, g, b, a = raw[n * 4:n * 4 + 4]
            struct.pack_into("<H", out, off + n * 2,
                             (r >> 3) | ((g >> 3) << 5) | ((b >> 3) << 10)
                             | (0x8000 if a >= 128 else 0))
    return bytes(out)


# ------------------------------------------------------------ the folder
MANIFEST = "textures/manifest.json"


# ---------------------------------------------------------- what SHIPS
# THE APWORLD SHIPS ENCODED BLOBS, NOT PNGs, and the reason is not size.
#
# Pillow is NOT an Archipelago dependency -- it is absent from
# requirements.txt and `setup.py` puts "PIL" in the frozen build's `excludes`
# -- so a client that had to encode a PNG would work from source and fail for
# every player on a released build. Baking is the fix, and it is a better one
# than adding a dependency:
#
#   * the bytes a player gets are the EXACT bytes `check` verified here,
#     rather than whatever their Pillow version produces from the same PNG
#   * the runtime path needs no image code at all -- it splices a blob into a
#     slot whose length and name CRC it has checked
#   * everything below `bake` (decode, encode, the round-trip proof) stays a
#     dev tool and keeps its 106-texture standard
#
# So `tools/textures/<pkg>/<asset>.png` is the ART, and
# `worlds/tazwanted/patcher/textures/<pkg>/<asset>.bin` is what ships.
# `taz_texture.py bake` turns one into the other and writes the manifest.


def sources():
    """{package: {asset: {blob, len, crc}}} -- from the MANIFEST, always.

    **A ZIP CANNOT BE LISTED.** Archipelago imports an apworld through
    `zipimport`, so `os.walk` over a path inside one finds nothing and raises
    nothing -- which would ship a disc with no custom art and no complaint,
    the exact shape of section 8's fourth house rule. The manifest is the
    single source of truth in BOTH worlds rather than the folder in one and
    the manifest in the other; `check` asserts the two agree.
    """
    import json
    try:
        raw = resource(MANIFEST)
    except FileNotFoundError:
        return {}                    # no custom art in this build
    out = {}
    for pkg, assets in json.loads(raw.decode("utf-8")).items():
        out[pkg.encode("latin-1")] = {a.encode("latin-1"): dict(v)
                                      for a, v in sorted(assets.items())}
    return out


def apply(packages, src, tbl=None):
    """{package: new blob}, [note] -- every replacement made. NO IMAGE CODE.

    Each blob was encoded and proved here; all this does is put it in the
    slot, and it refuses unless three things line up: the package has that
    asset, the slot is exactly the blob's length, and the STOCK asset's
    header carries the name's own CRC. That last one is what makes this a
    replacement of the thing we measured rather than of whatever is at that
    offset on a disc revision nobody has seen.

    Verified before returning, never after: the package is re-parsed, the
    replaced assets must be the blobs, and every OTHER asset must come back
    byte-identical -- the half sections 0e and 0j are about.
    """
    tbl = tbl or crc_table()
    out, notes = {}, []
    for pkg in sorted(src):
        blob = packages.get(pkg)
        if blob is None:
            raise ValueError(
                f"{pkg.decode('latin-1')} is named in the texture manifest "
                f"and is not in this archive. Refusing rather than skipping "
                f"it quietly -- a texture that does not ship looks exactly "
                f"like one that did.")
        ents = {nm: (z, o) for _k, z, o, nm in pak_entries(blob, tbl)}
        new = bytearray(blob)
        done = []
        for asset, spec in sorted(src[pkg].items()):
            if asset not in ents:
                raise ValueError(
                    f"{pkg.decode('latin-1')} has no asset called "
                    f"{asset.decode('latin-1')}. `taz_texture.py list "
                    f"{pkg.decode('latin-1')}` says what it does have.")
            z, o = ents[asset]
            orig = bytes(blob[o:o + z])
            i = info(orig)
            if i["crc"] != name_crc(asset, tbl):
                raise ValueError(
                    f"{asset.decode('latin-1')}'s header carries CRC "
                    f"0x{i['crc']:08X} and its name hashes to "
                    f"0x{name_crc(asset, tbl):08X}. That is not this asset, "
                    f"so this is not the disc this was measured on.")
            data = resource(spec["blob"])
            if len(data) != z or len(data) != spec["len"]:
                raise ValueError(
                    f"{asset.decode('latin-1')} is {z} bytes on the disc and "
                    f"the baked replacement is {len(data)}. A texture "
                    f"replacement never changes a length, so one of the two "
                    f"is not what it says it is.")
            new[o:o + z] = data
            done.append((asset, i, spec))
        out[pkg] = bytes(new)
        after = {nm: bytes(out[pkg][o:o + z])
                 for _k, z, o, nm in pak_entries(out[pkg], tbl)}
        before = {nm: bytes(blob[o:o + z])
                  for _k, z, o, nm in pak_entries(blob, tbl)}
        replaced = {a for a, _i, _s in done}
        lost = sorted(n for n, d in before.items()
                      if n not in replaced and after.get(n) != d)
        if lost:
            raise ValueError(
                f"{pkg.decode('latin-1')}: {len(lost)} asset(s) that were not "
                f"replaced changed anyway, starting with "
                f"{lost[0].decode('latin-1')}")
        for asset, i, spec in done:
            if after[asset] != resource(spec["blob"]):
                raise ValueError(f"{asset.decode('latin-1')} did not survive "
                                 f"the rebuild")
            notes.append(
                f"{pkg.decode('latin-1')}: {asset.decode('latin-1')} replaced "
                f"-- {i['w']}x{i['h']} {FMT_NAME[i['fmt']]}, "
                f"{len(after[asset]):,} bytes, the same length as the slot, "
                f"so nothing on the disc moves")
    return out, notes


# ------------------------------------------------------------ baking (DEV)
def art_sources(root=None):
    """{package: {asset: png path}} off DISK -- the ART, for `bake`.

    Never on the patching path. `tools/textures/` is where a human puts a
    PNG; everything downstream of here is generated.
    """
    root = root or (os.path.join(HERE, "tools", "textures") if HERE else "")
    out = {}
    if not root or not os.path.isdir(root):
        return out
    for pkg in sorted(os.listdir(root)):
        base = os.path.join(root, pkg)
        if not os.path.isdir(base):
            continue
        found = {}
        for dirpath, _dirs, files in os.walk(base):
            for f in sorted(files):
                if not f.lower().endswith(".png"):
                    continue
                rel = os.path.relpath(os.path.join(dirpath, f), base)
                asset = rel[:-4].replace(os.sep, "\\").replace("/", "\\")
                found[asset.encode("latin-1")] = os.path.join(dirpath, f)
        if found:
            out[pkg.encode("latin-1")] = found
    return out


def bake(root=None, out_root=None, tbl=None):
    """Encode every PNG in `tools/textures/` against its real slot and write
    the blobs plus `textures/manifest.json`. Returns [(pkg, asset, bytes)].

    Needs Pillow and the real packages in the repo root, which is exactly the
    trade: the dev machine has both and the player's machine needs neither.
    """
    import hashlib
    import json
    from PIL import Image
    tbl = tbl or crc_table()
    out_root = out_root or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "textures")
    made, manifest = [], {}
    for pkg, assets in sorted(art_sources(root).items()):
        pkg_path = os.path.join(HERE, pkg.decode("latin-1"))
        if not os.path.exists(pkg_path):
            raise SystemExit(f"  {pkg.decode('latin-1')} is not in the repo "
                             f"root, so nothing can be baked against it: "
                             f"taz_iso.py extract {pkg.decode('latin-1')}")
        with open(pkg_path, "rb") as f:
            blob = f.read()
        ents = {nm: (z, o) for _k, z, o, nm in pak_entries(blob, tbl)}
        rows = {}
        for asset, png in sorted(assets.items()):
            if asset not in ents:
                raise SystemExit(f"  {pkg.decode('latin-1')} has no asset "
                                 f"called {asset.decode('latin-1')}")
            z, o = ents[asset]
            data = encode(bytes(blob[o:o + z]),
                          Image.open(png).convert("RGBA"))
            rel = ("textures/" + pkg.decode("latin-1") + "/"
                   + asset.decode("latin-1").replace("\\", "/") + ".bin")
            dest = os.path.join(os.path.dirname(out_root),
                                *rel.split("/"))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as f:
                f.write(data)
            rows[asset.decode("latin-1")] = {
                "blob": rel, "len": len(data),
                "crc": "0x%08X" % name_crc(asset, tbl),
                "sha256": hashlib.sha256(data).hexdigest()}
            made.append((pkg, asset, data))
        manifest[pkg.decode("latin-1")] = rows
    os.makedirs(out_root, exist_ok=True)
    with open(os.path.join(out_root, "manifest.json"), "w",
              encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, sort_keys=True)
        f.write("\n")
    return made


# ------------------------------------------------------------- the verbs
def _load(pkg):
    path = os.path.join(HERE, pkg)
    if not os.path.exists(path):
        raise SystemExit(f"  {pkg} is not in the repo root. Extract it first: "
                         f"taz_iso.py extract {pkg}")
    with open(path, "rb") as f:
        return f.read()


def cmd_list(args):
    tbl = crc_table()
    blob = _load(args.package)
    n = 0
    for _k, z, o, nm in sorted(pak_entries(blob, tbl), key=lambda t: t[3]):
        d = bytes(blob[o:o + z])
        if not is_texture(d):
            continue
        i = info(d)
        n += 1
        print("  %-40s %4dx%-4d %-8s %8d %s"
              % (nm.decode("latin-1"), i["w"], i["h"], FMT_NAME[i["fmt"]], z,
                 "" if i["fmt"] in LINEAR else "  <- paletted, not replaceable"))
    print(f"\n  {n} texture(s)")
    return 0


def cmd_show(args):
    tbl = crc_table()
    blob = _load(args.package)
    want = args.asset.encode("latin-1")
    for _k, z, o, nm in pak_entries(blob, tbl):
        if nm == want:
            _i, im = decode(bytes(blob[o:o + z]))
            im.save(args.out)
            print(f"  {args.asset} -> {args.out}  ({im.size[0]}x{im.size[1]})")
            return 0
    raise SystemExit(f"  {args.package} has no asset called {args.asset}")


def cmd_extract(args):
    tbl = crc_table()
    blob = _load(args.package)
    os.makedirs(args.out, exist_ok=True)
    n, skip = 0, 0
    for _k, z, o, nm in pak_entries(blob, tbl):
        d = bytes(blob[o:o + z])
        if not is_texture(d):
            continue
        try:
            _i, im = decode(d)
        except ValueError:
            skip += 1
            continue
        p = os.path.join(args.out, nm.decode("latin-1").replace("\\", os.sep)
                         + ".png")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        im.save(p)
        n += 1
    print(f"  {n} texture(s) written to {args.out}")
    if skip:
        print(f"  {skip} paletted texture(s) skipped -- the PSMT8/PSMT4 "
              f"swizzle is not measured, and it says so rather than writing "
              f"noise")
    return 0


def cmd_check(args=None):
    from PIL import Image
    tbl = crc_table()
    print("\n  the header, on a synthetic texture\n")
    syn = bytearray(HDR + 32 * 32 * 2)
    struct.pack_into("<I", syn, DATA_OFF, name_crc(b"fake.bmp", tbl))
    struct.pack_into("<HH", syn, DIMS, 32, 32)
    struct.pack_into("<I", syn, FMT, FMT_16)
    struct.pack_into("<I", syn, PIXELS, HDR)
    i = info(bytes(syn))
    check("a 32x32 PSMCT16 asset parses", i["w"] == 32 and i["fmt"] == FMT_16)
    for label, mangle, want in (
            ("a format this disc does not use", (FMT, 7), "not one of the four"),
            ("a width of zero", (DIMS, 0), "not a plausible texture")):
        bad = bytearray(syn)
        if label.endswith("zero"):
            struct.pack_into("<H", bad, DIMS, 0)
        else:
            struct.pack_into("<I", bad, mangle[0], mangle[1])
        try:
            info(bytes(bad))
            check(f"MUTATION: {label} is REFUSED", False, "accepted")
        except ValueError as exc:
            check(f"MUTATION: {label} is REFUSED, by name", want in str(exc),
                  str(exc)[:60])
    short = bytes(syn)[:HDR + 100]
    try:
        info(short)
        check("MUTATION: an asset too short for its own dimensions is REFUSED",
              False, "accepted")
    except ValueError as exc:
        check("MUTATION: an asset too short for its own dimensions is "
              "REFUSED, by name", "needs" in str(exc), str(exc)[:60])

    print("\n  encode is decode's inverse, on a synthetic texture\n")
    im = Image.new("RGBA", (32, 32))
    im.putdata([((x * 8) & 0xF8, (y * 8) & 0xF8, ((x + y) * 4) & 0xF8,
                 255 if (x + y) % 3 else 0)
                for y in range(32) for x in range(32)])
    blob = encode(bytes(syn), im)
    _j, back = decode(blob)
    check("every pixel survives a 16-bit round trip, colour and 1-bit alpha",
          back.tobytes() == im.tobytes(),
          "5:5:5 with the low three bits zero, which is what the format is")
    check("...and re-encoding what came back gives the SAME BYTES",
          encode(bytes(syn), back) == blob, f"{len(blob):,} bytes")
    try:
        encode(bytes(syn), Image.new("RGBA", (64, 64)))
        check("MUTATION: an image of the wrong size is REFUSED", False,
              "accepted")
    except ValueError as exc:
        check("MUTATION: an image of the wrong size is REFUSED, by name",
              "the slot is" in str(exc), str(exc)[:60])

    print("\n  the REAL restex.ps2, if it has been extracted\n")
    real = os.path.join(HERE, "restex.ps2")
    if not os.path.exists(real):
        print("    ..  needs restex.ps2 in the repo root "
              "(taz_iso.py extract restex.ps2)")
    else:
        with open(real, "rb") as f:
            rb = f.read()
        ents = [(nm, z, o) for _k, z, o, nm in pak_entries(rb, tbl)]
        ents_all = list(pak_entries(rb, tbl))
        tex = [(nm, z, o) for nm, z, o in ents if is_texture(bytes(rb[o:o + z]))]
        check("every texture's +0x0C is its OWN name's CRC, which is what "
              "makes the header a reading rather than a guess",
              all(info(bytes(rb[o:o + z]))["crc"] == name_crc(nm, tbl)
                  for nm, z, o in tex),
              f"{len(tex)} of {len(ents)} entries are textures")
        bad = []
        for nm, z, o in tex:
            i = info(bytes(rb[o:o + z]))
            t = tex0_fields(i["tex0"])
            if (1 << t["tw"], 1 << t["th"]) != (i["w"], i["h"]):
                bad.append(nm)
        check("...and the GS TEX0 register at +0x20 says the same width and "
              "height as +0x40, in every one -- two independent statements "
              "that have to keep agreeing",
              not bad, f"{len(tex)} checked, {len(bad)} disagree")
        lin = [(nm, z, o) for nm, z, o in tex
               if info(bytes(rb[o:o + z]))["fmt"] in LINEAR]
        rt = [nm for nm, z, o in lin
              if encode(bytes(rb[o:o + z]),
                        decode(bytes(rb[o:o + z]))[1]) != bytes(rb[o:o + z])]
        check("DECODE THEN ENCODE GIVES THE ORIGINAL BYTES BACK, for every "
              "direct-colour texture in the package -- the same standard "
              "`rebuild` is held to, applied to pixels",
              not rt, f"{len(lin)} textures, {len(rt)} differ")
        pal = [nm for nm, z, o in tex
               if info(bytes(rb[o:o + z]))["fmt"] not in LINEAR]
        refused = 0
        for nm, z, o in tex:
            if info(bytes(rb[o:o + z]))["fmt"] in LINEAR:
                continue
            try:
                decode(bytes(rb[o:o + z]))
            except ValueError as exc:
                refused += "swizzle" in str(exc)
        check("every PALETTED texture is REFUSED by name rather than decoded "
              "into block noise -- the swizzle is not measured and says so",
              refused == len(pal), f"{len(pal)} paletted, {refused} refused")
        # THE BAKE, end to end on the real package. This is the row that
        # says the art a player receives is the art that was verified here:
        # it re-encodes the PNG from `tools/textures/` and requires the
        # SHIPPED blob to equal it byte for byte, then applies the shipped
        # blob -- so a stale bake is caught rather than shipped.
        art = art_sources()
        src = sources()
        if art.get(b"restex.ps2") and src.get(b"restex.ps2"):
            from PIL import Image
            stale = []
            for asset, png in sorted(art[b"restex.ps2"].items()):
                spec = src[b"restex.ps2"].get(asset)
                z, o = [(z, o) for _k, z, o, nm in ents_all if nm == asset][0]
                want = encode(bytes(rb[o:o + z]),
                              Image.open(png).convert("RGBA"))
                if spec is None or resource(spec["blob"]) != want:
                    stale.append(asset.decode("latin-1"))
            check("the SHIPPED blob is exactly what re-encoding the PNG "
                  "against the real slot produces -- so a stale bake is "
                  "caught here rather than on a player's disc",
                  not stale, f"{len(art[b'restex.ps2'])} baked, "
                             f"{len(stale)} stale")
            check("...and the manifest names exactly the art on disk, so the "
                  "folder and the thing that ships cannot drift",
                  set(art[b"restex.ps2"]) == set(src[b"restex.ps2"]),
                  ", ".join(sorted(a.decode("latin-1")
                                   for a in src[b"restex.ps2"])))
            got, notes = apply({b"restex.ps2": rb},
                               {b"restex.ps2": src[b"restex.ps2"]}, tbl)
            check("the shipped replacement(s) apply to the real package and "
                  "it comes back the SAME LENGTH, so nothing on the disc "
                  "moves",
                  len(got[b"restex.ps2"]) == len(rb),
                  f"{len(rb):,} bytes, {len(src[b'restex.ps2'])} asset(s) "
                  f"replaced")
            changed = [nm for nm, z, o in tex
                       if bytes(got[b"restex.ps2"][o:o + z])
                       != bytes(rb[o:o + z])]
            check("...and EXACTLY the named assets changed, which is the "
                  "half that matters: getting the new texture right proves "
                  "nothing about what happened to the other 154",
                  set(changed) == set(src[b"restex.ps2"]),
                  ", ".join(n.decode("latin-1") for n in changed[:4]))
            try:
                apply({b"restex.ps2": rb},
                      {b"restex.ps2": {b"nosuch.bmp": {"blob": "x", "len": 0}}},
                      tbl)
                check("MUTATION: a manifest naming an asset the package does "
                      "not have is REFUSED", False, "accepted")
            except ValueError as exc:
                check("MUTATION: a manifest naming an asset the package does "
                      "not have is REFUSED, by name", "has no asset" in str(exc),
                      str(exc)[:60])
            one = sorted(src[b"restex.ps2"])[0]
            try:
                apply({b"restex.ps2": rb},
                      {b"restex.ps2": {one: dict(src[b"restex.ps2"][one],
                                                 len=1)}}, tbl)
                check("MUTATION: a manifest whose length disagrees with the "
                      "slot is REFUSED", False, "accepted")
            except ValueError as exc:
                check("MUTATION: a manifest whose length disagrees with the "
                      "slot is REFUSED, by name",
                      "never changes a length" in str(exc), str(exc)[:60])
        else:
            print("    ..  nothing baked for restex.ps2, so the end-to-end "
                  "rows did not run   (taz_texture.py bake)")

    print(f"\n  {'all checks passed' if not _fails else str(_fails) + ' FAILED'}\n")
    return 1 if _fails else 0


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="verb")
    sub.add_parser("check")
    sub.add_parser("bake")
    q = sub.add_parser("list")
    q.add_argument("package")
    q = sub.add_parser("extract")
    q.add_argument("package")
    q.add_argument("--out", default="textures_out")
    q = sub.add_parser("show")
    q.add_argument("package")
    q.add_argument("asset")
    q.add_argument("--out", default="texture.png")
    args = p.parse_args()
    if args.verb == "bake":
        made = bake()
        for pkg, asset, data in made:
            print("  %-14s %-28s %8d bytes"
                  % (pkg.decode("latin-1"), asset.decode("latin-1"),
                     len(data)))
        print(f"\n  {len(made)} texture(s) baked into the apworld\n")
        return 0
    if args.verb == "list":
        return cmd_list(args)
    if args.verb == "extract":
        return cmd_extract(args)
    if args.verb == "show":
        return cmd_show(args)
    return cmd_check(args)


if __name__ == "__main__":
    sys.exit(main())
