#!/usr/bin/env python3
r"""taz_patch.py -- write a new disc image, with files replaced and moved.

    py -3.13 tools\taz_patch.py check              offline, on a fixture
    py -3.13 tools\taz_patch.py copy --out X.bin   a byte-identical rebuild
                                                   of the real disc, which is
                                                   the only honest proof the
                                                   writer is not lossy

WHAT THIS IS FOR
----------------
Section 4 of TAZ_ISO_PATCHER.md needs to put different bytes in `TAZ.PS2` and
have the result boot. Question 2 measured what that costs: the disc is packed
solid -- 21 files, ZERO gaps, a 150-sector tail, and one usable spare sector
inside the archive -- so anything that grows moves everything after it.
Caleb's call in session 18 was to grow and shift rather than refuse a mode.

So this module does exactly one thing: given the player's image and a set of
whole-file replacements, write a NEW image with those files in place, every
later file relocated, the ISO9660 directory records and the PVD corrected,
and every sector legally sealed.

THE THREE THINGS THAT MAKE IT CHEAPER THAN IT SOUNDS
----------------------------------------------------
1. **Moving a sector costs three bytes.** For Mode 2 the address is covered by
   neither the EDC (which starts at 0x010) nor the ECC (computed with the
   header forced to zero). So a relocated file is a verbatim sector copy with
   bytes 12..14 rewritten -- no EDC, no ECC, no Reed-Solomon. Only sectors
   whose USER DATA changes are re-encoded. `taz_iso.check` asserts this.
2. **The directories do not move.** Every ISO9660 directory extent on this
   disc sits below lba 24 and every file sits above it, so relocation changes
   what the directory records SAY and never where they ARE. The path tables
   point at directory extents, so they stay valid untouched. `_plan` asserts
   this rather than assuming it -- on a disc laid out differently it refuses.
3. **The disc is gapless**, so "where does everything go" is a running total
   rather than a fitting problem.

WHAT IT DOES NOT DO
-------------------
It does not know what a costume is. It replaces whole ISO9660 files. Building
the new `TAZ.PS2` -- re-laying 609 packages and their archive directory -- is
`taz_build.py`'s job and belongs above this layer.

A replacement is either the new file's bytes, or a `Sectors` -- a size, a set
of verbatim copy runs from the old file, and the sectors that actually differ.
The second exists because a voice patch changes about fifty sectors of a
336MB file and materialising the other 172,000 to say so costs ~700MB of RAM.
"""

import argparse
import os
import struct
import sys

from ._paths import HERE

from .taz_iso import (Disc, Bytes, IsoDisc, IsoBytes, open_disc,      # noqa
                      RAW, USER, DATA_OFF, SYNC, PVD_LBA,   # noqa
                     walk, dir_records, sector_seal, sector_sealed,
                     lba_to_msf, sector_form, find_iso, _u32le)

_fails = 0


def check(label, ok, note=""):
    global _fails
    if not ok:
        _fails += 1
    print(f"    {'ok  ' if ok else 'FAIL'}  {label}" + (f"   [{note}]" if note else ""))
    return ok


def sectors_for(nbytes):
    return (nbytes + USER - 1) // USER


