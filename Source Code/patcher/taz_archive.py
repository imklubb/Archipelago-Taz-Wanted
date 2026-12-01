#!/usr/bin/env python3
r"""taz_archive.py -- read and rewrite TAZ.PS2's own directory.

    py -3.13 tools\taz_archive.py check      offline, against the real
                                             header/pool/directory in
                                             tools/data/taz_archive.bin

WHY THIS LAYER EXISTS
---------------------
`taz_patch.write_image` moves whole ISO9660 files. Sections 4.1 and 4.2 move
PACKAGES, and all 608 of those live inside one ISO9660 file. This is the bit
in between: given what packages should be in the archive and how big each one
is, produce the header, the name pool, the directory, and a placement plan
saying which relative sector each package starts at.

It does NOT hold 336MB in memory. `plan()` returns placements and metadata;
whoever writes the image streams the package bytes into the sectors the plan
names.

WHAT THE ARCHIVE IS, MEASURED (session 18)
------------------------------------------
It is a package, with `unit` 2048 instead of 0x10, so every offset in it is a
relative SECTOR. Real layout, off the disc:

    sector       0            the header
    sectors      1 ..172,029  the 608 packages
    sectors 172,030 ..172,036  the name pool, 13,004 bytes, 608 names
    sectors 172,037 ..172,046  the directory, 19,488 bytes = 609 * 0x20
    sector  172,047            spare

Three ways it differs from an ordinary package, all of which a writer has to
get right and none of which are guessable:

  * **No tag block, so no `TAG_KEY` entry.** It holds packages, not typed
    assets. `build_pak` always wrote one; it takes `tags=None` now.
  * **`+0x14` is ZERO.** In an ordinary package that field is the tag block,
    which is why `pak_pool` reads it and why an archive reader that trusts it
    finds nothing. The names are at `+0x28`.
  * **`unit` 2048**, so relocating a package is a directory edit.

And two header fields nothing had ever written, measured across keeper, aqua,
deptstr and the archive itself and now produced by `build_pak`:

    +0x20  ceil((dir + dirsz) / unit)     the end of the directory
    +0x28  POOL_KEY's own +0x00           where the NAMES start
"""

import os
import struct
import sys

from ._paths import HERE

from .taz_iso import (USER, POOL_KEY, TAG_KEY, name_crc, game_table,   # noqa
                     _u32le)

HDR = 0x40
ENT = 0x20

_fails = 0


def check(label, ok, note=""):
    global _fails
    if not ok:
        _fails += 1
    print(f"    {'ok  ' if ok else 'FAIL'}  {label}" + (f"   [{note}]" if note else ""))
    return ok


