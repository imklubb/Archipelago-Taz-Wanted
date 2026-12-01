#!/usr/bin/env python3
r"""taz_model.py -- section 4.2 step 1. Which level package holds which model.

    py -3.13 tools\taz_model.py check     offline, against the real eleven
    py -3.13 tools\taz_model.py show      what travels and what stays, per level

WHAT A COSTUME IS, AND WHY `costume\` IS NOT THE ANSWER
-------------------------------------------------------
Section 4.2 said level 9 "must lose the rapper's ~40 `costume\` entries and
gain the surfer's". Measured on the real packages in session 21, the prefix is
not the costume:

    aqua.ps2      20 under costume\      deptstr.ps2   43 under costume\
    zoohub.ps2     8                     ghost.ps2     16

Three different things live in there, and only the first travels:

  * **the costume** -- its actors and the textures they wear. 168 of the 184
    distinct `costume\` names in the eleven packages appear in exactly ONE of
    them, which is what a costume looks like.
  * **Taz's own body** -- `noseshine.bmp`, `spottypants.bmp`, `earslined2.bmp`
    and six more, in seven to nine of the eleven packages and BYTE-IDENTICAL
    in every one. They are not any costume's and they must not be carried off
    a level by one.
  * **the level's own sprites** -- `objects\bank - sprite bank.obe` in aqua
    names `starfish`, `fishyellow`, `goldnugget03` and `raybanspecs`; ghost's
    `ghost_sprites02.obe` names `eyeball`; goldmine's names `diamond02`. Ten
    of the eleven levels have at least one. **Moving the prefix would delete
    these from the level that needs them**, and nothing in the package would
    say so -- it is a texture that resolves to nothing at run time.

So a costume is the prefix MINUS those two, and the two are measured rather
than listed:

    SHARED        a `costume\` name in two or more of the eleven packages,
                  byte-identical wherever it appears
    LEVEL_NEEDS   a `costume\` name referenced by a NON-costume asset of the
                  same package, by 4-aligned little-endian name CRC

WHY NOT THE REFERENCE CLOSURE, WHICH IS THE OBVIOUS ANSWER
-----------------------------------------------------------
An `.obe` names its textures by 4-byte little-endian CRC -- `dedupe` records
it and `keeper.obe` naming seven of its eight textures reproduces exactly.
The obvious definition of a costume is therefore the transitive closure from
its actors, and session 21 built it, and **it is wrong.**

`costume\bandana.obe` is one of the ninja's four actors and the closure gives
it `ninjakatana01.bmp` and not `bandana.bmp`. `costume\aquatrunks.bmp` is
reachable from nothing at all. Caleb, session 21, on the assets the closure
left behind in deptstr -- `blaccap`, `jordan`, `record`, `beatbox09`:

> "The costume ish things you mentioned are part of the DJ costume for sure"

So the closure MISSES real references: the big body actors carry a texture
list and the small accessory actors evidently do not, or not in this form.
Used as a definition it would strip a costume of half its wardrobe on the way
out of a level.

**It is kept, in ONE direction only.** `level_needs` asks whether a level's
own scenery references a `costume\` asset, and there a false positive costs
one asset that could have travelled while a false negative costs the level a
texture -- so the scan is used where being over-eager is the safe failure. It
is never used to decide what a costume IS.

WHAT IT COSTS TO BE WRONG, IN EACH DIRECTION
---------------------------------------------
    an asset that should travel and does not    the costume renders without it
    an asset that should stay and travels       the LEVEL renders without it
    a name that lands twice in one package      bkFind binary-searches the
                                                directory; a duplicate key is
                                                unresolvable -- REFUSED here

`SHARED` and `LEVEL_NEEDS` both fail towards "stays", and a shared name is
carried by the costume as well, so the destination has it either way. The one
case that rule exists for is real: `zoohub.ps2` grants the reindeer and holds
EIGHT assets -- antlers, a red nose, three snow sprites and `spottypants.bmp`.
Nothing else. A level receiving the reindeer must not have its own copy of
Taz's body swept out to make room for that.
"""

import os
import struct
import sys