# ------------------------------------------------------ a file, not held
class Sectors:
    """A replacement file described sector by sector instead of held whole.

    `write_image` takes {path: bytes}, which is right for a file you can hold.
    `TAZ.PS2` is 352,354,304 bytes and section 4.1 changes about fifty sectors
    of it -- the header, five built voice banks, the name pool, the directory
    and the trailer. Handing over the whole thing to say "almost all of this
    is exactly what it was" costs ~700MB of RAM: the blob, plus one 2048-byte
    slice per sector in the plan, plus the dict holding them.

    A `Sectors` says the same thing in a handful of entries:

        runs  [(rel, count, src_rel)]  copy `count` sectors VERBATIM from the
                                       old file's `src_rel` onward
        data  {rel: bytes}             the sectors that actually differ

    A verbatim run is free in a way worth restating: for Mode 2 the address
    bytes are covered by neither the EDC nor the ECC, so a copied sector is
    the source sector with three BCD bytes rewritten. No re-encoding, and
    `taz_iso.check` asserts exactly that.

    **Every sector must be claimed exactly once.** A file with a hole in it
    would be written as whatever the output lba happened to hold -- a plausible
    2048 bytes of some other file, at the right offset, in a package the game
    parses. That is this project's recurring failure mode, so it is a refusal
    and not a warning.
    """

    def __init__(self, nbytes, runs=(), data=None):
        self.nbytes = nbytes
        self.runs = [tuple(r) for r in runs]
        self.data = dict(data or {})
        n = sectors_for(nbytes)
        claimed = bytearray(n)

        def take(rel, why):
            if not 0 <= rel < n:
                raise ValueError(f"{why} sector {rel}, outside the file's "
                                 f"0..{n - 1}")
            if claimed[rel]:
                raise ValueError(f"{why} sector {rel}, which something else "
                                 f"already claims. Two writers for one sector "
                                 f"means the answer depends on ordering.")
            claimed[rel] = 1

        for rel, count, src in self.runs:
            if count <= 0:
                raise ValueError(f"a copy run of {count} sectors says nothing")
            if src < 0:
                raise ValueError(f"a copy run from source sector {src}")
            for i in range(count):
                take(rel + i, "a copy run covers")
        for rel, blob in self.data.items():
            if len(blob) > USER:
                raise ValueError(f"sector {rel} was given {len(blob)} bytes, "
                                 f"which is more than one holds")
            take(rel, "new data covers")
        holes = [i for i in range(n) if not claimed[i]]
        if holes:
            raise ValueError(
                f"{len(holes)} of the file's {n} sectors are claimed by "
                f"nothing (first {holes[0]}). An unclaimed sector is written "
                f"as whatever the output lba already held, which reads back as "
                f"real data at the right offset. Refusing.")

    @property
    def sectors(self):
        return sectors_for(self.nbytes)

    def __repr__(self):
        return (f"Sectors({self.nbytes:,} bytes, {self.sectors:,} sectors: "
                f"{sum(c for _r, c, _s in self.runs):,} copied verbatim, "
                f"{len(self.data):,} new)")


def _replacement_size(v):
    return v.nbytes if isinstance(v, Sectors) else len(v)


# ------------------------------------------------------------ both-endian
#
# ISO9660 stores its numbers TWICE -- little-endian then big-endian -- and
# `dir_records` only ever reads the little half because that is all a reader
# needs. A WRITER that updates only the little half produces an image that
# mounts in PCSX2 and is malformed, which is the worst possible failure: it
# looks like it worked. Every numeric field this module writes goes through
# these two, and `check` mutates one half at a time to prove it.
def put_both32(buf, off, value):
    struct.pack_into("<I", buf, off, value)
    struct.pack_into(">I", buf, off + 4, value)


def both32_ok(buf, off):
    return _u32le(buf, off) == struct.unpack_from(">I", buf, off + 4)[0]


def put_both16(buf, off, value):
    struct.pack_into("<H", buf, off, value)
    struct.pack_into(">H", buf, off + 2, value)


# ---------------------------------------------------------------- planning
def directory_extents(disc):
    """[(lba, size)] of every ISO9660 directory extent, root included."""
    pvd = disc.sector(PVD_LBA)
    root = pvd[156:156 + 34]
    out = [(_u32le(root, 2), _u32le(root, 10))]
    seen = set()
    i = 0
    while i < len(out):
        lba, size = out[i]
        i += 1
        if (lba, size) in seen:
            continue
        seen.add((lba, size))
        for name, e, sz, isdir in dir_records(disc, lba, size):
            if isdir and (e, sz) not in seen:
                out.append((e, sz))
    return out


def volume_descriptors(disc):
    """[(lba, type)] from logical sector 16 to the terminator inclusive."""
    out = []
    lba = PVD_LBA
    while lba < disc.sectors:
        s = disc.sector(lba)
        if s[1:6] != b"CD001":
            break
        out.append((lba, s[0]))
        if s[0] == 255:
            break
        lba += 1
    return out


def path_table_extents(pvd):
    """[(lba, bytes)] for the L and M path tables, optional copies included.

    MEASURED on SLUS_20236: four tables at lbas 18, 19, 20, 21, holding two
    records each -- the root at 22 and MODULES at 23. They name DIRECTORY
    extents only, which is the whole reason relocating files does not touch
    them. That is an argument, not a guarantee, so `_plan` checks it.
    """
    size = _u32le(pvd, 132)
    out = []
    for off, be in ((140, False), (144, False), (148, True), (152, True)):
        v = (struct.unpack_from(">I", pvd, off)[0] if be
             else _u32le(pvd, off))
        if v:
            out.append((v, size))
    return out