class Archive:
    """The header, pool and directory of TAZ.PS2, parsed.

    Construct from the three regions rather than from the whole 336MB file --
    `taz_iso.py archive` writes exactly those three, concatenated.
    """

    def __init__(self, blob):
        self.hdr = bytearray(blob[:USER])
        self.unit = _u32le(self.hdr, 0x04)
        self.count = _u32le(self.hdr, 0x0C)
        self.dir_s = _u32le(self.hdr, 0x10)
        self.poolsz = _u32le(self.hdr, 0x2C)
        self.dirsz = _u32le(self.hdr, 0x30)
        if self.dirsz != self.count * ENT:
            raise ValueError(f"+0x30 dirsz {self.dirsz} is not count "
                             f"{self.count} * 0x20")
        want = USER + self.poolsz + self.dirsz
        if len(blob) < want:
            raise ValueError(f"need {want} bytes (header + pool + directory), "
                             f"got {len(blob)}")
        self.pool = bytes(blob[USER:USER + self.poolsz])
        self.dir = bytes(blob[USER + self.poolsz:want])
        self.tail = bytes(blob[want:])      # the directory's sector padding
                                            # onward, trailer included

        self.entries = []           # [(key, sector, size, name)] as on disc
        for i in range(self.count):
            e = i * ENT
            key = _u32le(self.dir, e + 0x04)
            no = _u32le(self.dir, e + 0x0C)
            end = self.pool.find(b"\x00", no)
            nm = self.pool[no:end if end >= 0 else no]
            self.entries.append((key, _u32le(self.dir, e + 0x00),
                                 _u32le(self.dir, e + 0x08), nm))

    @classmethod
    def from_disc(cls, disc, lba, size):
        """The same three regions, read straight off a disc.

        `taz_iso.py archive` writes them to a fixture and prints diagnostics
        about them; this reads them into memory. The order is the one thing
        that matters and it is not the obvious one: **the directory has to be
        read FIRST**, because the archive's +0x14 is zero and the only record
        of where the name pool lives is the POOL_KEY entry. A reader that
        trusts +0x14 the way `pak_pool` does finds nothing. That is measured
        on the disc as well as in the RAM dump, so it is the file's own value
        and not something the loader zeroed.
        """
        hdr = disc.sector(lba)
        cnt, dir_s = _u32le(hdr, 0x0C), _u32le(hdr, 0x10)
        poolsz, dirsz = _u32le(hdr, 0x2C), _u32le(hdr, 0x30)
        dirb = disc.read(lba + dir_s, dirsz)
        pool_s = None
        for i in range(cnt):
            if _u32le(dirb, i * ENT + 0x04) == POOL_KEY:
                pool_s = _u32le(dirb, i * ENT + 0x00)
                break
        if pool_s is None:
            raise ValueError(
                "this archive's directory has no POOL_KEY entry, so there is "
                "no record anywhere of where its names are. Is this TAZ.PS2?")
        sect = size // USER
        tail_at = dir_s + -(-dirsz // USER)
        tail = (disc.read(lba + tail_at, (sect - tail_at) * USER)
                if tail_at < sect else b"")
        return cls(hdr + disc.read(lba + pool_s, poolsz) + dirb + tail)

    @property
    def total_sectors(self):
        """How many sectors the whole archive occupies.

        Derived from the layout -- directory end plus whatever tail was read
        -- rather than from the ISO9660 file size, so it works on the fixture
        too. `check` asserts it agrees with the trailer's own middle word,
        which is the same number arrived at from the other direction.
        """
        return (self.dir_s + -(-self.dirsz // self.unit)
                + len(self.tail) // self.unit)

    @property
    def pool_s(self):
        """Where the names are, from POOL_KEY rather than from +0x14."""
        return next(s for k, s, _z, _n in self.entries if k == POOL_KEY)

    @property
    def packages(self):
        """Everything except the pool pseudo-entry: (key, sector, size, name)."""
        return [e for e in self.entries if e[0] != POOL_KEY]

    def names(self):
        return {nm: (sec, sz) for _k, sec, sz, nm in self.packages}


def plan(packages, header, unit=USER, first=1, tail=1, directory=None):
    """Lay the archive out. Returns (blob_header, pool, directory, places).

    packages:  [(label, size_bytes)] -- the DATA, in the order it should sit
               on the disc. Order matters and is preserved. Each entry gets
               its own extent, and `label` is what `places` reports back.
    directory: [(name, label)] -- the NAMES, in pool order, each naming one of
               the labels above. Defaults to one name per package in data
               order, which is exactly what the stock archive is.

    places: [(label, sector, size)] -- where the caller must stream each
    package's bytes.

    `tail` is how many spare sectors to leave after the directory. The real
    archive has one.

    WHY A NAME AND AN EXTENT ARE NOT THE SAME THING, and why this grew a
    parameter. The archive maps NAME -> EXTENT. On the stock disc that map is
    a bijection -- 608 names, 608 extents, one each -- so a `plan` that
    derived the directory straight from the data list was indistinguishable
    from a correct one, and it round-tripped byte-identically. Section 4.1 is
    the first thing that tells them apart:

      * pointing `deptstrcossie_uk` at `aquacossie_uk`'s extent is the WHOLE
        of the voice patch, and it is two names on one extent
      * under `completely_random` eleven names can share a single extent
      * the reindeer's built bank takes over a name whose old extent is still
        referenced by whichever level got the tarzan voice -- so the name and
        the data it used to own go separate ways

    Passing `directory` costs nothing when it is the identity: the stock
    archive still comes back byte-identical, which `check` asserts.
    """
    tbl = plan.tbl
    at = first
    places = []
    where = {}
    for nm, sz in packages:
        if nm in where:
            raise ValueError(f"two packages are both labelled {nm!r}. A label "
                             f"has to name one extent or the directory cannot "
                             f"say which one it means.")
        where[nm] = (at, sz)
        places.append((nm, at, sz))
        at += -(-sz // unit)

    if directory is None:
        directory = [(nm, nm) for nm, _sz in packages]
    seen = set()
    for name, label in directory:
        if label not in where:
            raise ValueError(f"the directory points {name.decode('latin-1')} "
                             f"at {label!r}, which is not one of the "
                             f"{len(packages)} packages being laid out")
        if name in seen:
            raise ValueError(f"{name.decode('latin-1')} is in the directory "
                             f"twice. The game binary-searches on the key and "
                             f"would resolve whichever it happened to land "
                             f"on.")
        seen.add(name)

    pool = bytearray()
    noff = {}
    for name, _label in directory:
        noff[name] = len(pool)
        pool += name + b"\x00"
    poolsz = len(pool)

    pool_s = at
    at += -(-poolsz // unit)
    dir_s = at

    rows = [(name_crc(name, tbl), where[label][0], where[label][1],
             noff[name]) for name, label in directory]
    rows.append((POOL_KEY, pool_s, poolsz, poolsz))
    rows.sort(key=lambda r: r[0])

    d = bytearray()
    for key, sec, sz, no in rows:
        e = bytearray(ENT)
        struct.pack_into("<I", e, 0x00, sec)
        struct.pack_into("<I", e, 0x04, key)
        struct.pack_into("<I", e, 0x08, sz)
        struct.pack_into("<I", e, 0x0C, no)
        d += e
    dirsz = len(d)
    at += -(-dirsz // unit)

    # THE TRAILER. `build_pak` writes {0, X, 1} after an ordinary package's
    # directory, and session 18 found the archive has one too -- in sector
    # 172,047, 2048-ALIGNED rather than butted against the directory's last
    # byte, holding {0, 172048, 1}.
    #
    # X does NOT follow build_pak's `(dir_end + 0x20) // unit`: that gives
    # 172,046 here, not 172,048. What fits BOTH samples is
    #
    #     align_up(dir_end, unit) / unit  +  ceil(0x20 / unit)
    #
    #     keeper   unit   16   14,102 + 2 = 14,104   observed 14,104
    #     TAZ.PS2  unit 2048  172,047 + 1 = 172,048  observed 172,048
    #
    # i.e. 0x20 bytes past the trailer's own position, rounded up to a unit.
    # TWO SAMPLES, ONE PER UNIT SIZE, so this is a fit and not a measurement,
    # and it is written down as one. For the archive the same number is also
    # its total sector count, which is a second reading the two samples cannot
    # separate -- but `check` asserts BOTH descriptions agree, so if a future
    # rebuild ever makes them disagree it says so rather than picking one.
    trail_at = -(-(dir_s * unit + dirsz) // unit)
    total = trail_at + tail
    trailer = struct.pack("<3I", 0, trail_at + -(-0x20 // unit), 1)

    hdr = bytearray(header[:USER].ljust(USER, b"\x00"))
    struct.pack_into("<I", hdr, 0x04, unit)
    struct.pack_into("<I", hdr, 0x0C, len(rows))
    struct.pack_into("<I", hdr, 0x10, dir_s)
    struct.pack_into("<I", hdr, 0x14, 0)          # no tag block. See the note.
    struct.pack_into("<I", hdr, 0x18, 0)
    struct.pack_into("<I", hdr, 0x20, -(-(dir_s * unit + dirsz) // unit))
    struct.pack_into("<I", hdr, 0x28, pool_s)
    struct.pack_into("<I", hdr, 0x2C, poolsz)
    struct.pack_into("<I", hdr, 0x30, dirsz)
    struct.pack_into("<I", hdr, 0x34, 0)          # runtime: the loader writes
                                                  # TAZ.PS2's own lba here
    tailblob = bytearray(tail * unit)
    tailblob[0:len(trailer)] = trailer
    return bytes(hdr), bytes(pool), bytes(d), places, bytes(tailblob), total


plan.tbl = None


# ------------------------------------------------------------------- check
def cmd_check(args=None):
    fx = os.path.join(HERE, "tools", "data", "taz_archive.bin")
    if not os.path.exists(fx):
        print("\n    ..  needs tools/data/taz_archive.bin")
        print("        Make it with:  py -3.13 tools\\taz_iso.py archive")
        print("        Skipped, which is NOT a pass.\n")
        return 2
    _tab, tbl = game_table(getattr(args, "dump", None))
    if tbl is None:
        print("\n    ..  needs ee_dump.bin for the CRC table. NOT a pass.\n")
        return 2
    plan.tbl = tbl
    a = Archive(open(fx, "rb").read())

    print("\n  the real archive, parsed\n")
    check("unit is 2048, so every offset in it is a relative sector",
          a.unit == USER, str(a.unit))
    check("it has a POOL_KEY entry", any(k == POOL_KEY for k, _s, _z, _n
                                         in a.entries))
    check("it has NO TAG_KEY entry, unlike every ordinary package",
          not any(k == TAG_KEY for k, _s, _z, _n in a.entries),
          "no tag block: the archive holds packages, not typed assets")
    check("+0x14 is zero -- the field an ordinary package uses for its tag "
          "block", _u32le(a.hdr, 0x14) == 0)
    check("+0x28 is where the names start, and it agrees with POOL_KEY",
          _u32le(a.hdr, 0x28) == next(s for k, s, _z, _n in a.entries
                                      if k == POOL_KEY),
          str(_u32le(a.hdr, 0x28)))
    check(f"{len(a.packages)} package names, every one re-hashing to its own "
          f"key", all(name_crc(nm, tbl) == k
                      for k, _s, _z, nm in a.packages),
          f"{sum(1 for k, _s, _z, nm in a.packages if name_crc(nm, tbl) == k)}"
          f"/{len(a.packages)}")
    keys = [k for k, _s, _z, _n in a.entries]
    check("the directory is sorted by key, because the game binary-searches "
          "it", keys == sorted(keys))

    print("\n  the layout it describes\n")
    pk = [e for e in a.entries if e[0] == POOL_KEY][0]
    first = min(s for _k, s, _z, _n in a.packages)
    last = max(s + -(-z // USER) for _k, s, z, _n in a.packages)
    check("the packages start at relative sector 1, leaving the header "
          "sector 0", first == 1, str(first))
    check("the pool sits after the last package", pk[1] >= last,
          f"pool at {pk[1]}, packages end at {last}")
    check("the directory sits after the pool",
          a.dir_s >= pk[1] + -(-a.poolsz // USER),
          f"dir at {a.dir_s}")
    holes = 0
    at = 1
    for _k, s, z, _n in sorted(a.packages, key=lambda t: t[1]):
        if s > at:
            holes += s - at
        at = max(at, s + -(-z // USER))
    check("the 608 packages are packed with NO gaps between them",
          holes == 0, f"{holes} spare sector(s)")

    print("\n  rebuilding it -- the same packages, the same order\n")
    order = sorted(a.packages, key=lambda t: t[1])
    hdr2, pool2, dir2, places, tail2, total = plan(
        [(nm, z) for _k, _s, z, nm in order], bytes(a.hdr))
    check("the name pool comes back BYTE-IDENTICAL", pool2 == a.pool,
          f"{len(pool2)} vs {len(a.pool)} bytes")
    check("the directory comes back BYTE-IDENTICAL", dir2 == a.dir,
          f"{len(dir2)} vs {len(a.dir)} bytes"
          + ("" if len(dir2) != len(a.dir) else
             f", {sum(1 for i in range(len(dir2)) if dir2[i] != a.dir[i])}"
             f" bytes differ"))
    check("the header comes back BYTE-IDENTICAL", hdr2 == bytes(a.hdr),
          ", ".join(f"+0x{i:02X}" for i in range(0, 0x40)
                    if hdr2[i] != a.hdr[i]) or "all 2048 bytes")
    check("every package is placed back at the sector it came from",
          all(p[1] == s for p, (_k, s, _z, _n) in zip(places, order)))
    check("the TRAILER after the directory comes back BYTE-IDENTICAL",
          tail2 == a.tail,
          f"{len(tail2)} vs {len(a.tail)} bytes; "
          + (", ".join(f"+{i}" for i in range(min(len(tail2), len(a.tail)))
                       if tail2[i] != a.tail[i])[:60] or "identical"))
    check("the rebuilt total matches TAZ.PS2's real sector count",
          total == 352354304 // USER, f"{total:,} vs 172,048")
    check("...and the trailer's own word agrees with that total, which is "
          "the second reading of it the two samples cannot separate",
          struct.unpack_from("<I", tail2, 4)[0] == total,
          f"trailer says {struct.unpack_from('<I', tail2, 4)[0]:,}, "
          f"total is {total:,}")

    print("\n  and it still works when something CHANGES\n")
    grown = [(nm, z + (100000 if nm == order[0][3] else 0))
             for _k, _s, z, nm in order]
    hdr3, pool3, dir3, places3, tail3, total3 = plan(grown, bytes(a.hdr))
    check("growing the first package moves every later one",
          places3[1][1] > places[1][1],
          f"second package {places[1][1]} -> {places3[1][1]}")
    check("...and the pool is unchanged, because no NAME changed",
          pool3 == a.pool)
    check("...and the header's +0x10, +0x20 and +0x28 all track",
          _u32le(hdr3, 0x10) > a.dir_s
          and _u32le(hdr3, 0x28) > _u32le(a.hdr, 0x28)
          and _u32le(hdr3, 0x20) > _u32le(a.hdr, 0x20),
          f"dir {a.dir_s}->{_u32le(hdr3, 0x10)}, "
          f"pool {_u32le(a.hdr, 0x28)}->{_u32le(hdr3, 0x28)}, "
          f"end {_u32le(a.hdr, 0x20)}->{_u32le(hdr3, 0x20)}")

    added = [(b"zoohubcossie_uk.ps2", 45056)] + \
            [(nm, z) for _k, _s, z, nm in order]
    hdr4, pool4, dir4, places4, tail4, total4 = plan(added, bytes(a.hdr))
    check("ADDING a package grows the name pool, which the handoff said "
          "could not happen", len(pool4) == len(a.pool) + 20,
          f"{len(a.pool)} -> {len(pool4)}; "
          f"len('zoohubcossie_uk.ps2') + 1 = 20")
    check("...and its directory gains exactly one entry, still sorted",
          len(dir4) == len(a.dir) + ENT
          and [_u32le(dir4, i * ENT + 4)
               for i in range(len(dir4) // ENT)]
          == sorted(_u32le(dir4, i * ENT + 4)
                    for i in range(len(dir4) // ENT)))
    check("...and every OTHER name's pool offset moved, which is exactly "
          "what an append would have got wrong",
          _u32le(dir4, [i for i in range(len(dir4) // ENT)
                        if _u32le(dir4, i * ENT + 4)
                        == name_crc(order[0][3], tbl)][0] * ENT + 0x0C) == 20,
          "the old first name now starts 20 bytes into the pool")

    print("\n  a NAME and an EXTENT are not the same thing\n")
    # The voice patch's whole shape, on the real directory: give one level
    # another level's voice by pointing its name at the other's extent, and
    # create a name for level 3 which has none. Nothing moves.
    aqua = b"aquacossie_uk.ps2"
    dept = b"deptstrcossie_uk.ps2"
    labels = [(nm, z) for _k, _s, z, nm in order]
    share = [(nm, nm) for nm, _z in labels]
    share = [(nm, aqua if nm == dept else lb) for nm, lb in share]
    share.append((b"zoohubcossie_uk.ps2", aqua))
    hdr5, pool5, dir5, places5, tail5, total5 = plan(labels, bytes(a.hdr),
                                                     directory=share)
    check("the identity directory is what the stock archive is -- passing it "
          "explicitly changes nothing",
          plan(labels, bytes(a.hdr),
               directory=[(nm, nm) for nm, _z in labels])[:3]
          == (hdr2, pool2, dir2))
    check("every package still sits exactly where it did, because a repoint "
          "moves no data",
          [p[1] for p in places5] == [p[1] for p in places],
          f"{len(places5)} extents, {sum(z for _n, _s, z in places5):,} bytes, "
          f"none of them moved")

    def _ent(dirb, name):
        k = name_crc(name, tbl)
        i = [j for j in range(len(dirb) // ENT)
             if _u32le(dirb, j * ENT + 4) == k]
        return (_u32le(dirb, i[0] * ENT), _u32le(dirb, i[0] * ENT + 8)) if i \
            else None
    check("Looningdale's asks for its own voice and gets the surfer's extent",
          _ent(dir5, dept) == _ent(dir5, aqua) == _ent(a.dir, aqua),
          f"deptstrcossie_uk -> {_ent(dir5, dept)}, which is where "
          f"aquacossie_uk has always been")
    check("...and aqua's own entry is untouched, so BOTH names resolve",
          _ent(dir5, aqua) == _ent(a.dir, aqua))
    check("the eleventh level gains a name the disc never had, pointing at an "
          "extent that already exists -- no new package data",
          _ent(dir5, b"zoohubcossie_uk.ps2") == _ent(a.dir, aqua)
          and len(dir5) == len(a.dir) + ENT
          and len(pool5) == len(a.pool) + 20,
          f"pool {len(a.pool):,} -> {len(pool5):,}, directory "
          f"{len(a.dir):,} -> {len(dir5):,}")
    check("...and the archive does not grow by one sector for it",
          total5 == total, f"{total5:,} vs {total:,}")

    for label, bad_dir, want in (
            ("a name pointed at a package that is not being laid out",
             share + [(b"nosuch.ps2", b"nosuchdonor.ps2")], "not one of"),
            ("the same name twice, which the binary search cannot resolve",
             share + [(dept, aqua)], "twice")):
        try:
            plan(labels, bytes(a.hdr), directory=bad_dir)
            check(f"MUTATION: {label} is REFUSED", False, "accepted")
        except ValueError as exc:
            check(f"MUTATION: {label} is REFUSED, by name", want in str(exc),
                  str(exc)[:70])
    try:
        plan(labels + [labels[0]], bytes(a.hdr))
        check("MUTATION: two packages sharing a label is REFUSED", False,
              "accepted")
    except ValueError as exc:
        check("MUTATION: two packages sharing a label is REFUSED, because a "
              "label has to name one extent", "both labelled" in str(exc))

    # MUTATION: the append the handoff described -- one entry bolted on, pool
    # untouched -- and what it produces.
    bad = bytearray(a.dir) + bytes(ENT)
    struct.pack_into("<I", bad, len(a.dir) + 0x0C, len(a.pool))
    off = _u32le(bad, len(a.dir) + 0x0C)
    check("MUTATION: the 'append one entry, leave the pool alone' plan gives "
          "the new entry a name offset PAST the end of the pool",
          off >= len(a.pool),
          f"offset {off} into a {len(a.pool)}-byte pool -- the name is "
          f"nowhere in the file")

    print(f"\n  {'all checks passed' if not _fails else str(_fails) + ' FAILED'}\n")
    return 1 if _fails else 0


if __name__ == "__main__":
    raise SystemExit(cmd_check())