from ._paths import HERE

from .taz_iso import (                                            # noqa: E402
    LEVEL_PACKAGE, COSTUME_NAME, SHUFFLE_LEVELS, TAG_KEY, POOL_KEY,
    build_pak, crc_table, dedupe, fourcc_at, name_crc, pak_entries,
    pak_extras, pak_pool, pak_unit, tag_block, tag_index, _u32le,
)
from .taz_voice import HOME_LEVEL, carried_header                 # noqa: E402

PREFIX = b"costume\\"

# Assets a costume needs that are NOT under costume\, keyed by the DONOR
# LEVEL PACKAGE. Mirrored from `taz_iso.COSTUME_EXTRAS` / the injector's copy,
# which is the list several sessions went into; `check` asserts they agree.
#
# The rapper's blast effect is the whole of it, and it is NOT reachable from
# any rapper actor by CRC -- the attack code names it directly -- so no scan
# will ever find it. That is exactly why the list is hand-maintained.
EXTRAS = {
    "deptstr": [b"extras\\rapperblast.obe", b"extras\\rapperblastalpha.tga"],
}

# The level packages, in the order `show` prints them.
LEVELS = tuple(sorted(SHUFFLE_LEVELS))

_fails = 0


def check(label, ok, note=""):
    global _fails
    if not ok:
        _fails += 1
    print(f"    {'ok  ' if ok else 'FAIL'}  {label}" + (f"   [{note}]" if note else ""))
    return ok


# ------------------------------------------------------------- reading one
def members(blob):
    """[(name, bytes, extra)] in the package's own DATA order.

    Data order rather than directory order, because the directory is sorted by
    name CRC and rebuilding from it would reorder every asset in the file.
    `rebuild` sorts the same way and is byte-identical on all eleven level
    packages, so this is the order that reproduces them.
    """
    ex = pak_extras(blob)
    return [(nm, blob[o:o + sz], ex[k])
            for k, sz, o, nm in sorted(pak_entries(blob), key=lambda t: t[2])
            if k not in (TAG_KEY, POOL_KEY)]


def tags_of(blob):
    """The package's tag block, exactly as long as its own entry says."""
    sz = next(z for k, z, _o, _n in pak_entries(blob) if k == TAG_KEY)
    at = pak_pool(blob)
    return blob[at:at + sz]


def under_prefix(blob):
    """Every `costume\\` name in a package."""
    return {nm for nm, _b, _e in members(blob) if nm.lower().startswith(PREFIX)}


def level_needs(blob, tbl=None):
    """{costume asset: {the non-costume assets that reference it}}.

    An `.obe` refers to its textures by 4-byte little-endian name CRC --
    documented in `taz_iso.dedupe`, and `keeper.obe` naming seven of its eight
    textures is the case that proves the reader. Every one of the 98 reference
    sites in the six costume actors of `aqua.ps2` and `deptstr.ps2` is
    4-ALIGNED, so only aligned offsets are scanned: it is the same answer on
    keeper and a quarter of the false positives.

    Measured across the eleven, ten of them have at least one, and every one
    of them is a level's sprite bank naming a pickup:

        icedome   snowbit03                    <- objects\\bank - sprite bank
        aqua      starfish fishyellow
                  goldnugget03 raybanspecs     <- objects\\bank - sprite bank
        deptstr   basketball                   <- objects\\bank - sprite bank
                  sneaker                      <- objects\\bank - sprite bank2
        contruct  cheese                       <- objects\\bank - sprite bank
        ghost     eyeball                      <- objects\\ghost_sprites02
        goldmine  diamond02                    <- objects\\bank - sprite bank
        grandc    goldnugget03                 <- objects\\feather
        tazhub    caterpillar leaftree         <- objects\\sprite bank

    zoohub, safari and museum have none.
    """
    tbl = tbl if tbl is not None else crc_table()
    mem = members(blob)
    crcs = {name_crc(nm, tbl): nm for nm, _b, _e in mem}
    out = {}
    for nm, data, _e in mem:
        if nm.lower().startswith(PREFIX):
            continue
        own = name_crc(nm, tbl)
        for i in range(0, max(0, len(data) - 3), 4):
            v = struct.unpack_from("<I", data, i)[0]
            if v == own:
                continue
            t = crcs.get(v)
            if t is not None and t.lower().startswith(PREFIX):
                out.setdefault(t, set()).add(nm)
    return out


