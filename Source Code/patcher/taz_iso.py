#!/usr/bin/env python3
r"""taz_iso.py -- read the game's own disc image, without patching it.

    py -3.13 taz_iso.py check                    offline. a synthetic disc,
                                                 built and parsed here, so the
                                                 sector maths is proven before
                                                 it meets the real 747MB image
    py -3.13 taz_iso.py layout                   the disc's GEOMETRY: every
                                                 file in LBA order, every gap,
                                                 the tail, and whether this
                                                 file's EDC/ECC writer
                                                 reproduces the pressed bytes
    py -3.13 taz_iso.py list                     every file on the disc
    py -3.13 taz_iso.py verify                   cross-check EVERY .ps2's LBA
                                                 and size against the game's
                                                 OWN table in ee_dump.bin
    py -3.13 taz_iso.py extract keeper.ps2       carve one file out
    py -3.13 taz_iso.py asset ghost.ps2 "costume\tazwerewolf.obe"
                                                 carve one asset out of a package

WHY THIS EXISTS
---------------
Section 3e's plan needs the RAW, pre-relocation bytes of a costume actor. They
cannot come from a RAM dump: a loaded container is the file image, but the
loader rewrites pointers in place -- 312 words in `keeper`, 680 in `taz`,
measured by diffing the same package loaded at two different addresses in the
two dumps. There is no relocation table in the file, so those cannot be undone.
The bytes have to come off the disc.

This is also, eventually, client code. The player supplies their own disc image
(as every AP world requires), the client reads a costume out of it, and nothing
is ever patched or redistributed.

THE DISC IS A CD, NOT A DVD, AND NOT A 2048-BYTE ISO
---------------------------------------------------
`Taz - Wanted (USA).cue` says:

    TRACK 01 MODE2/2352

746,983,440 bytes / 2352 = 317,595 sectors exactly. So each sector is 2352
raw bytes and the 2048 bytes of user data sit at **+24** (12 sync, 4 header,
8 subheader), with EDC/ECC after. **A logical LBA N is at byte N * 2352 + 24.**
Getting that wrong reads plausible-looking garbage rather than failing, which is
why `check` exists.

Note this corrects an earlier note in the handoff that assumed a DVD5 and
quoted ~4.1GB of spare room. It is a CD: 317,595 sectors total.

**"and the game's data ends at sector 175,642" USED TO FOLLOW THAT SENTENCE.
It was wrong and it is deleted.** `taz_packages.py` line 609 already says why
-- an earlier session sorted the LBA list and the size list separately and
zipped them, pairing unrelated values -- but the retraction never reached this
docstring, so the number went on being read as measured for several sessions.
Nothing here now claims to know where the data ends: `layout` measures it,
and until it has been run against the real image the answer is UNKNOWN.

THE 609 PACKAGES ARE NOT ISO9660 FILES. THEY LIVE INSIDE `TAZ.PS2`.
------------------------------------------------------------------
The disc's ISO9660 filesystem holds only **21** files. One of them is

    TAZ.PS2   lba 25   352,354,304 bytes = 172,048 sectors

which is 336MB -- exactly the total of the 609 entries in the game's table,
and the master container's owner tag is literally `"TAZ"`. So `TAZ.PS2` is
the archive, and **`entry+0x00` is an LBA RELATIVE to TAZ.PS2's start**, not
an absolute disc LBA. Every one of the 609 fits inside it (max relative end
172,037 of 172,048) and none overlaps another.

The master container confirms it from the other side: its `+0x00` flags have
**bit31 CLEAR** -- the streaming variant, which reads through a handle rather
than from memory -- and its `+0x18` data base is 0.

    absolute logical sector of a package = TAZ.PS2's lba + entry+0x00
    absolute byte offset in the .bin     = that * 2352 + 24

The first version of `verify` compared the game's table against absolute
ISO9660 LBAs and got "0 agree, 0 disagree, 21 missing". That was the tool
being wrong, not the disc.
"""

import argparse
import os
import struct
import sys
import json

from ._paths import HERE

RAW = 2352                  # bytes per sector in MODE2/2352
USER = 2048                 # bytes of user data in one
DATA_OFF = 24               # 12 sync + 4 header + 8 subheader
SYNC = b"\x00" + b"\xff" * 10 + b"\x00"

PVD_LBA = 16                # ISO9660 always
DEFAULTS = (
    r"D:\Users\Caleb Pryor\LaunchBox\Games\PS2"
    r"\Taz - Wanted (USA) (En,Fr,De,Es,It).bin",
    os.path.join(HERE, "taz.bin"),
)

_fails = 0


def check(label, ok, note=""):
    global _fails
    if not ok:
        _fails += 1
    print(f"    {'ok  ' if ok else 'FAIL'}  {label}" + (f"   [{note}]" if note else ""))
    return ok


# --------------------------------------------------------------- the medium
class Disc:
    """A MODE2/2352 image, addressed by logical sector."""

    def __init__(self, path):
        self.path = path
        self.size = os.path.getsize(path)
        self.fh = open(path, "rb")
        if self.size % RAW:
            raise ValueError(
                f"{self.size} bytes is not a whole number of {RAW}-byte "
                f"sectors -- is this really MODE2/2352? A 2048-byte ISO needs "
                f"a different reader.")
        self.sectors = self.size // RAW

    def sector(self, lba):
        """The 2048 user bytes of one logical sector."""
        if not 0 <= lba < self.sectors:
            raise IndexError(f"lba {lba} outside 0..{self.sectors - 1}")
        self.fh.seek(lba * RAW + DATA_OFF)
        return self.fh.read(USER)

    def read(self, lba, nbytes):
        """nbytes from lba onward, user data only, sectors stitched."""
        out = bytearray()
        while len(out) < nbytes:
            out += self.sector(lba)
            lba += 1
        return bytes(out[:nbytes])

    def sync_ok(self, lba=PVD_LBA):
        self.fh.seek(lba * RAW)
        return self.fh.read(12) == SYNC

    def close(self):
        self.fh.close()


class IsoDisc(Disc):
    """The same disc as a 2048-byte ISO -- user data only, no raw wrapper.

    SESSION 27, and it came out of a live incident. 1.1.0 shipped, and the
    first report was a player whose `.bin` was refused. Their file was
    650,434,560 bytes, which is 317,595 * 2048 -- the RIGHT dump of the RIGHT
    game, run through a "convert to ISO" tool. `Disc.__init__` even said so:
    *"A 2048-byte ISO needs a different reader."* This is that reader.

    WHY THIS IS SAFE HERE AND WOULD NOT BE ON EVERY DISC. An ISO keeps each
    sector's 2048 bytes of user data and throws away the sync, the header,
    the subheader and the 304 bytes of EDC/ECC. On a **Form 1** sector those
    2048 bytes are the whole payload, so nothing is lost. On a **Form 2**
    sector the payload is 2324 bytes and an ISO truncates it -- real data
    loss, unrecoverable. Section "the disc survey" measured this disc:

        All 317,595 sectors are Mode 2 Form 1. Not one Form 2 sector.

    So for THIS disc an ISO is a complete, lossless view, and `iso_of()`
    below is exactly invertible in the direction that matters. `check`
    re-asserts the Form 1 census rather than trusting this paragraph.

    LBA NUMBERING IS UNCHANGED. Sector N is sector N in both forms; only the
    stride and the offset differ. That is why every extent, every directory
    record and every address this project has measured is geometry-blind, and
    why supporting the ISO is a reader and a writer rather than a re-survey.
    """

    STRIDE, OFFSET = USER, 0

    def __init__(self, path):
        self.path = path
        self.size = os.path.getsize(path)
        self.fh = open(path, "rb")
        if self.size % USER:
            raise ValueError(
                f"{self.size} bytes is not a whole number of {USER}-byte "
                f"sectors, so it is not an ISO either.")
        self.sectors = self.size // USER

    def sector(self, lba):
        if not 0 <= lba < self.sectors:
            raise IndexError(f"lba {lba} outside 0..{self.sectors - 1}")
        self.fh.seek(lba * USER)
        return self.fh.read(USER)

    def sync_ok(self, lba=PVD_LBA):
        """There is no sync pattern in an ISO, so prove it another way.

        `sync_ok` exists to answer "is this really the medium I think it is",
        and for an ISO the honest answer is the ISO9660 signature -- the
        thing that IS present -- rather than a constant that was discarded.
        Returning True unconditionally would make the reader claim more than
        it can see.
        """
        return self.sector(PVD_LBA)[1:6] == b"CD001"


class IsoBytes(IsoDisc):
    """An in-memory ISO -- for `check`, and the only way the suites can
    exercise the ISO path without a 650MB file in the sandbox."""

    def __init__(self, blob):
        self.blob = blob
        self.size = len(blob)
        if self.size % USER:
            raise ValueError("not a whole number of 2048-byte sectors")
        self.sectors = self.size // USER
        self.path = "<synthetic iso>"

    def sector(self, lba):
        if not 0 <= lba < self.sectors:
            raise IndexError(f"lba {lba} outside 0..{self.sectors - 1}")
        o = lba * USER
        return self.blob[o:o + USER]

    def close(self):
        pass


def is_iso(size):
    """Does a file of this size look like an ISO rather than a raw dump?

    Asked of the SIZE and not the contents on purpose: it is the one
    question that can be answered before opening 650MB, and the two answers
    are mutually exclusive for any real image -- 2352 and 2048 share a factor
    of 16, so a file can only be both if it is a multiple of 37,632, and this
    disc is not.
    """
    return size % USER == 0 and size % RAW != 0


def open_disc(path):
    """A reader for whichever of the two forms this file is.

    One entry point so that nothing downstream has to know, and so that a
    file that is neither is refused HERE with a sentence about what it is,
    rather than deeper in with a stride that happens to divide.
    """
    size = os.path.getsize(path)
    if size % RAW == 0:
        return Disc(path)
    if size % USER == 0:
        return IsoDisc(path)
    raise ValueError(
        f"{os.path.basename(path)} is {size:,} bytes, which is not a whole "
        f"number of 2352-byte sectors (a raw MODE2/2352 dump) nor of "
        f"2048-byte ones (an ISO), so it is not a disc image this can read.")


def iso_of(raw_path, out=None, progress=None):
    """The 2048-byte ISO a raw MODE2/2352 image reduces to.

    Used two ways: to DERIVE the ISO's sha256 from the one disc this project
    was measured against -- so the ISO gate is a measurement rather than a
    number somebody typed -- and to write one out. Returns the sha256 either
    way, so `out=None` costs one read and no disk.
    """
    import hashlib
    h = hashlib.sha256()
    disc = Disc(raw_path)
    fh = open(out, "wb") if out else None
    try:
        for lba in range(disc.sectors):
            u = disc.sector(lba)
            h.update(u)
            if fh:
                fh.write(u)
            if progress and lba % 20000 == 0:
                progress(lba, disc.sectors)
    finally:
        if fh:
            fh.close()
        disc.close()
    return h.hexdigest()


class Bytes(Disc):
    """The same, over an in-memory image -- for `check`."""

    def __init__(self, blob):
        self.blob = blob
        self.size = len(blob)
        if self.size % RAW:
            raise ValueError("not a whole number of sectors")
        self.sectors = self.size // RAW
        self.path = "<synthetic>"

    def sector(self, lba):
        if not 0 <= lba < self.sectors:
            raise IndexError(f"lba {lba} outside 0..{self.sectors - 1}")
        o = lba * RAW + DATA_OFF
        return self.blob[o:o + USER]

    def sync_ok(self, lba=PVD_LBA):
        o = lba * RAW
        return self.blob[o:o + 12] == SYNC

    def close(self):
        pass


# ============================================================ THE SECTOR
#
# Everything above READS a sector. To patch one we have to WRITE it, and a
# MODE2/2352 sector carries 304 bytes of error detection and correction that
# have to be right or the emulator rejects the image. ECMA-130 annex A plus
# the CD-XA extension; the layout of Mode 2 Form 1 is
#
#     0x000  12   sync           00 FF*10 00
#     0x00C   3   address        min sec frame, BCD, lba + 150
#     0x00F   1   mode           2
#     0x010   8   subheader      (file, channel, submode, coding) TWICE
#     0x018 2048  user data
#     0x818   4   EDC            over 0x010..0x818, little-endian
#     0x81C 172   P parity
#     0x8C8 104   Q parity
#
# Form 2 (submode bit 0x20) is 2324 bytes of user data, an EDC at 0x92C over
# 0x010..0x92C, and NO ECC at all. Its EDC is allowed to be zero and on many
# pressed discs it is.
#
# THE ONE THING THAT MAKES RELOCATION CHEAP, and it is worth stating before
# the code because it decides how much work section 4.2 of TAZ_ISO_PATCHER.md
# actually is: **for Mode 2 the address bytes are protected by neither.** The
# EDC starts at 0x010, and the ECC is computed with the four header bytes
# forced to ZERO (that is the CD-XA difference from Mode 1, where the header
# IS covered). So MOVING a sector to a different LBA rewrites three BCD bytes
# and nothing else -- the 304 bytes of EDC/ECC are still correct. Only a
# sector whose USER DATA changes needs re-encoding. `check` asserts exactly
# this, by encoding the same payload at two LBAs and requiring the images to
# differ in bytes 12..14 and nowhere else.
#
# SPEED. `ecc_write` is 4,300 GF(256) steps per sector in pure Python, ~2ms.
# That is fine for the hundreds of sectors a costume swap rewrites and far too
# slow for all 317,595, which is why `layout` verifies a SAMPLE and says how
# big the sample was rather than quietly checking a handful and printing "ok".
GF_POLY = 0x11D             # x^8+x^4+x^3+x^2+1, the RSPC field
EDC_POLY_REV = 0xD8018001   # x^32+x^31+x^16+x^15+x^4+x^3+x+1, reversed

_F_LUT = [0] * 256          # multiply by alpha
_B_LUT = [0] * 256
for _i in range(256):
    _j = ((_i << 1) ^ (GF_POLY if _i & 0x80 else 0)) & 0xFF
    _F_LUT[_i] = _j
    _B_LUT[_i ^ _j] = _i

_EDC_LUT = []
for _i in range(256):
    _e = _i
    for _ in range(8):
        _e = (_e >> 1) ^ (EDC_POLY_REV if _e & 1 else 0)
    _EDC_LUT.append(_e)

# (major_count, minor_count, major_mult, minor_inc, where the parity goes)
P_PARITY = (86, 24, 2, 86, 0x81C)
Q_PARITY = (52, 43, 86, 88, 0x8C8)

SUBMODE_FORM2 = 0x20


def edc(buf):
    """The 32-bit EDC of a byte range."""
    c = 0
    for b in buf:
        c = (c >> 8) ^ _EDC_LUT[(c ^ b) & 0xFF]
    return c & 0xFFFFFFFF


def _pq(sector, major_count, minor_count, major_mult, minor_inc, at):
    """One parity pass. `sector` is a 2352-byte bytearray, written in place.

    The index space is the one the standard interleaves over: 0..3 are the
    header bytes -- ZERO for Mode 2, see the note above -- and 4.. are the
    2060 bytes from 0x10 onward. Q's space runs past those, into the P parity
    this function wrote on the previous call, which is why P must go first.
    """
    size = major_count * minor_count
    for major in range(major_count):
        index = (major >> 1) * major_mult + (major & 1)
        a = b = 0
        for _ in range(minor_count):
            t = 0 if index < 4 else sector[0x10 + index - 4]
            index += minor_inc
            if index >= size:
                index -= size
            a ^= t
            b ^= t
            a = _F_LUT[a]
        a = _B_LUT[_F_LUT[a] ^ b]
        sector[at + major] = a
        sector[at + major + major_count] = a ^ b


def ecc_write(sector):
    """P then Q, in place. Form 1 only -- Form 2 has no ECC."""
    _pq(sector, *P_PARITY)
    _pq(sector, *Q_PARITY)


def sector_form(raw):
    """(mode, form) of a raw 2352-byte sector. form is None for non-Mode-2."""
    mode = raw[15]
    if mode != 2:
        return mode, None
    return 2, 2 if raw[18] & SUBMODE_FORM2 else 1