def _plan(disc, replace):
    """Where every file ends up. Returns (rows, dirs, total).

    rows is [(path, old_lba, old_size, new_lba, new_size)] in LBA order.
    """
    files, pvd = walk(disc)
    rows = sorted(((l, s, n) for n, l, s in files))
    dirs = directory_extents(disc)

    first_file = rows[0][0]

    # A SECOND DIRECTORY TREE IS THE FAILURE THAT LOOKS LIKE SUCCESS.
    # A supplementary descriptor (Joliet, type 2) carries its own root and its
    # own records for the same files. Relocating a file and rewriting only the
    # primary tree leaves the secondary one pointing at where the file USED to
    # be -- and which tree gets read is up to the reader, so the image boots
    # for one person and not another. SLUS_20236 has no type 2: the set is a
    # PVD at 16 and a terminator at 17, measured. A disc that has one is
    # refused rather than half-patched.
    extra = [(l, t) for l, t in volume_descriptors(disc) if t not in (1, 255)]
    if extra:
        raise ValueError(
            f"this image has volume descriptor(s) {extra} besides the primary "
            f"and the terminator. A second directory tree would go stale when "
            f"files move and this writer does not rewrite one. Refusing.")

    for dl, ds in dirs:
        if dl + sectors_for(ds) > first_file:
            raise ValueError(
                f"a directory extent at lba {dl} runs into the file area "
                f"(first file at {first_file}). This writer moves files past "
                f"directories and would overwrite one. Refusing.")

    # The path tables name directory extents. Directories do not move, so the
    # tables stay valid untouched -- but only while that is true of THIS disc.
    for pl, ps in path_table_extents(pvd):
        if pl + sectors_for(ps) > first_file:
            raise ValueError(
                f"a path table at lba {pl} sits in the file area (first file "
                f"at {first_file}). Moving files would overwrite it. Refusing.")

    # gaplessness is what makes a running total correct; measure it, do not
    # assume it, and keep any gap that IS there rather than silently closing
    # it -- a closed gap is a relocation nobody asked for.
    out, at = [], first_file
    prev_end = None
    for lba, size, name in rows:
        if prev_end is not None and lba > prev_end:
            at += lba - prev_end                 # preserve the gap verbatim
        new_size = (_replacement_size(replace[name]) if name in replace
                    else size)
        out.append((name, lba, size, at, new_size))
        at += sectors_for(new_size)
        prev_end = lba + sectors_for(size)

    orig_total = disc.sectors
    orig_tail = orig_total - prev_end
    return out, dirs, at + orig_tail