def shared_names(packages):
    """`costume\\` names that belong to no costume, and the ones that clash.

    packages: {level: blob}

    Returns (shared, clashing). A name in two or more packages with the same
    bytes everywhere is SHARED -- Taz's own body, and the odd prop two
    costumes both wear. A name in two or more with DIFFERENT bytes would be a
    genuine conflict; there are none on this disc, and the caller refuses
    rather than guessing if one ever appears.

    Measured, session 21 -- the whole 2..10 band, all byte-identical:

        earslined2 noseshine        9    bodyeyebrow2 bodytoes3 eyeblink3
        muzzlestubble tongueline4   8      eyetex3 spottypants        7
        safaripack_straps01         3    elbowpad02 goldnugget03
                                         mtweety_bar01 mtweety_tube01
                                         shadesshine snowbit03        2

    `spottypants.bmp` is in SEVEN, including `zoohub.ps2`, which holds eight
    assets in total -- so it is Taz's own and not the DJ's, even though it sits
    beside four that are.
    """
    seen = {}
    for lvl, blob in packages.items():
        for nm, data, _e in members(blob):
            if nm.lower().startswith(PREFIX):
                seen.setdefault(nm, []).append((lvl, data))
    shared, clashing = set(), {}
    for nm, where in seen.items():
        if len(where) < 2:
            continue
        if len({d for _l, d in where}) == 1:
            shared.add(nm)
        else:
            clashing[nm] = sorted(l for l, _d in where)
    return shared, clashing


def split(blob, level, shared, tbl=None):
    """(gives, takes, stays) for one level package, by name.

    **The two are not the same set, and flattening them into one is a bug
    session 21 wrote and its own check caught.**

        gives   what LEAVES when this level's costume is granted elsewhere
                = the prefix, minus the shared assets, minus what the level's
                  own scenery needs, plus this level's EXTRAS
        takes   what ARRIVES with that costume somewhere else
                = gives, PLUS the shared assets this package happens to hold
        stays   the remainder of the prefix

    Shared assets travel IN and not OUT, and the asymmetry is the whole point:

      * out. `zoohub.ps2` holds eight assets and six of them are the reindeer.
        If shared travelled out, a level granting the reindeer would have its
        own copy of Taz's body swept away to make room and get nothing back.
      * in. `ghost.ps2` carries `earslined2`, `noseshine` and `spottypants`
        and NOT `bodyeyebrow2`, `bodytoes3`, `eyeblink3`, `muzzlestubble` or
        `tongueline4` -- the werewolf replaces those with `wolf*` variants. A
        surfer arriving in ghost needs the five ghost has never had, so the
        donor brings its copies along.

    Where the destination already has one, `edit` sees identical bytes and
    skips it, so the cost of carrying them is nothing on ten levels out of
    eleven and a few KB on the one that needs it.

    **An open question this deliberately does not depend on.** `zoohub.ps2`
    ships with none of Taz's body textures at all and the zoo renders fine,
    so they are evidently resident in something every level loads -- `taz.ps2`
    is the candidate and it has not been read (`taz_iso.py extract taz.ps2`
    returns the 352MB ISO9660 file of that name, not the package). If that is
    so, every per-level copy is redundant and none of this matters. Carrying
    them is what makes the answer not matter.
    """
    tbl = tbl if tbl is not None else crc_table()
    have = {nm for nm, _b, _e in members(blob)}
    pref = under_prefix(blob)
    needs = set(level_needs(blob, tbl))
    extra = {e for e in EXTRAS.get(LEVEL_PACKAGE[level], ()) if e in have}
    gives = (pref - shared - needs) | extra
    # **TAKES IS THE WHOLE PREFIX**, and session 21's play-test is why.
    #
    # `level_needs` finds `costume\` textures the level's own sprite bank
    # references, and this file used to conclude they were the LEVEL's. The
    # game's `parts` table says otherwise. Disassembled, each of the eleven
    # `parts` stubs names FIVE textures, and they are exactly the ones
    # `level_needs` and the orphan set had set aside:
    #
    #     parts[aquasurfer]  aquatrunks fishyellow goldnugget03
    #                        raybanspecs starfish
    #     parts[rapper]      basketball blaccap jordan sneaker spottypants
    #     parts[swat]        cheese      parts[tarzan]  caterpillar leaftree
    #
    # Caleb had already said so from the other direction, on the four the
    # reference closure left behind in deptstr: "part of the DJ costume for
    # sure". So they belong to the COSTUME -- they are its pickup and HUD
    # sprites -- and a costume that moves without them arrives incomplete.
    #
    # They are COPIED, not moved: still absent from `gives`, because the
    # level's own sprite bank references them and a level that loses one
    # renders a pickup as nothing. Copying costs a few KB and is right in both
    # directions; `edit` skips any the destination already has byte for byte.
    # `| extra` because EXTRAS live OUTSIDE the prefix -- the rapper's blast
    # is under `extras\`, so `takes = pref` alone would have left it behind,
    # which is what the identity check caught the moment this changed.
    takes = pref | extra
    return gives, takes, pref - gives