def lba_to_msf(lba):
    """The three BCD address bytes for a logical sector."""
    m, r = divmod(lba + 150, 75)
    mi, se = divmod(m, 60)
    return bytes(((mi // 10) * 16 + mi % 10,
                  (se // 10) * 16 + se % 10,
                  (r // 10) * 16 + r % 10))


def sector_seal(raw, lba=None):
    """Recompute a sector's address, EDC and ECC. Returns new bytes.

    This is the patcher's whole write path: change the user data, call this,
    and the sector is legal again. `lba` None leaves the address alone, which
    is what an in-place edit wants.
    """
    s = bytearray(raw)
    if len(s) != RAW:
        raise ValueError(f"a sector is {RAW} bytes, not {len(s)}")
    if lba is not None:
        s[12:15] = lba_to_msf(lba)
    mode, form = sector_form(s)
    if mode != 2:
        raise ValueError(f"mode {mode} sector -- this disc is MODE2/2352, so "
                         f"refusing rather than writing a mode 1 layout")
    if form == 2:
        struct.pack_into("<I", s, 0x92C, edc(s[0x10:0x92C]))
        return bytes(s)
    struct.pack_into("<I", s, 0x818, edc(s[0x10:0x818]))
    ecc_write(s)
    return bytes(s)


def sector_sealed(raw):
    """Is this sector's EDC/ECC already what `sector_seal` would write?

    Returns (ok, why). A Form 2 sector with a zero EDC is REPORTED as such
    rather than called broken: the standard allows it and pressed discs use
    it, but a writer that emits zero when the disc emits a real value would
    be silently wrong, so the two cases stay distinguishable.
    """
    mode, form = sector_form(raw)
    if mode != 2:
        return False, f"mode {mode}"
    if form == 2:
        stored = _u32le(raw, 0x92C)
        if stored == 0:
            return True, "form 2, EDC zero (allowed)"
        return (stored == edc(raw[0x10:0x92C])), "form 2"
    if _u32le(raw, 0x818) != edc(raw[0x10:0x818]):
        return False, "EDC"
    s = bytearray(raw)
    ecc_write(s)
    if bytes(s[0x81C:0x81C + 172]) != bytes(raw[0x81C:0x81C + 172]):
        return False, "P parity"
    if bytes(s[0x8C8:0x8C8 + 104]) != bytes(raw[0x8C8:0x8C8 + 104]):
        return False, "Q parity"
    return True, "form 1"


# ---- the INDEPENDENT check of all of the above, used only by `check`
#
# `ecc_write` agreeing with itself proves nothing. RSPC is a pair of
# Reed-Solomon codes -- (26,24) for P, (45,43) for Q -- over the same field,
# with roots {alpha^0, alpha^1}. Written out as parity EQUATIONS rather than
# as an accumulator loop, the two syndromes of every codeword must be zero.
# That is a different statement of the same requirement, derived from the
# standard rather than from the code above, and it is what `check` asserts.
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x = (_x << 1) ^ (GF_POLY if _x & 0x80 else 0)
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gmul(a, b):
    return 0 if not a or not b else _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def rspc_codewords(major_count, minor_count, major_mult, minor_inc, at):
    """Every codeword as a list of byte INDEXES in the standard's space."""
    size = major_count * minor_count
    out = []
    for major in range(major_count):
        index = (major >> 1) * major_mult + (major & 1)
        idx = []
        for _ in range(minor_count):
            idx.append(index)
            index += minor_inc
            if index >= size:
                index -= size
        base = 4 + at - 0x10
        idx += [base + major, base + major + major_count]
        out.append(idx)
    return out


def rspc_syndromes(raw, args):
    """[(codeword, S0, S1)] for the ones that FAIL. [] means valid parity."""
    bad = []
    for idx in rspc_codewords(*args):
        n = len(idx)
        s0 = s1 = 0
        for k, i in enumerate(idx):
            v = 0 if i < 4 else raw[0x10 + i - 4]
            s0 ^= v
            s1 ^= _gmul(_GF_EXP[(n - 1 - k) % 255], v)
        if s0 or s1:
            bad.append((idx, s0, s1))
    return bad


def rspc_locate(raw, args):
    """Find a single corrupted byte from the P syndromes alone.

    Returns (sector_offset, xor_delta) or None. Correction is not something
    the patcher needs -- it is here because being able to LOCATE an injected
    error proves the parity really is the RS code the standard describes, and
    not merely some self-consistent checksum. A wrong generator gives a
    nonsense position; `check` injects errors and requires the position back.
    """
    for idx, s0, s1 in rspc_syndromes(raw, args):
        if not s0:
            continue
        n = len(idx)
        k = (n - 1 - ((_GF_LOG[s1] - _GF_LOG[s0]) % 255)) % 255
        if 0 <= k < n and idx[k] >= 4:
            return 0x10 + idx[k] - 4, s0
        return None
    return None


# -------------------------------------------------------------- ISO9660
def _u32le(b, o):
    return struct.unpack_from("<I", b, o)[0]


def dir_records(disc, lba, size):
    """Yield (name, lba, size, is_dir) from a directory extent."""
    raw = disc.read(lba, size)
    pos = 0
    while pos < len(raw):
        ln = raw[pos]
        if ln == 0:
            # padding to the end of this sector; skip to the next one
            nxt = (pos // USER + 1) * USER
            if nxt <= pos:
                break
            pos = nxt
            continue
        ext = _u32le(raw, pos + 2)
        sz = _u32le(raw, pos + 10)
        flags = raw[pos + 25]
        nlen = raw[pos + 32]
        name = raw[pos + 33:pos + 33 + nlen]
        if name not in (b"\x00", b"\x01"):          # . and ..
            txt = name.decode("latin-1").split(";")[0]
            yield txt, ext, sz, bool(flags & 2)
        pos += ln


def walk(disc):
    """Every file on the disc, recursively. [(path, lba, size)]"""
    pvd = disc.sector(PVD_LBA)
    if pvd[1:6] != b"CD001":
        raise ValueError("no ISO9660 PVD at logical sector 16 -- wrong "
                         "sector size, or not a data disc")
    root = pvd[156:156 + 34]
    rlba, rsize = _u32le(root, 2), _u32le(root, 10)
    out = []

    def rec(lba, size, prefix):
        for name, e, sz, isdir in dir_records(disc, lba, size):
            if isdir:
                rec(e, sz, prefix + name + "/")
            else:
                out.append((prefix + name, e, sz))

    rec(rlba, rsize, "")
    return out, pvd


# ------------------------------------------------------- the on-disc header
#
# MEASURED, by extracting keeper.ps2 off the disc and diffing it against the
# same package resident in ee_dump.bin. **The package loader rewrites exactly
# FOUR header words and nothing else:**
#
#     +0x00 flags   14273E10 -> 94273E10   bit31 set: "data is in memory"
#     +0x10 dir     00003700 -> base + 0x3700 * unit
#     +0x14 pool    000036F0 -> base + 0x36F0 * unit
#     +0x18 data    00000000 -> base + 0
#
# So on disc those three are offsets in units of `unit` (0x10 for a package),
# NOT bytes. Reading them as bytes gives 0x3700 instead of 0x37000, which lands
# in the middle of a texture and yields a directory that looks unsorted -- that
# is exactly the failure this reader hit first time out.
#
# The other 401 differing words are ALL inside individual assets (334 in
# keeper.obe, 8-9 per texture). The name pool and the directory are untouched,
# byte for byte. Those per-asset fixups are done by the resource factories when
# an asset is loaded, NOT by the package loader -- which is why handing the game
# raw disc bytes is correct and why a synthetic container only has to get those
# four header words right.
PAK_FLAG_IN_MEMORY = 0x80000000

# The tag block is a list of 4-byte fourccs naming the asset TYPES a package
# contains, and entry +0x14 is the BYTE OFFSET of that entry's fourcc within
# it. VERIFIED across safari, ghost, keeper, glyphs and resobjs -- 1,600+
# entries, no exceptions: every texture points at "TEXR", every .obe at
# "ACTR", and each level package's single world object at "SET ".
TAG_TEXR, TAG_ACTR, TAG_SET = b"TEXR", b"ACTR", b"SET "
# SAMP -- sound. MEASURED on `zoohubsound_uk.ps2`, 751,616 bytes, 61 entries,
# whose whole tag block is `SAMP` and nothing else. Every voice and SFX bank
# on the disc is one of these, so section 4.1 cannot build the reindeer's
# bank without it: `asset_tag` answered None for a .wav and `tag_block`
# returned b"", which would have produced a package with no type at all.
#
# `rebuild` already handled these WITHOUT this constant, because it carries
# the donor's fourcc across via `src_tags` instead of deriving it -- the
# question-4 fix earning its keep on a package type it was never tested
# against. Deriving is only needed when building something from scratch.
#
# WHERE SAMP SORTS IN A MIXED BLOCK IS UNMEASURED. Every sound package seen
# is pure SAMP, and no package anywhere mixes it with TEXR/ACTR/SET, so the
# position below is a guess and is only ever exercised for a block of one.
TAG_SAMP = b"SAMP"
TEXTURE_EXT = (".bmp", ".gif", ".tga", ".lom", ".dat")
SOUND_EXT = (".wav",)


def asset_tag(name):
    """Which fourcc an asset belongs under, from its extension."""
    low = (name.decode("latin-1") if isinstance(name, bytes) else name).lower()
    if low.endswith(".obe"):
        return TAG_ACTR
    if any(low.endswith(x) for x in TEXTURE_EXT):
        return TAG_TEXR
    if any(low.endswith(x) for x in SOUND_EXT):
        return TAG_SAMP
    return None


def tag_block(names):
    """The canonical tag block for a set of assets, in the game's own order.

    NOTE that `asset_tag` can never answer TAG_SET, so neither can this: the
    only asset the game files under "SET " is a level's `world.obe`, and its
    extension says ACTR like every other .obe. To carry a real type across
    from a donor, go through `fourcc_at` / `tag_index` instead of re-deriving
    it here -- see the `src_tags` note in `build_pak`.
    """
    want = {asset_tag(n) for n in names} - {None}
    return b"".join(t for t in (TAG_TEXR, TAG_ACTR, TAG_SET, TAG_SAMP)
                    if t in want)


def fourcc_at(block, off):
    """The type code at a byte offset into a tag block, or None."""
    if not block or off < 0 or off + 4 > len(block):
        return None
    return bytes(block[off:off + 4])


def tag_index(block, four):
    """Where a fourcc sits in a tag block, or None. FOUR-ALIGNED, deliberately.

    `block.index(four)` would answer 3 for b"RACT" in b"TEXRACTR" -- a real
    offset into a real block, and complete nonsense. Type codes only ever
    begin on a 4-byte boundary, so the search only looks there.
    """
    for i in range(0, len(block) - 3, 4):
        if block[i:i + 4] == four:
            return i
    return None


def pak_unit(blob):
    return _u32le(blob, 0x04)


def pak_dir(blob):
    return _u32le(blob, 0x10) * pak_unit(blob)


def pak_pool(blob):
    return _u32le(blob, 0x14) * pak_unit(blob)


def pak_extras(blob):
    """{key: (+0x10, +0x14, +0x18, +0x1C)} -- the per-entry metadata."""
    dirb = pak_dir(blob)
    return {_u32le(blob, dirb + i * 0x20 + 0x04):
            struct.unpack_from("<4I", blob, dirb + i * 0x20 + 0x10)
            for i in range(_u32le(blob, 0x0C))}


def pak_entries(blob, tbl=None):
    """[(key, size, data_offset, name)] for a package in its ON-DISC form."""
    cnt = _u32le(blob, 0x0C)
    dirb, pool, unit = pak_dir(blob), pak_pool(blob), pak_unit(blob)
    out = []
    for i in range(cnt):
        e = dirb + i * 0x20
        o = pool + 0x10 + _u32le(blob, e + 0x0C)
        end = blob.find(b"\0", o)
        out.append((_u32le(blob, e + 0x04), _u32le(blob, e + 0x08),
                    _u32le(blob, e + 0x00) * unit,
                    blob[o:end if end >= 0 else o + 64]))
    return out


# ------------------------------------------------ the game's own table
def game_table(dump=None):
    """{crc: (lba, size)} from [0x003FC940] in a RAM dump."""
    dump = dump or os.path.join(HERE, "ee_dump.bin")
    if not os.path.exists(dump):
        return None, None
    with open(dump, "rb") as f:
        d = f.read()
    arc = _u32le(d, 0x003FC940)
    cnt = _u32le(d, arc + 0x0C)
    base = _u32le(d, arc + 0x10)
    tbl = list(struct.unpack_from("<256I", d, 0x0047C880))
    out = {}
    for i in range(cnt):
        e = base + i * 0x20
        out[_u32le(d, e + 0x04)] = (_u32le(d, e + 0x00), _u32le(d, e + 0x08))
    return out, tbl


CRC_POLY = 0x04C11DB7       # see crc_table()
_CRC_TBL = None


def crc_table():
    """The game's CRC-32 table, GENERATED -- no RAM dump needed.

    MEASURED, session 19. The 256 words at `0x0047C880` are the textbook
    MSB-first CRC-32 table for the standard polynomial 0x04C11DB7, with no
    reflection and no initial or final XOR. Generated here and compared word
    for word against the dump's copy: 256/256. `check` asserts it, and
    asserts it a second way that needs no dump at all -- `TAG_KEY` is
    `crc("tagtable.pak.sys")`, a constant measured several sessions ago from
    an entirely different direction, and the generated table reproduces it.

    WHY IT MATTERS, and it is section 6 rather than convenience. Every name
    lookup in this project went through `game_table(dump)`, so anything that
    hashed a name needed `ee_dump.bin` -- 32MB, taken from a running game.
    That is fine for a tool on this machine and impossible for a patcher a
    player runs on their own disc. The archive directory on the disc already
    carries the (lba, size) half of what `game_table` returns; the CRC half is
    this, and it is a page of arithmetic.
    """
    global _CRC_TBL
    if _CRC_TBL is None:
        out = []
        for i in range(256):
            c = i << 24
            for _ in range(8):
                c = (((c << 1) ^ CRC_POLY) if c & 0x80000000 else c << 1) \
                    & 0xFFFFFFFF
            out.append(c)
        _CRC_TBL = out
    return _CRC_TBL


def name_crc(text, tbl=None):
    """The game's CRC-32. Takes str OR bytes -- pool names arrive as bytes."""
    tbl = crc_table() if tbl is None else tbl
    raw = text if isinstance(text, bytes) else text.encode("latin-1")
    c = 0
    for b in raw:
        c = ((c << 8) & 0xFFFFFFFF) ^ tbl[((c >> 24) ^ b) & 0xFF]
    return c


# ------------------------------------------------------------ synthetic disc
def make_synthetic():
    """A tiny MODE2/2352 ISO9660 image with known contents.

    The point is to exercise the SAME code paths the real disc will: the
    +24 data offset, sector stitching, the PVD at 16, and a directory record.

    **THE LITERALS BELOW ARE DELIBERATELY NOT THE MODULE CONSTANTS.** They are
    the CD-XA standard's numbers, written out again on purpose. Building the
    fake from RAW/USER/DATA_OFF/PVD_LBA would move the writer and the reader
    together, so a wrong constant would still pass -- which is exactly the
    failure the handoff's section 2 is about, and it DID happen here: the first
    version of this function used the constants, and mutating DATA_OFF from 24
    to 16 sailed through all seven checks.

    Every sector is now SEALED -- real address, real subheader, real EDC, real
    P and Q parity -- so the image is one a drive would accept rather than one
    that merely parses. That is what makes it a fixture for the writer as well
    as for the reader. The seal deliberately goes on last and through
    `sector_seal`, so the sector maths gets exercised 25 times per `check`
    whether or not the real disc is on the machine.
    """
    RAW_L, USER_L, OFF_L, PVD_L = 2352, 2048, 24, 16    # CD-XA Mode 2 Form 1
    files = {
        "TEST.PS2": bytes(range(256)) * 12,          # 3072B -> 2 sectors
        "SMALL.PS2": b"HELLO" * 7,                   # 35B   -> 1 sector
    }
    root_lba = 18
    lba, placed = 20, {}
    for nm, data in files.items():
        placed[nm] = (lba, len(data))
        lba += (len(data) + USER_L - 1) // USER_L
    total = lba + 2

    def mkrec(name, elba, size, isdir=False):
        nm = (name + ";1").encode() if not isdir else name
        rec = bytearray(33 + len(nm))
        rec[2:6] = struct.pack("<I", elba)
        rec[10:14] = struct.pack("<I", size)
        rec[25] = 2 if isdir else 0
        rec[32] = len(nm)
        rec[33:] = nm
        if len(rec) % 2:
            rec += b"\x00"
        rec[0] = len(rec)
        return bytes(rec)

    rootdir = bytearray()
    rootdir += mkrec(b"\x00", root_lba, USER_L, True)
    rootdir += mkrec(b"\x01", root_lba, USER_L, True)
    for nm, (l, s) in placed.items():
        rootdir += mkrec(nm, l, s)
    rootdir += b"\x00" * (USER_L - len(rootdir))

    pvd = bytearray(USER_L)
    pvd[0] = 1
    pvd[1:6] = b"CD001"
    pvd[6] = 1
    pvd[156:156 + 34] = mkrec(b"\x00", root_lba, USER_L, True).ljust(34, b"\x00")

    logical = {PVD_L: bytes(pvd), root_lba: bytes(rootdir)}
    for nm, (l, s) in placed.items():
        data = files[nm]
        for i in range((s + USER_L - 1) // USER_L):
            logical[l + i] = data[i * USER_L:(i + 1) * USER_L].ljust(USER_L, b"\x00")

    img = bytearray()
    for i in range(total):
        sec = bytearray(RAW_L)
        sec[0:12] = b"\x00" + b"\xff" * 10 + b"\x00"
        sec[15] = 2
        sec[16:20] = bytes((0, 0, 0x08, 0))      # subheader, twice, as the
        sec[20:24] = bytes((0, 0, 0x08, 0))      # standard requires
        sec[OFF_L:OFF_L + USER_L] = logical.get(i, bytes(USER_L))
        img += sector_seal(bytes(sec), lba=i)
    return bytes(img), files, placed


# ---------------------------------------------------------------- the verbs
def find_iso(given):
    """The disc to work on. An explicit path is OBEYED or REFUSED, never
    quietly replaced.

    SESSION 27, and this had already bitten twice in one session in two
    other places. The old loop was `[given] + DEFAULTS`, first one that
    exists -- so naming a file that is not there fell through to whatever
    was on the dev machine and worked, silently, on a different disc.
    `taz_iso.py manifest --iso <a path with a typo in it>` produced a
    perfectly good manifest of the wrong file, and the only reason it was
    caught is that the right answer happened to be sitting in DEFAULTS.

    A default is for when nothing was asked for. When something WAS asked
    for and is not there, the answer is to say so.
    """
    if given:
        if os.path.exists(given):
            return given
        sys.exit(f"  {given}\n  is not there. Refusing to fall back to a "
                 f"different file -- you named this one, so working on some "
                 f"other disc is never what you meant.")
    for p in DEFAULTS:
        if p and os.path.exists(p):
            return p
    sys.exit("  could not find the disc image. Pass --iso PATH.\n"
             "  Expected something like:\n    " + DEFAULTS[0])


# The boot executable of the disc this project measured. Its sha256 is the
# one thing about a Taz image that does NOT depend on how the disc was
# mastered: re-lay a CD out as a DVD, pad it, move every file, and
# SLUS_202.36 is still the same 4,002,736 bytes. So it answers "is this the
# same GAME BUILD" separately from "is this the same DISC", and those are
# exactly the two questions that come apart when somebody hands you an image
# that is the right game and the wrong shape.
# This disc's own numbers, kept HERE rather than imported from the package's
# __init__: `identify` has to work on an image that is not this disc, so it
# must not depend on anything that only makes sense once one is accepted.
DISC_SECTORS = 317_595
DISC_ISO_SHA256 = \
    "6943f09ffb75efc66c345ac069e3eea1b8991e67aebcfd19d885176d0dc31cd8"

BOOT_ELF = "SLUS_202.36"
BOOT_ELF_SHA256 = \
    "efc911f07d967fd5046989e1bb825b184e13638feb3f4605d4085bfa0a7491a5"
BOOT_ELF_BYTES = 4_002_736


# Where the loaded image starts, so a file offset in SLUS_202.36 can be named
# as the address the disassembly uses. One PT_LOAD at vaddr 0x00100000 from
# file offset 0x1000 -- section 4.3a measured it and `taz_elf` has relied on
# it since session 12.
ELF_VADDR, ELF_FILEOFF = 0x00100000, 0x1000
# The 45,168 bytes session 26 proved free and put the trampolines in. Named
# here only so `compare` can say whether somebody else's patch landed in the
# same place ours does -- which would be the one difference that is not
# merely interesting.
TRAMP_BASE, TRAMP_END = 0x0045CD48, 0x00467DB8


def stream_file(disc, lba, size, chunk_sectors=512):
    """A file's bytes, a chunk at a time, in whichever form the disc is.

    `disc.read()` would build the whole thing in memory, and TAZ.PS2 is
    352MB. This yields instead, and reads MANY sectors per call -- an ISO's
    are contiguous so they come out in one go, and a raw image's have to be
    sliced out of their wrappers, but neither wants 172,048 separate seeks.
    """
    want = size
    while want > 0:
        n = min(chunk_sectors, (want + USER - 1) // USER)
        if isinstance(disc, (IsoDisc, IsoBytes)):
            if isinstance(disc, IsoBytes):
                blob = disc.blob[lba * USER:(lba + n) * USER]
            else:
                disc.fh.seek(lba * USER)
                blob = disc.fh.read(n * USER)
        else:
            if isinstance(disc, Bytes):
                raw = disc.blob[lba * RAW:(lba + n) * RAW]
            else:
                disc.fh.seek(lba * RAW)
                raw = disc.fh.read(n * RAW)
            blob = b"".join(raw[i * RAW + DATA_OFF:i * RAW + DATA_OFF + USER]
                            for i in range(len(raw) // RAW))
        if not blob:
            return
        take = min(len(blob), want)
        yield blob[:take]
        want -= take
        lba += n


def hash_on_disc(disc, lba, size):
    import hashlib
    h = hashlib.sha256()
    for chunk in stream_file(disc, lba, size):
        h.update(chunk)
    return h.hexdigest()


def diff_runs(a, b, limit=None):
    """[(offset, a_bytes, b_bytes)] for every run where two blobs differ."""
    runs, i, n = [], 0, min(len(a), len(b))
    while i < n:
        if a[i] == b[i]:
            i += 1
            continue
        j = i
        while j < n and a[j] != b[j]:
            j += 1
        runs.append((i, a[i:j], b[i:j]))
        if limit and len(runs) >= limit:
            break
        i = j
    return runs


# ------------------------------------------------- IDENTITY BY CONTENTS
#
# SESSION 27, and it is a change of mind the evidence forced.
#
# For twenty-six sessions "is this the disc" meant "does the whole image
# hash to d1393e19...". That is exact, cheap and layout-BOUND: re-master the
# same game onto a DVD and every byte moves, so the answer is no even though
# the game is identical. Caleb turned up with exactly that image -- a CD-to-
# DVD conversion -- and the honest reading of it was:
#
#   17 files identical, 4 changed in place, 1 extra (3,000MiB of ballast)
#
# and all eighteen changed bytes were media-type constants:
#
#   SLUS_202.36  0x0031B744  move $s0,$a0  ->  li $s0, 2      sceCdMmode(DVD)
#   SLUS_202.36  0x0031B87C  move $v0,$s0  ->  li $v0, 0x12   SCECdPS2CD
#   BSTREAM.IRX  0x0000F8    move $a0,$s0  ->  li $a0, 2      sceCdMmode(DVD)
#   BKERNEL.IRX  0x0003E0    nop           ->  li $a0, 2      sceCdMmode(DVD)
#   IOPRP243.IMG 0x021A14    lbu  $v0,0(v0)->  li $v0, 0x14   SCECdPS2DVD
#
# Not one byte of game content. The two EE patches sit 55,269 instructions
# from the nearest address this project writes, in a 1,088,560-byte stretch
# of executable it never reads.
#
# So identity moves from the IMAGE to the CONTENTS: the set of files and
# their hashes, which survives a re-master because it is what a re-master
# preserves. And it is not weaker -- it is the same bytes checked, minus the
# arrangement, PLUS a rule about what a difference is allowed to be.
#
# WHY THE ALLOWANCE IS SAFE, and it is three arguments and not one:
#
#   1. Every allowed difference is one whole word replaced by `addiu rX,
#      zero, K` with K one of the five CD/DVD constants. An immediate load of
#      2 cannot be a costume table, a jump table or a trampoline.
#   2. There is a CAP. Eighteen bytes across four files is a media patch; a
#      hundred is somebody else's mod, and the count is what tells them apart.
#   3. And it is belt and braces, because `taz_elf` VERIFIES EVERY ADDRESS IT
#      WRITES against the word it expects, and refuses BY NAME otherwise. An
#      image that got past this and had been altered somewhere that matters
#      would still be caught there -- which is the check that has existed
#      since session 12 and is why this allowance is a second line and not
#      the only one.
MEDIA_CONSTANTS = (1, 2, 0x12, 0x13, 0x14)
MEDIA_WORD_MASK = 0xFFE00000        # addiu rX, zero, imm
MEDIA_WORD_ADDIU = 0x24000000
MAX_MEDIA_WORDS = 16                # 5 seen; room for another tool's, not a mod


def is_media_word(word):
    """Is this `addiu rX, zero, <a CD/DVD constant>`?"""
    return ((word & MEDIA_WORD_MASK) == MEDIA_WORD_ADDIU
            and (word & 0xFFFF) in MEDIA_CONSTANTS)


def media_only_diff(blob_a, blob_b):
    """(ok, notes) -- do these differ ONLY by media-constant loads?

    Word-aligned whole-word replacements only. A difference that straddles
    two words, or is not four bytes, is not a `li` and is refused: that is
    the shape of the patch that was measured, and anything else is something
    else.
    """
    if len(blob_a) != len(blob_b):
        return False, ["different sizes"]
    notes, words = [], 0
    for off, xa, _xb in diff_runs(blob_a, blob_b):
        base = off & ~3
        end = (off + len(xa) + 3) & ~3
        for w in range(base, end, 4):
            wa = int.from_bytes(blob_a[w:w + 4], "little")
            wb = int.from_bytes(blob_b[w:w + 4], "little")
            if wa == wb:
                continue
            words += 1
            if not is_media_word(wa):
                return False, [
                    f"0x{w:06X} became 0x{wa:08X}, which is not a load of a "
                    f"CD/DVD constant -- this is not a media conversion"]
            notes.append(f"0x{w:06X} 0x{wb:08X} -> 0x{wa:08X} "
                         f"(li r{(wa >> 16) & 31}, {wa & 0xFFFF})")
            if words > MAX_MEDIA_WORDS:
                return False, [f"more than {MAX_MEDIA_WORDS} changed words -- "
                               f"too much to be a media conversion"]
    return True, notes


def manifest_path(given=None):
    if given:
        return given
    return os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data", "taz_disc_manifest.json")


def load_manifest(given=None):
    """The disc's file list. From disk in the repo, from the zip when shipped.

    THE SAME SHAPE `taz_elf.catcher_table` ALREADY USED, and it is copied
    deliberately rather than reinvented. The manifest lives in the WORLD's
    data directory, not the patcher's, so `_paths.resource` -- which asks
    `pkgutil.get_data` for a path relative to `worlds.tazwanted.patcher` --
    cannot reach it. The first attempt here passed `"../data/..."`, which
    `zipimport` answers with None, so the manifest silently did not exist
    inside the apworld and every converted image was refused with "there is
    no disc manifest in this build". It said so out loud, which is the only
    reason it took one log line to find.

    Repo first (that is where `check` and the CLI run), then the package by
    its real name, then by whatever name it was actually imported under --
    section 9.6b's sandbox loads it privately as `_taz_patcher`, and a
    lookup hardcoded to `worlds.tazwanted` finds nothing there.
    """
    import json as _json
    if given:
        if not os.path.exists(given):
            return None
        with open(given, encoding="utf-8") as f:
            return _json.load(f)
    from ._paths import DEV_ROOT
    if DEV_ROOT:
        p = os.path.join(DEV_ROOT, "worlds", "tazwanted", "data",
                         "taz_disc_manifest.json")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                return _json.load(f)
    import pkgutil
    from ._paths import PKG
    for pkg in ("worlds.tazwanted", PKG.rsplit(".", 1)[0]):
        try:
            raw = pkgutil.get_data(pkg, "data/taz_disc_manifest.json")
            if raw:
                return _json.loads(raw.decode("utf-8"))
        except Exception:                                     # noqa: BLE001
            continue
    p = manifest_path(None)
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return _json.load(f)
    return None


def disc_identity(path, manifest=None, progress=None):
    """Is this image the disc, by CONTENTS? ('exact'|<variant>|None, notes).

    Layout-blind on purpose -- see the essay above `MEDIA_CONSTANTS`. Files
    the manifest does not mention are IGNORED, which is what lets a
    3,000MiB `DUMMY.BIN` of ballast sit in an image without being hashed or
    objected to: it is not the game, nothing reads it, and it is not this
    function's business whether a disc has spare room on it.
    """
    doc = manifest if isinstance(manifest, dict) else load_manifest(manifest)
    if not doc:
        return None, ["there is no disc manifest in this build, so an image "
                      "can only be recognised by its whole-file hash"]
    want = doc.get("files") or {}
    variants = doc.get("variants") or []
    try:
        disc = open_disc(path)
    except ValueError as exc:
        return None, [str(exc)]
    try:
        got, _pvd = walk(disc)
    except Exception as exc:                                  # noqa: BLE001
        disc.close()
        return None, [f"the directory tree did not parse: {exc}"]
    rows = {n: (l, s) for n, l, s in got}
    notes, mismatched = [], {}
    missing = [n for n in want if n not in rows]
    if missing:
        disc.close()
        return None, [f"not on this image: {', '.join(sorted(missing)[:6])}"]
    for i, (name, meta) in enumerate(sorted(want.items())):
        lba, size = rows[name]
        if size != meta["size"]:
            disc.close()
            return None, [f"{name} is {size:,} bytes here and {meta['size']:,} "
                          f"on the disc, so this is not the same file"]
        h = hash_on_disc(disc, lba, size)
        if h != meta["sha256"]:
            mismatched[name] = h
        if progress:
            progress(i + 1, len(want))
    disc.close()
    if not mismatched:
        return "exact", ["every file on this image is the file the disc has"]
    # ...and if they do not all match, do they match a MEASURED variant?
    for var in variants:
        vf = var.get("files") or {}
        if all(vf.get(n) == h for n, h in mismatched.items()) and \
                all(n in mismatched for n in vf):
            return var.get("name", "a known variant"), [
                f"{len(mismatched)} file(s) differ from the pressed disc and "
                f"every one of them is what {var.get('name')!r} makes of it",
                *(f"    {n}" for n in sorted(mismatched))]
    notes.append(f"{len(mismatched)} file(s) are not what the disc has and "
                 f"match no measured variant:")
    notes += [f"    {n}  {h[:16]}..." for n, h in sorted(mismatched.items())]
    return None, notes


def cmd_variant(args):
    """MEASURE a converted image and, if it is only a media patch, allow it.

    The same shape as `ELEPHANT_ROOMS`: nothing is allowed because it seemed
    likely, only because it was measured. A candidate has to pass three
    gates before it earns a row -- every game file identical, every changed
    file the same SIZE, and every changed WORD a load of a CD/DVD constant --
    and the row that comes out is a list of hashes, so what is accepted
    afterwards is those exact bytes and not the argument that produced them.
    """
    import json as _json
    a_path = find_iso(getattr(args, "iso", None))
    b_path = args.against or DEFAULTS[0]
    if not os.path.exists(b_path):
        sys.exit(f"  no known-good image at {b_path} -- pass --against PATH")
    mp = manifest_path(args.manifest)
    if not os.path.exists(mp):
        sys.exit(f"  no manifest at {mp} -- run `taz_iso.py manifest` first")
    with open(mp, encoding="utf-8") as f:
        doc = _json.load(f)

    A, B = open_disc(a_path), open_disc(b_path)
    ga, _ = walk(A)
    gb, _ = walk(B)
    ra = {n: (l, s) for n, l, s in ga}
    rb = {n: (l, s) for n, l, s in gb}
    print(f"\n  measuring {os.path.basename(a_path)}\n")

    changed, bad = {}, []
    for name, meta in sorted((doc.get("files") or {}).items()):
        if name not in ra:
            bad.append(f"{name} is not on the image at all")
            continue
        la, sa = ra[name]
        if sa != meta["size"]:
            bad.append(f"{name} is a different SIZE ({sa:,} vs "
                       f"{meta['size']:,}) -- not a media patch")
            continue
        h = hash_on_disc(A, la, sa)
        if h == meta["sha256"]:
            print(f"    {name:<22} identical")
            continue
        lb, sb = rb[name]
        blob_a = b"".join(stream_file(A, la, sa))
        blob_b = b"".join(stream_file(B, lb, sb))
        ok, notes = media_only_diff(blob_a, blob_b)
        if not ok:
            bad.append(f"{name}: {notes[0]}")
            print(f"    {name:<22} CHANGED -- and not a media patch")
            continue
        print(f"    {name:<22} media patch, {len(notes)} word(s)")
        for n in notes:
            print(f"        {n}")
        changed[name] = h
    A.close()
    B.close()

    if bad:
        print("\n  REFUSED -- this is not only a media conversion:")
        for b in bad:
            print(f"    {b}")
        print()
        return 1
    if not changed:
        print("\n  nothing differs; this image already matches the disc.\n")
        return 0
    name = args.name or "CD-to-DVD conversion"
    doc.setdefault("variants", [])
    doc["variants"] = [v for v in doc["variants"] if v.get("name") != name]
    doc["variants"].append({"name": name, "files": changed})
    with open(mp, "w", encoding="utf-8") as f:
        _json.dump(doc, f, indent=2, sort_keys=True)
        f.write("\n")
    print(f"\n  ALLOWED. Wrote variant {name!r} with "
          f"{len(changed)} file(s) into\n  {mp}\n")
    return 0


def cmd_manifest(args):
    """The disc's identity as a file list, written out.

    This is what makes a re-mastered image checkable: the arrangement is
    gone, the contents are not. Generated from the ONE .bin this project was
    measured against, so it describes the same disc every other constant
    here describes.
    """
    import hashlib
    import json as _json
    src = find_iso(getattr(args, "iso", None))
    if os.path.getsize(src) % RAW:
        sys.exit("  the manifest is taken from the RAW .bin")
    disc = Disc(src)
    whole = hashlib.sha256()
    with open(src, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            whole.update(chunk)
    got, _pvd = walk(disc)
    rows = {}
    print(f"\n  {os.path.basename(src)}  {len(got)} file(s)\n")
    for name, lba, size in sorted(got):
        h = hash_on_disc(disc, lba, size)
        rows[name] = {"size": size, "sha256": h}
        print(f"    {name:<22}{size:>13,}  {h[:16]}...")
    disc.close()
    out = args.out or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data", "taz_disc_manifest.json")
    doc = {"disc": "Taz - Wanted (USA) (En,Fr,De,Es,It)",
           "raw_sha256": whole.hexdigest(),
           "raw_bytes": os.path.getsize(src),
           "sectors": disc.sectors,
           "files": rows}
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        _json.dump(doc, f, indent=2, sort_keys=True)
        f.write("\n")
    print(f"\n  wrote {out}")
    print(f"  {len(rows)} files, raw sha256 {whole.hexdigest()}\n")
    return 0


def cmd_compare(args):
    """Is this image the same GAME as the disc, file by file?

    SESSION 27. A 3.8GB image turned out to be Taz - Wanted converted from CD
    to DVD: a 3,000MiB `DUMMY.BIN` of ballast, every file relocated, and
    SLUS_202.36 the same 4,002,736 bytes with a different sha256. "Same game,
    different disc" is a state the whole-image hash cannot express, and
    guessing which files survived a re-master is exactly the inference that
    has now been wrong twice in one session.

    So: walk both filesystems, hash every file in both, and for anything that
    is the same SIZE and different BYTES, print the differing runs with the
    address the disassembly would call them. That last part is the whole
    point -- a conversion that only patches the disc-type check is a
    different proposition from one that touches the code this project
    measured, and the bytes say which.
    """
    a_path = find_iso(getattr(args, "iso", None))
    b_path = args.against or DEFAULTS[0]
    if not os.path.exists(b_path):
        sys.exit(f"  no known-good image at {b_path}\n  pass --against PATH")
    A, B = open_disc(a_path), open_disc(b_path)
    print(f"\n  A  {os.path.basename(a_path)}"
          f"   ({type(A).__name__}, {A.sectors:,} sectors)")
    print(f"  B  {os.path.basename(b_path)}"
          f"   ({type(B).__name__}, {B.sectors:,} sectors)\n")

    ga, _ = walk(A)
    gb, _ = walk(B)
    ra = {n: (l, s) for n, l, s in ga}
    rb = {n: (l, s) for n, l, s in gb}

    same, resized, changed, only_a, only_b = [], [], [], [], []
    print(f"  {'file':<22}{'A size':>15}{'B size':>15}   verdict")
    for name in sorted(set(ra) | set(rb)):
        if name not in rb:
            only_a.append(name)
            print(f"  {name:<22}{ra[name][1]:>15,}{'-':>15}   only on A")
            continue
        if name not in ra:
            only_b.append(name)
            print(f"  {name:<22}{'-':>15}{rb[name][1]:>15,}   only on B")
            continue
        (la, sa), (lb, sb) = ra[name], rb[name]
        if sa != sb:
            resized.append(name)
            print(f"  {name:<22}{sa:>15,}{sb:>15,}   DIFFERENT SIZE")
            continue
        ha = hash_on_disc(A, la, sa)
        hb = hash_on_disc(B, lb, sb)
        if ha == hb:
            same.append(name)
            print(f"  {name:<22}{sa:>15,}{sb:>15,}   identical")
        else:
            changed.append(name)
            print(f"  {name:<22}{sa:>15,}{sb:>15,}   SAME SIZE, DIFFERENT BYTES")

    print(f"\n  {len(same)} identical, {len(changed)} changed in place, "
          f"{len(resized)} resized, {len(only_a)} only on A, "
          f"{len(only_b)} only on B")

    # ---- and for anything that changed in place, WHAT changed
    for name in changed:
        (la, sa), (lb, _sb) = ra[name], rb[name]
        blob_a = b"".join(stream_file(A, la, sa))
        blob_b = b"".join(stream_file(B, lb, sa))
        runs = diff_runs(blob_a, blob_b)
        nbytes = sum(len(x) for _o, x, _y in runs)
        print(f"\n  {name}: {nbytes:,} byte(s) differ in {len(runs)} run(s) "
              f"of {sa:,}  ({nbytes / sa * 100:.4f}%)")
        is_elf = name.upper().startswith(BOOT_ELF)
        for off, xa, xb in runs[:args.bytes]:
            where = f"file 0x{off:06X}"
            if is_elf and off >= ELF_FILEOFF:
                va = off - ELF_FILEOFF + ELF_VADDR
                where += f"  vaddr 0x{va:08X}"
                if TRAMP_BASE <= va < TRAMP_END:
                    where += "  *** INSIDE OUR TRAMPOLINE ARENA"
            print(f"    {where}  {len(xa)} byte(s)")
            print(f"      B {xb[:24].hex(' ')}{' ...' if len(xb) > 24 else ''}")
            print(f"      A {xa[:24].hex(' ')}{' ...' if len(xa) > 24 else ''}")
        if len(runs) > args.bytes:
            print(f"    ... and {len(runs) - args.bytes} more run(s)")
    A.close()
    B.close()
    print()
    return 0


def cmd_identify(args):
    """What IS this image? Facts first, verdict last.

    SESSION 27, and it exists because of a wrong call. A 3.8GB file was
    refused, and the refusal said "an ISO of a different disc" -- which was an
    INFERENCE from a sector count, dressed as a finding. Caleb: *"That is a
    real iso though, it runs the game, so something is wrong."* He had run it.
    The size mismatch was a fact; "a different disc" was not.

    So this reads the image instead of measuring it from outside: the volume
    descriptor, the filesystem, SYSTEM.CNF's boot line, and the sha256 of the
    boot ELF. A disc can be the same GAME and a different DISC -- a CD
    re-mastered onto DVD is exactly that -- and only the contents can tell
    those apart.
    """
    import hashlib
    src = find_iso(getattr(args, "iso", None))
    size = os.path.getsize(src)
    print(f"\n  {os.path.basename(src)}\n  {size:,} bytes")
    for stride, what in ((RAW, "raw MODE2/2352"), (USER, "2048-byte ISO")):
        if size % stride == 0:
            print(f"    = {size // stride:,} sectors as a {what}")
        else:
            print(f"    not a whole number of {stride}-byte sectors "
                  f"({size % stride} over)")
    try:
        disc = open_disc(src)
    except ValueError as exc:
        print(f"\n  {exc}\n")
        return 1
    print(f"  reading it as: {type(disc).__name__}"
          f"  ({disc.sectors:,} sectors)\n")

    # ---- the volume descriptor
    try:
        pvd = disc.sector(PVD_LBA)
    except Exception as exc:                                  # noqa: BLE001
        print(f"  no sector 16 to read: {exc}\n")
        disc.close()
        return 1
    if pvd[1:6] != b"CD001":
        print("  sector 16 is not an ISO9660 volume descriptor, so this is "
              "not a filesystem this can read at all.\n")
        disc.close()
        return 1
    vol_id = pvd[40:72].decode("latin-1").strip()
    vol_sectors = _u32le(pvd, 80)
    block = int.from_bytes(pvd[128:130], "little") or USER
    print(f"  volume id          {vol_id!r}")
    print(f"  volume space size  {vol_sectors:,} sectors "
          f"x {block} = {vol_sectors * block:,} bytes")
    if vol_sectors and vol_sectors * block != size:
        print(f"  ...which is NOT the file's size. "
              f"{size - vol_sectors * block:+,} bytes beyond the volume "
              f"-- padding, a second track, or a longer disc.")
    print(f"  this project's disc {DISC_SECTORS:,} sectors\n")

    # ---- the filesystem
    try:
        got, _pvd = walk(disc)
    except Exception as exc:                                  # noqa: BLE001
        print(f"  the directory tree did not parse: {exc}\n")
        disc.close()
        return 1
    print(f"  {len(got)} file(s) in the root tree:")
    for name, lba, fsize in sorted(got)[:24]:
        print(f"    {name:<20} lba {lba:>9,}  {fsize:>13,} bytes")
    if len(got) > 24:
        print(f"    ... and {len(got) - 24} more")

    # ---- SYSTEM.CNF names the game, out of the disc's own mouth
    cnf = [r for r in got if r[0].upper().startswith("SYSTEM.CNF")]
    if cnf:
        _n, lba, fsize = cnf[0]
        print("\n  SYSTEM.CNF:")
        for line in disc.read(lba, fsize).decode("latin-1").splitlines():
            if line.strip():
                print(f"    {line.strip()}")

    # ---- and the boot ELF, which is the game rather than the disc
    elf = [r for r in got if r[0].upper().startswith(BOOT_ELF)]
    verdict = []
    if not elf:
        print(f"\n  {BOOT_ELF} is NOT on this image, so whatever it is, it "
              f"is not Taz - Wanted (USA).")
        verdict.append("not this game")
    else:
        _n, lba, fsize = elf[0]
        blob = disc.read(lba, fsize)
        h = hashlib.sha256(blob).hexdigest()
        print(f"\n  {BOOT_ELF}  lba {lba:,}  {fsize:,} bytes")
        print(f"    sha256 {h}")
        print(f"    wanted {BOOT_ELF_SHA256}")
        if h == BOOT_ELF_SHA256:
            print("    -> THE SAME GAME BUILD. Every address this project "
                  "measured lives in this executable.")
            verdict.append("same game build")
        else:
            print("    -> a DIFFERENT executable: another revision, region, "
                  "or an already-patched copy.")
            verdict.append("different game build")

    # ---- is the DISC the one we measured, in either form?
    print()
    if size < DISC_SECTORS * USER:
        print(f"  {size:,} bytes is smaller than this disc's ISO "
              f"({DISC_SECTORS * USER:,}), so it cannot contain it whole.")
        disc.close()
        print(f"\n  VERDICT: {'; '.join(verdict) or 'unrecognised'}\n")
        return 0
    lead = DISC_SECTORS * USER
    h = hashlib.sha256()
    with open(src, "rb") as f:
        left = lead
        while left:
            chunk = f.read(min(1 << 22, left))
            if not chunk:
                break
            h.update(chunk)
            left -= len(chunk)
    led = h.hexdigest()
    print(f"  first {lead:,} bytes sha256 {led}")
    if led == DISC_ISO_SHA256:
        print("    -> and that IS this disc's ISO. The game data is here, "
              "in the right order, with something appended.")
        verdict.append("this disc, with a tail")
    else:
        print("    -> not this disc's ISO, so the sectors are not merely "
              "this disc with something added on the end.")

    disc.close()
    print(f"\n  VERDICT: {'; '.join(verdict) or 'unrecognised'}\n")
    return 0


def cmd_isohash(args):
    """The ISO form of the measured disc, as a sha256 and a size.

    Session 27. A player's dump was refused because it was a 2048-byte ISO --
    the right game through a conversion tool. The patcher can read those (see
    `IsoDisc`), but only if it can tell THE disc's ISO from any other, and
    that hash cannot be guessed or looked up: it has to be derived from the
    one .bin this project has ever been measured against. So this reads the
    raw disc, reduces every sector to its 2048 user bytes and prints the
    result, ready to paste into `patcher/__init__.py`.

    It also RE-PROVES the premise on the way past. An ISO is only lossless
    if every sector is Form 1, so the census is taken here rather than
    assumed -- one Form 2 sector and the whole idea is unsound, and this
    would be the place that noticed.
    """
    src = find_iso(args.iso)
    size = os.path.getsize(src)
    print(f"\n  {os.path.basename(src)}   {size:,} bytes")
    if size % RAW:
        sys.exit(f"  that is not a raw MODE2/2352 image -- this verb turns "
                 f"the RAW disc into its ISO, so it needs the .bin.")

    disc = Disc(src)
    print(f"  {disc.sectors:,} sectors -- checking every one is Form 1, "
          f"because an ISO of a Form 2 sector loses 276 bytes\n")
    forms = {}
    with open(src, "rb") as fh:
        for lba in range(disc.sectors):
            fh.seek(lba * RAW)
            head = fh.read(24)
            mode = head[15]
            form = None if mode != 2 else (2 if head[18] & SUBMODE_FORM2 else 1)
            forms[(mode, form)] = forms.get((mode, form), 0) + 1
            if lba % 40000 == 0:
                print(f"    census {lba:>9,} / {disc.sectors:,}", flush=True)
    disc.close()
    for (m, f), c in sorted(forms.items(), key=lambda t: -t[1]):
        print(f"    mode {m}"
              + ("" if f is None else f" form {f}")
              + f": {c:,}")
    if set(forms) != {(2, 1)}:
        sys.exit("\n  *** NOT every sector is Mode 2 Form 1. An ISO of this "
                 "disc would DISCARD 276 bytes of every Form 2 sector, so it "
                 "is not a lossless view and must not be accepted. Refusing "
                 "to print a hash that would bless it.\n")
    print("    -> all Form 1, so the ISO is lossless for this disc\n")

    def prog(lba, total):
        print(f"    reducing {lba:>9,} / {total:,}", flush=True)

    h = iso_of(src, args.out, progress=prog)
    print(f"\n  raw   {size:,} bytes   sha256 {sha256_of(src)}")
    print(f"  iso   {disc_sectors(src) * USER:,} bytes   sha256 {h}")
    if args.out:
        print(f"  written: {args.out}")
    print(f"\n  Paste into worlds/tazwanted/patcher/__init__.py:\n"
          f"\n    VANILLA_ISO_SHA256 = \"{h}\"\n")

    # AND IF THERE IS AN ACTUAL ISO TO HAND, answer the question the constant
    # exists to answer, now, on a real file rather than on a derivation. This
    # is the whole theory meeting evidence: a conversion tool nobody here
    # wrote, run by somebody else, has to land on the same bytes this
    # computes from the .bin. If it does not, the reader is unsound for real
    # files however well it does on synthetic ones.
    if getattr(args, "compare", None):
        c = args.compare
        if not os.path.exists(c):
            print(f"  --compare: {c} is not there\n")
            return 1
        csize = os.path.getsize(c)
        print(f"  comparing {os.path.basename(c)}   {csize:,} bytes")
        if csize != disc_sectors(src) * USER:
            print(f"  *** it is {csize:,} bytes and this disc's ISO is "
                  f"{disc_sectors(src) * USER:,}, so it is not a 2048 image "
                  f"of THIS disc whatever it hashes to.\n")
            return 1
        ch = sha256_of(c)
        print(f"  sha256    {ch}")
        if ch == h:
            print("\n  *** IT MATCHES. That file is this disc, as an ISO -- "
                  "so a conversion nobody here wrote lands on exactly the "
                  "bytes this derives from the .bin, and the reader is "
                  "sound for real files and not merely synthetic ones.\n")
            return 0
        print("\n  *** IT DOES NOT MATCH. Same size, different contents: "
              "either it is an ISO of a different revision or region, or it "
              "was made from something other than this .bin.\n")
        return 1
    return 0


def sha256_of(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def disc_sectors(path):
    return os.path.getsize(path) // RAW


def cmd_check(args):
    print("\n  the medium\n")
    img, files, placed = make_synthetic()
    disc = Bytes(img)
    check("a synthetic MODE2/2352 image parses at all",
          disc.sectors == len(img) // RAW,
          f"{disc.sectors} sectors")
    check("the sync pattern is where MODE2/2352 says", disc.sync_ok())
    got, pvd = walk(disc)
    check("the PVD at logical sector 16 is found", pvd[1:6] == b"CD001")
    check("both planted files are listed",
          sorted(n for n, _, _ in got) == sorted(files),
          str(sorted(n for n, _, _ in got)))
    ok = True
    for nm, lba, size in got:
        want = files[nm]
        ok = ok and disc.read(lba, size) == want and size == len(want)
    check("every planted file reads back byte-identically, including the "
          "one that spans two sectors", ok)

    print("\n  the sector, byte for byte -- can we WRITE one?\n")
    import random as _rnd
    rng = _rnd.Random(0x7A2)
    payload = bytes(rng.randrange(256) for _ in range(2048))
    base = bytearray(RAW)
    base[0:12] = SYNC
    base[15] = 2
    base[16:20] = base[20:24] = bytes((0, 0, 0x08, 0))
    base[24:24 + 2048] = payload
    sealed = sector_seal(bytes(base), lba=150)

    # The independent statement: RSPC's parity EQUATIONS, not our accumulator.
    pbad = rspc_syndromes(sealed, P_PARITY)
    qbad = rspc_syndromes(sealed, Q_PARITY)
    check("every P codeword satisfies both RSPC parity equations",
          not pbad, f"{len(pbad)} of {P_PARITY[0]} fail")
    check("every Q codeword satisfies both RSPC parity equations",
          not qbad, f"{len(qbad)} of {Q_PARITY[0]} fail")
    check("a sealed sector reads back as sealed", sector_sealed(sealed)[0])

    # MUTATION. A checker that cannot fail is not a checker.
    caught = 0
    for off in (24, 1000, 2071, 0x818, 0x81C, 0x8C8, 0x8FF):
        m = bytearray(sealed)
        m[off] ^= 0x5A
        if not sector_sealed(bytes(m))[0]:
            caught += 1
    check("flipping ONE byte of the data, the EDC, the P or the Q is caught",
          caught == 7, f"{caught}/7")

    # The strong one: locate an injected error from the syndromes ALONE. A
    # self-consistent but WRONG generator cannot do this.
    located = 0
    for _ in range(24):
        pos = rng.randrange(24, 24 + 2048)
        delta = rng.randrange(1, 256)
        m = bytearray(sealed)
        m[pos] ^= delta
        if rspc_locate(bytes(m), P_PARITY) == (pos, delta):
            located += 1
    check("a single flipped byte is LOCATED and VALUED from the P syndromes "
          "alone", located == 24, f"{located}/24 -- this is what says the "
          f"parity is really RS(26,24) over GF(256) and not merely "
          f"self-consistent")

    # The finding that decides how expensive relocation is.
    moved = sector_seal(bytes(base), lba=99999)
    diff = [i for i in range(RAW) if sealed[i] != moved[i]]
    check("MOVING a Form 1 sector rewrites the 3 address bytes and NOTHING "
          "else -- so relocation does not re-encode",
          diff == [12, 13, 14], f"differs at {diff[:8]}"
          + (" ..." if len(diff) > 8 else ""))

    # Form 2 has no ECC and a different EDC extent; refusing to notice would
    # corrupt every audio/video sector on the disc.
    f2 = bytearray(base)
    f2[18] = f2[22] = SUBMODE_FORM2
    f2s = sector_seal(bytes(f2))
    check("a Form 2 sector is sealed by its own rules, not Form 1's",
          sector_form(f2s) == (2, 2) and sector_sealed(f2s)[0]
          and f2s[0x81C:0x92C] == bytes(f2[0x81C:0x92C])
          and _u32le(f2s, 0x92C) == edc(f2s[0x10:0x92C]),
          "EDC at 0x92C over 2332 bytes; 0x81C..0x92C left alone, no P/Q")
    check("...and its EDC is NOT the one Form 1 would have written",
          _u32le(f2s, 0x92C) != edc(f2s[0x10:0x818]),
          "a Form 2 sector sealed as Form 1 would put 2324 bytes of video "
          "outside the checksum")

    print("\n  every verb can actually be run\n")
    # `archive` crashed on Caleb's machine with AttributeError: 'Namespace'
    # object has no attribute 'out' -- the function read `args.out` and its
    # subparser never declared it. Nothing offline caught that, because
    # nothing offline BUILT the parser. This does: for every verb, the set of
    # `args.X` the function reads must be a subset of what its subparser plus
    # the top-level options declare. It is a cheap check and it fails loudly
    # at the only moment that is cheap to fix.
    # Read the AST, not the text. The first draft used a regex over
    # `inspect.getsource`, and it reported `check` as missing `out` because
    # the COMMENT above says `args.out`. A checker that reads its own prose
    # as code is exactly the sort of thing this file is supposed to catch.
    import ast as _ast
    import inspect as _insp
    import textwrap as _tw
    _ap = _build_parser()
    _subs = [a for a in _ap._actions
             if isinstance(a, argparse._SubParsersAction)][0]
    _top = {a.dest for a in _ap._actions} - {"help"}
    _bad = []
    for _verb, _sp in _subs.choices.items():
        _fn = _sp.get_default("fn")
        if _fn is None:
            _bad.append((_verb, "no fn"))
            continue
        _have = _top | {a.dest for a in _sp._actions} - {"help"}
        _tree = _ast.parse(_tw.dedent(_insp.getsource(_fn)))
        _want = {n.attr for n in _ast.walk(_tree)
                 if isinstance(n, _ast.Attribute)
                 and isinstance(n.value, _ast.Name) and n.value.id == "args"}
        _miss = sorted(_want - _have - {"fn"})
        if _miss:
            _bad.append((_verb, ", ".join(_miss)))
    check(f"all {len(_subs.choices)} verbs declare every option their own "
          f"code reads", not _bad,
          "; ".join(f"{v} is missing {m}" for v, m in _bad) or
          " ".join(sorted(_subs.choices)))

    print("\n  the reader refuses what it cannot read\n")
    try:
        Bytes(img[:-1])
        check("a truncated image is rejected", False, "it was accepted")
    except ValueError:
        check("a truncated image is rejected, not silently misread", True)
    try:
        # a 2048-byte-per-sector image must NOT parse as MODE2/2352
        flat = b"".join(img[i * RAW + DATA_OFF:i * RAW + DATA_OFF + USER]
                        for i in range(disc.sectors))
        pad = flat + bytes((-len(flat)) % RAW)
        walk(Bytes(pad))
        check("a 2048-byte ISO is NOT mistaken for MODE2/2352", False,
              "it parsed, which means the check is not discriminating")
    except Exception:
        check("a 2048-byte ISO is NOT mistaken for MODE2/2352", True,
              "wrong sector size fails loudly instead of reading garbage")

    print("\n  the name hash, without a 32MB RAM dump\n")
    gen = crc_table()
    check("TAG_KEY is crc('tagtable.pak.sys') under the GENERATED table -- a "
          "constant measured sessions ago from a different direction",
          name_crc("tagtable.pak.sys", gen) == TAG_KEY,
          f"0x{name_crc('tagtable.pak.sys', gen):08X}")
    check("it is a table and not an accident: 256 distinct words, tbl[0] is "
          "zero, tbl[1] is the polynomial",
          len(set(gen)) == 256 and gen[0] == 0 and gen[1] == CRC_POLY,
          f"poly 0x{CRC_POLY:08X}")
    _dump_tbl = game_table(args.dump if hasattr(args, "dump") else None)[1]
    if _dump_tbl is None:
        print("    ..  no ee_dump.bin, so the generated table was NOT compared")
        print("        against the game's own copy. NOT a pass -- but the")
        print("        TAG_KEY check above did run, and it needs no dump.")
    else:
        check("...and it is word for word the table at 0x0047C880 in the "
              "game's own memory", gen == _dump_tbl,
              f"{sum(1 for a, b in zip(gen, _dump_tbl) if a == b)}/256 words")
        # MUTATION: one wrong word in a 256-word table changes the hash of
        # almost nothing, which is exactly why this is compared word for word
        # rather than by hashing one string through it.
        bent = list(gen)
        bent[0x5A] ^= 1
        check("MUTATION: one flipped bit in one word of the table is caught "
              "by the word-for-word comparison and NOT by hashing one name",
              bent != _dump_tbl
              and name_crc("tagtable.pak.sys", bent) == TAG_KEY,
              "'tagtable.pak.sys' never indexes 0x5A, so it still hashes right")

    print("\n  the package format -- can we WRITE one?\n")
    kp = os.path.join(HERE, "keeper.ps2")
    _, tbl = game_table(args.dump if hasattr(args, "dump") else None)
    if not os.path.exists(kp) or tbl is None:
        print("    ..  needs keeper.ps2 (taz_iso.py extract keeper.ps2) and")
        print("        ee_dump.bin. Skipped, which is NOT a pass.")
    else:
        orig = open(kp, "rb").read()
        again = rebuild(orig, tbl)
        check("a real package parses in its on-disc form",
              pak_dir(orig) < len(orig) and pak_pool(orig) < len(orig),
              f"dir 0x{pak_dir(orig):X}, pool 0x{pak_pool(orig):X}")
        check("taking keeper.ps2 apart and rebuilding it gives the SAME "
              "LENGTH", len(again) == len(orig), f"{len(again)} vs {len(orig)}")
        if len(again) == len(orig):
            bad = [i for i in range(len(orig)) if orig[i] != again[i]]
            check("...and is BYTE-IDENTICAL, which is the only proof that the "
                  "format is understood", not bad,
                  f"{len(bad)} bytes differ, first at 0x{bad[0]:X}" if bad else "")
        a, b = pak_entries(orig), pak_entries(again)
        check("the rebuild's directory matches entry for entry",
              sorted((k, sz, nm) for k, sz, _, nm in a)
              == sorted((k, sz, nm) for k, sz, _, nm in b),
              f"{len(a)} vs {len(b)} entries")

    zs = os.path.join(HERE, "zoohubsound_uk.ps2")
    if os.path.exists(zs) and tbl is not None:
        orig = open(zs, "rb").read()
        again = rebuild(orig, tbl)
        check("a SOUND package rebuilds byte-identically too -- a third tag "
              "block shape, 61 entries, 751KB",
              again == orig, f"{len(orig):,} bytes, tag block "
              f"{orig[pak_pool(orig):pak_pool(orig) + 4].decode('latin-1')!r}")
        check("...and .wav now derives its own type, which is what building "
              "the reindeer's bank from scratch needs",
              asset_tag(b"reindeerbells.wav") == TAG_SAMP
              and tag_block([b"reindeerbells.wav"]) == TAG_SAMP)
    else:
        print("    ..  no zoohubsound_uk.ps2 here, so the SAMP round-trip did")
        print("        not run. Get it with: taz_iso.py extract "
              "zoohubsound_uk.ps2")

    print("\n  the real disc, if it is here\n")
    p = None
    for c in DEFAULTS:
        if os.path.exists(c):
            p = c
            break
    if p is None:
        print("    ..  not on this machine, so the rest of `check` did not run.")
        print("        That is expected in the sandbox. Run it where the .bin is.")
    else:
        real = Disc(p)
        check(f"{os.path.basename(p)} is a whole number of sectors",
              True, f"{real.sectors} sectors, {real.size} bytes")
        check("its sync pattern matches MODE2/2352", real.sync_ok())
        f, pvd = walk(real)
        check("its ISO9660 root directory lists files", len(f) > 0,
              f"{len(f)} files")
        real.close()

    print(f"\n  {'all checks passed' if not _fails else str(_fails) + ' FAILED'}\n")
    return 1 if _fails else 0


def cmd_list(args):
    disc = Disc(find_iso(args.iso))
    files, pvd = walk(disc)
    print(f"\n  {os.path.basename(disc.path)}   {disc.sectors} sectors "
          f"({disc.size} bytes, MODE2/2352)")
    print(f"  volume {pvd[40:72].decode('latin-1').strip()!r}   "
          f"{len(files)} files\n")
    print("    %-34s %10s %9s" % ("path", "bytes", "lba"))
    for nm, lba, sz in sorted(files, key=lambda t: t[0].lower()):
        if args.only and args.only.lower() not in nm.lower():
            continue
        print("    %-34s %10d %9d" % (nm, sz, lba))
    print()
    disc.close()
    return 0


def cmd_layout(args):
    """Question 2 of TAZ_ISO_PATCHER.md, measured rather than assumed.

    Everything in section 7 is scoped by this, so it answers the whole
    question in one pass and writes the answer down:

      * is TAZ.PS2 the last file, and what sits after it
      * every gap BETWEEN files, which is where a package can grow without
        moving anything
      * the tail: last file -> the volume's declared size -> the image's end
      * the CD boundary: 333,000 sectors is a 74-minute disc, 360,000 an
        80-minute one. Past those it stops being burnable, whatever PCSX2
        will mount
      * and, because it costs one more pass over sectors already in cache,
        whether `sector_seal` REPRODUCES the pressed bytes. That is the one
        thing `check` cannot prove offline: the syndrome tests there say the
        parity is a valid RS code, but a wrong convention -- P and Q swapped,
        the Mode 2 header not zeroed -- is self-consistent and would pass
        every one of them. Only the real disc settles it.
    """
    disc = Disc(find_iso(args.iso))
    files, pvd = walk(disc)
    vol = pvd[40:72].decode("latin-1").strip()
    vol_sectors = _u32le(pvd, 80)
    block = struct.unpack_from("<H", pvd, 128)[0]

    print(f"\n  {os.path.basename(disc.path)}")
    print(f"    {disc.size:,} bytes / {RAW} = {disc.sectors:,} sectors, "
          f"MODE2/2352")
    print(f"    volume {vol!r}   declares {vol_sectors:,} sectors of "
          f"{block}-byte blocks")
    if vol_sectors != disc.sectors:
        print(f"    ** the image is {disc.sectors - vol_sectors:+,} sectors "
              f"against what the volume declares")

    rows = sorted(((l, s, n) for n, l, s in files))
    print(f"\n  {len(files)} ISO9660 files, in LBA order\n")
    print("    %-24s %11s %10s %10s %10s" %
          ("path", "bytes", "lba", "sectors", "end"))
    prev_end, gaps = None, []
    for lba, sz, nm in rows:
        nsec = (sz + USER - 1) // USER
        if prev_end is not None and lba > prev_end:
            gaps.append((prev_end, lba - prev_end))
            print("    %-24s %11s %10d %10d %10s" %
                  ("  (gap)", "", prev_end, lba - prev_end, lba))
        print("    %-24s %11d %10d %10d %10d" % (nm, sz, lba, nsec,
                                                 lba + nsec))
        prev_end = max(prev_end or 0, lba + nsec)
    data_end = prev_end or 0

    arc = [r for r in rows if r[2].split("/")[-1].upper() == "TAZ.PS2"]
    after = [r for r in rows if arc and r[0] > arc[0][0]]
    print()
    if not arc:
        print("    TAZ.PS2 is NOT on this disc -- wrong game?")
    elif not after:
        print(f"    TAZ.PS2 IS the last file. Growing it only has to push "
              f"into the tail.")
    else:
        moved = sum((s + USER - 1) // USER for _l, s, _n in after)
        print(f"    TAZ.PS2 is NOT the last file. {len(after)} file(s) sit "
              f"after it, {moved:,} sectors "
              f"({moved * USER / 1048576:.0f}MB), and growing TAZ.PS2 "
              f"relocates all of them:")
        for l, s, n in after:
            print(f"        {n:<24} {s:>12,} bytes at lba {l:,}")

    tail = disc.sectors - data_end
    print(f"\n  free space\n")
    print(f"    between files      {sum(g for _a, g in gaps):,} sectors in "
          f"{len(gaps)} gap(s)")
    for at, g in sorted(gaps, key=lambda t: -t[1])[:6]:
        print(f"        {g:>10,} sectors at lba {at:,} "
              f"({g * USER / 1048576:.1f}MB)")
    print(f"    after the last file {tail:,} sectors "
          f"({tail * USER / 1048576:.1f}MB of user data)")
    for name, limit in (("74-minute CD", 333000), ("80-minute CD", 360000)):
        room = limit - disc.sectors
        print(f"    to a {name:<13} {room:+,} sectors "
              f"({room * USER / 1048576:+.0f}MB)")

    # ---- one linear pass: what is actually IN every sector
    print(f"\n  scanning all {disc.sectors:,} sectors ...", flush=True)
    # Blankness is measured over the form's OWN user extent. Testing every
    # sector over Form 1's 2048 bytes would call a Form 2 sector blank whose
    # only content sits in the 276 bytes past where Form 1 stops, and those
    # are exactly the sectors a naive patcher would then overwrite.
    zero1, zero2 = bytes(USER), bytes(2324)
    forms, blank, run, best = {}, 0, 0, (0, 0)
    disc.fh.seek(0)
    lba = 0
    CH = 512
    while lba < disc.sectors:
        chunk = disc.fh.read(RAW * CH)
        if not chunk:
            break
        for k in range(0, len(chunk), RAW):
            raw = chunk[k:k + RAW]
            kind = sector_form(raw)
            forms[kind] = forms.get(kind, 0) + 1
            if kind[1] == 2:
                empty = raw[DATA_OFF:DATA_OFF + 2324] == zero2
            else:
                empty = raw[DATA_OFF:DATA_OFF + USER] == zero1
            if empty:
                blank += 1
                run += 1
                if run > best[1]:
                    best = (lba - run + 1, run)
            else:
                run = 0
            lba += 1
    print(f"    sector kinds       " + ", ".join(
        f"mode {m}{'' if f is None else ' form %d' % f}: {c:,}"
        for (m, f), c in sorted(forms.items(), key=lambda t: -t[1])))
    print(f"    blank user data    {blank:,} sectors "
          f"({blank * USER / 1048576:.0f}MB)")
    print(f"    longest blank run  {best[1]:,} sectors from lba {best[0]:,}")

    # ---- does our writer reproduce the pressed bytes?
    want = args.sample
    picks = sorted({0, 15, 16, 17, PVD_LBA + 1, disc.sectors - 1}
                   | {r[0] + d for r in rows for d in (0, 1, 2)}
                   | {r[0] + (r[1] + USER - 1) // USER - 1 for r in rows}
                   | {data_end + d for d in (0, 1, 2) if data_end + d < disc.sectors}
                   | {i * max(1, disc.sectors // max(1, want - 64))
                      for i in range(max(1, want - 64))})
    picks = [p for p in picks if 0 <= p < disc.sectors][:want]
    print(f"\n  sealing {len(picks):,} real sectors and comparing with what "
          f"is pressed ...", flush=True)
    same = diff = skipped = 0
    examples = []
    for p in picks:
        disc.fh.seek(p * RAW)
        raw = disc.fh.read(RAW)
        if raw[:12] != SYNC:
            skipped += 1
            continue
        try:
            got = sector_seal(raw, lba=p)
        except ValueError:
            skipped += 1
            continue
        if got == raw:
            same += 1
        else:
            diff += 1
            if len(examples) < 6:
                bad = [i for i in range(RAW) if got[i] != raw[i]]
                examples.append((p, sector_form(raw), bad[:6], len(bad)))
    print(f"    {same:,} reproduce BYTE-IDENTICALLY, {diff:,} do not, "
          f"{skipped:,} skipped (no sync / not mode 2)")
    for p, form, bad, n in examples:
        print(f"        lba {p:,} {form}: {n} byte(s) differ, first at "
              f"{['0x%X' % b for b in bad]}")
    if diff == 0 and same:
        print("    So the EDC/ECC writer agrees with a pressed disc on every")
        print("    sector tried, including the address bytes. That is the")
        print("    proof `check` cannot give offline.")

    out = {
        "image": os.path.basename(disc.path), "bytes": disc.size,
        "sectors": disc.sectors, "volume": vol,
        "volume_sectors": vol_sectors, "block": block,
        "files": [{"path": n, "lba": l, "bytes": s,
                   "sectors": (s + USER - 1) // USER} for l, s, n in rows],
        "data_end": data_end, "tail_sectors": tail,
        "gaps": [{"lba": a, "sectors": g} for a, g in gaps],
        "taz_ps2_is_last": bool(arc) and not after,
        "after_taz_ps2": [n for _l, _s, n in after],
        "sector_kinds": {f"mode{m}" + ("" if f is None else f"form{f}"): c
                         for (m, f), c in forms.items()},
        "blank_sectors": blank,
        "longest_blank_run": {"lba": best[0], "sectors": best[1]},
        "seal": {"tried": len(picks), "identical": same, "different": diff,
                 "skipped": skipped},
    }
    path = args.out or os.path.join(HERE, "tools", "data",
                                    "taz_disc_layout.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
    print(f"\n  -> {path}")

    # A few real sectors, so the writer can be worked on away from the disc.
    # Metadata sectors plus a handful from inside the archive: enough to
    # exercise a real subheader and real parity, far too little to be
    # anything but a test fixture.
    if args.sample_out is not False:
        keep = [0, 15, 16, 17, 18, 19]
        if arc:
            keep += [arc[0][0], arc[0][0] + 1, arc[0][0] + 2]
        keep += [data_end, disc.sectors - 1]
        for (m, f), _c in sorted(forms.items()):
            if f == 2:
                keep.append(best[0])
                break
        blob = bytearray()
        idx = []
        for p in sorted({k for k in keep if 0 <= k < disc.sectors}):
            disc.fh.seek(p * RAW)
            blob += disc.fh.read(RAW)
            idx.append(p)
        sp = args.sample_out or os.path.join(HERE, "tools", "data",
                                             "taz_disc_sample.bin")
        with open(sp, "wb") as f:
            f.write(blob)
        with open(sp + ".json", "w", encoding="utf-8") as f:
            json.dump({"lbas": idx, "raw": RAW}, f)
        print(f"  -> {sp}   {len(idx)} raw sectors, {len(blob):,} bytes")
    disc.close()
    print()
    return 0


def find_archive(disc):
    """TAZ.PS2's (lba, size) from the ISO9660 filesystem."""
    for nm, lba, sz in walk(disc)[0]:
        if nm.split("/")[-1].upper() == "TAZ.PS2":
            return lba, sz
    sys.exit("  TAZ.PS2 is not on this disc -- is it the right game?")


def package(disc, name, table, tbl, arc_lba, arc_sect):
    """The raw bytes of one <name>.ps2, straight off the disc."""
    ent = table.get(name_crc(name, tbl))
    if ent is None:
        return None, None, None
    rel, size = ent
    if rel + (size + USER - 1) // USER > arc_sect:
        sys.exit(f"  {name}: extent runs past the end of TAZ.PS2 -- refusing")
    return disc.read(arc_lba + rel, size), rel, size


def cmd_verify(args):
    """The mutual confirmation, done the right way round."""
    disc = Disc(find_iso(args.iso))
    table, tbl = game_table(args.dump)
    if table is None:
        disc.close()
        print("\n  *** SKIPPED LOUDLY, WHICH IS NOT A PASS ***")
        print("  no ee_dump.bin, so there is nothing to cross-check against.\n")
        return 2
    arc_lba, arc_size = find_archive(disc)
    arc_sect = arc_size // USER
    print(f"\n  TAZ.PS2 at lba {arc_lba}, {arc_size} bytes "
          f"({arc_sect} sectors)")
    print(f"  the game's table has {len(table)} entries\n")

    ents = sorted(table.values())
    fits = sum(1 for l, s in ents if l + (s + USER - 1) // USER <= arc_sect)
    check("every entry's extent fits inside TAZ.PS2",
          fits == len(ents), f"{fits}/{len(ents)}")
    total = sum(s for _, s in ents)
    check("the entries total roughly TAZ.PS2's size",
          abs(total - arc_size) < arc_size * 0.02,
          f"{total} vs {arc_size}")
    # SHARING AN EXTENT IS NOT AN OVERLAP, and telling them apart is the
    # difference between a check that works on a patched disc and one that
    # cries wolf on every seed. `taz_voice.plan` gives two names the SAME
    # (sector, size) on purpose -- that is how a costume's voice moves without
    # a byte being copied, and under `completely_random` eleven levels can
    # share one extent. Identical extents are therefore legitimate. Extents
    # that PARTIALLY intersect are corruption in either disc, and always were.
    ov = shared = 0
    for i in range(1, len(ents)):
        pl, ps = ents[i - 1]
        cl, cs = ents[i]
        if (cl, cs) == (pl, ps):
            shared += 1
        elif cl < pl + (ps + USER - 1) // USER:
            ov += 1
    check("no two entries PARTIALLY overlap -- which is corruption on any "
          "disc", ov == 0, f"{ov} partial overlap(s)")
    check("shared extents are counted, not condemned", True,
          f"{shared} entry pair(s) share an extent exactly"
          + ("  -- none, so this is a stock disc" if not shared else
             "  -- legitimate on a patched disc, where a repointed voice "
             "bank is exactly this"))

    # The real test: pull a package off the disc and check its INSIDES against
    # the copy the game has in RAM. Names come from the on-disc pool.
    print()
    for nm in ("keeper.ps2", "glyphs.ps2"):
        blob, rel, size = package(disc, nm, table, tbl, arc_lba, arc_sect)
        if blob is None:
            check(f"{nm} is in the game's table", False)
            continue
        cnt = _u32le(blob, 0x0C)
        dirb, pool = pak_dir(blob), pak_pool(blob)
        ok = 0 < cnt < 4096 and dirb < size and pool < size
        check(f"{nm}: read {size}B from rel lba {rel}, header parses",
              ok, f"count {cnt}, dir 0x{dirb:X}, pool 0x{pool:X}, "
                  f"both inside a {size}B file"
                  if ok else f"count {cnt}, dir 0x{dirb:X}, pool 0x{pool:X}")
        if not ok:
            continue
        keys = [_u32le(blob, dirb + i * 0x20 + 0x04) for i in range(cnt)]
        check(f"{nm}: its directory is sorted by key", keys == sorted(keys))
        names, good = [], 0
        for i in range(cnt):
            e = dirb + i * 0x20
            o = pool + 0x10 + _u32le(blob, e + 0x0C)
            end = blob.find(b"\0", o)
            n = blob[o:end if end >= 0 else o + 64]
            names.append(n.decode("latin-1", "replace"))
            if name_crc(n, tbl) == _u32le(blob, e + 0x04):
                good += 1
        check(f"{nm}: {good}/{cnt} pool names re-hash to their own key",
              good >= cnt - 2,
              "2 per package are the pool and tag blocks, not assets")
        print(f"          {', '.join(sorted(x for x in names if x)[:6])}"
              + (" ..." if cnt > 6 else ""))

    print(f"\n  {'all checks passed' if not _fails else str(_fails) + ' FAILED'}")
    if not _fails:
        print("  The on-disc package parses with the SAME reader that reads the")
        print("  RAM copy, and its names hash to its own keys. Both readings")
        print("  confirm each other.\n")
    disc.close()
    return 1 if _fails else 0


def cmd_archive(args):
    """TAZ.PS2's OWN header, name pool and directory -- extracted, not guessed.

    The archive is itself a package, and session 18 measured its shape out of
    the 609-entry directory in `ee_dump.bin`:

        sector       0            the archive header
        sectors      1 ..172,029  the 608 packages
        sectors 172,030 ..172,036  the NAME POOL, 13,004 bytes
        sectors 172,037 ..172,046  the directory, 19,488 bytes = 609 * 0x20
        sector  172,047            spare

    **THERE IS A NAME POOL, AND `TAZ_HANDOFF.md` LINE 882 SAYS THERE IS NOT.**
    Its exact words about adding a package are "there is no name pool to grow,
    which is the part that makes growing a file inside a container horrible.
    That problem does not exist here." It does exist. Every directory entry's
    +0x0C is an offset into a 13,004-byte pool -- 609 distinct values, ordered
    exactly as the data is, with the largest equal to the header's +0x2C
    poolsz because that entry IS the pool (`POOL_KEY`, at relative sector
    172,030). The plan that line supports -- append the sectors, insert one
    0x20 entry, bump +0x0C and +0x30 -- would give the new entry a name offset
    past the end of the pool and leave its name nowhere in the file.

    It is not actually horrible, because the patcher re-lays the whole archive
    rather than appending to it, and re-laying rewrites the pool for free. But
    an append that trusted that line would have produced a corrupt archive
    that still parsed, which is the failure mode this project keeps meeting.

    `TAG_KEY` is ABSENT, unlike every ordinary package: the archive holds
    packages rather than typed assets, so it has no fourcc tag block. A writer
    that emits one because `build_pak` always does would be wrong.

    What this verb does: pull the header sector, the pool and the directory
    off the disc into ONE ~35KB file, so the archive writer can be developed
    and tested away from the 713MB image.
    """
    disc = Disc(find_iso(args.iso))
    arc_lba, arc_size = find_archive(disc)
    arc_sect = arc_size // USER
    hdr = disc.sector(arc_lba)

    unit = _u32le(hdr, 0x04)
    cnt = _u32le(hdr, 0x0C)
    dir_s = _u32le(hdr, 0x10)
    hdr_pool = _u32le(hdr, 0x14)
    poolsz = _u32le(hdr, 0x2C)
    dirsz = _u32le(hdr, 0x30)

    # THE ARCHIVE'S HEADER DOES NOT RECORD WHERE ITS POOL IS. +0x14 is 0 on
    # disc, exactly as it is in the RAM dump -- so this is the file's own
    # value and not something the streaming loader zeroed on load. For an
    # ordinary package +0x14 IS the pool and `pak_pool` reads it; for the
    # archive the only record of the pool's location is the POOL_KEY entry in
    # the directory. So the directory is read FIRST and the pool derived from
    # it, which also means a rebuild must write +0x14 as 0 here and as a real
    # offset in a level package. The first draft of this verb checked +0x14
    # and refused the real disc, which is how the difference was found.
    dirb = disc.read(arc_lba + dir_s, dirsz)
    pool_s = pool_sz_seen = None
    for i in range(cnt):
        e = i * 0x20
        if _u32le(dirb, e + 0x04) == POOL_KEY:
            pool_s = _u32le(dirb, e + 0x00)
            pool_sz_seen = _u32le(dirb, e + 0x08)
            break
    print(f"\n  TAZ.PS2  lba {arc_lba}  {arc_size:,}B  {arc_sect:,} sectors")
    print(f"    +0x04 unit   {unit:,}")
    print(f"    +0x0C count  {cnt:,}")
    print(f"    +0x10 dir    {dir_s:,}   (relative SECTOR, unit is {unit})")
    print(f"    +0x14 pool   {hdr_pool:,}"
          + ("   <- ZERO. the archive does not record its own pool here; "
             "POOL_KEY does" if hdr_pool == 0 else ""))
    print(f"    POOL_KEY     relative sector {pool_s}, {pool_sz_seen} bytes"
          if pool_s is not None else
          "    POOL_KEY     *** NOT IN THE DIRECTORY ***")
    print(f"    +0x2C poolsz {poolsz:,}")
    print(f"    +0x30 dirsz  {dirsz:,}"
          f"   = {dirsz // 0x20} x 0x20"
          + ("  agrees with count" if dirsz // 0x20 == cnt else
             "  *** DISAGREES WITH COUNT ***"))

    ok = True
    for label, v in (
            ("unit is 2048", unit == USER),
            ("the directory is inside the file",
             dir_s + (dirsz + USER - 1) // USER <= arc_sect),
            ("POOL_KEY is in the directory", pool_s is not None),
            ("the pool it points at is inside the file",
             pool_s is not None and 0 < pool_s < arc_sect),
            ("the pool comes before the directory",
             pool_s is not None and pool_s < dir_s),
            ("POOL_KEY's size agrees with the header's +0x2C poolsz",
             pool_sz_seen == poolsz),
            ("dirsz matches the count", dirsz // 0x20 == cnt)):
        if not v:
            ok = False
        print(f"    {'ok  ' if v else 'FAIL'}  {label}")
    if not ok:
        print("\n  The on-disc header does not look like what the RAM dump")
        print("  described. Refusing to write a fixture from it.\n")
        disc.close()
        return 1

    pool = disc.read(arc_lba + pool_s, poolsz)
    names = pool.split(b"\x00")
    print(f"\n  the pool holds {sum(1 for n in names if n):,} names, "
          f"first {names[0].decode('latin-1')!r}, "
          f"last {[n for n in names if n][-1].decode('latin-1')!r}")

    _tab, tbl = game_table(args.dump)
    if tbl is not None:
        good = 0
        for i in range(cnt):
            e = i * 0x20
            no = _u32le(dirb, e + 0x0C)
            end = pool.find(b"\x00", no)
            nm = pool[no:end if end >= 0 else no]
            if nm and name_crc(nm, tbl) == _u32le(dirb, e + 0x04):
                good += 1
        print(f"  {good}/{cnt} entries' pool names re-hash to their own key"
              f"   (POOL_KEY is the one that cannot)")

    # EVERYTHING FROM THE DIRECTORY TO THE END OF THE FILE, not just dirsz.
    # `build_pak` writes a 12-byte trailer after an ordinary package's
    # directory -- {0, (dir_end + 0x20) / unit, 1}, present in all 17 packages
    # resident in the dumps -- and whether the ARCHIVE has one is unmeasured.
    # The first version of this verb stopped at dirsz and left those ~3KB
    # unseen, which is the one region of TAZ.PS2 nothing has looked at.
    tail_from = dir_s + (dirsz + USER - 1) // USER
    tail = disc.read(arc_lba + tail_from, (arc_sect - tail_from) * USER) \
        if tail_from < arc_sect else b""
    after = dirb[dirsz:] if len(dirb) > dirsz else b""
    print(f"  {arc_sect - tail_from} sector(s) sit after the directory; "
          f"{'all zero' if not any(tail) else 'NOT all zero -- see the fixture'}")

    out = args.out or os.path.join(HERE, "tools", "data", "taz_archive.bin")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "wb") as f:
        f.write(hdr + pool + dirb + tail)
    with open(out + ".json", "w", encoding="utf-8") as f:
        json.dump({"arc_lba": arc_lba, "arc_bytes": arc_size,
                   "arc_sectors": arc_sect, "unit": unit, "count": cnt,
                   "dir_sector": dir_s, "pool_sector": pool_s,
                   "poolsz": poolsz, "dirsz": dirsz,
                   "tail_sectors": arc_sect - tail_from,
                   "tail_bytes": len(tail),
                   "tail_all_zero": not any(tail),
                   "layout": ["header 2048", f"pool {poolsz}",
                              f"dir {dirsz}", f"tail {len(tail)}"]},
                  f, indent=1)
    print(f"\n  -> {out}   {len(hdr) + len(pool) + len(dirb) + len(tail):,} "
          f"bytes (header {len(hdr)} + pool {len(pool):,} + directory "
          f"{len(dirb):,} + tail {len(tail):,})")
    disc.close()
    print()
    return 0


def cmd_extract(args):
    """A package out of TAZ.PS2, or a real ISO9660 file if it is one."""
    disc = Disc(find_iso(args.iso))
    files, _ = walk(disc)
    hit = [(n, l, s) for n, l, s in files
           if n.split("/")[-1].lower() == args.name.lower()]
    out = args.out or os.path.join(HERE, os.path.basename(args.name))
    if hit:                                     # a genuine ISO9660 file
        nm, lba, sz = hit[0]
        data = disc.read(lba, sz)
        print(f"\n  {nm} is a real ISO9660 file: lba {lba}, {sz} bytes")
    else:                                       # inside TAZ.PS2
        table, tbl = game_table(args.dump)
        if table is None:
            disc.close()
            sys.exit("  need ee_dump.bin to locate a package inside TAZ.PS2")
        arc_lba, arc_size = find_archive(disc)
        data, rel, sz = package(disc, args.name, table, tbl,
                                arc_lba, arc_size // USER)
        if data is None:
            disc.close()
            sys.exit(f"  {args.name!r} is neither an ISO9660 file nor in the "
                     f"game's table.\n  Try: taz_iso.py list, or "
                     f"taz_packages.py disc")
        print(f"\n  {args.name} inside TAZ.PS2: relative lba {rel}, {sz} bytes")
        print(f"  absolute logical sector {arc_lba + rel}, "
              f"byte {(arc_lba + rel) * RAW + DATA_OFF} of the .bin")
    with open(out, "wb") as f:
        f.write(data)
    print(f"  -> {out}\n")
    disc.close()
    return 0


def cmd_asset(args):
    """Carve one asset out of a package, straight off the disc."""
    disc = Disc(find_iso(args.iso))
    table, tbl = game_table(args.dump)
    if tbl is None:
        disc.close()
        sys.exit("  need ee_dump.bin for the CRC table")
    arc_lba, arc_size = find_archive(disc)
    blob, rel, sz = package(disc, args.pkg, table, tbl,
                            arc_lba, arc_size // USER)
    disc.close()
    if blob is None:
        sys.exit(f"  {args.pkg!r} is not in the game's table.")
    nm = args.pkg
    cnt = _u32le(blob, 0x0C)
    unit = _u32le(blob, 0x04)
    dirb, pool = pak_dir(blob), pak_pool(blob)
    print(f"\n  {nm}: {sz} bytes, {cnt} entries, unit {unit}")
    print(f"  dir 0x{dirb:X}  pool 0x{pool:X}  (raw fields 0x{_u32le(blob, 0x10):X}"
          f" / 0x{_u32le(blob, 0x14):X}, in units of 0x{unit:X})")
    if dirb >= sz or pool >= sz:
        print(f"\n  those land past the end of a {sz}-byte file. Refusing.\n")
        return 1
    key = name_crc(args.asset, tbl)
    lo, hi, found = 0, cnt - 1, None
    while lo <= hi:
        mid = (lo + hi) >> 1
        e = dirb + mid * 0x20
        k = _u32le(blob, e + 0x04)
        if k == key:
            found = e
            break
        lo, hi = (mid + 1, hi) if k < key else (lo, mid - 1)
    if found is None:
        sys.exit(f"  {args.asset!r} (crc {key:08X}) is not in {nm}")
    off = _u32le(blob, found + 0x00) * unit
    asz = _u32le(blob, found + 0x08)
    out = args.out or os.path.join(
        HERE, args.asset.replace("\\", "_").replace("/", "_"))
    with open(out, "wb") as f:
        f.write(blob[off:off + asz])
    print(f"\n  {args.asset}  entry 0x{found - dirb:X}  data +0x{off:X}  "
          f"{asz} bytes -> {out}\n")
    return 0


# The two pseudo-entries every package carries. MEASURED across all 17
# packages resident in the two dumps: both are always present, and
# POOL_KEY's size always equals the header's +0x2C poolsz.
TAG_KEY = 0xDD11D63F        # = crc("tagtable.pak.sys"), LOWERCASED. The pool
                            # stores the mixed-case "TagTable.pak.sys" while
                            # the key hashes the lowercase form -- a build-tool
                            # habit, not runtime case folding.
POOL_KEY = 0x3488F6A2       # the name table itself. Its name is NOT anywhere
                            # in the 32MB image, hashed either as-is or
                            # lowercased, so it could not be recovered. The
                            # KEY is what matters and it is constant.


def build_pak(members, tbl, unit=0x10, header=None, align=2048,
              tags=b"TEXRACTR", src_tags=None):
    """Write a package in its ON-DISC form.

    members: [(name_bytes, data_bytes, extra)] where `extra` is the 4-tuple of
    per-entry metadata (+0x10, +0x14, +0x18, +0x1C). MEASURED on keeper.ps2:

        +0x10  1 for every real asset, 0 for the two pseudo-entries
        +0x14  0 for the textures, 4 for the .obe -- it looks like the byte
               offset of this asset's fourcc INSIDE the tag block
               ("TEXR" at 0, "ACTR" at 4), which fits every entry, but that is
               an inference from one package, not a measurement across many
        +0x18  } together a 64-bit little-endian Windows FILETIME: the source
        +0x1C  } asset's build timestamp, ~2001 for every entry

    src_tags: the tag block those `extra` tuples CAME FROM. Give it whenever
    you have it.

    WHY IT EXISTS, and it is a bug this fixed rather than a nicety. +0x14 is a
    byte offset into a tag block, so a member moving between packages needs it
    translated, and the translation used to go through `asset_tag` -- the file
    extension. That is right for 1,034 of `deptstr.ps2`'s 1,035 entries and
    wrong for exactly one: `world.obe`, whose type is "SET " (offset 8) and
    whose extension says "ACTR" (offset 4). The two-code tag blocks on
    `keeper.ps2` and `cos05.ps2` have no "SET " at all, which is why every
    round-trip test ever run here passed.

    With `src_tags` the type is READ rather than guessed -- the fourcc at
    +0x14 in the old block, looked up in the new one. MEASURED: `aqua.ps2`
    (605 entries) and `deptstr.ps2` (1,035) both rebuild byte-identically with
    it, and both come back one byte wrong without it.

    A member whose type is missing from `tags` keeps the donor's word rather
    than being given a wrong one. That cannot arise for a costume package --
    everything in one is a texture or an actor -- and a level package rebuild
    passes the block it took the entries from.

    None of it is understood well enough to SYNTHESISE, and none of it needs to
    be: when a costume package is built from a donor's entries, these are the
    same assets, so their metadata is copied across verbatim.

    Layout, measured from keeper.ps2 and reproduced byte-identically:

        0x0000            header, padded to `align`
        `align`..         asset data, each member aligned to `unit`
        pool + 0x00       the tag block: 4-byte fourccs naming the asset TYPES
                          in this package ("TEXR" + "ACTR" for textures and an
                          actor), padded out to 0x10
        pool + 0x10       the names, NUL-terminated, in the SAME order as the
                          data, with "TagTable.pak.sys" appended last.
                          +0x2C poolsz counts from here and includes the final
                          NUL.
        dir               the directory, at the next `unit` boundary
        end               padded to `align`

    The directory holds one entry per member plus TAG_KEY and POOL_KEY, sorted
    ascending by key because bkFind binary-searches it.
    """
    hdr = bytearray(header if header else bytes(0x40))
    if not header:
        struct.pack_into("<I", hdr, 0x04, unit)

    data = bytearray()
    placed = []
    for nm, blob, extra in members:
        while len(data) % unit:
            data += b"\x00"
        placed.append((nm, align + len(data), len(blob), extra))
        data += blob
    while len(data) % unit:
        data += b"\x00"

    pool_at = align + len(data)
    names = bytearray()
    noff = {}
    for nm, _, _, _ in placed:
        noff[nm] = len(names)
        names += nm + b"\x00"
    tag_noff = len(names)
    if tags is not None:
        names += b"TagTable.pak.sys\x00"
    poolsz = len(names)

    if tags is not None:
        data += tags.ljust(0x10, b"\x00")
    names_at = align + len(data)
    data += names
    while len(data) % unit:
        data += b"\x00"
    dir_at = align + len(data)

    rows = []
    for nm, at, sz, extra in placed:
        f10, f14, f18, f1c = extra
        # READ from the donor's block when we have it, GUESSED from the
        # extension only when we do not. See the src_tags note above.
        t = fourcc_at(src_tags, f14) if src_tags else asset_tag(nm)
        j = tag_index(tags, t) if t is not None else None
        if j is not None:
            f14 = j                      # translated, because our tag block
                                         # may differ from the donor's
        rows.append((name_crc(nm, tbl), at, sz, noff[nm], (f10, f14, f18, f1c)))
    if tags is not None:
        rows.append((TAG_KEY, pool_at, len(tags), tag_noff, (0, 0, 0, 0)))
    rows.append((POOL_KEY, names_at, poolsz, poolsz, (0, 0, 0, 0)))
    rows.sort(key=lambda r: r[0])

    d = bytearray()
    for key, at, sz, no, extra in rows:
        e = bytearray(0x20)
        struct.pack_into("<I", e, 0x00, at // unit)
        struct.pack_into("<I", e, 0x04, key)
        struct.pack_into("<I", e, 0x08, sz)
        struct.pack_into("<I", e, 0x0C, no)
        for j, v in enumerate(extra):
            struct.pack_into("<I", e, 0x10 + j * 4, v)
        d += e
    data += d

    # A 12-byte trailer follows the directory: {0, (dir_end + 0x20) / unit, 1}.
    # VERIFIED against all 17 packages resident across the two dumps, 17/17.
    # What it is for is unknown -- the offset it holds points at zeros in every
    # package -- but it is present in every one, so it gets written.
    dir_end = align + len(data)
    data += struct.pack("<3I", 0, (dir_end + 0x20) // unit, 1)

    struct.pack_into("<I", hdr, 0x0C, len(rows))
    struct.pack_into("<I", hdr, 0x10, dir_at // unit)
    struct.pack_into("<I", hdr, 0x14, 0 if tags is None else pool_at // unit)
    struct.pack_into("<I", hdr, 0x18, 0)
    struct.pack_into("<I", hdr, 0x2C, poolsz)
    struct.pack_into("<I", hdr, 0x30, len(d))
    # +0x20 and +0x28. MEASURED across every real package -- keeper, aqua,
    # deptstr and TAZ.PS2 itself -- and build_pak has never written either:
    #
    #     +0x20  ceil((dir + dirsz) / unit)   the end of the directory
    #     +0x28  POOL_KEY's own +0x00          where the NAMES start, which is
    #                                          pool + 0x10 when there is a tag
    #                                          block and pool when there is not
    #
    # `cos05.ps2`, which this function generated, carries 0 in both where all
    # four real packages carry real values. That has been harmless so far
    # because the injector's packages live in memory and the loader evidently
    # tolerates zero. It stops being harmless at section 4.2: `rebuild` passes
    # the donor's header through verbatim, so a package whose CONTENT changed
    # would keep +0x20 and +0x28 pointing at where its pool and directory USED
    # to be -- and a stale pointer is worse than an absent one. Byte-identical
    # round-trips never caught it because nothing moves in a round-trip.
    struct.pack_into("<I", hdr, 0x20, -(-(dir_at + len(d)) // unit))
    struct.pack_into("<I", hdr, 0x28, names_at // unit)
    out = bytearray(hdr) + b"\x00" * (align - len(hdr)) + data
    while len(out) % align:
        out += b"\x00"
    return bytes(out)


def rebuild(blob, tbl):
    """Take a package apart and put it back together, for `check`.

    If this is not byte-identical the format is not understood, so it is
    deliberately strict: same header, same alignment, same tag block.
    """
    ents = pak_entries(blob)
    pool_at, unit = pak_pool(blob), pak_unit(blob)
    dirb = pak_dir(blob)
    extras = {}
    for i in range(_u32le(blob, 0x0C)):
        e = dirb + i * 0x20
        extras[_u32le(blob, e + 0x04)] = struct.unpack_from("<4I", blob, e + 0x10)
    real = [(nm, blob[o:o + sz], extras[k]) for k, sz, o, nm in
            sorted(ents, key=lambda t: t[2])
            if k not in (TAG_KEY, POOL_KEY)]
    align = min(o for k, _, o, _ in ents if k not in (TAG_KEY, POOL_KEY))
    tagsz = next(sz for k, sz, _, _ in ents if k == TAG_KEY)
    tags = blob[pool_at:pool_at + tagsz]
    return build_pak(real, tbl, unit=unit, header=blob[:0x40], align=align,
                     tags=tags, src_tags=tags)


def dedupe(picked, reference, tbl, tag=b"wolf"):
    """Rename assets whose names already exist in a resident package.

    WHY. The global resource lookup is keyed on the NAME HASH alone. If our
    package carries `costume\\noseshine.bmp` and the level already has one
    resident, the game resolves the level's copy -- same size, different
    pixels -- and the model renders in the wrong colours. Measured: 3 of the
    werewolf's 16 assets collide with safari (`earslined2.bmp`,
    `noseshine.bmp`, `spottypants.bmp`), all at identical sizes.

    An `.obe` refers to its textures by 4-byte little-endian CRC. VERIFIED on
    keeper.ps2: 7 of its 8 textures appear as their own CRC inside keeper.obe.
    So renaming is a two-part edit -- the pool name, and every CRC reference
    inside the other assets.

    Returns (new_picked, report).
    """
    ours = {nm for nm, _, _ in picked}
    report = []
    renames = {}
    for nm, blob, extra in picked:
        if nm not in reference:
            continue
        head, _, base = nm.rpartition(b"\\")
        for n in range(1, 100):
            alias = (head + b"\\" if head else b"") + tag + \
                    (b"" if n == 1 else str(n).encode()) + b"_" + base
            if alias not in reference and alias not in ours:
                break
        renames[nm] = alias
        ours.add(alias)

    out = []
    for nm, blob, extra in picked:
        data = bytearray(blob)
        for old, new in renames.items():
            ok, nk = name_crc(old, tbl), name_crc(new, tbl)
            pat, rep = struct.pack("<I", ok), struct.pack("<I", nk)
            n = data.count(pat)
            if n:
                data[:] = data.replace(pat, rep)
                report.append((nm, old, new, n))
        out.append((renames.get(nm, nm), bytes(data), extra))
    return out, renames, report


# The level packages, recovered by brute-forcing the 609-entry catalogue
# against every ASCII run in both dumps -- 588 of 609 names came back (97%).
# Note "contruct" is the game's own spelling, not a typo here.
LEVEL_PACKAGE = {
    3: "zoohub", 4: "icedome", 5: "safari", 6: "aqua",
    9: "deptstr", 10: "museum", 11: "contruct",
    14: "ghost", 15: "goldmine", 16: "grandc",
    18: "tazhub", 19: "tazhub",
}
LEVEL_NAME = {
    3: "Yosemite Zoo", 4: "Ice Burg", 5: "Zooney Tunes", 6: "Looney Lagoon",
    9: "Looningdale's", 10: "Samsonian Museum", 11: "Bank of Samerica",
    14: "Taz: Haunted", 15: "Cartoon Strip-Mine", 16: "Granny Canyon",
    18: "Tazland A-maze-ment", 19: "Tazland",
}
# From the booth's jump table at 0x0049CAA0 -- see section 3e.
# Level 10 grants NINJA. Its case uses `move a1, zero` rather than
# `li a1, N` -- costume 0 needs no immediate -- so a scan looking only for
# addiu missed it. The disc confirms it: museum's costume actors are exactly
# ninja's four.
BOOTH_GRANTS = {3: 0x3, 4: 0xB, 5: 0xD, 6: 0x5, 9: 0x6, 10: 0x0, 11: 0xC,
                14: 0x7, 15: 0x9, 16: 0x1, 18: 0xA, 19: 0xE}
# CUT CONTENT: these have SetCostume cases and string literals but their
# actors are in NO level package on the disc. Caleb confirmed they are cut.
# trippy has a booth grant (level 19, a boss level) but no assets either.
CUT_COSTUMES = {0x2: "construction", 0x4: "explorer", 0x8: "miner",
                0xE: "trippy"}
# So the usable shuffle pool is ELEVEN costumes over ELEVEN levels.
SHUFFLE_POOL = (0x0, 0x1, 0x3, 0x5, 0x6, 0x7, 0x9, 0xA, 0xB, 0xC, 0xD)
SHUFFLE_LEVELS = (3, 4, 5, 6, 9, 10, 11, 14, 15, 16, 18)
COSTUME_NAME = {
    0x0: "ninja", 0x1: "cowboy", 0x2: "construction", 0x3: "reindeer",
    0x4: "explorer", 0x5: "aquasurfer", 0x6: "rapper", 0x7: "werewolf",
    0x8: "miner", 0x9: "indy", 0xA: "tarzan", 0xB: "snowboarder",
    0xC: "swat", 0xD: "skater", 0xE: "trippy",
}


def setcostume_actors(dump):
    """{costume_id: [actor names]} from SetCostume's OWN LoadActor sites.

    CAVEAT: the cases share bodies -- tarzan (0xA) falls straight into
    cowboy's (0x1), so tarzan reads as 0 actors and cowboy picks up
    `taztarzan.obe`. Treat this as "what the code mentions near this case",
    authoritative on names and NOT on attribution. The disc listing below is
    the ground truth for what actually exists where.
    """
    with open(dump, "rb") as f:
        d = f.read()

    def u(a):
        return _u32le(d, a)

    def cstr(a):
        e = d.find(b"\0", a, a + 64)
        return d[a:e if e >= 0 else a + 64]

    cases = [(i, u(0x0049D170 + i * 4)) for i in range(15)]
    bounds = sorted({a for _, a in cases}) + [0x001CAA34]
    out = {}
    for cid, start in cases:
        end = min([b for b in bounds if b > start], default=0x001CAA34)
        acts = []
        for a in range(start, end, 4):
            w = u(a)
            if (w >> 26) != 0x03:
                continue
            if (((a + 4) & 0xF0000000) | ((w & 0x03FFFFFF) << 2)) != 0x0023C430:
                continue
            # Collect EVERY costume string materialised in the window, not
            # just the first. Breaking out after one match dropped the main
            # body actor of almost every costume (31 found instead of 51) --
            # the accessories are built closer to the call than the body is.
            for pp in range(a - 40, a + 8, 4):
                ww = u(pp)
                op, rs, rt, lo = ww >> 26, (ww >> 21) & 31, (ww >> 16) & 31, \
                    ww & 0xFFFF
                if not (op == 0x09 and rt == rs):
                    continue
                for q in range(pp - 4, pp - 40, -4):
                    v = u(q)
                    if (v >> 26) == 0x0F and ((v >> 16) & 31) == rt:
                        addr = ((v & 0xFFFF) << 16) + \
                            (lo - 0x10000 if lo & 0x8000 else lo)
                        nm = cstr(addr)
                        # compare the DECODED form -- `nm` is bytes and `acts`
                        # holds str, so the old membership test never matched
                        # and every actor appeared twice (once for LoadActor,
                        # once for the FindLoadedActor that follows it).
                        txt = nm.decode("latin-1")
                        if nm.lower().startswith(b"costume\\") \
                                and txt not in acts:
                            acts.append(txt)
                        break
        out[cid] = acts
    return out


def cmd_inventory(args):
    """Every costume, every actor, and which package holds them."""
    import json
    disc = Disc(find_iso(args.iso))
    table, tbl = game_table(args.dump)
    if tbl is None:
        disc.close()
        sys.exit("  need ee_dump.bin for the CRC table")
    arc_lba, arc_size = find_archive(disc)
    arc_sect = arc_size // USER
    dumppath = args.dump or os.path.join(HERE, "ee_dump.bin")
    code = setcostume_actors(dumppath)

    out = {"levels": {}, "setcostume": {("0x%X" % k): v
                                        for k, v in code.items()}}
    seen_actor = {}
    print()
    for lvl in sorted(LEVEL_PACKAGE):
        pkg = LEVEL_PACKAGE[lvl] + ".ps2"
        blob, rel, sz = package(disc, pkg, table, tbl, arc_lba, arc_sect)
        cid = BOOTH_GRANTS.get(lvl)
        head = (f"  level {lvl:>2}  {LEVEL_NAME[lvl]:<21} {pkg:<14} "
                f"grants {COSTUME_NAME.get(cid, '(none)') if cid is not None else '?'}")
        if blob is None:
            print(head + "   *** NOT ON THE DISC ***")
            continue
        ents = pak_entries(blob)
        cos = [(n, esz) for k, esz, o, n in ents
               if n.lower().startswith(b"costume\\")]
        act = [(n, z) for n, z in cos if n.lower().endswith(b".obe")]
        tex = [(n, z) for n, z in cos if not n.lower().endswith(b".obe")]
        print(head + f"   {len(act)} actor(s), {len(tex)} texture(s), "
                     f"{sum(z for _, z in cos)} bytes")
        for n, z in sorted(act):
            dup = seen_actor.get(n)
            print(f"        actor   {z:>8}  {n.decode()}"
                  + (f"   ALSO IN {dup}" if dup else ""))
            seen_actor.setdefault(n, pkg)
        if args.verbose:
            for n, z in sorted(tex):
                print(f"        tex     {z:>8}  {n.decode()}")
        out["levels"][str(lvl)] = {
            "name": LEVEL_NAME[lvl], "package": LEVEL_PACKAGE[lvl],
            "grants": cid, "grants_name": COSTUME_NAME.get(cid),
            "actors": [n.decode() for n, _ in sorted(act)],
            "textures": [n.decode() for n, _ in sorted(tex)],
            "bytes": sum(z for _, z in cos),
        }
    disc.close()

    # which costumes does the CODE mention that no level package carries?
    print()
    have = {n.lower() for n in seen_actor}
    for cid in sorted(code):
        want = [a for a in code[cid]]
        missing = [a for a in want
                   if a.lower().encode("latin-1") not in have]
        if missing:
            print(f"  costume 0x{cid:X} {COSTUME_NAME[cid]:<13} "
                  f"{len(missing)}/{len(want)} actor(s) in NO level package "
                  f"we listed:")
            for a in missing:
                print(f"        {a}")
    path = args.out or os.path.join(HERE, "tools", "data",
                                    "taz_costumes.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2)
    print(f"\n  -> {path}\n")
    return 0


# Assets a costume needs that are NOT under costume\, keyed by DONOR PACKAGE.
# Only what has been seen in a real directory listing goes in here.
COSTUME_EXTRAS = {
    # The DJ's attack effect -- the visible "sound waves". The attack animation
    # is called `rapperghettoblast`, which is what tied the name to it.
    "deptstr": ["extras\\rapperblast.obe", "extras\\rapperblastalpha.tga"],
}


def cmd_costume(args):
    """Build a small package holding one costume, out of a donor package.

    This is the artifact section 3e needs: ~250KB of raw, pre-relocation bytes
    with a real directory around them, which the client can put into memory and
    register with NewPackageNode.
    """
    disc = Disc(find_iso(args.iso))
    table, tbl = game_table(args.dump)
    if tbl is None:
        disc.close()
        sys.exit("  need ee_dump.bin for the CRC table")
    arc_lba, arc_size = find_archive(disc)
    donor = args.donor if args.donor.endswith(".ps2") else args.donor + ".ps2"
    blob, rel, sz = package(disc, donor, table, tbl, arc_lba, arc_size // USER)
    disc.close()
    if blob is None:
        sys.exit(f"  {donor} is not in the game's table")
    print(f"\n  donor {donor}: {sz} bytes, rel lba {rel}")

    ents = pak_entries(blob)
    extras = pak_extras(blob)
    pfx = args.prefix.lower().encode("latin-1")
    # A COSTUME IS NOT ALL UNDER costume\. The DJ's sound-wave effect -- the
    # thing that shows where his attack lands -- is `extras\rapperblast.obe`
    # plus `extras\rapperblastalpha.tga`, and a prefix filter on costume\ drops
    # both, so the attack was invisible. Found by listing deptstr.ps2's own
    # directory, not by reading code.
    #
    # These are exact names, matched case-insensitively, and a name that is not
    # in the donor is REPORTED rather than skipped silently -- a typo here would
    # otherwise look exactly like a costume that has no extras.
    also = [a.lower().encode("latin-1") for a in
            (args.also or []) + COSTUME_EXTRAS.get(args.donor.replace(".ps2", ""), [])]
    want = lambda n: n.lower().startswith(pfx) or n.lower() in also
    picked = [(nm, blob[o:o + esz], extras[k])
              for k, esz, o, nm in sorted(ents, key=lambda t: t[2])
              if want(nm)]
    got = {nm.lower() for nm, _b, _e in picked}
    missing = [a.decode("latin-1") for a in also if a not in got]
    if also:
        print(f"  plus {len(also) - len(missing)} named extra(s) outside "
              f"{args.prefix!r}"
              + (f", and {len(missing)} NOT FOUND: {missing}" if missing else ""))
    if not picked:
        sys.exit(f"  nothing in {donor} starts with {args.prefix!r}. "
                 f"Try: taz_iso.py pak (on an extracted copy)")
    renames, report = {}, []
    if args.dedupe:
        ref = args.dedupe if args.dedupe.endswith(".ps2") else args.dedupe + ".ps2"
        disc = Disc(find_iso(args.iso))
        rblob, _, rsz = package(disc, ref, table, tbl, arc_lba,
                                arc_size // USER)
        disc.close()
        if rblob is None:
            sys.exit(f"  --dedupe {ref} is not in the game's table")
        refnames = {n for _, _, _, n in pak_entries(rblob)}
        print(f"  dedupe against {ref}: {len(refnames)} names\n")
        picked, renames, report = dedupe(picked, refnames, tbl)
        for nm, old, new, n in report:
            print(f"      in {nm.decode():<30} {old.decode()} -> "
                  f"{new.decode()}   {n} CRC reference(s) patched")
        for old, new in renames.items():
            if not any(r[1] == old for r in report):
                print(f"      renamed {old.decode()} -> {new.decode()}   "
                      f"(no CRC references found -- harmless, but note it)")
        if not renames:
            print("      nothing collided; the package is unchanged")
        print()

    tags = tag_block([n for n, _, _ in picked])
    total = sum(len(b) for _, b, _ in picked)
    print(f"  {len(picked)} asset(s) matching {args.prefix!r}, {total} bytes, "
          f"tags {tags.decode('latin-1')!r}\n")
    for nm, b, _ in picked:
        print(f"      {len(b):>9}  {nm.decode('latin-1')}")

    out = build_pak(picked, tbl, unit=pak_unit(blob), align=2048, tags=tags)
    path = args.out or os.path.join(HERE, "costume.ps2")
    with open(path, "wb") as f:
        f.write(out)
    print(f"\n  -> {path}   {len(out)} bytes "
          f"({(len(out) + 2047) // 2048} sectors)")

    # verify it by reading it back with the same reader the game's logic mirrors
    back = pak_entries(out)
    names = {n for _, _, _, n in back if n}
    ok = all(nm in names for nm, _, _ in picked)
    same = all(out[o:o + esz] == dict((n, b) for n, b, _ in picked)[nm]
               for k, esz, o, nm in back
               if nm in dict((n, b) for n, b, _ in picked))
    keys = [k for k, _, _, _ in back]
    print(f"  re-parses: {len(back)} entries, sorted={keys == sorted(keys)}, "
          f"all assets present={ok}, bytes identical to donor={same}")
    if not (ok and same and keys == sorted(keys)):
        print("  *** something is wrong -- do NOT use this file ***")
        return 1
    print("\n  Next: the client writes this into free EE memory, fixes the four")
    print("  header words to the loaded form (bit31 in +0x00; +0x10/+0x14/+0x18")
    print("  becoming base + field * unit), then calls NewPackageNode via")
    print("  notify.call. See section 3e.\n")
    return 0


def cmd_pak(args):
    """Parse a .ps2 that has already been extracted, in its on-disc form."""
    blob = open(args.path, "rb").read()
    _, tbl = game_table(args.dump)
    if tbl is None:
        sys.exit("  need ee_dump.bin for the CRC table")
    unit = pak_unit(blob)
    print(f"\n  {os.path.basename(args.path)}  {len(blob)} bytes")
    print(f"    +0x00 flags  {_u32le(blob, 0x00):08X}   bit31 "
          f"{'SET (already the loaded form?)' if _u32le(blob, 0x00) & PAK_FLAG_IN_MEMORY else 'clear -- on-disc form'}")
    print(f"    +0x04 unit   {unit}")
    print(f"    +0x0C count  {_u32le(blob, 0x0C)}")
    print(f"    +0x10 dir    {_u32le(blob, 0x10):08X} -> 0x{pak_dir(blob):X}")
    print(f"    +0x14 pool   {_u32le(blob, 0x14):08X} -> 0x{pak_pool(blob):X}")
    print(f"    +0x18 data   {_u32le(blob, 0x18):08X}")
    print(f"    +0x2C poolsz {_u32le(blob, 0x2C)}   +0x30 dirsz "
          f"{_u32le(blob, 0x30)}")
    ents = pak_entries(blob)
    keys = [k for k, _, _, _ in ents]
    print(f"\n    directory sorted by key: {keys == sorted(keys)}")
    good = sum(1 for k, _, _, n in ents if name_crc(n, tbl) == k)
    print(f"    {good}/{len(ents)} pool names re-hash to their own key "
          f"(2 are the pool and tag blocks)\n")
    print("    %-8s %9s %9s  %s" % ("key", "bytes", "at", "name"))
    for k, sz, o, n in sorted(ents, key=lambda t: t[2]):
        print("    %08X %9d %9d  %s" % (k, sz, o,
              n.decode("latin-1", "replace")[:44]))
    print()
    return 0


def _build_parser():
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--iso", default=None, help="path to the .bin")
    ap.add_argument("--dump", default=None, help="a RAM dump for cross-checks")
    sub = ap.add_subparsers(dest="verb", required=True)
    sub.add_parser("check").set_defaults(fn=cmd_check)
    ih = sub.add_parser("isohash")
    ih.add_argument("--out", default=None,
                    help="also WRITE the ISO here (650MB); default is to "
                         "hash it without touching the disk")
    # `--iso` BEFORE OR AFTER THE VERB. This file's convention is before --
    # it is a top-level argument shared by every verb -- and `isohash` is the
    # one verb whose whole job is to be handed a path, so it is also the one
    # most likely to be typed the other way round. argparse.SUPPRESS is what
    # makes accepting both safe: without it the subparser's own default would
    # OVERWRITE a value the top-level parser had already stored, and
    # `--iso X isohash` would silently lose X and fall back to DEFAULTS --
    # which on this machine is a real file, so it would have hashed the WRONG
    # disc rather than failing.
    ih.add_argument("--iso", default=argparse.SUPPRESS,
                    help="the raw MODE2/2352 .bin to reduce (may also be "
                         "given before the verb)")
    ih.add_argument("--compare", default=None,
                    help="an ISO you already have: say whether it is THIS "
                         "disc, without waiting for the constant to ship")
    ih.set_defaults(fn=cmd_isohash)
    idf = sub.add_parser("identify")
    idf.add_argument("--iso", default=argparse.SUPPRESS,
                     help="any disc image -- say what it actually IS")
    idf.set_defaults(fn=cmd_identify)
    cmp_ = sub.add_parser("compare")
    cmp_.add_argument("--iso", default=argparse.SUPPRESS,
                      help="the image in question")
    cmp_.add_argument("--against", default=None,
                      help="the known-good raw .bin (default: the usual one)")
    cmp_.add_argument("--bytes", type=int, default=40,
                      help="how many differing runs to print in full")
    cmp_.set_defaults(fn=cmd_compare)
    mf = sub.add_parser("manifest")
    mf.add_argument("--iso", default=argparse.SUPPRESS,
                    help="the known-good raw .bin to describe")
    mf.add_argument("--out", default=None,
                    help="where to write it (default: the world's data dir)")
    mf.set_defaults(fn=cmd_manifest)
    vr = sub.add_parser("variant")
    vr.add_argument("--iso", default=argparse.SUPPRESS,
                    help="a converted image to MEASURE and allow")
    vr.add_argument("--against", default=None, help="the known-good raw .bin")
    vr.add_argument("--name", default=None, help="what to call this variant")
    vr.add_argument("--manifest", default=None)
    vr.set_defaults(fn=cmd_variant)
    ly = sub.add_parser("layout")
    ly.add_argument("--sample", type=int, default=768,
                    help="how many real sectors to re-seal and compare "
                         "(default 768, ~2ms each)")
    ly.add_argument("--out", default=None)
    ly.add_argument("--sample-out", default=None,
                    help="where to write the raw-sector fixture")
    ly.set_defaults(fn=cmd_layout)
    li = sub.add_parser("list")
    li.add_argument("--only", default="")
    li.set_defaults(fn=cmd_list)
    ve = sub.add_parser("verify")
    ve.add_argument("--show-missing", action="store_true")
    ve.set_defaults(fn=cmd_verify)
    ar = sub.add_parser("archive")
    ar.add_argument("--out", default=None,
                    help="where to write the header+pool+directory fixture")
    ar.set_defaults(fn=cmd_archive)
    iv = sub.add_parser("inventory")
    iv.add_argument("--verbose", action="store_true", help="list textures too")
    iv.add_argument("--out", default=None)
    iv.set_defaults(fn=cmd_inventory)
    mx = sub.add_parser("matrix")
    mx.add_argument("--iso", default=None)
    mx.add_argument("--dump", default=None)
    mx.add_argument("--out", default=None)
    mx.set_defaults(fn=cmd_matrix)
    co = sub.add_parser("costume")
    co.add_argument("donor", help="e.g. ghost, or safari")
    co.add_argument("--prefix", default="costume\\")
    co.add_argument("--also", action="append", default=None,
                    help="an exact asset name outside --prefix to include too. "
                         "Repeatable. COSTUME_EXTRAS already covers the ones "
                         "that are known.")
    co.add_argument("--dedupe", default=None,
                    help="a resident package (e.g. safari) whose names ours "
                         "must not collide with. Renames the clashes and "
                         "patches the CRC references inside the assets.")
    co.add_argument("--out", default=None)
    co.set_defaults(fn=cmd_costume)
    pk = sub.add_parser("pak")
    pk.add_argument("path", help="an extracted .ps2")
    pk.set_defaults(fn=cmd_pak)
    ex = sub.add_parser("extract")
    ex.add_argument("name")
    ex.add_argument("--out", default=None)
    ex.set_defaults(fn=cmd_extract)
    As = sub.add_parser("asset")
    As.add_argument("pkg")
    As.add_argument("asset")
    As.add_argument("--out", default=None)
    As.set_defaults(fn=cmd_asset)
    return ap


def main():
    args = _build_parser().parse_args()
    return args.fn(args)



# =========================================================== THE 121 MATRIX
#
# Every one of the eleven live costumes against every one of the eleven booth
# levels, checked OFFLINE against the disc. This exists so that his emulator
# time goes on combinations that are actually interesting rather than on 121
# runs, and so that a combination which cannot work is known before he loads it.
#
# What it can settle without the game:
#   * does the donor package carry the costume's actors and its five particle
#     bitmaps at all
#   * which asset names COLLIDE with the target level's package -- measured
#     against every name in that package, not just the costume\ ones, because
#     the global lookup is keyed on the hash alone and does not care about the
#     prefix
#   * whether a dedupe alias would itself collide
#   * how big the built package is, in bytes and sectors
#
# What it cannot settle: whether the model renders. That needs a run, and the
# `plan` output picks which runs are worth doing.
MATRIX_COSTUME = {
    0x0: ("ninja", 10), 0x1: ("cowboy", 16), 0x3: ("reindeer", 3),
    0x5: ("aquasurfer", 6), 0x6: ("rapper", 9), 0x7: ("werewolf", 14),
    0x9: ("indy", 15), 0xA: ("tarzan", 18), 0xB: ("snowboarder", 4),
    0xC: ("swat", 11), 0xD: ("skater", 5),
}
# The five removal-particle bitmaps per costume, decoded from LoadCostumeBits'
# cases at 0x0049D6B0 -- see the handoff, section 1b. Recorded here so the
# matrix can say whether a donor package actually carries them.
MATRIX_BITS = {
    0x3: ["rednose", "snowbit01", "snowbit02", "snowbit03", "spottypants"],
    0xB: ["beanie", "skigogs", "snowbit03", "snowjoke", "spottypants"],
    0xD: ["larmpad", "rarmpad", "spottypants", "thawk", "yellacap"],
    0x5: ["aquatrunks", "fishyellow", "goldnugget03", "raybanspecs", "starfish"],
    0x6: ["basketball", "blaccap", "jordan", "sneaker", "spottypants"],
    0x0: ["bandana", "ninjajacket", "ninjapants", "shurikan", "spottypants"],
    0xC: ["barmpad", "capswat", "cheese", "swatbackpack", "swatshades"],
    0x7: ["eyeball", "othereyeball", "spottypants", "toothy", "werepants"],
    0x9: ["adder", "diamond", "indyhat", "necklace", "spottypants"],
    0x1: ["banditohat", "banditomask", "bullet", "cowbelt", "goldnugget03"],
    0xA: ["caterpillar", "leafgreen", "leaftree", "tarzanbra", "tarzanpants"],
}


def _all_names(blob):
    """Every name in a package, lowercased. Collisions do not respect prefix."""
    return {nm.lower() for _k, _sz, _o, nm in pak_entries(blob) if nm}


def cmd_matrix(args):
    disc = Disc(find_iso(args.iso))
    table, tbl = game_table(args.dump)
    if tbl is None:
        disc.close()
        sys.exit("  need ee_dump.bin for the CRC table")
    arc_lba, arc_size = find_archive(disc)
    arc_sect = arc_size // USER

    cache = {}

    def pkg(name):
        if name not in cache:
            blob, _rel, sz = package(disc, name + ".ps2", table, tbl, arc_lba,
                                     arc_sect)
            if blob is None:
                sys.exit(f"  {name}.ps2 is not in the game's table")
            cache[name] = blob
            print(f"    read {name}.ps2  {sz} bytes")
        return cache[name]

    levels = sorted(MATRIX_COSTUME[c][1] for c in MATRIX_COSTUME)
    print(f"\n  reading the {len(levels)} level packages once each:")
    for lv in levels:
        pkg(LEVEL_PACKAGE[lv])
    disc.close()

    pfx = b"costume\\"
    out = {"costumes": {}, "levels": {str(l): LEVEL_PACKAGE[l] for l in levels},
           "matrix": {}}
    print(f"\n  {len(MATRIX_COSTUME)} costumes x {len(levels)} levels "
          f"= {len(MATRIX_COSTUME) * len(levels)} combinations\n")

    for cid in sorted(MATRIX_COSTUME):
        cname, home = MATRIX_COSTUME[cid]
        donor = pkg(LEVEL_PACKAGE[home])
        ents = pak_entries(donor)
        extras = pak_extras(donor)
        picked = [(nm, donor[o:o + esz], extras[k])
                  for k, esz, o, nm in sorted(ents, key=lambda t: t[2])
                  if nm.lower().startswith(pfx)]
        actors = [nm.decode("latin-1") for nm, _b, ex in picked if ex[0] == 1]
        bits = MATRIX_BITS[cid]
        have_bits = {b: any(nm.decode("latin-1").lower()
                            == f"costume\\{b}.bmp" for nm, _b, _e in picked)
                     for b in bits}
        out["costumes"]["0x%X" % cid] = {
            "name": cname, "home": home, "package": LEVEL_PACKAGE[home],
            "assets": len(picked), "actors": actors,
            "bits": bits,
            "bits_missing": [b for b, ok in have_bits.items() if not ok],
        }
        for lv in levels:
            ref = _all_names(pkg(LEVEL_PACKAGE[lv]))
            deduped, renames, _report = dedupe(list(picked), ref, tbl)
            alias_clash = sorted(a.decode("latin-1") for a in renames.values()
                                 if a.lower() in ref)
            built = build_pak(deduped, tbl, unit=pak_unit(donor), align=2048,
                              tags=tag_block([n for n, _b, _e in deduped]))
            key = "0x%X/%d" % (cid, lv)
            out["matrix"][key] = {
                "costume": cname, "level": lv, "vanilla": lv == home,
                "bytes": len(built), "sectors": (len(built) + 2047) // 2048,
                "collisions": sorted(n.decode("latin-1")
                                     for n in renames),
                "alias_clash": alias_clash,
            }
    path = args.out or os.path.join(HERE, "tools", "data",
                                    "taz_costume_matrix.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1, sort_keys=True)

    # the readable summary
    print("  bytes of the built package, per costume x level "
          "(* = vanilla, ! = an alias still collides)\n")
    print("            " + "".join(f"{lv:>8}" for lv in levels))
    worst = []
    for cid in sorted(MATRIX_COSTUME):
        cname, home = MATRIX_COSTUME[cid]
        row = f"    {cname:<10}"
        for lv in levels:
            m = out["matrix"]["0x%X/%d" % (cid, lv)]
            mark = "*" if m["vanilla"] else ("!" if m["alias_clash"] else " ")
            row += f"{m['bytes'] // 1024:>7}K{mark}"
            if m["alias_clash"]:
                worst.append((cname, lv, m["alias_clash"]))
        print(row)
    print()
    nc = {}
    for k, m in out["matrix"].items():
        nc[len(m["collisions"])] = nc.get(len(m["collisions"]), 0) + 1
    print("  name collisions per combination: "
          + ", ".join(f"{n} collision(s) x{c}" for n, c in sorted(nc.items())))
    mb = [(c["name"], c["bits_missing"]) for c in out["costumes"].values()
          if c["bits_missing"]]
    print("  costumes missing a particle bitmap: "
          + (", ".join(f"{n} ({', '.join(m)})" for n, m in mb) or "none"))
    if worst:
        print("  *** alias still collides -- these need a different tag:")
        for cname, lv, cl in worst:
            print(f"      {cname} into level {lv}: {cl}")
    print(f"\n  -> {path}")
    print("  Send that file back and the test plan comes out of it.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