def _rewrite_directory(disc, lba, size, moved):
    """A directory extent's bytes, with every record repointed. `moved` is
    {(old_lba, old_size): (new_lba, new_size)} keyed on what the record says
    now, because a name is not unique across directories and an extent is."""
    raw = bytearray(disc.read(lba, sectors_for(size) * USER))
    pos, hits = 0, 0
    while pos < len(raw):
        ln = raw[pos]
        if ln == 0:
            nxt = (pos // USER + 1) * USER
            if nxt <= pos:
                break
            pos = nxt
            continue
        key = (_u32le(raw, pos + 2), _u32le(raw, pos + 10))
        if key in moved:
            nl, ns = moved[key]
            put_both32(raw, pos + 2, nl)
            put_both32(raw, pos + 10, ns)
            hits += 1
        pos += ln
    return bytes(raw), hits


def write_image(src, out, replace=None, progress=None, as_iso=None):
    """Write a new image. `replace` is {iso path: new bytes}.

    Returns a dict of what happened, so a caller can assert on it rather than
    on stdout.
    """
    replace = replace or {}
    disc = src if isinstance(src, (Disc, Bytes)) else open_disc(src)
    # WHICH FORM COMES OUT. The source's, unless asked otherwise. An ISO in
    # and a raw .bin out would mean inventing 304 bytes of EDC/ECC and an
    # 8-byte subheader for all 317,595 sectors -- five minutes of pure-Python
    # Reed-Solomon to reconstruct something the player's emulator is about to
    # ignore. ISO in, ISO out is not a degraded path; it is the same user
    # data with less wrapping, and PCSX2 boots it directly.
    iso_out = isinstance(disc, (IsoDisc, IsoBytes)) if as_iso is None else as_iso
    rows, dirs, total = _plan(disc, replace)

    unknown = set(replace) - {r[0] for r in rows}
    if unknown:
        raise ValueError(f"not on this disc: {sorted(unknown)}")

    moved = {(ol, os_): (nl, ns) for _n, ol, os_, nl, ns in rows
             if (ol, os_) != (nl, ns)}
    newdirs = {}
    dir_hits = 0
    for dl, ds in dirs:
        blob, hits = _rewrite_directory(disc, dl, ds, moved)
        newdirs[dl] = blob
        dir_hits += hits

    # the PVD's own root record and its volume size
    pvd = bytearray(disc.sector(PVD_LBA))
    put_both32(pvd, 80, total)
    rk = (_u32le(pvd, 156 + 2), _u32le(pvd, 156 + 10))
    if rk in moved:
        put_both32(pvd, 156 + 2, moved[rk][0])
        put_both32(pvd, 156 + 10, moved[rk][1])

    # what occupies each output sector: ("copy", src_lba) or ("data", bytes)
    plan = {}
    plan[PVD_LBA] = ("data", bytes(pvd))
    for dl, blob in newdirs.items():
        for i in range(len(blob) // USER):
            plan[dl + i] = ("data", blob[i * USER:(i + 1) * USER])
    for name, ol, os_, nl, ns in rows:
        b = replace.get(name)
        if isinstance(b, Sectors):
            have = sectors_for(os_)
            # NOT `src`: that is this function's own parameter, and shadowing
            # it made `isinstance(src, Disc)` at the bottom compare an int,
            # which closed the CALLER'S disc under it. The harness caught it
            # one minute after it was written, which is the argument for
            # having written the harness.
            for rel, count, from_ in b.runs:
                if from_ + count > have:
                    raise ValueError(
                        f"{name}: a copy run wants source sectors "
                        f"{from_}..{from_ + count - 1} and the file on the "
                        f"disc is only {have} long. Refusing to read past it.")
                for i in range(count):
                    plan[nl + rel + i] = ("copy", ol + from_ + i)
            for rel, blob in b.data.items():
                plan[nl + rel] = ("data", bytes(blob).ljust(USER, b"\x00"))
        elif b is not None:
            for i in range(sectors_for(ns)):
                plan[nl + i] = ("data", b[i * USER:(i + 1) * USER]
                                .ljust(USER, b"\x00"))
        else:
            for i in range(sectors_for(os_)):
                plan[nl + i] = ("copy", ol + i)

    blank = None
    written = {"sealed": 0, "copied": 0, "blank": 0}
    with open(out, "wb") as f:
        if iso_out:
            # THE ISO WRITER, and it is short because there is nothing to
            # seal. Every branch below reduces to "which 2048 bytes", where
            # the raw writer also has to answer "and what wrapper around
            # them". Same plan, same LBAs, same directory records -- the
            # ONLY difference between the two images is the 304 bytes per
            # sector that an ISO does not carry.
            zero = bytes(USER)
            # RUN-BATCHED, and it is not premature. Session 27 met a
            # CD-to-DVD image with a 3,000MiB `DUMMY.BIN` in it: 1,536,000
            # consecutive sectors that are all "copy the next one". A sector
            # at a time is 1.86 million seek/read/write triples through
            # Python for one file nothing even reads. Sectors whose source
            # is contiguous are moved in one call instead; anything else
            # falls back to the sector-at-a-time path, so the fast case is
            # an optimisation and never a second implementation.
            RUN = 512
            lba = 0
            while lba < total:
                what = plan.get(lba)
                src_lba = (lba if what is None and lba < disc.sectors
                           else what[1] if what and what[0] == "copy" else None)
                if src_lba is None:
                    if what is None:
                        f.write(zero)
                        written["blank"] += 1
                    else:
                        f.write(bytes(what[1]).ljust(USER, b"\x00")[:USER])
                        written["sealed"] += 1
                    lba += 1
                else:
                    # how far does "same source, one after another" go?
                    n = 1
                    while n < RUN and lba + n < total:
                        nxt = plan.get(lba + n)
                        nsrc = (lba + n if nxt is None and lba + n < disc.sectors
                                else nxt[1] if nxt and nxt[0] == "copy" else None)
                        if nsrc != src_lba + n:
                            break
                        n += 1
                    f.write(_users(disc, src_lba, n))
                    written["copied"] += n
                    lba += n
                if progress and lba % 20000 < RUN:
                    progress(lba, total)
            if not isinstance(src, (Disc, Bytes)):
                disc.close()
            return {"total": total, "rows": rows, "moved": len(moved),
                    "dir_records_repointed": dir_hits, "iso": True, **written}
        for lba in range(total):
            what = plan.get(lba)
            if what is None:
                # not claimed by any file: keep the source sector if there is
                # one (the system area and the tail are real sectors with real
                # submodes), otherwise a blank Form 1 sector.
                if lba < disc.sectors:
                    raw = _raw(disc, lba)
                    f.write(raw[:12] + lba_to_msf(lba) + raw[15:])
                    written["copied"] += 1
                else:
                    if blank is None:
                        b = bytearray(RAW)
                        b[0:12] = SYNC
                        b[15] = 2
                        blank = bytearray(sector_seal(bytes(b), lba=0))
                    blank[12:15] = lba_to_msf(lba)
                    f.write(bytes(blank))
                    written["blank"] += 1
                continue
            kind, val = what
            if kind == "copy":
                raw = _raw(disc, val)
                f.write(raw[:12] + lba_to_msf(lba) + raw[15:])
                written["copied"] += 1
            else:
                raw = _raw(disc, lba) if lba < disc.sectors else None
                base = bytearray(raw if raw else bytes(RAW))
                if not raw:
                    base[0:12] = SYNC
                    base[15] = 2
                    base[16:20] = base[20:24] = bytes((0, 0, 0x08, 0))
                base[DATA_OFF:DATA_OFF + USER] = val
                f.write(sector_seal(bytes(base), lba=lba))
                written["sealed"] += 1
            if progress and lba % 20000 == 0:
                progress(lba, total)
    if not isinstance(src, (Disc, Bytes)):
        disc.close()
    return {"total": total, "rows": rows, "moved": len(moved),
            "dir_records_repointed": dir_hits, "iso": False, **written}


def _users(disc, lba, n):
    """`n` sectors of user data from `lba`, in one read where possible."""
    if isinstance(disc, Bytes):
        raw = disc.blob[lba * RAW:(lba + n) * RAW]
    elif isinstance(disc, IsoBytes):
        return bytes(disc.blob[lba * USER:(lba + n) * USER])
    elif isinstance(disc, IsoDisc):
        disc.fh.seek(lba * USER)
        return disc.fh.read(n * USER)
    else:
        disc.fh.seek(lba * RAW)
        raw = disc.fh.read(n * RAW)
    return b"".join(raw[i * RAW + DATA_OFF:i * RAW + DATA_OFF + USER]
                    for i in range(len(raw) // RAW))


def _raw(disc, lba):
    if isinstance(disc, Bytes):
        return disc.blob[lba * RAW:(lba + 1) * RAW]
    disc.fh.seek(lba * RAW)
    return disc.fh.read(RAW)


# ------------------------------------------------------------------- verbs
def cmd_copy(args):
    src = find_iso(args.iso)
    out = args.out or os.path.join(HERE, "taz_rebuilt.bin")
    print(f"\n  {os.path.basename(src)} -> {out}")

    def prog(lba, total):
        print(f"    {lba:>9,} / {total:,}", flush=True)

    r = write_image(src, out, progress=prog)
    print(f"\n  {r['total']:,} sectors: {r['copied']:,} copied, "
          f"{r['sealed']:,} re-sealed, {r['blank']:,} new")
    print(f"  {r['moved']} file(s) moved, {r['dir_records_repointed']} "
          f"directory record(s) repointed")
    a = os.path.getsize(src)
    b = os.path.getsize(out)
    print(f"  {a:,} bytes in, {b:,} bytes out"
          + ("   SAME SIZE" if a == b else f"   {b - a:+,}"))
    if a == b:
        import hashlib
        h1 = hashlib.sha256(open(src, "rb").read()).hexdigest()
        h2 = hashlib.sha256(open(out, "rb").read()).hexdigest()
        print(f"  sha256 in  {h1}")
        print(f"  sha256 out {h2}")
        print("  " + ("BYTE-IDENTICAL -- the writer is not lossy."
                      if h1 == h2 else
                      "*** THEY DIFFER. The writer is lossy; do not use it."))
        print()
        return 0 if h1 == h2 else 1
    print()
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--iso", default=None)
    sub = ap.add_subparsers(dest="verb", required=True)
    from taz_patch_test import cmd_check as _chk
    sub.add_parser("check").set_defaults(fn=_chk)
    cp = sub.add_parser("copy")
    cp.add_argument("--out", default=None)
    cp.set_defaults(fn=cmd_copy)
    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