# ---------------------------------------------------------------- the edit
def retag(extra, src_tags, dst_tags, nm):
    """Translate one member's +0x14 from the donor's tag block into ours.

    +0x14 is the BYTE OFFSET of this asset's fourcc inside its package's tag
    block, so a member moving between packages needs it re-aimed. `build_pak`
    does exactly this, but it takes ONE `src_tags` for every member -- and an
    edit has members from two packages. So each incoming member is translated
    HERE, into destination coordinates, and `build_pak` is then given the
    destination's block as both `tags` and `src_tags`, where the translation
    it does is the identity.

    All eleven level packages carry `TEXRACTRSET ` and this is the identity
    today. It is done anyway because the alternative is being right by luck,
    and because `world.obe` is `SET ` and not `ACTR` -- section 9.9's fourth
    trap, which cost a byte-identical round-trip once already.
    """
    f10, f14, f18, f1c = extra
    four = fourcc_at(src_tags, f14)
    if four is None:
        raise ValueError(
            f"{nm.decode('latin-1')} has +0x14 = {f14}, which is not a fourcc "
            f"offset in its own package's tag block {src_tags!r}")
    j = tag_index(dst_tags, four)
    if j is None:
        raise ValueError(
            f"{nm.decode('latin-1')} is a {four.decode('latin-1')!r} and the "
            f"destination's tag block {dst_tags!r} has no such code")
    return (f10, j, f18, f1c)


