#!/usr/bin/env python3
r"""taz_elf.py -- section 4.3. The level-keyed tables inside SLUS_202.36.

    py -3.13 tools\taz_elf.py check      offline, on a synthetic ELF, and on
                                         the real one if it has been extracted
                                         (taz_iso.py extract SLUS_202.36)

WHAT `0x004A1BE0` ACTUALLY IS -- MEASURED, session 19
-----------------------------------------------------
`TAZ_ISO_PATCHER.md` section 4.3 called it the "voice" table and assumed it
held a costume id per level, like the other three. It does not. **It holds a
POINTER PER LEVEL to a small per-costume code stub**, and each stub names its
own costume's wavs as `lui`/`addiu` immediates into a 16-byte-stride string
table at `0x004A19E8`:

    lvl  3 zoohub   reindeer     0x0021DECC  20B  reindeerbells.wav
    lvl  5 safari   skater       0x0021DEE0  40B  tazskate_1.wav   _2
    lvl  6 aqua     aquasurfer   0x0021DF08  40B  tazsurf_1.wav    _2
    lvl  4 icedome  snowboarder  0x0021DF30  40B  tazsnowboard_1.wav _2
    lvl  9 deptstr  rapper       0x0021DF58  64B  hiphoptaz.wav tazrap_1 _2
    lvl 10 museum   ninja        0x0021DF98  40B  tazninja_1.wav   _2
    lvl 11 contruct swat         0x0021DFC0  40B  tazswat_1.wav    _2
    lvl 16 grandc   cowboy       0x0021DFE8  40B  tazbandit_1.wav  _2
    lvl 15 goldmine indy         0x0021E010  40B  tazindy_1.wav    _2
    lvl 14 ghost    werewolf     0x0021E038  40B  tazwerewolf_1_alt 1.wav _2
    lvl 18 tazhub   tarzan       0x0021E060  40B  taztarzan_1.wav  _2

The stubs sit contiguously in the same order as the string table, so a scan
that does not bound each one at the NEXT one's address reads straight through
into its neighbours. It did, twice, before that table was right -- which is
why `stub_names` takes an explicit end and never guesses one.

WHY THIS MODULE EXISTS AT ALL, AND WHY IT IS ONLY ELEVEN WORDS
--------------------------------------------------------------
Section 4.1 gives a level another costume's cossie PACKAGE. A cossie bank's
wavs are named after the COSTUME (`tazrap_1.wav`, `tazsurf_1.wav`), so a
repointed bank supplies the DONOR'S names -- and until something asks for
those names the costume is SILENT, not wrong-voiced. The thing that asks is
the stub above. **Writing aqua's stub address into `voice[9 - 3]` makes
Looningdale's ask for `tazsurf_1.wav`, which 4.1 has already put there.**

So the audible half of section 4.3 is eleven words and needs neither 4.2 nor
the other three tables. The other thirty-three wait for 4.2, as planned.

NOTHING HERE IS HARDCODED FROM THE MEASUREMENT ABOVE
-----------------------------------------------------
The table above is the record; the code does not read it. `stubs()` derives
"which stub belongs to which costume" from the ELF BEING PATCHED, via
`HOME_LEVEL`: the stub for the aquasurfer is whatever `voice[6 - 3]` says,
because level 6 is the aquasurfer's home. A disc revision that moved the code
still patches correctly, and one whose table does not look like a table is
refused rather than written to.
"""

import argparse
import json
import os
import struct
import sys

from ._paths import HERE, DEV_ROOT

from .taz_iso import (COSTUME_NAME, LEVEL_PACKAGE, SHUFFLE_LEVELS,   # noqa: E402
                     SHUFFLE_POOL, find_iso, Disc, walk)
from .taz_voice import HOME_LEVEL                                # noqa: E402

ELF_NAME = "SLUS_202.36"
VOICE_TABLE = 0x004A1BE0        # indexed level - 3

# THE FOUR LEVEL-KEYED TABLES -- section 4.3. All four are indexed `level - 3`
# and all four hold a POINTER PER LEVEL to a small per-costume stub, which is
# the shape section 4.3a measured for `voice` and session 21 confirmed for the
# other three. Verified against the real SLUS_202.36: for every costume, and
# for all four tables, `table[home(costume) - 3]` is exactly the address
# `costume_data.COSTUME_ROWS` records -- **44 of 44 words, two readings of
# the same thing out of two different files.** So the machinery `voice`
# needed generalises with no new measurement.
#
#     grant   what the booth hands out
#     parts   which ACTORS the costume is made of -- the one that makes a
#             moved model visible, and the reason step 1 alone shows nothing
#     anim    the animation set, which is what section 0f's attack sound
#             turned out to hang off
#     voice   section 4.3a, shipped in session 20
TABLES = {
    "grant": 0x0049CAA0,
    "parts": 0x0049D6B0,
    "anim": 0x004A1B70,
    "voice": VOICE_TABLE,
}
# The three that name assets in the LEVEL PACKAGE, and therefore must move
# EXACTLY WHEN THE MODELS DO. Patching these without section 4.2 step 1 asks a
# level for actors its package does not hold; moving the models without
# patching these asks for the actors the package no longer holds. Either half
# alone is worse than neither, which is why `taz_build` gates them together.
MODEL_TABLES = ("grant", "parts", "anim")
CODE_LO, CODE_HI = 0x00100000, 0x00500000

_fails = 0


def check(label, ok, note=""):
    global _fails
    if not ok:
        _fails += 1
    print(f"    {'ok  ' if ok else 'FAIL'}  {label}" + (f"   [{note}]" if note else ""))
    return ok


class Elf:
    """SLUS_202.36, addressed by virtual address rather than file offset.

    A RAM dump makes this look unnecessary -- `ee_dump.bin` loads at 0 and
    file offset == address, which is how every measurement in this project
    was taken. The FILE is an ELF32 and its `0x004A1BE0` is somewhere else
    entirely, so a patcher that reused the dump's arithmetic would write into
    the middle of something. The mapping comes from the program headers.
    """

    def __init__(self, blob):
        self.blob = bytearray(blob)
        if self.blob[:4] != b"\x7fELF":
            raise ValueError("not an ELF -- is this really SLUS_202.36?")
        if self.blob[4] != 1 or self.blob[5] != 1:
            raise ValueError(f"ELF class {self.blob[4]}, data {self.blob[5]}: "
                             f"this reader is 32-bit little-endian only, "
                             f"which is what a PS2 executable is")
        machine = struct.unpack_from("<H", self.blob, 0x12)[0]
        if machine != 8:
            raise ValueError(f"e_machine {machine}, not 8 (MIPS)")
        self.entry = struct.unpack_from("<I", self.blob, 0x18)[0]
        phoff = struct.unpack_from("<I", self.blob, 0x1C)[0]
        phentsize = struct.unpack_from("<H", self.blob, 0x2A)[0]
        phnum = struct.unpack_from("<H", self.blob, 0x2C)[0]
        self.segments = []
        for i in range(phnum):
            p = phoff + i * phentsize
            typ, off, vaddr, _pa, filesz, memsz = struct.unpack_from(
                "<6I", self.blob, p)
            if typ == 1 and filesz:                 # PT_LOAD with contents
                self.segments.append((vaddr, off, filesz, memsz))
        if not self.segments:
            raise ValueError("no loadable segment with file contents")

    def off(self, vaddr, size=4):
        """The file offset of a virtual address, or a refusal.

        A vaddr inside a segment's memsz but past its filesz is .bss -- real
        memory at run time, no bytes in the file. Writing there is impossible
        and reading it would silently give the next segment's data, so it is
        told apart from a plain miss.
        """
        for va, off, filesz, memsz in self.segments:
            if va <= vaddr < va + filesz:
                if vaddr + size > va + filesz:
                    raise ValueError(f"0x{vaddr:08X}+{size} runs off the end "
                                     f"of its segment")
                return off + (vaddr - va)
            if va <= vaddr < va + memsz:
                raise ValueError(
                    f"0x{vaddr:08X} is in .bss -- it exists at run time and "
                    f"has no bytes in the file, so it cannot be patched")
        raise ValueError(f"0x{vaddr:08X} is in no loadable segment")

    def u32(self, vaddr):
        return struct.unpack_from("<I", self.blob, self.off(vaddr))[0]

    def put_u32(self, vaddr, value):
        struct.pack_into("<I", self.blob, self.off(vaddr), value)

    def cstr(self, vaddr, limit=64):
        o = self.off(vaddr, 1)
        end = self.blob.find(b"\x00", o, o + limit)
        return bytes(self.blob[o:end if end >= 0 else o + limit])

    def bytes(self):
        return bytes(self.blob)


# ------------------------------------------------------------- the table
def slot(level, table="voice"):
    """Where a level's word lives. All four tables are indexed `level - 3`."""
    return TABLES[table] + (level - 3) * 4


def stubs(elf, table="voice"):
    """{costume id: stub address}, read out of the ELF rather than recorded.

    A costume's stub is whatever its HOME level's word points at, because on
    a stock disc every level grants its own costume. So this is self-
    describing: it needs no address from the measurement in the docstring,
    and it is checked for being a plausible table before anything is written.

    The same reading works for all four tables, which is what session 21
    checked rather than assumed -- 44 of 44 words against `COSTUME_ROWS`.
    """
    out = {}
    for cid, home in HOME_LEVEL.items():
        addr = elf.u32(slot(home, table))
        if not CODE_LO <= addr < CODE_HI:
            raise ValueError(
                f"{table}[{home} - 3] is 0x{addr:08X}, which is not a code "
                f"address. This does not look like the table section 4.3a "
                f"measured; refusing to patch a disc revision I cannot read.")
        out[cid] = addr
    if len(set(out.values())) != len(out):
        dupes = [f"{COSTUME_NAME[c]}=0x{a:08X}" for c, a in sorted(out.items())]
        raise ValueError(f"two costumes share a {table} stub, so the table is "
                         f"not one stub per costume: {dupes}")
    return out


def stub_names(elf, addr, end):
    """The wav names a stub builds, in order. `end` is REQUIRED.

    The eleven stubs are laid out contiguously, so a scan with no upper bound
    runs into the next stub and reports its names too -- which reads exactly
    like a costume with more lines than it has. Bound it at the next stub's
    address and there is nothing to get wrong.
    """
    names, hi = [], None
    for at in range(addr, end, 4):
        w = elf.u32(at)
        op = w >> 26
        if op == 0x0F:                                  # lui rt, imm
            hi = (w & 0xFFFF, (w >> 16) & 0x1F)
        elif op == 0x09 and hi and ((w >> 21) & 0x1F) == hi[1]:   # addiu
            imm = w & 0xFFFF
            imm -= 0x10000 if imm >= 0x8000 else 0
            target = (hi[0] << 16) + imm
            try:
                s = elf.cstr(target)
            except ValueError:
                continue
            if s.lower().endswith(b".wav") and s not in names:
                names.append(s)
    return names


def stub_bounds(table):
    """{stub address: where it ends} -- the next stub, in address order."""
    order = sorted(set(table.values()))
    end = {}
    for i, a in enumerate(order):
        end[a] = order[i + 1] if i + 1 < len(order) else a + 0x40
    return end


def voices(elf, costume_map):
    """What each level's voice word should become. Decides, writes nothing.

    Returns [(level, costume, old, new, names)].
    """
    missing = sorted(set(SHUFFLE_LEVELS) - set(costume_map))
    if missing:
        raise ValueError(f"costume_map is missing level(s) {missing}")
    table = stubs(elf)
    end = stub_bounds(table)
    rows = []
    for level in SHUFFLE_LEVELS:
        cid = costume_map[level]
        if cid not in table:
            raise ValueError(f"level {level}: costume 0x{cid:X} has no home "
                             f"level, so it has no voice stub")
        new = table[cid]
        rows.append((level, cid, elf.u32(slot(level)), new,
                     stub_names(elf, new, end[new])))
    return rows


def apply_voices(elf, costume_map):
    """Write the eleven words. Returns the same rows `voices` decided."""
    rows = voices(elf, costume_map)
    for level, _cid, _old, new, _names in rows:
        elf.put_u32(slot(level), new)
    return rows


def table_rows(elf, costume_map, table):
    """What each level's word in `table` should become. Writes nothing.

    Returns [(level, costume, old, new)]. Same decision as `voices` makes for
    the voice table, and deliberately the same shape so a caller can report
    all four the same way.
    """
    missing = sorted(set(SHUFFLE_LEVELS) - set(costume_map))
    if missing:
        raise ValueError(f"costume_map is missing level(s) {missing}")
    st = stubs(elf, table)
    rows = []
    for level in SHUFFLE_LEVELS:
        cid = costume_map[level]
        if cid not in st:
            raise ValueError(f"level {level}: costume 0x{cid:X} has no home "
                             f"level, so it has no {table} stub")
        rows.append((level, cid, elf.u32(slot(level, table)), st[cid]))
    return rows


def apply_models(elf, costume_map):
    """Write the THIRTY-THREE words that make a moved model visible.

    `grant`, `parts` and `anim` -- section 4.3's other three tables. Returns
    {table: rows}.

    **THIS IS HALF OF A PAIR AND MUST NOT BE SHIPPED ALONE.** `parts` names
    the ACTORS a costume is built from, and those actors live in the LEVEL
    package. So:

        models moved, parts unpatched   the level is asked for the actors it
                                        no longer holds -- the costume is
                                        MISSING rather than swapped
        parts patched, models unmoved   the level is asked for actors it never
                                        held -- the same failure, from the
                                        other side

    Either half alone is worse than neither, which is why `taz_build` gates
    these on the same switch that moves the models and why `--no-models`
    leaves all thirty-three alone. The voice table is NOT in here: its stubs
    name wavs in a SOUND bank, which section 4.1 moves independently, and that
    is exactly why the voice slice could ship in session 20 without this.
    """
    out = {}
    for table in MODEL_TABLES:
        rows = table_rows(elf, costume_map, table)
        for level, _cid, _old, new in rows:
            elf.put_u32(slot(level, table), new)
        out[table] = rows
    return out


# ------------------------------------------------------ the save checksum
#
# The load half of the memory card race SaveWatch (game.py) closes from the
# client side. On load, 0x0027B150 takes the CRC of the file it just read and
#
#     0x0027B178   bne v0, v1, 0x0027B1E0      (0x14430019)
#
# sends any mismatch to "*** WARNING *** save data is corrupt.", which resets
# the file to defaults and shows "Load failed! Check memory card". A file the
# client wrote into mid-save fails exactly that way -- and nothing is wrong
# with it except the checksum: the bytes on the card are the ones the client
# meant to write.
#
# Nopping the branch makes the load take the valid path either way. The cost
# is that a genuinely damaged file now loads instead of being refused -- and
# on a PCSX2 card file, where the card itself has ECC and is rewritten whole,
# that is a far rarer thing than the race this answers.
SAVE_CRC_CHECK = 0x0027B178
SAVE_CRC_BNE = 0x14430019           # bne v0, v1, 0x0027B1E0


def apply_save_check(elf):
    """Let a save whose checksum does not match load anyway. Returns notes.

    Checks the word first and leaves anything unexpected alone -- the address
    is only right for the executable it was read from.
    """
    try:
        word = elf.u32(SAVE_CRC_CHECK)
    except ValueError as exc:
        return [f"save checksum: {exc} -- NOT patched"]
    if word == NOP:
        return ["save checksum: already off"]
    if word != SAVE_CRC_BNE:
        return [f"save checksum: 0x{SAVE_CRC_CHECK:08X} holds 0x{word:08X}, "
                f"not the expected 0x{SAVE_CRC_BNE:08X} -- left alone, NOT "
                f"patched"]
    elf.put_u32(SAVE_CRC_CHECK, NOP)
    return []