def edit(dst, src, dst_travels, src_travels, tbl=None, tag=b"cos"):
    """Rebuild `dst` with `src`'s costume in place of its own.

    dst, src         whole packages, on-disc form
    dst_travels      the names to REMOVE from dst   (its own costume)
    src_travels      the names to TAKE from src     (the granted costume)

    Returns (blob, report) where report names every decision that was not a
    plain move: assets skipped because the destination already had them
    byte-for-byte, and assets renamed because it had them with DIFFERENT
    bytes.

    ORDER. **Each incoming asset takes the place of an outgoing one**, in the
    order each appears in its own package's data, and any surplus follows the
    last of them. Retained members never move relative to each other.

    That rule is worth the four lines it costs, because it makes the edit
    REPRODUCE ITS INPUT: run it with a level's own costume as the donor and
    every incoming asset lands in the slot its identical twin just left, so
    the package comes back byte for byte. A costume's assets are scattered --
    aqua's twenty run from data index 6 to 559 with the level's own textures
    interleaved -- so an append-at-the-end rule would reorder the file and
    that check would be impossible to write. It is the same standard
    `rebuild()` is held to and the one that found section 0h, applied to the
    function that does the new thing rather than the one that repeats the old.
    """
    tbl = tbl if tbl is not None else crc_table()
    dst_tags, src_tags = tags_of(dst), tags_of(src)
    dm, sm = members(dst), members(src)
    smap = {nm: (b, e) for nm, b, e in sm}
    missing = [n for n in src_travels if n not in smap]
    if missing:
        raise ValueError(f"the donor does not hold "
                         f"{[m.decode('latin-1') for m in missing]}")

    keep = [(nm, b, e) for nm, b, e in dm if nm not in dst_travels]

    # The destination AFTER removal is what an incoming name can collide with.
    present = {nm: b for nm, b, _e in keep}
    report, incoming = [], []
    for nm, b, e in sm:                       # donor data order
        if nm not in src_travels:
            continue
        if nm in present:
            if present[nm] == b:
                report.append(("skip", nm, None))
                continue
            report.append(("clash", nm, None))
        incoming.append((nm, b, retag(e, src_tags, dst_tags, nm)))

    # Anything still colliding differs in its bytes, so both copies have to
    # exist and ours has to be renamed -- and every CRC reference to it inside
    # the assets we are carrying has to be repointed. That is `dedupe`, which
    # exists for exactly this and was measured on the werewolf against safari.
    clashes = {nm for what, nm, _ in report if what == "clash"}
    if clashes:
        incoming, renames, refs = dedupe(incoming, set(present), tbl, tag=tag)
        report = [r for r in report if r[0] != "clash"]
        for old, new in renames.items():
            n = sum(c for _a, o, _n, c in refs if o == old)
            report.append(("rename", old, (new, n)))

    out, i, last = [], 0, None
    for nm, b, e in dm:
        if nm in dst_travels:
            if i < len(incoming):
                out.append(incoming[i])
                i += 1
            last = len(out)
        else:
            out.append((nm, b, e))
    if i < len(incoming):
        pos = len(out) if last is None else last
        out[pos:pos] = incoming[i:]

    names = [nm for nm, _b, _e in out]
    if len(names) != len(set(names)):
        dupes = sorted({n.decode("latin-1") for n in names
                        if names.count(n) > 1})
        raise ValueError(f"the edit would put {dupes} in the package twice. "
                         f"bkFind binary-searches the directory, so a "
                         f"duplicate key is unresolvable.")

    tags = tag_block([nm for nm, _b, _e in out])
    # `tag_block` derives from extensions and can never answer "SET ", so it
    # cannot reproduce a level package's own block -- keep the destination's,
    # which is what every member has just been translated into.
    if set(fourcc_at(tags, i) for i in range(0, len(tags), 4)) - \
            set(fourcc_at(dst_tags, i) for i in range(0, len(dst_tags), 4)):
        raise ValueError(f"the edit needs a type the destination's tag block "
                         f"{dst_tags!r} does not have")
    hdr = bytearray(carried_header(dst))
    # +0x1C IS THE NUMBER OF FOURCCS and `bFixupPackage` reads it -- section
    # 0h, which cost two boots and three broken levels. A level package's
    # block is `TEXRACTRSET `, so it is 3 here and not the 1 a sound bank
    # carries. Recomputed rather than carried, so it is right by construction
    # even if an edit ever changes the block.
    struct.pack_into("<I", hdr, 0x1C, len(dst_tags) // 4)
    blob = build_pak(out, tbl, unit=pak_unit(dst), header=bytes(hdr),
                     align=min(o for k, _z, o, _n in pak_entries(dst)
                               if k not in (TAG_KEY, POOL_KEY)),
                     tags=dst_tags, src_tags=dst_tags)
    return blob, report


def renames_of(report):
    """{old name: new name} out of an `edit` report, for `verify`."""
    return {old: new for what, old, x in report if what == "rename"
            for new, _n in (x,)}


def verify(blob, dst, src, dst_travels, src_travels, tbl=None, renames=None):
    """Read the EDITED package back and grade it against both sources.

    The standard is section 8's: compare BYTES, not content. Every asset in
    the output must be byte-identical to the asset of that name in whichever
    package it came from, the directory must be sorted and complete, and the
    header words `bFixupPackage` reads must be right.

    Returns a list of complaints; empty is a pass.
    """
    tbl = tbl if tbl is not None else crc_table()
    bad = []
    dm = {nm: b for nm, b, _e in members(dst)}
    sm = {nm: b for nm, b, _e in members(src)}
    out = {nm: b for nm, b, _e in members(blob)}

    for nm in sorted(set(dm) - dst_travels):
        if nm not in out:
            bad.append(f"{nm.decode('latin-1')} was dropped and should have stayed")
        elif out[nm] != dm[nm]:
            bad.append(f"{nm.decode('latin-1')} stayed but its bytes changed")
    for nm in sorted(dst_travels):
        if nm in out and nm not in src_travels:
            bad.append(f"{nm.decode('latin-1')} should have gone with the old costume")
    # An asset that collided is present under an ALIAS, and the destination's
    # own copy still holds its name -- so the rename map has to be given here
    # or the check reads the wrong entry and calls a correct edit wrong.
    #
    # A rename also changes the bytes of every asset that REFERENCED it, so
    # "byte-identical to the donor" is the wrong standard for those. The
    # substitution is recomputed here from the names alone rather than taken
    # on trust from `dedupe`'s own report: if the two ever disagree about
    # which CRC replaced which, this says so.
    renames = renames or {}
    sub = [(struct.pack("<I", name_crc(o, tbl)),
            struct.pack("<I", name_crc(n, tbl)))
           for o, n in renames.items()]
    for nm in sorted(src_travels):
        key = renames.get(nm, nm)
        want = sm[nm]
        for old, new in sub:
            want = want.replace(old, new)
        if key not in out:
            bad.append(f"{nm.decode('latin-1')} did not arrive at all")
        elif out[key] != want:
            bad.append(f"{nm.decode('latin-1')} arrived with the wrong bytes")

    keys = [k for k, _z, _o, _n in pak_entries(blob)]
    if keys != sorted(keys):
        bad.append("the directory is not sorted, so bkFind cannot binary-search it")
    if len(set(keys)) != len(keys):
        bad.append("the directory holds the same key twice")
    want = len(tags_of(dst)) // 4
    if _u32le(blob, 0x1C) != want:
        bad.append(f"+0x1C is {_u32le(blob, 0x1C)} and the tag block has {want} "
                   f"fourcc(s); bFixupPackage stops relocating the tag block "
                   f"pointer when it is zero")
    for off, why in ((0x38, "the build number bFixupPackage warns about"),
                     (0x24, "1 in every real package"),
                     (0x04, "the unit")):
        if _u32le(blob, off) != _u32le(dst, off):
            bad.append(f"+0x{off:02X} is {_u32le(blob, off)} and the "
                       f"destination's is {_u32le(dst, off)} -- {why}")
    return bad


# ---------------------------------------------------------------- the plan
def plan(packages, costume_map, tbl=None):
    """What every level package has to become. Pure; touches no bytes.

    packages:    {level: blob} for the eleven
    costume_map: {level: costume id}

    Returns (jobs, notes). A job is (level, cid, donor level, remove, add) and
    a level whose grant is unchanged GETS NO JOB -- which is what makes a
    vanilla map byte-identical, and it is the same shape `taz_voice.plan` uses
    for a repoint that is already where it belongs.
    """
    tbl = tbl if tbl is not None else crc_table()
    missing = sorted(set(SHUFFLE_LEVELS) - set(costume_map))
    if missing:
        raise ValueError(f"costume_map is missing level(s) {missing}")
    absent = sorted(set(SHUFFLE_LEVELS) - set(packages))
    if absent:
        raise ValueError(f"no package for level(s) {absent}")

    shared, clashing = shared_names(packages)
    notes = []
    if clashing:
        raise ValueError(
            f"{sorted(n.decode('latin-1') for n in clashing)} appears under "
            f"costume\\ in more than one level package with DIFFERENT bytes. "
            f"Refusing to guess which one is Taz's.")

    parts = {lvl: split(packages[lvl], lvl, shared, tbl) for lvl in packages}
    jobs = []
    for lvl in sorted(SHUFFLE_LEVELS):
        cid = costume_map[lvl]
        home = HOME_LEVEL.get(cid)
        if home is None:
            raise ValueError(f"level {lvl}: costume 0x{cid:X} has no home")
        if home == lvl:
            continue
        # what the destination GIVES UP, and what the donor SENDS -- see split
        jobs.append((lvl, cid, home, parts[lvl][0], parts[home][1]))
    for lvl, cid, home, rem, add in jobs:
        notes.append(f"{LEVEL_PACKAGE[lvl]} <- {COSTUME_NAME[cid]}: "
                     f"{len(rem)} out, {len(add)} in")
    return jobs, notes


def apply(packages, costume_map, tbl=None):
    """plan() and then do it. {level: (blob, report)} for the levels that changed.

    **Every package is verified here, against both the sources it was made
    from, before it is returned** -- and the rename map is threaded through so
    the check can read the right entry. A caller that forgot to verify would
    get an image that mounts, boots, and dresses Taz wrong, which is the class
    of failure sections 0e through 0i are all about. Raises rather than
    returning something a caller has to remember to inspect.
    """
    tbl = tbl if tbl is not None else crc_table()
    jobs, notes = plan(packages, costume_map, tbl)
    out = {}
    for lvl, cid, home, rem, add in jobs:
        blob, report = edit(packages[lvl], packages[home], rem, add, tbl)
        bad = verify(blob, packages[lvl], packages[home], rem, add, tbl,
                     renames_of(report))
        if bad:
            raise ValueError(
                f"{LEVEL_PACKAGE[lvl]}.ps2 <- {COSTUME_NAME[cid]} did not "
                f"verify: {bad}")
        out[lvl] = (blob, report)
    return out, notes


# ------------------------------------------------------------------- verbs
def _read_packages(root=None):
    """{level: blob} for whichever of the eleven are sitting in the repo root."""
    root = root or HERE
    got = {}
    for lvl in LEVELS:
        p = os.path.join(root, LEVEL_PACKAGE[lvl] + ".ps2")
        if os.path.exists(p):
            with open(p, "rb") as f:
                got[lvl] = f.read()
    return got


def cmd_show(args=None):
    pk = _read_packages()
    if not pk:
        print("\n  no level packages in the repo root. Extract them:")
        print("      taz_iso.py extract <level>.ps2\n")
        return 1
    tbl = crc_table()
    shared, clashing = shared_names(pk)
    print(f"\n  {len(pk)} of 11 level package(s)\n")
    print(f"  SHARED -- in two or more, byte-identical, belongs to no costume "
          f"({len(shared)}):")
    for n in sorted(shared):
        print(f"      {n.decode('latin-1')}")
    if clashing:
        print("  CLASHING -- in two or more with different bytes:")
        for n, w in clashing.items():
            print(f"      {n.decode('latin-1')}  {w}")
    print()
    print("  level      costume        prefix  gives  takes  stays   bytes out")
    for lvl in sorted(pk):
        gv, tk, st = split(pk[lvl], lvl, shared, tbl)
        mm = {nm: b for nm, b, _e in members(pk[lvl])}
        cid = [c for c, h in HOME_LEVEL.items() if h == lvl]
        print("  %-2d %-9s %-13s %4d %6d %6d %6d %10s"
              % (lvl, LEVEL_PACKAGE[lvl],
                 COSTUME_NAME.get(cid[0], "?") if cid else "?",
                 len(under_prefix(pk[lvl])), len(gv), len(tk), len(st),
                 format(sum(len(mm[n]) for n in gv), ",")))
    if args and getattr(args, "verbose", False):
        for lvl in sorted(pk):
            gv, tk, st = split(pk[lvl], lvl, shared, tbl)
            print(f"\n  {LEVEL_PACKAGE[lvl]} stays: "
                  f"{sorted(n.decode('latin-1').split(chr(92))[-1] for n in st)}")
    print()
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    verb = argv[0] if argv else "check"
    if verb == "show":
        class A:
            verbose = "-v" in argv or "--verbose" in argv
        return cmd_show(A())
    if verb == "check":
        from taz_model_test import run
        return run()
    print(__doc__.split("\n\n")[0])
    print("\n  verbs: check show\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