def elf_on_disc(disc):
    """(iso path, bytes) for the executable, whatever the disc calls it."""
    hit = [(n, lba, sz) for n, lba, sz in walk(disc)[0]
           if n.split("/")[-1].upper().replace(".", "") == ELF_NAME.replace(".", "")
           or n.split("/")[-1].upper() == ELF_NAME]
    if not hit:
        raise ValueError(f"{ELF_NAME} is not on this disc")
    name, lba, size = hit[0]
    return name, disc.read(lba, size)


# ------------------------------------------------------------------- check
def _fake_elf():
    """A minimal PS2-shaped ELF: one PT_LOAD, a voice table, eleven stubs.

    Built from the standard's literals rather than this module's constants,
    and laid out the way the real one is -- stubs contiguous, in string-table
    order -- because that adjacency is the thing `stub_names` has to survive.
    """
    base = 0x00100000
    size = 0x00420000                       # enough to hold 0x004A1BE0
    img = bytearray(size)

    strings, at = {}, 0x004A19E8 - base
    for cid in sorted(HOME_LEVEL, key=lambda c: HOME_LEVEL[c]):
        # the reindeer's is spelled differently in the real ELF too -- it is
        # a sound effect, not a voice line, and level 3's stub names it
        # directly. The fixture copies that rather than smoothing it over.
        nm = (b"reindeerbells.wav" if COSTUME_NAME[cid] == "reindeer"
              else f"taz{COSTUME_NAME[cid]}_1.wav".encode())
        strings[cid] = base + at
        img[at:at + len(nm)] = nm
        at += 16 if len(nm) < 16 else 32

    stub_at = 0x0021DECC - base
    where = {}
    for cid in sorted(HOME_LEVEL, key=lambda c: HOME_LEVEL[c]):
        where[cid] = base + stub_at
        v = strings[cid]
        hi, lo = (v >> 16) & 0xFFFF, v & 0xFFFF
        if lo >= 0x8000:
            hi += 1
        struct.pack_into("<I", img, stub_at, 0x3C040000 | hi)        # lui a0
        struct.pack_into("<I", img, stub_at + 4, 0x24840000 | lo)    # addiu a0
        struct.pack_into("<I", img, stub_at + 8, 0x03E00008)         # jr ra
        stub_at += 0x28

    for level, cid in ((lv, c) for c, lv in HOME_LEVEL.items()):
        struct.pack_into("<I", img, slot(level) - base, where[cid])

    # THE OTHER THREE TABLES. The fixture has to have them or the fake is
    # LESS capable than the real thing in exactly the place the new code
    # reads -- and `patch_image` would then be exercised only on a disc where
    # `apply_models` refuses. Their stubs carry no names, because nothing
    # reads names out of them; what matters is that each is a distinct code
    # address and that `table[home - 3]` is its own costume's, which is the
    # property `stubs` relies on.
    other_at = 0x001C9AC4 - base
    for table in MODEL_TABLES:
        spot = {}
        for cid in sorted(HOME_LEVEL, key=lambda c: HOME_LEVEL[c]):
            spot[cid] = base + other_at
            struct.pack_into("<I", img, other_at, 0x03E00008)         # jr ra
            other_at += 0x14
        for level, cid in ((lv, c) for c, lv in HOME_LEVEL.items()):
            struct.pack_into("<I", img, slot(level, table) - base, spot[cid])

    # THE SPECIALS TABLE -- indy's flying hat. Same argument as the three
    # above: without it the fake is less capable than the real thing exactly
    # where `hat_rows` reads, so the offline suite would only ever see the
    # refusal path and the happy path would first run on a disc. Level 15's
    # arm NAMES the hat, because that string is the whole check; one other
    # level owns an arm of its own so the refusal has something real to
    # refuse, and everything else is the no-op.
    # THE SPECIALS TABLE -- indy's flying hat. Same argument as the three
    # above: without it the fake is less capable than the real thing exactly
    # where `hat_rows` reads, so the offline suite would only ever see the
    # refusal path and the happy path would first run on a disc. Level 15's
    # arm NAMES the hat, because that string is the whole check; one other
    # level owns an arm of its own so the refusal has something real to
    # refuse, and everything else is the no-op.
    #
    # SESSION 26 RESHAPED THEM. These arms used to end `jr ra`, which is not
    # what the real table holds and not something a trampoline can be built
    # from -- so the fixture could only ever exercise the refusal, which is
    # the failure the note above describes, arrived at from the other side.
    # They are now CASE LABELS: a prologue that reaches a shared tail, with
    # indy's branching into a LoadActor call it shares with another arm,
    # because that shared call is the one shape `arm_body` has to get right.
    hat_str = 0x004A2F20
    img[hat_str - base:hat_str - base + len(HAT_ASSET)] = HAT_ASSET
    s_base, s_n, s_bias = SPECIAL_TABLE
    noop_arm, home_arm, other_arm = 0x002278F0, 0x00227374, 0x0022778C

    def _put(at, *words):
        for k, w in enumerate(words):
            struct.pack_into("<I", img, at - base + k * 4, w & 0xFFFFFFFF)

    def _bz(at, target):
        """`beq zero, zero, target` sitting at `at` -- an arm's way out."""
        return 0x10000000 | (((target - (at + 4)) // 4) & 0xFFFF)

    def _bs0z(at, target):
        """`beq s0, zero, target` -- the conditional way out the DJ's draw
        arm has, and the one thing a trampoline has to RELOCATE."""
        return 0x12000000 | (((target - (at + 4)) // 4) & 0xFFFF)

    hi, lo = (hat_str >> 16) & 0xFFFF, hat_str & 0xFFFF
    if lo >= 0x8000:
        hi += 1
    _put(noop_arm, 0x2402FFFF, 0x17C20003)                # the shared tail
    _put(other_arm,
         0x3C040000 | hi,                                 # lui a0, hi
         0x0C08F10C,                                      # jal 0x0023C430
         0x0000302D,                                      #   move a2, zero
         _bz(other_arm + 12, noop_arm),                   # -> the tail
         0x00000000)
    _put(home_arm,
         0x3C02003D,                                      # lui v0, 0x3D
         0x3C040000 | hi,                                 # lui a0, hi(hat)
         0xAC4012C8,                                      # sw zero, 0x12C8(v0)
         0x24840000 | lo,                                 # addiu a0, a0, lo
         _bz(home_arm + 16, other_arm + 4),               # -> the SHARED jal
         0x2645C4E0)                                      #   addiu a1, s2, ..
    for i2 in range(s_n):
        lv = i2 + s_bias
        arm = (home_arm if lv == HAT_HOME
               else other_arm if lv == 18 else noop_arm)
        struct.pack_into("<I", img, s_base + i2 * 4 - base, arm)

    # THE DJ'S TWO ARM TABLES AND HIS WAVE TEST -- session 26, and the same
    # argument a third time. `blast_rows` plans a trampoline per conflicting
    # arm and rewrites the buffer's level test; none of that had a fixture,
    # so all of it would have run first on a disc.
    d_base, d_n, d_bias = BLAST_DRAW
    u_base, u_n, u_bias = BLAST_UPDATE
    d_tail, d_home, d_other = 0x00227E44, 0x00227E34, 0x00227D9C
    u_tail, u_home, u_other = 0x00228420, 0x00228414, 0x002283F4
    _put(d_tail, 0x3C02003D, 0x8C431298)                  # the shared tail
    _put(d_home,
         _bs0z(d_home, d_tail),                           # nothing to draw ->
         0x3C020040,                                      #   (delay slot)
         0x0C07C4BC,                                      # jal 0x001F12F0
         0x8C44F070)                                      #   lw a0, -0xF90(v0)
    _put(d_other,
         _bs0z(d_other, d_tail + 4),
         0x3C02003D,
         0x0C05EA4A,                                      # jal -- this level's
         0x00000000,                                      #   own effect
         _bz(d_other + 16, d_tail + 4),
         0x3C02003D)
    _put(u_tail, 0x3C03003D, 0x8C621298)
    _put(u_home, 0x3C020040, 0x0C07C35E, 0x8C44F070)      # falls into the tail
    _put(u_other,
         0x3C02003D,
         0x8C4312C8,
         0x10600000 | (((u_tail + 4 - (u_other + 12)) // 4) & 0xFFFF),
         0x3C03003D,
         0x0C08A244,
         0x00000000,
         _bz(u_other + 24, u_tail + 4),
         0x3C03003D)
    for i2 in range(d_n):
        lv = i2 + d_bias
        struct.pack_into("<I", img, d_base + i2 * 4 - base,
                         d_home if lv == BLAST_HOME
                         else d_other if lv == 15 else d_tail)
    for i2 in range(u_n):
        lv = i2 + u_bias
        struct.pack_into("<I", img, u_base + i2 * 4 - base,
                         u_home if lv == BLAST_HOME
                         else u_other if lv in (3, 10, 15) else u_tail)
    # ...and the five words of the wave buffer's level test, at the addresses
    # the real one has them, so `wave_rows` is exercised rather than refused.
    _put(BLAST_IMM, BLAST_IMM_WORD)
    _put(BLAST_TEST, BLAST_TEST_WORD, BLAST_IMM_B_WORD, BLAST_ELSE_WORD,
         BLAST_RA_WORD)
    _put(0x00243370, 0x24041940)                          # the allocation
    _put(0x002433D4, 0x7BB40040)                          # the epilogue
    # ...and tarzan's drop height, for the same reason a third time: without
    # it `apply_elephant` can only ever be exercised on the refusal path.
    _put(ELEPHANT_AT, *ELEPHANT_WORDS)

    ph = struct.pack("<8I", 1, 0x100, base, base, size, size, 5, 0x10)
    hdr = bytearray(0x34)
    hdr[0:4] = b"\x7fELF"
    hdr[4:8] = bytes((1, 1, 1, 0))
    struct.pack_into("<HHI", hdr, 0x10, 2, 8, 1)          # ET_EXEC, MIPS, v1
    struct.pack_into("<III", hdr, 0x18, base, 0x34, 0)    # entry, phoff
    struct.pack_into("<HHHH", hdr, 0x28, 0x34, 0x20, 1, 0)
    return bytes(hdr).ljust(0x34, b"\x00") + ph.ljust(0x100 - 0x34, b"\x00") \
        + bytes(img), where


def _edges_into(elf, addrs, lo=CODE_LO, hi=0x004C5000):
    """{address: the set of instructions that branch or jump to it}.

    A patch that replaces a branch leaves what came after it unreachable
    only if nothing ELSE could arrive there. This answers that by reading
    the whole text rather than by reasoning about it.
    """
    want, out = set(addrs), {}
    for at in range(lo, hi, 4):
        try:
            w = elf.u32(at)
        except ValueError:
            break
        op = w >> 26
        if op in (0x01, 0x04, 0x05, 0x06, 0x07, 0x14, 0x15, 0x16, 0x17):
            t = _branch_target(at, w)
        elif op in (0x02, 0x03):
            t = ((at + 4) & 0xF0000000) | ((w & 0x03FFFFFF) << 2)
        else:
            continue
        if t in want:
            out.setdefault(t, set()).add(at)
    return out


def _elephant_badrow(elf, costume_map, catchers):
    """What a row naming a keeper that is not in the file comes back with."""
    global ELEPHANT_ROOMS
    keep = ELEPHANT_ROOMS
    try:
        ELEPHANT_ROOMS = ((keep[0][0], "no such keeper", 300.0, 2000.0),)
        return " ".join(elephant_rows(elf, costume_map, catchers)[1]) or ""
    finally:
        ELEPHANT_ROOMS = keep


def _elephant_refused(elf, costume_map, catchers):
    """Did it decline, say why, and leave the drop height alone?"""
    was = elf.u32(ELEPHANT_AT)
    writes, notes = apply_elephant(elf, costume_map, catchers)
    return (not writes and elf.u32(ELEPHANT_AT) == was
            and any("refusing to write it" in n for n in notes))


def _mask_of(elf):
    """The level bitmask out of a patched wave trampoline -- read back from
    the executable rather than remembered, so the check reads what the game
    will read."""
    at = ((elf.u32(BLAST_TEST) & 0x03FFFFFF) << 2) | ((BLAST_TEST + 4) & 0xF0000000)
    return ((elf.u32(at + 8) & 0xFFFF) << 16) | (elf.u32(at + 12) & 0xFFFF)


def _dirty(blob, vaddr):
    """The same ELF with one byte of the free region no longer free."""
    e = Elf(blob)
    e.put_u32(vaddr, 0xDEADBEEF)
    return e


def _word(blob, vaddr, value):
    """The same ELF with one instruction replaced."""
    e = Elf(blob)
    e.put_u32(vaddr, value)
    return e


def _note_only(elf, costume_map, slot_at):
    """Did `apply_blast` decline that one arm with a note and leave it?"""
    was = elf.u32(slot_at)
    _lv, _w, notes = apply_blast(elf, costume_map)
    return (elf.u32(slot_at) == was
            and any("left alone" in n for n in notes))


def _wave_refused(elf, costume_map):
    """Did `wave_rows` decline, say why, and leave the test alone?"""
    was = elf.u32(BLAST_TEST)
    _lv, _w, notes = apply_blast(elf, costume_map)
    return (elf.u32(BLAST_TEST) == was
            and any("refusing to write it" in n for n in notes))


def cmd_check(args=None):
    blob, where = _fake_elf()
    e = Elf(blob)

    print("\n  a virtual address is not a file offset\n")
    check("the synthetic ELF parses and has one loadable segment",
          len(e.segments) == 1, str([hex(s[0]) for s in e.segments]))
    check("0x004A1BE0 maps to a file offset that is NOT itself, which is the "
          "whole reason this class exists",
          e.off(VOICE_TABLE) != VOICE_TABLE,
          f"vaddr 0x{VOICE_TABLE:08X} -> file 0x{e.off(VOICE_TABLE):08X}; the "
          f"RAM dump's file offset == address does not hold for the FILE")
    for label, addr, want in (
            ("an address below every segment", 0x10, "no loadable segment"),
            ("an address above every segment", 0x7F000000, "no loadable")):
        try:
            e.off(addr)
            check(f"MUTATION: {label} is REFUSED", False, "accepted")
        except ValueError as exc:
            check(f"MUTATION: {label} is REFUSED", want in str(exc))
    for bad, want in ((b"\x7fELX" + blob[4:], "not an ELF"),
                      (blob[:4] + b"\x02" + blob[5:], "32-bit"),
                      (blob[:0x12] + struct.pack("<H", 3) + blob[0x14:],
                       "not 8 (MIPS)")):
        try:
            Elf(bad)
            check(f"MUTATION: an ELF that is {want!r} is REFUSED", False)
        except ValueError as exc:
            check(f"MUTATION: a file that is {want} is REFUSED",
                  want.split("(")[0].strip() in str(exc), str(exc)[:56])

    print("\n  the voice table, read rather than recorded\n")
    table = stubs(e)
    check("every costume's stub is found via its HOME level, with no address "
          "taken from the docstring", table == where,
          f"{len(table)} stubs, {len(set(table.values()))} distinct")
    ends = stub_bounds(table)
    got = {cid: stub_names(e, a, ends[a]) for cid, a in table.items()}
    check("each stub names exactly its own costume's wav and NOT its "
          "neighbour's -- the failure a scan with no upper bound makes",
          all(len(v) == 1 and (COSTUME_NAME[c].encode() in v[0]
                               or v[0] == b"reindeerbells.wav")
              for c, v in got.items()),
          ", ".join(f"{COSTUME_NAME[c]}={v[0].decode()}"
                    for c, v in list(sorted(got.items()))[:3]) + " ...")
    wide = stub_names(e, table[0x5], table[0x5] + 0x400)
    check("MUTATION: the same scan with a bound 0x400 wide picks up the "
          "neighbours, which is exactly how 4.3a was got wrong twice",
          len(wide) > 1, f"{len(wide)} names instead of 1")

    print("\n  eleven words\n")
    from .taz_build import derange, VANILLA
    cmap = derange()
    rows = apply_voices(e, cmap)
    check("all eleven levels were decided", len(rows) == len(SHUFFLE_LEVELS))
    check("every level's word now points at the GRANTED costume's stub",
          all(e.u32(slot(lv)) == table[cmap[lv]] for lv in SHUFFLE_LEVELS))
    check("...and reading the stub back names the granted costume's wav, "
          "which is the assertion that does not go through the patcher",
          all(stub_names(e, e.u32(slot(lv)), ends[e.u32(slot(lv))])[0]
              == stub_names(e, table[cmap[lv]], ends[table[cmap[lv]]])[0]
              for lv in SHUFFLE_LEVELS),
          ", ".join(f"{LEVEL_PACKAGE[lv]}<-{COSTUME_NAME[cmap[lv]]}"
                    for lv in list(SHUFFLE_LEVELS)[:3]) + " ...")
    changed = sum(1 for _lv, _c, old, new, _n in rows if old != new)
    check("a derangement changes all eleven, because it fixes nothing",
          changed == 11, f"{changed} words")

    e2 = Elf(blob)
    rows2 = apply_voices(e2, dict(VANILLA))
    check("a VANILLA map changes nothing at all, and the file comes back "
          "BYTE-IDENTICAL", e2.bytes() == blob
          and not [r for r in rows2 if r[2] != r[3]],
          "the same standard the archive and the image are held to")

    print("\n  it refuses what it cannot read\n")
    for label, mangle, want in (
            ("a voice word that is not a code address",
             lambda b: b[:e.off(slot(6))] + struct.pack("<I", 0x11)
             + b[e.off(slot(6)) + 4:], "not a code address"),
            ("two levels sharing one stub, so it is not one per costume",
             lambda b: b[:e.off(slot(6))]
             + struct.pack("<I", where[0x6]) + b[e.off(slot(6)) + 4:],
             "share a voice stub")):
        try:
            stubs(Elf(mangle(blob)))
            check(f"MUTATION: {label} is REFUSED", False, "accepted")
        except ValueError as exc:
            check(f"MUTATION: {label} is REFUSED, by name", want in str(exc),
                  str(exc)[:64])
    try:
        voices(Elf(blob), {3: 0x5})
        check("a costume_map missing levels is refused", False, "accepted")
    except ValueError as exc:
        check("a costume_map missing levels is refused", "missing" in str(exc))

    print("\n  indy's projectile: one word in the per-level specials table\n")
    h0 = Elf(blob)
    lv0, w0, _n0 = apply_hat(h0, dict(VANILLA))
    check("a VANILLA map writes nothing -- indy is already on the level whose "
          "arm loads his hat",
          lv0 == [HAT_HOME] and not w0 and h0.bytes() == blob,
          f"level {HAT_HOME}, 0 writes")
    h1 = Elf(blob)
    moved = dict(VANILLA)
    moved[14], moved[HAT_HOME] = HAT_COSTUME, 0x7     # indy <-> werewolf
    lv1, w1, _n1 = apply_hat(h1, moved)
    check("indy moved to a level with no specials of its own gets goldmine's "
          "ARM, unchanged -- the asset is already there, this is what "
          "instantiates it",
          lv1 == [14] and len(w1) == 1
          and h1.u32(special_slot(14)) == Elf(blob).u32(special_slot(HAT_HOME)),
          f"0x{w1[0][0]:08X}<-0x{w1[0][1]:08X}" if w1 else "no write")
    check("...and goldmine's own word is LEFT ALONE, because a LoadActor that "
          "cannot find its asset is a printf and the two `sw zero` that reset "
          "the hat's state flags have no other home",
          h1.u32(special_slot(HAT_HOME))
          == Elf(blob).u32(special_slot(HAT_HOME)),
          f"0x{h1.u32(special_slot(HAT_HOME)):08X}, unchanged")
    # SESSION 26. This used to assert the refusal. Levels 3, 10 and 18 load
    # specials of their own and session 25 could only choose between indy's
    # effect and theirs; a trampoline runs both, so the check is inverted --
    # and inverting it is stronger than deleting it, because what it now
    # asserts is that nothing is declined.
    h2 = Elf(blob)
    clash = dict(VANILLA)
    clash[18], clash[HAT_HOME] = HAT_COSTUME, 0xA     # indy <-> tarzan
    lv2, w2, n2 = apply_hat(h2, clash)
    v = Elf(blob)
    body2 = arm_body(v, v.u32(special_slot(HAT_HOME)), tails_of(v, SPECIAL_TABLE))
    t2 = h2.u32(special_slot(18))
    check("indy on a level that ALREADY loads specials is no longer refused: "
          "that level's slot gets a TRAMPOLINE which runs goldmine's own "
          "prologue and then jumps to the level's own arm, so BOTH happen",
          lv2 == [18] and w2 and TRAMP_BASE <= t2 < TRAMP_END
          and h2.u32(t2 + len(body2) * 4) == _j(0x0022778C)
          and h2.u32(t2 + len(body2) * 4 + 4) == NOP,
          f"0x{special_slot(18):08X} -> 0x{t2:08X}, {len(body2)} word(s) "
          f"then j 0x0022778C")
    check("...and the copied prologue is goldmine's OWN instructions, word "
          "for word -- including the delay slot LIFTED out of the branch it "
          "shares a LoadActor call through, which is the one shape "
          "`arm_body` has to get right",
          [h2.u32(t2 + k * 4) for k in range(len(body2))]
          == [w for _s, w in body2]
          and max(s for s, _w in body2) - min(s for s, _w in body2)
          > (len(body2) - 1) * 4,
          f"{len(body2)} word(s) identical, gathered from "
          f"0x{min(s for s, _w in body2):08X} and "
          f"0x{min(s for s, _w in body2 if s > 0x00227700):08X} -- the "
          f"branch between them is dropped, not copied")
    check("...and the destination level's OWN arm is untouched -- session 25 "
          "could only take one effect or the other, and this is the whole "
          "difference",
          h2.blob[h2.off(0x0022778C, 32):h2.off(0x0022778C, 32) + 32]
          == Elf(blob).blob[h2.off(0x0022778C, 32):h2.off(0x0022778C, 32) + 32],
          "0x0022778C, byte-identical")
    check("...and goldmine's own slot is still LEFT ALONE",
          h2.u32(special_slot(HAT_HOME))
          == Elf(blob).u32(special_slot(HAT_HOME)))
    h3 = Elf(bytearray(blob))
    h3.put_u32(special_slot(HAT_HOME), 0)
    lv3, w3, n3 = apply_hat(h3, moved)
    check("MUTATION: an executable with no specials table is REFUSED with a "
          "sentence, not a traceback from inside `arm_strings`",
          lv3 == [] and not w3 and n3 and "not a code address" in n3[0],
          n3[0][:70] if n3 else "no note")

    print("\n  tarzan's elephant: every room in ELEPHANT_ROOMS\n")
    cat = catcher_table()
    check("taz_catchers.json is readable and names EVERY keeper the table "
          "asks for, so the boxes and the CHECKS are one reading of one file "
          "rather than positions copied into the patcher",
          bool(cat) and all(elephant_post(cat, lv, nm)
                            for lv, nm, _d, _b in ELEPHANT_ROOMS),
          ", ".join(f"{nm} {tuple(round(v) for v in elephant_post(cat, lv, nm))}"
                    for lv, nm, _d, _b in ELEPHANT_ROOMS)
          if cat else "no catcher table")
    ev = Elf(blob)
    ew, _en = apply_elephant(ev, dict(VANILLA), cat)
    check("a map with tarzan on NONE of those levels writes nothing at all "
          "-- this is the only patch keyed on a costume being somewhere "
          "specific",
          not ew and ev.bytes() == blob)
    every = dict(VANILLA)
    for lv, _nm, _d, _b in ELEPHANT_ROOMS:
        every[lv] = ELEPHANT_COSTUME
    ez = Elf(blob)
    ew, en = apply_elephant(ez, every, cat)
    tz = ez.u32(ELEPHANT_AT)
    tramp = ((tz & 0x03FFFFFF) << 2) | ((ELEPHANT_AT + 4) & 0xF0000000)
    n_words = len(ew) - 2                       # the two in-place words
    check("tarzan on those levels turns the drop-height constant into a jump "
          "out, and the trampoline lands back on the `mtc1` that always "
          "consumed it",
          tz >> 26 == 0x02 and TRAMP_BASE <= tramp < TRAMP_END
          and ez.u32(ELEPHANT_AT + 4) == NOP
          and _j(ELEPHANT_RETURN) in [word for _a, word in ew],
          f"0x{ELEPHANT_AT:08X} -> 0x{tramp:08X} -> 0x{ELEPHANT_RETURN:08X}, "
          f"{n_words * 4} bytes for {len(ELEPHANT_ROOMS)} room(s)")
    want = {_f32(ELEPHANT_HIGH)}
    for (lv, nm, d, b), in ((r,) for r in ELEPHANT_ROOMS):
        px, pz = elephant_post(cat, lv, nm)
        want |= {_f32(v) for v in (d, px - b, px + b, pz - b, pz + b)}
    got = set()
    for i in range(n_words):
        w0 = ez.u32(tramp + i * 4)
        if w0 >> 26 == 0x0F and ez.u32(tramp + i * 4 + 4) >> 26 == 0x0D:
            got.add(((w0 & 0xFFFF) << 16)
                    | (ez.u32(tramp + i * 4 + 4) & 0xFFFF))
    check("...and every float it builds is a drop height or a side of a box, "
          "derived from the recorded posts -- one row, five floats",
          want <= got, f"{len(want)} wanted, {len(want & got)} found")
    # EVERY FP COMPARE HAS A SLOT BEFORE ITS BRANCH. This is the one that
    # would boot, look fine, and read the previous comparison's answer.
    bad = [i for i in range(n_words)
           if ez.u32(tramp + i * 4) >> 26 == 0x11
           and (ez.u32(tramp + i * 4) & 0x3F) == 0x34
           and ez.u32(tramp + i * 4 + 4) >> 26 == 0x11
           and ((ez.u32(tramp + i * 4 + 4) >> 21) & 0x1F) == 0x08]
    check("MEASURED: no `bc1t` sits in the instruction after its `c.olt.s` "
          "-- the condition bit is not readable that soon and the game's own "
          "code never does it, so a missing slot reads the PREVIOUS compare",
          not bad, f"{len(bad)} compare(s) with no slot")
    check("MUTATION: an executable whose drop-height load is not the three "
          "words section 0q measured is refused with a sentence, and tarzan's "
          "attack is left exactly as the disc ships it",
          _elephant_refused(_word(blob, ELEPHANT_AT, 0x24010001), every, cat))
    check("MUTATION: a row naming a keeper taz_catchers.json does not have is "
          "refused BY NAME rather than boxing an address nobody measured",
          "refusing to guess" in _elephant_badrow(Elf(blob), every, cat))
    # EVERY BOX SEPARATES ITS OWN KEEPER FROM THE OTHERS ON ITS LEVEL, worst
    # case. A keeper can wander a full leash from its post -- 1000 units,
    # game.E_LEASH -- so the separation that counts is the gap MINUS a leash,
    # and it only takes ONE axis to be outside because the box needs both. A
    # row whose box is too wide would lower the drop for the wrong keeper and
    # nothing in play would obviously say so.
    LEASH = 1000.0
    overlap = []
    for lv, nm, _d, half in ELEPHANT_ROOMS:
        px, pz = elephant_post(cat, lv, nm)
        for other in (cat.get(str(lv)) or {}).get("catchers", ()):
            if other.get("name") == nm:
                continue
            ox, _oy, oz = other["pos"]
            wx = max(0.0, abs(ox - px) - LEASH)
            wz = max(0.0, abs(oz - pz) - LEASH)
            if wx < half and wz < half:
                overlap.append(f"{nm} vs {other['name']}")
    check("MEASURED: every row's box separates its own keeper from every "
          "other keeper on its level, even with that keeper pulled a full "
          "leash toward it -- a box that is too wide lowers the drop for the "
          "wrong fight and nothing in play would say so",
          not overlap, str(overlap) if overlap
          else f"{len(ELEPHANT_ROOMS)} row(s), 0 overlaps")
    check("...and no keeper's recorded post is touched by any of it, which is "
          "why the checks still send -- the client matches a LEASH CENTRE and "
          "nothing here moves one",
          all(elephant_post(catcher_table(), lv, nm)
              == elephant_post(cat, lv, nm)
              for lv, nm, _d, _b in ELEPHANT_ROOMS))

    print("\n  the DJ's waves: two arms, a buffer, and the free space\n")

    def _raises(fn):
        """Did it refuse? A ValueError with a sentence in it, not a crash."""
        try:
            fn()
        except ValueError as exc:
            return str(exc)
        return ""

    b0 = Elf(blob)
    lb0, wb0, _nb0 = apply_blast(b0, dict(VANILLA))
    check("a VANILLA map opens no gate and writes no trampoline -- the "
          "rapper is already on the level the game built the waves for",
          lb0 == [BLAST_HOME] and not wb0 and b0.bytes() == blob,
          f"level {BLAST_HOME}, 0 writes")
    b1 = Elf(blob)
    mv = dict(VANILLA)
    mv[14], mv[BLAST_HOME] = BLAST_COSTUME, 0x7        # rapper <-> werewolf
    lb1, wb1, _nb1 = apply_blast(b1, mv)
    v = Elf(blob)
    check("a destination whose arms are BOTH the shared tail gets deptstr's "
          "arms themselves and no trampoline -- there is nothing there to "
          "preserve, so the cheap path stays the cheap path",
          lb1 == [14]
          and b1.u32(_blast_slot(BLAST_DRAW, 14))
          == v.u32(_blast_slot(BLAST_DRAW, BLAST_HOME))
          and b1.u32(_blast_slot(BLAST_UPDATE, 14))
          == v.u32(_blast_slot(BLAST_UPDATE, BLAST_HOME))
          and _arena(b1).used == 44,
          f"{_arena(b1).used} bytes of free space used, and that is the "
          f"wave mask alone")
    b2 = Elf(blob)
    both = dict(VANILLA)
    both[15], both[BLAST_HOME] = BLAST_COSTUME, 0x9    # rapper <-> indy
    lb2, wb2, _nb2 = apply_blast(b2, both)
    dbody = arm_body(v, v.u32(_blast_slot(BLAST_DRAW, BLAST_HOME)),
                     tails_of(v, BLAST_DRAW))
    td = b2.u32(_blast_slot(BLAST_DRAW, 15))
    tu = b2.u32(_blast_slot(BLAST_UPDATE, 15))
    check("a destination that owns BOTH arms gets two trampolines, and they "
          "do not overlap -- the arena is a bump allocator over space that "
          "was proven free, not two functions guessing at the same address",
          lb2 == [15] and TRAMP_BASE <= td < tu < TRAMP_END
          and tu - td == (len(dbody) + 2) * 4,
          f"draw 0x{td:08X}, update 0x{tu:08X}, "
          f"{_arena(b2).used} bytes used of {TRAMP_END - TRAMP_BASE:,}")
    check("...and the draw prologue's CONDITIONAL branch is relocated onto "
          "the trampoline's own exit, so `this level has nothing to draw` "
          "still skips to the destination's arm instead of into the tail it "
          "meant three hundred kilobytes away",
          _branch_target(td, b2.u32(td)) == td + len(dbody) * 4
          and b2.u32(td + len(dbody) * 4) == _j(0x00227D9C),
          f"beq -> 0x{_branch_target(td, b2.u32(td)):08X}, "
          f"which is `j 0x00227D9C`")
    check("...and both destination arms are byte-identical to the ones the "
          "game shipped",
          all(b2.blob[b2.off(a, 32):b2.off(a, 32) + 32]
              == v.blob[v.off(a, 32):v.off(a, 32) + 32]
              for a in (0x00227D9C, 0x002283F4)),
          "0x00227D9C and 0x002283F4, untouched")
    check("THE BUFFER IS NO LONGER ONE LEVEL. The two hardcoded compares "
          "become a jump to a bitmask, and the mask keeps the levels the "
          "SHIPPING game allocates for as well as the moved rapper's -- read "
          "out of the two immediates, so it is a superset of vanilla and no "
          "level loses a buffer it had",
          b2.u32(BLAST_TEST) >> 26 == 0x02 and b2.u32(BLAST_IMM_B) == NOP
          and _mask_of(b2) == (1 << 9) | (1 << 15) | (1 << 0x17),
          f"mask 0x{_mask_of(b2):08X} = levels "
          f"{[i for i in range(32) if _mask_of(b2) >> i & 1]}")
    b3 = Elf(blob)
    two = dict(VANILLA)
    two[15], two[3], two[BLAST_HOME] = BLAST_COSTUME, BLAST_COSTUME, 0x9
    lb3, _w3, _n3 = apply_blast(b3, two)
    check("...so TWO levels granted the rapper both get working waves, which "
          "is the thing `blast_rows` used to have to say it could not do",
          lb3 == [3, 15]
          and _mask_of(b3) == (1 << 3) | (1 << 9) | (1 << 15) | (1 << 0x17)
          and b3.u32(_blast_slot(BLAST_UPDATE, 3)) != v.u32(_blast_slot(BLAST_UPDATE, 3))
          and b3.u32(_blast_slot(BLAST_UPDATE, 15)) != v.u32(_blast_slot(BLAST_UPDATE, 15)),
          f"levels {[i for i in range(32) if _mask_of(b3) >> i & 1]}")
    check("MUTATION: free space that is NOT free is refused at the arena, "
          "before a word is planned -- one dump is one moment and a "
          "trampoline on top of something is the failure this cannot have",
          "not all zero" in _raises(
              lambda: Arena(_dirty(blob, TRAMP_BASE + 0x40))),
          _raises(lambda: Arena(_dirty(blob, TRAMP_BASE + 0x40)))[:70])
    check("MUTATION: an arm that ends `jr ra` is a FUNCTION, not a case "
          "label falling into a shared tail, and it is refused BY NAME "
          "rather than trampolined into something that returns twice",
          "is a FUNCTION" in _raises(
              lambda: arm_body(_word(blob, 0x00227E3C, 0x03E00008),
                               0x00227E34, tails_of(v, BLAST_DRAW))))
    check("...and `apply_blast` turns that refusal into a NOTE and leaves "
          "the arm alone, so one unrecognisable arm costs the DJ half an "
          "effect instead of costing the build",
          _note_only(_word(blob, 0x00227E3C, 0x03E00008), both,
                     _blast_slot(BLAST_DRAW, 15)))
    check("MUTATION: an arm whose only way out is a branch to somewhere "
          "that is NOT the shared tail is refused -- this reader does not "
          "know where such an arm ends and says so",
          "not the shared tail" in _raises(
              lambda: arm_body(_word(blob, 0x00227E34, 0x12000020),
                               0x00227E34, tails_of(v, BLAST_DRAW))))
    check("MUTATION: a relocated branch that cannot reach its target from "
          "the free region is refused, not silently truncated to 16 bits",
          "outside a 16-bit displacement" in _raises(
              lambda: _retarget(0x12000003, 0x00227E34, TRAMP_BASE,
                                0x00227E44)))
    check("MUTATION: a wave test that is not the five words section 26 "
          "measured leaves the buffer alone and SAYS SO, rather than "
          "writing a jump into the middle of something else",
          _wave_refused(_word(blob, BLAST_ELSE, 0x00000000), both))

    print("\n  the REAL executable, if it has been extracted\n")
    real = os.path.join(HERE, ELF_NAME)
    if not os.path.exists(real):
        print(f"    ..  no {ELF_NAME} here. Get it with:")
        print(f"        taz_iso.py extract {ELF_NAME}")
        print("        Skipped, which is NOT a pass -- everything above ran")
        print("        against a synthetic ELF this file built itself.")
    else:
        r = Elf(open(real, "rb").read())
        check(f"{ELF_NAME} parses as a 32-bit MIPS ELF",
              True, f"{len(r.blob):,} bytes, {len(r.segments)} loadable "
                    f"segment(s), entry 0x{r.entry:08X}")
        rt = stubs(r)
        re_ = stub_bounds(rt)
        names = {c: stub_names(r, a, re_[a]) for c, a in rt.items()}
        check("all eleven voice stubs are found, at the addresses 4.3a "
              "recorded from the RAM dump -- two readings of the same table "
              "from two different files",
              rt[0x3] == 0x0021DECC and rt[0x5] == 0x0021DF08
              and rt[0xA] == 0x0021E060,
              ", ".join(f"{COSTUME_NAME[c]} 0x{a:08X}"
                        for c, a in sorted(rt.items(), key=lambda t: t[1]))[:120])
        check("every stub names at least one wav, and the reindeer's names "
              "reindeerbells.wav -- the game's own code agreeing with "
              "SOUND_KEYWORD[0x3] from a third direction",
              all(names.values()) and names[0x3] == [b"reindeerbells.wav"],
              ", ".join(f"{COSTUME_NAME[c]}={v[0].decode()}"
                        for c, v in sorted(names.items()))[:150])
        check("...and no two costumes name the same wav",
              len({v[0] for v in names.values()}) == len(names))
        before = r.bytes()
        apply_voices(r, dict(VANILLA))
        check("a VANILLA map leaves the real executable BYTE-IDENTICAL",
              r.bytes() == before)

        # THE OTHER THREE TABLES, checked against a reading made somewhere
        # else entirely. `costume_data.COSTUME_ROWS` records (grant, parts,
        # anim, voice) per costume from several sessions of measurement; the
        # tables are indexed level-3 and on a stock disc every level grants
        # its own costume. So the two must agree, word for word, or one of
        # them is wrong.
        rows = _costume_rows()
        agree = sum(1 for cid, want in rows.items()
                    for i, t in enumerate(("grant", "parts", "anim", "voice"))
                    if r.u32(slot(HOME_LEVEL[cid], t)) == want[i])
        check("all FOUR level-keyed tables agree with COSTUME_ROWS, which was "
              "measured somewhere else entirely -- so the voice machinery "
              "generalises to the other three with no new measurement",
              agree == 44, f"{agree} of 44 words")
        for t in TABLES:
            st = stubs(r, t)
            check(f"...and `{t}` is one stub per costume, the shape 4.3a "
                  f"measured for the voice table",
                  len(set(st.values())) == 11,
                  f"0x{min(st.values()):08X}..0x{max(st.values()):08X}")
        before = r.bytes()
        apply_models(r, dict(VANILLA))
        check("a VANILLA map leaves the OTHER 33 words alone too",
              r.bytes() == before)
        # THE ATTACK SOUNDS, against the game's own table rather than against
        # a list somebody typed. `taz_voice.ATTACK_SOUND` is what the patcher
        # merges; `ATTACK_TABLE` at 0x004A7A90 is what the game plays. Two
        # readings out of two different files, and session 21's six silent
        # costumes are what it costs when nobody compares them.
        got = attack_sounds(r)
        from . import taz_voice as _V
        want = {c: tuple(v) for c, v in _V.ATTACK_SOUND.items()}
        check("taz_voice.ATTACK_SOUND is exactly what the game's own "
              "ATTACK_TABLE plays, costume by costume",
              got == want,
              ", ".join(f"{COSTUME_NAME[c]}={list(v)}"
                        for c, v in sorted(got.items()))[:150])
        check("...and the six costumes with no attack case have no entry, "
              "rather than an empty one that reads like a measurement",
              set(want) == set(got) and all(v for v in want.values()),
              f"{len(want)} of 11 costumes have an attack sound")
        # THE DJ'S SOUND WAVES -- the two gates, on the real executable.
        base = r.bytes()
        lv, w, _n = apply_blast(r, dict(VANILLA))
        check("a VANILLA map opens no sound-wave gate, because the rapper is "
              "already on the level the game built them for",
              lv == [BLAST_HOME] and not w and r.bytes() == base,
              f"level {BLAST_HOME}, 0 writes")
        check("...and the immediate the wave test starts from really was "
              "`addiu v0, zero, 0x9` before anything was written, so a disc "
              "revision that moved the test is refused rather than patched",
              _u32(base, BLAST_IMM) == BLAST_IMM_WORD,
              f"0x{BLAST_IMM_WORD:08X} at 0x{BLAST_IMM:08X}")
        check("...and the SECOND immediate is `addiu v0, zero, 0x17`, which "
              "is why `only one level can have the waves` was never quite "
              "true -- the shipping game allocates the buffer on two",
              _u32(base, BLAST_IMM_B) == BLAST_IMM_B_WORD,
              f"0x{BLAST_IMM_B_WORD:08X} at 0x{BLAST_IMM_B:08X}")
        check("THE FREE SPACE IS FREE IN THE SHIPPED EXECUTABLE -- 45,168 "
              "bytes of zero at 0x0045CD48, inside the loaded segment rather "
              "than in .bss, so it has file bytes to write. That it is also "
              "untouched by a RUNNING game is what `tools/taz_sentinel.py` "
              "settled, and no offline check can",
              not any(base[Elf(base).off(TRAMP_BASE, TRAMP_END - TRAMP_BASE):
                           Elf(base).off(TRAMP_BASE, TRAMP_END - TRAMP_BASE)
                           + (TRAMP_END - TRAMP_BASE)]),
              f"0x{TRAMP_BASE:08X}..0x{TRAMP_END:08X}, "
              f"{TRAMP_END - TRAMP_BASE:,} bytes")
        r2 = Elf(base)
        lv, w, _n = apply_blast(r2, _derangement())
        check("a derangement moves the rapper's draw arm, his update arm and "
              "his buffer -- and where the destination has nothing of its "
              "own, the arms it gets are deptstr's own words",
              lv and r2.u32(_blast_slot(BLAST_DRAW, lv[0]))
              == _u32(base, _blast_slot(BLAST_DRAW, BLAST_HOME))
              and r2.u32(_blast_slot(BLAST_UPDATE, lv[0]))
              == _u32(base, _blast_slot(BLAST_UPDATE, BLAST_HOME))
              and _mask_of(r2) >> lv[0] & 1,
              f"rapper on level {lv[0]}, mask 0x{_mask_of(r2):08X}")

        # ============ THE SEVEN PAIRS 0p-4 REFUSED, one at a time ============
        # Session 25 shipped a constraint because these could not be written.
        # Every one of them is now a trampoline, and the expected words are
        # WRITTEN OUT rather than derived: a check that built them the way
        # the patcher does would agree with the patcher about a mistake too.
        # Compare BYTES.
        DJ_DRAW = (0x12000003, 0x3C020040, 0x0C07C4BC, 0x8C44F070)
        DJ_UPD = (0x3C020040, 0x0C07C35E, 0x8C44F070)
        INDY = (0x3C02003D, 0x3C03003D, 0x3C04004A, 0xAC4012C8, 0xAC6012EC,
                0x24842F20, 0x2645C4E0, 0x0C08F10C, 0x0000302D, 0x2402FFFF)
        SEVEN = (
            ("the DJ's draw", 15, 0x00227D9C, DJ_DRAW, BLAST_COSTUME,
             lambda l: _blast_slot(BLAST_DRAW, l)),
            ("the DJ's update", 3, 0x00227EEC, DJ_UPD, BLAST_COSTUME,
             lambda l: _blast_slot(BLAST_UPDATE, l)),
            ("the DJ's update", 10, 0x00228318, DJ_UPD, BLAST_COSTUME,
             lambda l: _blast_slot(BLAST_UPDATE, l)),
            ("the DJ's update", 15, 0x002283F4, DJ_UPD, BLAST_COSTUME,
             lambda l: _blast_slot(BLAST_UPDATE, l)),
            ("indy's specials", 3, 0x00227478, INDY, HAT_COSTUME,
             special_slot),
            ("indy's specials", 10, 0x00227394, INDY, HAT_COSTUME,
             special_slot),
            ("indy's specials", 18, 0x0022778C, INDY, HAT_COSTUME,
             special_slot),
        )
        for what, level, dest, want, cid, slot_fn in SEVEN:
            rr = Elf(base)
            cm = dict(VANILLA)
            cm[level], cm[HOME_LEVEL[cid]] = cid, VANILLA[level]
            (apply_blast if cid == BLAST_COSTUME else apply_hat)(rr, cm)
            at = rr.u32(slot_fn(level))
            got = tuple(rr.u32(at + k * 4) for k in range(len(want)))
            check(f"0p-4 pair {COSTUME_NAME[cid]} on {LEVEL_PACKAGE[level]}: "
                  f"{what} arm is a trampoline whose copied prologue is the "
                  f"exact words section 26 disassembled, then `j "
                  f"0x{dest:08X}`",
                  TRAMP_BASE <= at < TRAMP_END and got == want
                  and rr.u32(at + len(want) * 4) == _j(dest)
                  and rr.u32(at + len(want) * 4 + 4) == NOP,
                  f"0x{at:08X}: "
                  + " ".join(f"{x:08X}" for x in got[:4])
                  + f" ... j 0x{dest:08X}")
            check(f"...and {LEVEL_PACKAGE[level]}'s own arm at 0x{dest:08X} "
                  f"is byte-identical to the shipped one, so it keeps the "
                  f"effect session 25 had to take away from it",
                  rr.blob[rr.off(dest, 64):rr.off(dest, 64) + 64]
                  == base[rr.off(dest, 64):rr.off(dest, 64) + 64])

        # ================= WHY NO REGISTER IS SAVED OR RESTORED =============
        # Derived here, from the executable being patched, because it is the
        # step most likely to produce a boot that looks fine.
        rl = Elf(base)
        arms = [("draw", lv2, tails_of(rl, BLAST_DRAW))
                for lv2 in (BLAST_HOME, 15)]
        arms += [("update", lv2, tails_of(rl, BLAST_UPDATE))
                 for lv2 in (BLAST_HOME, 3, 10, 15)]
        arms += [("specials", lv2, tails_of(rl, SPECIAL_TABLE))
                 for lv2 in (HAT_HOME, 3, 10, 18)]
        hazards = {}
        for what, lv2, tl in arms:
            slot_fn = (special_slot if what == "specials" else
                       (lambda l: _blast_slot(
                           BLAST_DRAW if what == "draw" else BLAST_UPDATE, l)))
            got = reads_before_writes(rl, rl.u32(slot_fn(lv2)), tl)
            if got:
                hazards[f"{what} {lv2}"] = got
        check("MEASURED: not one of the ten arms a trampoline touches reads "
              "a CALLER-SAVED register before writing it -- walked as a "
              "graph, branches followed, from the arm's entry to the shared "
              "tail. That is why no trampoline saves or restores anything",
              not hazards, str(hazards) if hazards else
              f"{len(arms)} arms, 0 hazards")
        callees = sorted({fn for lv2, tb in ((BLAST_HOME, BLAST_DRAW),
                                             (BLAST_HOME, BLAST_UPDATE),
                                             (HAT_HOME, SPECIAL_TABLE))
                          for fn in injected_calls(
                              rl, rl.u32((special_slot if tb is SPECIAL_TABLE
                                          else lambda l, _t=tb:
                                          _blast_slot(_t, l))(lv2)),
                              tails_of(rl, tb))})
        unsafe = {}
        for fn in callees:
            saved, restored = saves_and_restores(rl, fn)
            wrote = writes_registers(rl, fn)
            keep = {g for g in wrote if g in
                    ("s0", "s1", "s2", "s3", "s4", "s5", "s6", "s7", "fp")}
            if keep - set(saved) or any(restored.get(k) != o
                                        for k, o in saved.items()):
                unsafe[hex(fn)] = sorted(keep - set(saved))
        check("MEASURED: and every function a copied prologue CALLS saves "
              "and restores each s-register it writes, at the same frame "
              "offset -- so s2, which indy's prologue reads and zoohub's arm "
              "both reads and rewrites, survives the LoadActor between them",
              len(callees) == 3 and not unsafe,
              ", ".join(f"0x{f:08X}" for f in callees))
        into = _edges_into(rl, (BLAST_TEST, BLAST_IMM_B, BLAST_ELSE,
                                BLAST_RA))
        check("MEASURED: NOTHING in the executable branches into the four "
              "words of the wave buffer's level test -- the only way in is "
              "the fall-through `wave_rows` replaces, so the two "
              "instructions it leaves behind are unreachable rather than "
              "merely unused, and leaving them is legible instead of risky",
              into == {},
              str({hex(k): [hex(x) for x in v] for k, v in into.items()})
              or "0 edges in, from 0x00100000..0x004C5000")
        # INDY'S FLYING HAT -- the specials table, on the real executable.
        # The claim being checked is not "0x004A3010 is a table"; it is that
        # the arm level 15's word points at NAMES the hat. That is the same
        # standard `stubs()` is held to, and it is what makes a disc revision
        # that moved `special.cpp` fail loudly instead of writing a wrong word.
        h_arm = _u32(base, special_slot(HAT_HOME))
        h_names = arm_strings(Elf(base), h_arm,
                              _arm_end(Elf(base), SPECIAL_TABLE, h_arm))
        check("level 15's specials arm NAMES indy's flying hat, so the word "
              "this patches is evidence rather than an address",
              HAT_ASSET in h_names,
              f"0x{h_arm:08X} builds {[n.decode() for n in h_names]}")
        r4 = Elf(base)
        lv4, w4, _n4 = apply_hat(r4, dict(VANILLA))
        check("a VANILLA map writes no specials word, because indy is already "
              "on the level the game loads his hat for",
              lv4 == [HAT_HOME] and not w4 and r4.bytes() == base,
              f"level {HAT_HOME}, 0 writes")
        r5 = Elf(base)
        lv5, w5, _n5 = apply_hat(r5, _derangement())
        check("a derangement that puts indy on a level with no specials of "
              "its own gives that level goldmine's ARM, unchanged",
              len(w5) == 1 and w5[0][1] == h_arm
              and w5[0][0] == special_slot(lv5[0])
              and r5.u32(w5[0][0]) == h_arm,
              f"indy on {LEVEL_PACKAGE[lv5[0]]}: "
              f"0x{w5[0][0]:08X}<-0x{w5[0][1]:08X}" if w5 else "no write")
        # SESSION 26: THE REFUSAL IS GONE, and the seven pairs above are
        # where it went. What is checked here instead is the property that
        # made removing it safe -- every one of the 121 (costume, level)
        # combinations produces writes, so nothing is asked for that the
        # patcher then declines.
        declined = []
        for cid2 in SHUFFLE_POOL:
            for lv2 in SHUFFLE_LEVELS:
                rr = Elf(base)
                cm = {ll: (cid2 if ll == lv2 else VANILLA[ll])
                      for ll in SHUFFLE_LEVELS}
                _b, bw, bn = apply_blast(rr, cm)
                _h, hw, hn = apply_hat(rr, cm)
                if any("left alone" in n or "NOT patched" in n
                       for n in bn + hn):
                    declined.append((COSTUME_NAME[cid2], lv2))
        check("SESSION 26, INVERTED FROM 25d: the patcher declines NOTHING. "
              "All 121 (costume, level) combinations plan their writes, "
              "including the six 0p-4 shipped a generation constraint to "
              "avoid -- which is a stronger check than the one it replaces",
              not declined, f"121 pairs, {len(declined)} declined"
              + (f": {declined[:6]}" if declined else ""))
        # MUTATION: break the arm and the patcher must refuse rather than
        # write a word pointing at code that does not load the hat.
        r7 = Elf(base)
        r7.put_u32(0x00227388, 0x24840000)   # addiu a0, a0, 0 -- not the name
        lv7, w7, n7 = apply_hat(r7, _derangement())
        check("MUTATION: an arm that no longer names the hat is refused, not "
              "written -- the check is the string, not the address",
              lv7 == [] and not w7 and n7 and "does not name" in n7[0],
              n7[0][:90] if n7 else "no note")
        rows = apply_models(r, _derangement())
        moved = sum(1 for rs in rows.values() for x in rs if x[2] != x[3])
        check("a derangement rewrites all 33, because it fixes nothing",
              moved == 33 and r.bytes() != before,
              f"{moved} word(s) across {sorted(rows)}")
        check("...and `parts` now points every level at the actors of the "
              "costume it was GRANTED, which is what makes section 4.2's "
              "moved models visible",
              all(r.u32(slot(lv, "parts"))
                  == _costume_rows()[_derangement()[lv]][1]
                  for lv in SHUFFLE_LEVELS),
              "the one table that makes step 1 observable in play")

    print("\n  the save checksum\n")
    sc = Elf(blob)
    sc.put_u32(SAVE_CRC_CHECK, SAVE_CRC_BNE)
    n1 = apply_save_check(sc)
    check("the load's checksum branch is nopped, and nothing else moves",
          not n1 and sc.u32(SAVE_CRC_CHECK) == NOP
          and sum(a != b for a, b in zip(sc.bytes(), blob)) <= 4,
          f"0x{SAVE_CRC_CHECK:08X} -> 0x{sc.u32(SAVE_CRC_CHECK):08X}")
    check("a second pass knows it is done and writes nothing",
          apply_save_check(sc) == ["save checksum: already off"])
    sm = Elf(blob)
    sm.put_u32(SAVE_CRC_CHECK, 0x24020001)          # addiu v0, zero, 1
    n3 = apply_save_check(sm)
    check("MUTATION: an unexpected word is refused, not overwritten",
          sm.u32(SAVE_CRC_CHECK) == 0x24020001 and n3
          and "NOT patched" in n3[0], n3[0][:90] if n3 else "no note")

    print(f"\n  {'all checks passed' if not _fails else str(_fails) + ' FAILED'}\n")
    return 1 if _fails else 0


# ================================================================ TRAMPOLINES
# SESSION 26. Section 9.17, and the thing that makes 0p-4's constraint go away.
#
# THE ARMS ARE NOT FUNCTIONS AND THE NO-OP IS NOT A NO-OP. Every level-keyed
# arm table in this file -- the DJ's two and indy's one -- points INTO THE
# MIDDLE OF ONE BIG FUNCTION. Each level's arm is a short prologue that does
# that level's extra work and then reaches shared code; the value most levels
# carry, which five sessions of this file called "the no-op arm", is simply
# the address of that shared code. Disassembled:
#
#     00227E2C  beq zero, zero, 0x00227E48    <- some other level's arm ends
#     00227E30  lui v0, 0x3D                     (delay slot: the tail's own
#     00227E34  beq s0, zero, 0x00227E44          first instruction)
#     00227E38  lui v0, 0x40                  <- DEPTSTR'S DRAW ARM
#     00227E3C  jal 0x001F12F0                   the waves
#     00227E40  lw a0, -0x0F90(v0)
#     00227E44  lui v0, 0x3D                  <- the "no-op" arm...
#     00227E48  lw v1, 0x1298(v0)                ...is the COMMON TAIL
#
# So a destination that already owns an arm does not have to LOSE it. Point
# its table entry at a trampoline that runs the moved costume's prologue and
# then jumps to the destination's own prologue, which falls into the tail
# exactly as it always did. Both effects run. Nothing goes quiet.
#
#     <the moved costume's own prologue, copied>
#     j    <the destination level's own prologue>
#     nop
#
# ORDER IS FORCED, NOT CHOSEN. The destination's prologue must go LAST,
# because it is what reaches the common tail and there is no way to get
# control back after it.
#
# WHY NO REGISTER IS SAVED OR RESTORED, and it was read rather than assumed:
#
#   - Every one of the ten arms this touches -- three home arms and seven
#     destinations -- DEFINES every caller-saved register it uses before it
#     reads one. Walked as a graph, following branches, from the arm's entry
#     to the tail: not one of at/v0/v1/a0-a3/t0-t9/ra is read before being
#     written, and the same holds for the caller-saved FP registers on the
#     one long arm (zoohub's update, 248 instructions) that uses any.
#   - All three injected callees save AND restore every s-register they
#     touch, at identical frame offsets: 0x001F0D78 and 0x001F12F0 sq/lq
#     s0-s7 and fp, and 0x0023C430 sq/lq s0-s4 and writes no others. So s2 --
#     which indy's prologue reads and zoohub's arm both reads and rewrites --
#     survives the LoadActor call between them.
#
# The evidence is in the executable, so `check` re-derives it rather than
# taking this comment's word for it.
#
# THE SPACE, and the thing that had to be settled before a byte was written:
# 0x0045CD48 is 45,168 bytes that are zero in the file AND zero in a running
# game's RAM. One dump is one moment, so `tools/taz_sentinel.py` fills the
# region with an address-derived pattern, builds an otherwise-vanilla disc,
# and checks the pattern survives a play session. The R5900 has no execute
# permission to fight, so .data is as executable as .text.
#
# (9.17's second candidate, 0x00100104, is NOT usable: three of its 63 bytes
# are non-zero in `ee_dump.bin`. Recorded here so nobody spends the region
# twice.)
TRAMP_BASE = 0x0045CD48
TRAMP_END = 0x00467DB8              # the end of the zero run, exclusive
TRAMP_LIMIT = 48                    # instructions, per arm walked


class Arena:
    """A bump allocator over free space that has been PROVEN free.

    Refuses at construction if the region is not all zero in the executable
    it was handed, so an ELF whose .data got bigger fails loudly here rather
    than by having a trampoline written over something.

    One arena per Elf -- see `_arena` -- because the DJ's trampolines and
    indy's are planned by different functions and must not overlap.
    """

    def __init__(self, elf, base=TRAMP_BASE, end=TRAMP_END):
        self.base, self.end, self.at = base, end, base
        off = elf.off(base, end - base)         # raises if not in the file
        if any(elf.blob[off:off + (end - base)]):
            first = next(i for i in range(end - base) if elf.blob[off + i])
            raise ValueError(
                f"the free region 0x{base:08X}..0x{end:08X} is not all zero "
                f"in this executable -- first byte at 0x{base + first:08X}. "
                f"Refusing to put a trampoline on top of something.")

    def reserve(self, n_words):
        """`n_words` words of space, word-aligned, or a refusal."""
        need = n_words * 4
        if self.at + need > self.end:
            raise ValueError(
                f"the free region is {self.end - self.base} bytes and the "
                f"trampolines want {self.at + need - self.base}")
        at, self.at = self.at, self.at + need
        return at

    @property
    def used(self):
        return self.at - self.base


def _arena(elf):
    """The one arena belonging to this Elf, made on first use."""
    a = getattr(elf, "_tramp_arena", None)
    if a is None:
        a = Arena(elf)
        elf._tramp_arena = a
    return a


# ------------------------------------------------------------ the assembler
def _j(target):
    if target & 3 or target >> 28 != 0:
        raise ValueError(f"0x{target:08X} is not a `j` target this can reach")
    return 0x08000000 | ((target >> 2) & 0x03FFFFFF)


NOP = 0x00000000


def _is_branch(word):
    """(taken-target-relative?, unconditional?) for a PC-relative branch."""
    op = word >> 26
    if op == 0x01:                                   # regimm bltz/bgez/...
        return True, False
    if op in (0x04, 0x05, 0x14, 0x15):               # beq/bne/beql/bnel
        uncond = op in (0x04, 0x14) and ((word >> 21) & 31) == ((word >> 16) & 31)
        return True, uncond
    if op in (0x06, 0x07, 0x16, 0x17):               # blez/bgtz/...
        return True, False
    return False, False


def _branch_target(at, word):
    imm = word & 0xFFFF
    return at + 4 + (imm - 0x10000 if imm & 0x8000 else imm) * 4


def _retarget(word, at, new_at, new_target):
    """The same branch, at `new_at`, pointing at `new_target`."""
    delta = (new_target - (new_at + 4)) // 4
    if not -0x8000 <= delta < 0x8000:
        raise ValueError(
            f"the branch copied from 0x{at:08X} cannot reach "
            f"0x{new_target:08X} from 0x{new_at:08X} -- "
            f"{delta} is outside a 16-bit displacement")
    return (word & 0xFFFF0000) | (delta & 0xFFFF)


# ----------------------------------------------------------- reading an arm
def arm_body(elf, entry, tails, limit=TRAMP_LIMIT):
    """The instructions an arm runs before it reaches the shared tail.

    Returns [(source vaddr, word)] in EXECUTION order, which is not always
    address order: an unconditional branch is FOLLOWED rather than copied,
    its delay slot emitted first, and the walk continues at the target. That
    is what indy's arm needs -- it ends `beq zero, zero, 0x002277C8` into a
    LoadActor call it shares with tazhub's arm, and the shared call is part
    of what the arm DOES rather than part of the tail.

    A conditional branch is copied as-is and must target the tail; the caller
    relocates it onto the trampoline's exit. Anything else this reader does
    not understand -- a `jr`, a conditional branch that leaves the arm, a
    walk that will not terminate -- is refused BY NAME rather than guessed
    at, because a trampoline assembled from a guess boots and goes quiet.
    """
    out, at, seen = [], entry, set()
    while len(out) < limit:
        if at in tails:
            return out
        if at in seen:
            raise ValueError(f"the arm at 0x{entry:08X} loops back to "
                             f"0x{at:08X} before reaching the tail")
        seen.add(at)
        w = elf.u32(at)
        if w == 0x03E00008:                                     # jr ra
            raise ValueError(f"0x{at:08X} is `jr ra`: the arm at "
                             f"0x{entry:08X} is a FUNCTION, not a case label "
                             f"falling into a shared tail. This executable is "
                             f"not the one section 9.17 measured.")
        rel, uncond = _is_branch(w)
        if rel and uncond:
            tgt = _branch_target(at, w)
            out.append((at + 4, elf.u32(at + 4)))       # the delay slot first
            at = tgt
            continue
        if rel:
            tgt = _branch_target(at, w)
            if tgt not in tails:
                raise ValueError(
                    f"0x{at:08X} branches to 0x{tgt:08X}, which is not the "
                    f"shared tail {sorted(hex(t) for t in tails)}. This "
                    f"reader only knows how to move an arm whose only way "
                    f"out is the tail.")
            out.append((at, w))
            out.append((at + 4, elf.u32(at + 4)))               # delay slot
            at += 8
            continue
        out.append((at, w))
        if (w >> 26) in (0x02, 0x03):                    # j / jal: delay slot
            out.append((at + 4, elf.u32(at + 4)))
            at += 8
            continue
        at += 4
    raise ValueError(f"the arm at 0x{entry:08X} runs past {limit} "
                     f"instructions without reaching the tail")


# ------------------------------------------------- the register-safety proof
# THE STEP MOST LIKELY TO PRODUCE A BOOT THAT LOOKS FINE. A trampoline runs
# the moved costume's `jal` and then hands control to the destination level's
# own prologue. If that prologue READS a register the call clobbered, the
# level quietly loses an effect nobody was looking at -- which is the exact
# failure mode this whole document exists for.
#
# So it is not assumed, it is derived, here, from the executable being
# patched -- and it is derived on BOTH sides:
#
#   `reads_before_writes` walks an arm as a GRAPH, following branches, and
#   reports every caller-saved register read before it is written. A `jal`
#   inside the arm kills the whole caller-saved set, because the callee may
#   have written any of it.
#
#   `saves_and_restores` reads a callee's prologue and epilogue and reports
#   the s-registers it sq's and lq's, at what frame offsets. A register that
#   is saved and restored at the same offset survives the call.
#
# Together they answer the question in one sentence: the copied prologue can
# only disturb caller-saved registers, and no destination arm reads one
# before writing it.
CALLER_SAVED = frozenset(
    (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 24, 25, 31))
REG_NAME = ("zero", "at", "v0", "v1", "a0", "a1", "a2", "a3",
            "t0", "t1", "t2", "t3", "t4", "t5", "t6", "t7",
            "s0", "s1", "s2", "s3", "s4", "s5", "s6", "s7",
            "t8", "t9", "k0", "k1", "gp", "sp", "fp", "ra")
_LOADS = frozenset((0x20, 0x21, 0x23, 0x24, 0x25, 0x37, 0x1E))
_STORES = frozenset((0x28, 0x29, 0x2B, 0x3F, 0x1F))
_IMM_W = frozenset((0x08, 0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x19))


def _reads_writes(word):
    """(reads, writes) as register numbers, for the forms this needs.

    Deliberately CONSERVATIVE about reads and deliberately narrow about
    writes: a form this does not recognise contributes no writes, so a
    register it actually defines still counts as read-before-written further
    on. The bias is toward reporting a hazard that is not there rather than
    missing one that is.
    """
    op = word >> 26
    rs, rt, rd = (word >> 21) & 31, (word >> 16) & 31, (word >> 11) & 31
    if word == 0:
        return (), ()
    if op == 0:
        fn = word & 0x3F
        if fn == 0x08:                                          # jr
            return (rs,), ()
        if fn == 0x09:                                          # jalr
            return (rs,), (rd or 31,)
        if fn in (0x00, 0x02, 0x03, 0x38, 0x3A, 0x3B, 0x3C, 0x3E, 0x3F):
            return (rt,), (rd,)                                 # shift by sa
        if fn in (0x10, 0x12):                                  # mfhi/mflo
            return (), (rd,)
        if fn in (0x11, 0x13):                                  # mthi/mtlo
            return (rs,), ()
        if fn in (0x18, 0x19, 0x1A, 0x1B):                      # mult/div
            return (rs, rt), ()
        if fn in (0x0C, 0x0D):                                  # syscall/break
            return (), ()
        return (rs, rt), (rd,)
    if op in _LOADS:
        return (rs,), (rt,)
    if op in _STORES:
        return (rs, rt), ()
    if op == 0x0F:                                              # lui
        return (), (rt,)
    if op in _IMM_W:
        return (rs,), (rt,)
    if op in (0x04, 0x05, 0x14, 0x15):                          # beq/bne
        return (rs, rt), ()
    if op in (0x06, 0x07, 0x16, 0x17):                          # blez/bgtz
        return (rs,), ()
    if op == 0x01:                                              # regimm
        return (rs,), ((31,) if rt in (0x10, 0x11, 0x12, 0x13) else ())
    if op == 0x03:                                              # jal
        return (), (31,)
    if op == 0x11:                                              # COP1 moves
        sub = (word >> 21) & 31
        if sub in (0x04, 0x06):                                 # mtc1/ctc1
            return (rt,), ()
        if sub in (0x00, 0x02):                                 # mfc1/cfc1
            return (), (rt,)
        return (), ()
    if op in (0x31, 0x35, 0x39, 0x3D):                          # lwc1/swc1/...
        return (rs,), ()
    return (), ()


def reads_before_writes(elf, entry, stops, limit=4000):
    """Caller-saved registers this arm reads before it writes them.

    Every path from `entry` to something in `stops`, branches followed. An
    empty result is the claim a trampoline needs: whatever the injected call
    clobbered, this arm does not care.
    """
    hazard, seen, work = set(), set(), [(entry, frozenset())]
    while work:
        at, defined = work.pop()
        while True:
            if at in stops or (at, defined) in seen or len(seen) > limit:
                break
            seen.add((at, defined))
            word = elf.u32(at)
            reads, writes = _reads_writes(word)
            for r in reads:
                if r in CALLER_SAVED and r not in defined:
                    hazard.add(r)
            defined = defined | frozenset(writes)
            op = word >> 26
            rel, _u = _is_branch(word)
            if rel or op in (0x02, 0x03):
                slot = elf.u32(at + 4)                  # the delay slot runs
                sr, sw = _reads_writes(slot)
                for r in sr:
                    if r in CALLER_SAVED and r not in defined:
                        hazard.add(r)
                defined = defined | frozenset(sw)
                if rel:
                    work.append((_branch_target(at, word), defined))
                    at += 8
                    continue
                if op == 0x02:                                   # j
                    tgt = ((at + 4) & 0xF0000000) | ((word & 0x03FFFFFF) << 2)
                    work.append((tgt, defined))
                    break
                defined = defined | CALLER_SAVED     # jal: the callee may
                at += 8                              # have written all of it
                continue
            if word == 0x03E00008:                                  # jr ra
                break
            at += 4
    return sorted(REG_NAME[r] for r in hazard)


def saves_and_restores(elf, fn, limit=2000):
    """({reg: frame offset saved}, {reg: restored}) for one function.

    Only sq/lq through sp, which is what this compiler emits for a register
    save on the R5900 -- the game's own epilogues are full of `lq ra, 0xF0
    (sp)`. A register saved and restored at the same offset survives the
    call, and that is the whole claim.
    """
    saved, restored = {}, {}
    at = fn
    for _ in range(limit):
        word = elf.u32(at)
        op, rs, rt = word >> 26, (word >> 21) & 31, word >> 16 & 31
        if rs == 29 and op == 0x1F:
            saved.setdefault(REG_NAME[rt], word & 0xFFFF)
        if rs == 29 and op == 0x1E:
            restored.setdefault(REG_NAME[rt], word & 0xFFFF)
        if word == 0x03E00008:
            return saved, restored
        at += 4
    raise ValueError(f"no `jr ra` within {limit} instructions of "
                     f"0x{fn:08X}")


def writes_registers(elf, fn, limit=2000):
    """Every register a function writes, so "it saved what it touched" can
    be checked rather than "it saved something"."""
    out, at = set(), fn
    for _ in range(limit):
        word = elf.u32(at)
        out |= set(_reads_writes(word)[1])
        if word == 0x03E00008:
            return {REG_NAME[r] for r in out if r}
        at += 4
    raise ValueError(f"no `jr ra` within {limit} instructions of 0x{fn:08X}")


def injected_calls(elf, home_arm, tails):
    """Every `jal` target a copied prologue will execute.

    These are the functions whose register behaviour has to be checked, and
    reading them out of the arm means the list cannot go stale when an arm
    moves.
    """
    return [((w & 0x03FFFFFF) << 2) | ((src + 4) & 0xF0000000)
            for src, w in arm_body(elf, home_arm, tails) if (w >> 26) == 0x03]


def tails_of(elf, table):
    """The shared-tail addresses an arm in `table` can reach.

    DERIVED, never recorded, for the reason `_table_noop` is: the commonest
    value in a level-keyed arm table is the address of the shared code. The
    address one word past it is included because an arm that has nothing to
    put in its branch delay slot fills it with the tail's OWN first
    instruction and branches past it -- see 0x00227E2C.
    """
    noop = _table_noop(elf, table)
    return {noop, noop + 4}


# ----------------------------------------------------------- building one
def plan_tramp(elf, arena, home_arm, dest_arm, tails, label=""):
    """A trampoline that runs `home_arm`'s work and then `dest_arm`'s.

    Returns (vaddr, [(vaddr, word)]) -- where it went and what to write --
    and writes nothing. `dest_arm` is JUMPED to rather than copied, so the
    destination level's own effect runs from its own address, byte for byte
    the code the shipping game runs.
    """
    body = arm_body(elf, home_arm, tails)
    at = arena.reserve(len(body) + 2)
    exit_at = at + len(body) * 4                        # where `j dest` lands
    words, moved = [], {src: at + i * 4 for i, (src, _w) in enumerate(body)}
    for i, (src, w) in enumerate(body):
        here = at + i * 4
        rel, uncond = _is_branch(w)
        if rel and not uncond:
            # The only conditional branch a home arm has is "this level has
            # nothing to do" -- it targets the tail, and on the trampoline
            # that means "skip the injected work and go to the destination".
            tgt = _branch_target(src, w)
            w = _retarget(w, src, here, moved.get(tgt, exit_at))
        elif (w >> 26) in (0x02, 0x03):
            # j/jal are absolute within a 256MB region. Both the source and
            # the trampoline are in region 0, so the encoding is unchanged --
            # but say so out loud rather than relying on it.
            if (src + 4) >> 28 != (here + 4) >> 28:
                raise ValueError(
                    f"{label}: the jump at 0x{src:08X} cannot be copied to "
                    f"0x{here:08X} -- different 256MB regions")
        words.append((here, w))
    words.append((exit_at, _j(dest_arm)))
    words.append((exit_at + 4, NOP))
    return at, words


def tramp_entry(elf, arena, table, home_level, dest_level, slot_fn, label=""):
    """What `table[dest_level]` should become so BOTH effects run.

    Returns (word, writes, note). When the destination has no arm of its own
    the answer is the home arm itself and there is no trampoline -- that is
    the shipping behaviour and it stays the cheap path.
    """
    tails = tails_of(elf, table)
    home_arm = elf.u32(slot_fn(home_level))
    dest_arm = elf.u32(slot_fn(dest_level))
    if dest_arm in tails:
        return home_arm, [], None
    if home_arm in tails:
        return dest_arm, [], None                # nothing to add; leave it
    at, writes = plan_tramp(elf, arena, home_arm, dest_arm, tails, label)
    return at, writes, (
        f"{label}: 0x{at:08X} runs 0x{home_arm:08X} and then "
        f"0x{dest_arm:08X}, so the moved costume's effect and the level's "
        f"own both happen")


# ---------------------------------------------------------- the DJ's waves
# A FIFTH KIND OF LEVEL-KEYED THING, and the first that is not a table of
# per-costume stubs. Session 21, from Caleb's earlier measurement of the
# effect and confirmed word for word against SLUS_202.36.
#
# The rapper's "sound waves" are NOT an object -- `extras\rapperblast.obe`
# travels correctly and is not what draws them. They are procedural geometry
# hung off the boombox, and THREE separate things are keyed on the LEVEL BYTE:
#
#   0x00243340  addiu v0, zero, 0x9    the costume object's constructor
#   0x00243364  addiu v0, zero, 0x17   allocates the 0x1940-byte buffer at
#   0x0024335C  lb v1, 0x187C(v1)      +0x1DC ONLY on level 9 or level 23
#   0x004A3150[level - 1]              the per-level DRAW arm
#   0x004A31A0[level]                  the per-level UPDATE arm
#
# So on any other level the buffer is null and both arms are no-ops, and the
# DJ's attack draws nothing and does no damage. That is exactly what session
# 21's play-test found, and it is why `blast fix` exists in the injector: it
# did all of this at run time. The patcher has to do it statically.
#
# **THE TABLES ARE NOT EMPTY APART FROM LEVEL 9.** The draw table has live
# arms for levels 1, 7, 9, 12, 15, 17, 19 and 20, and the update table for a
# dozen more -- those are other levels' own effects. Handing a destination
# level 9's arm would enable the waves and DESTROY whatever that level draws,
# which is the "one thing wrong and something else goes quiet" failure this
# project keeps paying for. So a destination whose arms are not the no-op is
# REFUSED, by name, and the DJ loses his waves there rather than the level
# losing its own effect.
BLAST_COSTUME = 0x6
BLAST_HOME = 9
BLAST_IMM = 0x00243340              # addiu v0, zero, 0x9
BLAST_IMM_WORD = 0x24020009         # what must be there before anything moves
# THE SECOND IMMEDIATE, and the reason "only one level can have the waves"
# was never quite true. The comment above this block has recorded both since
# session 21; every summary of it since has carried one. The test is
#
#     0024335C  lb   v1, 0x187C(v1)          the current level
#     00243360  beq  v1, v0, 0x00243370      level 9  -> allocate
#     00243364  addiu v0, zero, 0x17         (delay slot)
#     00243368  bne  v1, v0, 0x002433D4      level 23 -> allocate, else skip
#     0024336C  lq   ra, 0x50(sp)            (delay slot, always executed)
#
# so the shipping game allocates the buffer on TWO levels. `wave_rows`
# replaces the pair of compares with a jump to a trampoline that tests a
# BITMASK, which makes the number of levels that can have working waves the
# number of levels, full stop.
BLAST_IMM_B = 0x00243364
BLAST_IMM_B_WORD = 0x24020017
BLAST_TEST = 0x00243360             # beq v1, v0, <allocate>
BLAST_TEST_WORD = 0x10620003
BLAST_ELSE = 0x00243368             # bne v1, v0, <skip>
BLAST_ELSE_WORD = 0x1462001A
BLAST_RA = 0x0024336C               # lq ra, 0x50(sp), hoisted into the slot
BLAST_RA_WORD = 0x7BBF0050
BLAST_LEVEL_REG = 3                 # v1, what `lb v1, 0x187C(v1)` leaves
BLAST_DRAW = (0x004A3150, 20, 1)    # (base, entries, index = level - THIS)
BLAST_UPDATE = (0x004A31A0, 22, 0)


def _u32(blob, vaddr):
    """One word out of a raw ELF image, for a check that must read the file
    BEFORE anything wrote to it."""
    return Elf(blob).u32(vaddr)


def _blast_slot(table, level):
    base, n, bias = table
    i = level - bias
    if not 0 <= i < n:
        raise ValueError(f"level {level} is outside the {n}-entry effect "
                         f"table at 0x{base:08X}")
    return base + i * 4


def _wave_measured(elf):
    """Is the level test the five words section 26 disassembled?

    Every one of them is read rather than assumed, and two of the five are
    read for their TARGETS rather than their bits -- where the allocation is
    and where the skip goes both come out of the branches themselves, so a
    disc revision that moved the allocation still patches and one that
    changed its shape is refused.
    """
    for at, want in ((BLAST_IMM, BLAST_IMM_WORD),
                     (BLAST_IMM_B, BLAST_IMM_B_WORD),
                     (BLAST_TEST, BLAST_TEST_WORD),
                     (BLAST_ELSE, BLAST_ELSE_WORD),
                     (BLAST_RA, BLAST_RA_WORD)):
        got = elf.u32(at)
        if got != want:
            return None, (f"0x{at:08X} is 0x{got:08X} and not the "
                          f"0x{want:08X} section 26 measured, so the sound "
                          f"-wave buffer's level test is not the shape this "
                          f"knows how to widen -- refusing to write it.")
    return (_branch_target(BLAST_TEST, elf.u32(BLAST_TEST)),        # allocate
            _branch_target(BLAST_ELSE, elf.u32(BLAST_ELSE))), None  # skip


def wave_rows(elf, levels):
    """Give the DJ's wave buffer to EVERY level in `levels`.

    Two hardcoded compares become `1 << level` against a bitmask, which is
    what stops "only one level can have working waves" from being true. The
    mask always keeps the levels the SHIPPING game allocates for -- read out
    of the two immediates, not typed in here -- so this is a superset of
    vanilla and no level ever loses a buffer it used to have.

    Returns (writes, notes). Writes nothing.
    """
    where, why = _wave_measured(elf)
    if why:
        return [], [why]
    alloc_at, skip_at = where
    keep = {elf.u32(BLAST_IMM) & 0xFFFF, elf.u32(BLAST_IMM_B) & 0xFFFF}
    mask_levels = sorted(keep | set(levels))
    if any(lv >= 32 for lv in mask_levels):
        return [], [f"level {max(mask_levels)} does not fit in a 32-bit "
                    f"level mask, so the wave buffer is left as the game "
                    f"ships it"]
    mask = 0
    for lv in mask_levels:
        mask |= 1 << lv

    at = _arena(elf).reserve(11)
    lo, hi = mask & 0xFFFF, (mask >> 16) & 0xFFFF
    lr = BLAST_LEVEL_REG
    words = [
        0x24010001,                              # addiu at, zero, 1
        0x00010804 | (lr << 21),                 # sllv  at, at, v1
        0x3C020000 | hi,                         # lui   v0, hi(mask)
        0x34420000 | lo,                         # ori   v0, v0, lo(mask)
        0x00221024,                              # and   v0, at, v0
        0x10400003,                              # beq   v0, zero, +3
        NOP,                                     #   (delay slot)
        _j(alloc_at),                            # j     <allocate>
        NOP,                                     #   (delay slot)
        _j(skip_at),                             # j     <skip>
        elf.u32(BLAST_RA),                       #   lq ra, 0x50(sp) -- what
    ]                                            #   0x0024336C did, verbatim
    writes = [(at + i * 4, w) for i, w in enumerate(words)]
    # ...and the two compares become one jump. `BLAST_ELSE` and `BLAST_RA`
    # are left alone rather than blanked: nothing branches to them -- the
    # only two edges into 0x00243360..0x0024336C are the two branches being
    # replaced -- so they are unreachable, and leaving them makes the change
    # legible in a disassembly instead of erasing what was there.
    writes.append((BLAST_TEST, _j(at)))
    writes.append((BLAST_IMM_B, NOP))            # the delay slot of that jump
    return writes, [
        f"the sound-wave buffer's level test is now a bitmask at "
        f"0x{at:08X}: levels {mask_levels} each allocate their own, so every "
        f"level granted the rapper has working waves rather than the first "
        f"one only"]


def blast_rows(elf, costume_map):
    """What the DJ's gates should become. Decides, writes nothing.

    Returns (levels, writes, notes) where `writes` is [(vaddr, word)] and
    `levels` is every level granted the rapper -- a list rather than session
    25's single level, because the buffer is no longer a single immediate
    and the arms are no longer refused.
    """
    want = [lv for lv in SHUFFLE_LEVELS if costume_map.get(lv) == BLAST_COSTUME]
    if not want:
        return [], [], []                    # nobody has the rapper
    away = [lv for lv in want if lv != BLAST_HOME]
    if not away:
        return want, [], []                  # already where the game puts it

    notes, writes = [], []
    bw, bn = wave_rows(elf, want)
    writes += bw
    notes += bn

    arena = _arena(elf)
    for level in away:
        for table, what in ((BLAST_DRAW, "draw"), (BLAST_UPDATE, "update")):
            at = _blast_slot(table, level)
            label = (f"the rapper's {what} on {LEVEL_PACKAGE[level]} "
                     f"(level {level})")
            try:
                word, tw, note = tramp_entry(
                    elf, arena, table, BLAST_HOME, level,
                    lambda lv, _t=table: _blast_slot(_t, lv), label)
            except ValueError as exc:
                # A REFUSAL IS STILL AVAILABLE and it is still the safe way
                # round: the level keeps its own effect and the DJ loses that
                # half of his. Session 25 shipped this for six pairs; now it
                # is the fallback for an executable this reader does not
                # recognise rather than the answer for a disc it does.
                notes.append(f"{label}: {exc} -- that arm is left alone, so "
                             f"the level keeps its own effect and the DJ "
                             f"loses this half of his there.")
                continue
            if note:
                notes.append(note)
            writes += tw
            writes.append((at, word))
    return want, writes, notes


def apply_blast(elf, costume_map):
    """Open the DJ's gates on every level that was granted the rapper."""
    levels, writes, notes = blast_rows(elf, costume_map)
    for at, word in writes:
        elf.put_u32(at, word)
    return levels, writes, notes


# ---------------------------------------------------------- INDY'S PROJECTILE
# Section 0l left this open with the right question already asked -- "not the
# asset, the thing that instantiates it" -- and this is the answer. It is a
# SIXTH kind of level-keyed patch and it is exactly one word.
#
# `throwhat`'s action arm resolves the flying hat BY NAME and bails on null,
# which is why a missing hat costs the whole attack and not just the visual:
#
#     00276A1C  addiu a0, a0, 0x2F20   'costume\indy_flyinghatobject.obe'
#     00276B24  jal 0x002E57B0         crc32(name, 32, 0)  -- the name hash
#     00276B44  jal 0x00245B38         spawn whatever has that hash
#     00276B50  beq a0, zero, 0x002777CC   NULL -> BAIL
#
# and the spawn resolves that hash against a LIST OF LOADED ACTORS, not
# against the package: a circular list headed at 0x003EF3E0 whose nodes carry
# `crc32(name)` at +0x2C and the actor at +0x8 (the walk is 0x0023C9F8). The
# only thing that ever adds a node is `LoadActor` at 0x0023C430, via the
# registrar at 0x0023C1B0 -- `C:/Taz/Source/actors.cpp`.
#
# **THE HAT IS LoadActor'd FROM EXACTLY ONE PLACE AND IT IS KEYED ON THE
# LEVEL.** `special.cpp`'s per-level loader switches on the level byte at
# 0x0046DD5C through a 30-entry jump table at 0x004A3010 (`sltiu v1, s7, 0x1E`
# at 0x00227044 is the bound), and level 15's arm is the only one in the game
# that names it:
#
#     00227374  sw zero, 0x12C8(v0)          goldmine's arm: two state flags
#     00227384  sw zero, 0x12EC(v1)
#     00227388  addiu a0, a0, 0x2F20         'costume\indy_flyinghatobject.obe'
#     0022738C  beq zero, zero, 0x002277C8   -> LoadActor(a0, a1, 0)
#     00227390  addiu a1, s2, -0x3B20        [0x0046C4E0], the LEVEL's package
#
# That last line is why this and section 4.2 are one change made in two
# files: the arm loads the hat OUT OF THE CURRENT LEVEL'S PACKAGE, and 4.2 is
# what put it there. It is also why the two costumes whose projectiles
# already worked did not need this -- the snowboarder's `snowball.obe` and
# the surfer's `aquasurfboard.obe` are in their SetCostume actor lists, so
# `LoadActor` runs for them when the costume is worn, wherever it is worn.
#
# **THE TABLE IS NOT EMPTY APART FROM LEVEL 15**, which is the trap 0k paid
# for once already: levels 3, 10 and 18 have arms of their own (tweety, and
# tazhub's piano/drumstick/anvil). Handing one of those level 15's arm would
# take that level's own specials with it, so a destination whose arm is not
# the no-op is REFUSED by name -- and the note says out loud that indy loses
# his whole attack there rather than just its visual, because that is what
# 0x00276B50 does.
#
# GOLDMINE'S OWN ENTRY IS LEFT ALONE, deliberately. Once 4.2 has moved the
# hat out of `goldmine.ps2` that arm's `LoadActor` fails -- and a failed
# `LoadActor` is a printf and a `return 0` (0x0023C4D0, "*** WARNING ***
# Actor %s not found"), nothing more. Clearing the entry would also drop the
# two `sw zero` that reset the hat's own state flags, and nothing else on the
# disc resets them.
HAT_COSTUME = 0x9
HAT_HOME = 15
HAT_ASSET = b"costume\\indy_flyinghatobject.obe"
SPECIAL_TABLE = (0x004A3010, 30, 0)     # (base, entries, index = level - THIS)


def _table_noop(elf, table):
    """The arm the majority of levels carry -- DERIVED, never recorded.

    Most levels have no specials and no effects, so the commonest value in
    one of these level-keyed arm tables is the do-nothing arm. Reading it out
    of the table being patched means a disc revision that moved the code
    still patches, and one whose table does not look like a table fails the
    checks rather than getting written to.
    """
    base, n, _bias = table
    seen = {}
    for i in range(n):
        v = elf.u32(base + i * 4)
        seen[v] = seen.get(v, 0) + 1
    return max(seen.items(), key=lambda kv: kv[1])[0]


def special_slot(level):
    base, n, bias = SPECIAL_TABLE
    i = level - bias
    if not 0 <= i < n:
        raise ValueError(f"level {level} is outside the {n}-entry specials "
                         f"table at 0x{base:08X}")
    return base + i * 4


def _arm_end(elf, table, arm):
    """Where an arm stops: the next arm in ADDRESS order, as `stub_bounds`.

    An arm is a case label inside one function, not a function, so there is
    no `jr ra` to stop at. Bounding at the next label is the same rule
    `stub_names` needs and for the same reason -- a scan with no upper bound
    reads its neighbour's strings and reports them as its own.
    """
    base, n, _bias = table
    order = sorted({elf.u32(base + i * 4) for i in range(n)})
    later = [a for a in order if a > arm]
    return min(later[0], arm + 0x40) if later else arm + 0x40


def arm_strings(elf, addr, end):
    """Every string an arm builds as a lui/addiu pair, in order.

    `stub_names` filters to `.wav` because that is all a voice stub has; this
    one keeps everything, because what identifies the hat's arm is an `.obe`.
    """
    out, hi = [], None
    for at in range(addr, end, 4):
        w = elf.u32(at)
        op = w >> 26
        if op == 0x0F:                                          # lui rt, imm
            hi = (w & 0xFFFF, (w >> 16) & 0x1F)
        elif op in (0x09, 0x19) and hi and ((w >> 21) & 0x1F) == hi[1]:
            imm = w & 0xFFFF                                    # addiu/daddiu
            imm -= 0x10000 if imm >= 0x8000 else 0
            try:
                s = elf.cstr((hi[0] << 16) + imm)
            except ValueError:
                continue
            # Printable only. A lui/addiu pair that happens to land on data
            # is not a string, and letting one through would put binary in a
            # refusal message that a human has to read.
            if s and s not in out and all(0x20 <= c < 0x7F for c in s):
                out.append(s)
    return out


def hat_rows(elf, costume_map):
    """Where indy's flying hat should be loaded. Decides, writes nothing.

    Returns (levels, writes, notes). `levels` is the levels that GET the hat,
    which is a list rather than a single level because every level's specials
    slot is independent -- under `completely_random` several levels can be
    granted indy and all of them can have it.
    """
    want = [lv for lv in SHUFFLE_LEVELS if costume_map.get(lv) == HAT_COSTUME]
    if not want:
        return [], [], []                    # nobody has indy
    notes = []
    home_at = special_slot(HAT_HOME)
    arm = elf.u32(home_at)
    noop = _table_noop(elf, SPECIAL_TABLE)
    # EVIDENCE, NOT AN ADDRESS. `arm` is whatever level 15's word says, and it
    # only earns the write if the code it points at actually names the hat.
    # A disc revision that moved `special.cpp` still patches; one that does
    # not have this arm is refused instead of written to.
    #
    # The address check comes FIRST and is not a formality: an executable with
    # no such table reads back as 0, and `arm_strings` would then be asked for
    # the bytes at vaddr 0 and raise from inside a planner. A refusal a human
    # can read beats a traceback from four frames down.
    if not CODE_LO <= arm < CODE_HI:
        notes.append(
            f"the specials table at 0x{SPECIAL_TABLE[0]:08X} has "
            f"0x{arm:08X} for level {HAT_HOME}, which is not a code address. "
            f"This executable does not have the table section 0l measured, so "
            f"indy's projectile is NOT patched.")
        return [], [], notes
    names = arm_strings(elf, arm, _arm_end(elf, SPECIAL_TABLE, arm))
    if arm == noop or HAT_ASSET not in names:
        notes.append(
            f"the specials arm for level {HAT_HOME} (0x{arm:08X}) does not "
            f"name {HAT_ASSET.decode()} -- it builds {[n.decode() for n in names]}. "
            f"That is not the table section 0l measured, so indy's projectile "
            f"is NOT patched on this executable.")
        return [], [], notes

    arena = _arena(elf)
    got_it, writes = [], []
    for level in want:
        if level == HAT_HOME:
            got_it.append(level)             # already where the game puts it
            continue
        at = special_slot(level)
        label = (f"indy's flying hat on {LEVEL_PACKAGE[level]} "
                 f"(level {level})")
        try:
            word, tw, note = tramp_entry(elf, arena, SPECIAL_TABLE, HAT_HOME,
                                         level, special_slot, label)
        except ValueError as exc:
            # SESSION 25's REFUSAL, kept as the fallback rather than the
            # answer. It costs indy his whole attack on that level, not just
            # its projectile -- 0x00276B50 bails when the object does not
            # resolve -- so it is only ever right for an executable this
            # reader does not recognise.
            notes.append(
                f"{label}: {exc} -- that level's specials word is left "
                f"alone, so it keeps its own specials and indy's ATTACK IS "
                f"LOST there rather than only its projectile.")
            continue
        if note:
            notes.append(note)
        writes += tw
        writes.append((at, word))
        got_it.append(level)
    return got_it, writes, notes


def apply_hat(elf, costume_map):
    """Load indy's flying hat on every level that was granted indy."""
    levels, writes, notes = hat_rows(elf, costume_map)
    for at, word in writes:
        elf.put_u32(at, word)
    return levels, writes, notes


# ------------------------------------------------------- TARZAN'S ELEPHANT
# A SEVENTH KIND OF LEVEL-KEYED PATCH, and the first keyed on a POSITION.
#
# Caleb, session 26: *"The way Tarzan attacks is by dropping an elephant from
# high up. This causes one catcher incredibly difficult to kill... in a room
# with a low ceiling... I had to basically spam the attack until the elephant
# clipped through."*
#
# THE FIRST ANSWER WAS WRONG, AND ONE DISC SAID SO. `0x0019D0D0` builds
# 20000.0 and writes it straight into an elephant's Y at `+0xC0`, in the
# function that plays `elephant_fall.wav` -- which looked conclusive and was
# not. A disc with that constant rewritten to zero, unconditionally, changed
# nothing: it is some other elephant. The `--elephant-anywhere` switch below
# exists because that question cost one boot to answer instead of an
# afternoon of reasoning, and the next wrong guess should cost the same.
#
# THE REAL ONE is the spawn itself, at `0x001CAD40`:
#
#     001CAD84  jal 0x0023C430           LoadActor('costume\elephant.obe')
#     001CADA4  swc1 $f20, 0x30(sp)      2500.0 -- how far to look for a target
#     001CADB4  jal 0x00166000           find one; null -> no elephant at all
#     001CADD8  jal 0x002D4CF0           copy THE TARGET's position into sp[0..2]
#     001CADE0  lwc1 $f1, 0x4(sp)          its y
#     001CADE8  lwc1 $f0, 0x0(sp)          its x
#     001CADF0  lui  at, 0x449C          }
#     001CADF4  ori  at, at, 0x4000      }  1250.0   <- THE DROP
#     001CADF8  mtc1 at, $f2
#     001CADFC  lui  at, 0x4248             50.0     -- a nudge along x
#     001CAE04  add.s $f1, $f1, $f2         y += 1250
#     001CAE08  add.s $f0, $f0, $f3         x += 50
#
# So the elephant is placed **1250 units above the thing it is dropping on**,
# not above Taz and not at a world height. That is why "from high up" is only
# a problem indoors: 1250 clears any outdoor fight and is more than the
# headroom over a keeper standing in a small room.
#
# WHY THIS IS NOT A GLOBAL CHANGE. Lowering the constant outright would fix
# every low-ceilinged room in the game in two words, and it was the cheaper
# thing to build. Caleb asked for the opposite -- *"I really only want it
# lowered for this one catcher if possible. Maybe we could use that catcher's
# position as a key"* -- so it is keyed on the level AND on where the TARGET
# is standing, and Tarzan's attack is untouched everywhere else.
#
# AND THE KEY IS THE TARGET'S OWN POSITION, which is better than the first
# attempt managed. `sp[0..2]` already holds it by the time the drop height is
# built, so the box is tested against the keeper being dropped on rather than
# against Taz standing near it -- no dereference, no second reading, and it
# cannot be fooled by Taz wandering into the box alone.
#
# WHY THE CHECK CANNOT BREAK. Nothing here moves anything. The client
# identifies a catcher by its LEASH CENTRE -- `E_SUB+0x30`, write-once in the
# constructor at 0x00171930 -- matched against `taz_catchers.json` within the
# level's radius. This patch changes one float in the elephant's spawn. The
# keeper's spawn, its leash centre, its leash radius and its takedown radius
# are all exactly what the disc shipped, so `match_post` answers what it
# always answered. **That is the whole reason to fix the elephant rather than
# move the catcher**: the catcher's position IS the check's identity, and
# moving it means editing `taz_catchers.json` to agree -- with a silent dead
# check if the two ever drift.
ELEPHANT_COSTUME = 0xA          # tarzan
# ---------------------------------------------------------------------------
# EVERY ROOM THE ELEPHANT IS TOO BIG FOR. ONE ROW EACH.
# ---------------------------------------------------------------------------
# (level, the keeper's name in taz_catchers.json, drop, box half-width)
#
# ADDING A ROOM IS ADDING A ROW, and that is the whole point of the shape.
# Confirmed in play on the first one; if a player finds another keeper the
# elephant will not reach, the recipe is:
#
#   1. `--elephant-anywhere --elephant-drop 300` and fight it. If the
#      elephant lands, the drop height is the problem and a row fixes it. If
#      it does not, the problem is something else and a row will not help --
#      that switch exists because this exact question already cost one wrong
#      afternoon.
#   2. Add the row below, naming the keeper EXACTLY as taz_catchers.json
#      does. The position comes out of that file, so there is nothing to
#      measure and nothing to keep in step.
#   3. `taz_elf.py check` covers the new row automatically -- it walks this
#      table rather than naming one keeper.
#
# The box only has to separate this keeper from the OTHERS ON ITS LEVEL, and
# a keeper can wander a full leash -- 1000 units, `game.E_LEASH` -- away from
# its post, so the separation that matters is the gap MINUS a leash, on the
# axis where the gap is widest. `check` computes exactly that for every row
# and fails if any other keeper could get inside. Ice Burg is the tight one:
# 1500 leaves 858 units of margin against the bridge keeper, where the mine
# and the bank have thousands.
ELEPHANT_ROOMS = (
    (11, "Ground Floor Red Building", 300.0, 2000.0),
    (4, "Walkway Leading To Igloos", 300.0, 1500.0),
    (15, "Below Spotlight Poster Building", 300.0, 2000.0),
)
ELEPHANT_AT = 0x001CADF0        # lui at, 0x449C  -- the drop height
ELEPHANT_WORDS = (0x3C01449C, 0x34214000, 0x44811000)   # lui / ori / mtc1 f2
ELEPHANT_RETURN = 0x001CADF8    # the `mtc1 at, $f2`, so only `at` is produced
ELEPHANT_HIGH = 1250.0          # what the disc ships
ELEPHANT_LOW = 300.0            # the default for a row that omits one
# No post POSITION is written here. Every one is read out of
# `taz_catchers.json`, which is the same file the client matches against --
# one reading, so a corrected position corrects both at once.
LEVEL_BYTE = 0x0046DD5C
# The registers the trampoline may use. `at` is the assembler temp and is
# free everywhere; t0 and t1 are not written by the spawn until 0x001CAE24
# and 0x001CAE60, both AFTER the return point. $f0 and $f1 are LIVE -- they
# are the target's x and y and the very next instructions add to them -- so
# the scratch float is $f3, which 0x001CADFC overwrites anyway.
_E_AT, _E_T0, _E_T1, _E_FS = 1, 8, 9, 3


def _f32(value):
    return struct.unpack("<I", struct.pack("<f", value))[0]


def _lui_ori(reg, value):
    """`lui reg, hi` / `ori reg, reg, lo` for a 32-bit literal."""
    return (0x3C000000 | (reg << 16) | ((value >> 16) & 0xFFFF),
            0x34000000 | (reg << 21) | (reg << 16) | (value & 0xFFFF))


def catcher_table():
    """`taz_catchers.json`, the same file the CLIENT matches posts against.

    Read from the world's data directory rather than copied into the patcher,
    because the whole safety argument for this patch is that the post it
    boxes and the post the check matches are ONE reading. Tried from the repo
    first -- which is where `check` and the CLI run -- then out of the
    package, which is how it comes back inside an `.apworld`. Returns {} if
    neither works, and `elephant_rows` then declines with a sentence.
    """
    if DEV_ROOT:
        path = os.path.join(DEV_ROOT, "worlds", "tazwanted", "data",
                            "taz_catchers.json")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                return json.load(fh)
    try:
        import pkgutil
        raw = pkgutil.get_data("worlds.tazwanted", "data/taz_catchers.json")
        return json.loads(raw.decode("utf-8")) if raw else {}
    except Exception:
        return {}


def elephant_post(catchers, level, name):
    """(x, z) of one keeper, out of taz_catchers.json.

    Refuses rather than guessing: a post that is not in the file means the
    file changed, and a box around the wrong place would either do nothing or
    lower the drop somewhere nobody asked for.
    """
    lvl = (catchers or {}).get(str(level)) or {}
    for row in lvl.get("catchers", ()):
        if row.get("name") == name:
            x, _y, z = row["pos"]
            return float(x), float(z)
    raise ValueError(
        f"taz_catchers.json has no {name!r} on level {level} -- refusing to "
        f"guess where the room is")


def elephant_rooms(costume_map):
    """The rows that apply to this seed: tarzan's levels, in table order."""
    return [r for r in ELEPHANT_ROOMS
            if costume_map.get(r[0]) == ELEPHANT_COSTUME]


def elephant_rows(elf, costume_map, catchers=None, drop=None, anywhere=False):
    """Lower the elephant's drop in the rooms it is too big for.

    Returns (writes, notes). Writes nothing.

    TWO BISECT SWITCHES, in the same spirit as `--no-dj` and `--no-models`,
    and the first one has already earned its place: "it did not seem to move"
    has two causes and one disc cannot tell them apart.

      drop=N       use N for every row instead of the row's own value.
      anywhere=T   forget the level and the boxes: rewrite the constant IN
                   PLACE, two words, no trampoline. If a disc built this way
                   still drops the elephant from the same height, the address
                   is wrong and no box was ever the problem -- which is
                   exactly what it said the first time. A disc built with this
                   has tarzan's attack changed everywhere; never ship one.
    """
    rooms = elephant_rooms(costume_map)
    if not rooms:
        return [], []                    # tarzan is nowhere that needs it
    catchers = catcher_table() if catchers is None else catchers
    got = tuple(elf.u32(ELEPHANT_AT + i * 4) for i in range(3))
    if got != ELEPHANT_WORDS:
        return [], [
            f"0x{ELEPHANT_AT:08X} is "
            + " ".join(f"0x{w:08X}" for w in got)
            + f", not the `lui/ori/mtc1` of {ELEPHANT_HIGH:g} section 0q "
              f"measured, so the elephant's drop height is not where this "
              f"expects it -- refusing to write it. Tarzan's attack is "
              f"unchanged, which is what an unpatched disc gives."]
    if anywhere:
        low = ELEPHANT_LOW if drop is None else float(drop)
        hi, lo = _lui_ori(_E_AT, _f32(low))
        return [(ELEPHANT_AT, hi), (ELEPHANT_AT + 4, lo)], [
            f"BISECT BUILD: the elephant drops from {low:g} above its target "
            f"on EVERY level and in every room -- the constant is rewritten "
            f"in place and there is no trampoline, no level test and no box. "
            f"This says whether 0x{ELEPHANT_AT:08X} is the drop height at "
            f"all. Do not ship it."]
    try:
        posts = [elephant_post(catchers, lv, nm) for lv, nm, _d, _b in rooms]
    except ValueError as exc:
        return [], [str(exc)]

    # BUILT BEFORE IT IS PLACED, so the reservation cannot be short. Every
    # branch inside is PC-relative and the only absolute jump is back to
    # `ELEPHANT_RETURN`, so none of this needs to know where it will live --
    # and a hand-counted length is exactly the kind of thing that is wrong by
    # five and silently lets the next trampoline overlap this one.
    w = []

    def emit(*words):
        w.extend(words)

    emit(*_lui_ori(_E_AT, _f32(ELEPHANT_HIGH)))       # at = the shipped drop
    to_end = []
    for (level, name, row_drop, box), (px, pz) in zip(rooms, posts):
        low = row_drop if drop is None else float(drop)
        # Each row bails to the NEXT row, not to the end, so two rooms on two
        # levels are independent and a third costs one more block.
        to_next = []
        emit(0x3C000000 | (_E_T0 << 16)
             | ((LEVEL_BYTE >> 16) + (1 if LEVEL_BYTE & 0x8000 else 0)))
        emit(0x80000000 | (_E_T0 << 21) | (_E_T0 << 16)   # lb t0, lo(LEVEL)(t0)
             | (LEVEL_BYTE & 0xFFFF))
        emit(0x24000000 | (_E_T1 << 16) | level)          # addiu t1, zero, lvl
        to_next.append(len(w))
        emit(0x14000000 | (_E_T0 << 21) | (_E_T1 << 16))  # bne t0, t1, NEXT
        emit(NOP)
        # THE BOX, on the TARGET's own x and z, which the spawn has already
        # put on the stack at sp+0 and sp+8. Four one-sided compares and not a
        # circle: a circle needs a multiply and a square root to say the same
        # thing, and the boxes only have to separate one keeper from the
        # others on its own level.
        for slot, lo_v, hi_v in ((0x0, px - box, px + box),
                                 (0x8, pz - box, pz + box)):
            for bound, below in ((lo_v, True), (hi_v, False)):
                emit(0xC7A00000 | (_E_FS << 16) | slot)   # lwc1 $f3, slot(sp)
                emit(*_lui_ori(_E_T1, _f32(bound)))
                emit(0x44000000 | (0x04 << 21) | (_E_T1 << 16)
                     | (2 << 11))                          # mtc1 t1, $f2
                emit(0x46000034 | ((2 if below else _E_FS) << 16)
                     | ((_E_FS if below else 2) << 11))    # c.olt.s
                # THE SLOT BETWEEN THE COMPARE AND THE BRANCH IS NOT OPTIONAL.
                # On this core the FP condition bit is not readable by the very
                # next instruction, and the game itself never does it: every
                # `c.olt.s` on the disc has an instruction between it and its
                # `bc1f`/`bc1t` -- 0x00228358 puts a `nop` there, 0x00163D34
                # puts real work. Without it the branch reads the PREVIOUS
                # compare.
                emit(NOP)
                to_next.append(len(w))
                emit(0x45010000)                           # bc1t NEXT
                emit(NOP)
        emit(*_lui_ori(_E_AT, _f32(low)))                  # at = this row's
        to_end.append(len(w))
        emit(0x10000000)                                   # beq zero,zero,END
        emit(NOP)
        nxt = len(w)
        for k in to_next:
            w[k] |= ((nxt - (k + 1)) & 0xFFFF)
    end = len(w)
    for k in to_end:
        w[k] |= ((end - (k + 1)) & 0xFFFF)
    emit(_j(ELEPHANT_RETURN))
    emit(NOP)

    at = _arena(elf).reserve(len(w))
    patch = [(at + i * 4, word) for i, word in enumerate(w)]
    # ...and the constant load becomes a jump out. The `mtc1 at, $f2` at
    # ELEPHANT_AT+8 is the RETURN POINT rather than something skipped, so the
    # trampoline only has to produce `at` and the shipped instruction does the
    # rest -- one fewer thing copied, and $f2 is written exactly where it
    # always was.
    patch.append((ELEPHANT_AT, _j(at)))
    patch.append((ELEPHANT_AT + 4, NOP))
    notes = [
        f"tarzan is on {LEVEL_PACKAGE[lv]}, so the elephant drops from "
        f"{(rd if drop is None else float(drop)):g} above its target instead "
        f"of {ELEPHANT_HIGH:g} INSIDE a {2 * bx:g}-unit box around the "
        f"{nm!r} keeper ({px:.0f}, {pz:.0f}) and nowhere else -- that room's "
        f"ceiling is what the elephant was clipping through. Nothing about "
        f"that keeper, its leash or its recorded post is touched, so its "
        f"check sends as before."
        for (lv, nm, rd, bx), (px, pz) in zip(rooms, posts)]
    notes.append(f"the elephant trampoline is at 0x{at:08X}, "
                 f"{len(w) * 4} bytes for {len(rooms)} room(s)")
    return patch, notes


def apply_elephant(elf, costume_map, catchers=None, drop=None,
                   anywhere=False):
    """Lower tarzan's elephant in the one room that needs it."""
    writes, notes = elephant_rows(elf, costume_map, catchers, drop, anywhere)
    for at, word in writes:
        elf.put_u32(at, word)
    return writes, notes


ATTACK_TABLE = 0x004A7A90        # 14 entries, index = the COSTUME ID
ATTACK_NONE = 0x00258A3C
ATTACK_NO_COSTUME = 0x00251928


def attack_sounds(elf):
    """{costume id: (wav, ...)} out of the game's own ATTACK_TABLE.

    Each entry is a code address -- the costume's attack case. The window
    between it and the next case is disassembled for lui/addiu string
    immediates, the same reading `stub_names` does for the voice stubs.
    Costumes whose case is `ATTACK_NONE`, and those whose case names no wav,
    are ABSENT from the result rather than present with an empty tuple: five
    of the eleven have an attack sound and six do not, and "no entry" and
    "measured to be empty" should not look the same.

    The OTHER source of a costume's sounds is `taz_voice.ANIM_SOUND`, and that
    one is now known to be complete -- see the note there.
    """
    cases = {elf.u32(ATTACK_TABLE + i * 4) for i in range(14)} \
        | {ATTACK_NONE, ATTACK_NO_COSTUME}
    out = {}
    for cid in HOME_LEVEL:
        case = elf.u32(ATTACK_TABLE + cid * 4)
        if case == ATTACK_NONE:
            continue
        end = min([c for c in cases if c > case] or [case + 0x120])
        names = list(stub_names(elf, case, min(end, case + 0x200)))
        wavs = tuple(dict.fromkeys(
            (n.decode("latin-1") if isinstance(n, bytes) else n)
            for n in names
            if (n.decode("latin-1") if isinstance(n, bytes) else n)
            .lower().endswith(".wav")))
        if wavs:
            out[cid] = wavs
    return out


def _costume_rows():
    """`costume_data.COSTUME_ROWS`, read from the world rather than copied.

    Imported rather than duplicated on purpose: the whole value of this check
    is that the two readings come from different files, and a copy pasted in
    here would agree with itself forever.

    IT MOVED, AND THE CHECK IS WHY THE RECORD SURVIVED. These eleven rows used
    to sit in `costume_inject.py`; session 25 deleted the injector and lifted
    the table into `costume_data.py`, whose whole reason for existing is this
    function. Still read as TEXT rather than imported: `worlds/tazwanted/
    __init__.py` drags in BaseClasses and 9.6b's sandbox has no Archipelago,
    so a real import would take the offline suites down with it.
    """
    p = os.path.join(HERE, "worlds", "tazwanted", "costume_data.py")
    src = open(p, "r", encoding="utf-8", errors="replace").read()
    at = src.index("COSTUME_ROWS = {")
    end = src.index("}", at) + 1
    ns = {}
    exec(src[at:end], ns)                                    # noqa: S102
    return ns["COSTUME_ROWS"]


def _derangement():
    lv = list(SHUFFLE_LEVELS)
    return {l: [c for c, h in HOME_LEVEL.items()
                if h == lv[(i + 1) % len(lv)]][0]
            for i, l in enumerate(lv)}


def cmd_show(args):
    """What the executable says now, level by level."""
    src = os.path.join(HERE, ELF_NAME)
    if os.path.exists(src):
        e = Elf(open(src, "rb").read())
        where = ELF_NAME
    else:
        disc = Disc(find_iso(args.iso))
        where, blob = elf_on_disc(disc)
        disc.close()
        e = Elf(blob)
    table = stubs(e)
    ends = stub_bounds(table)
    print(f"\n  {where}: the VOICE table at 0x{VOICE_TABLE:08X}\n")
    for lv in SHUFFLE_LEVELS:
        a = e.u32(slot(lv))
        who = [c for c, s in table.items() if s == a]
        nm = stub_names(e, a, ends.get(a, a + 0x40))
        print(f"    lvl {lv:<2} {LEVEL_PACKAGE[lv]:<9} -> 0x{a:08X}  "
              f"{COSTUME_NAME[who[0]] if who else '?':<12} "
              f"{', '.join(n.decode() for n in nm)}")
    print()
    return 0


def _build_parser():
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--iso", default=None)
    sub = ap.add_subparsers(dest="verb", required=True)
    sub.add_parser("check").set_defaults(fn=cmd_check)
    sub.add_parser("show").set_defaults(fn=cmd_show)
    return ap


def main():
    args = _build_parser().parse_args()
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
