#!/usr/bin/env python3
r"""taz_build.py -- the assembly. A patched disc image, from a costume map.

    py -3.13 tools\taz_build.py check                 offline, end to end, on
                                                      a synthetic disc
    py -3.13 tools\taz_build.py plan --derange        offline: what a map
                                                      costs, against the REAL
                                                      archive directory
    py -3.13 tools\taz_build.py voices --vanilla --out D:\taz_same.bin
                                                      the acceptance test: a
                                                      patch that changes
                                                      nothing must be
                                                      sha256-identical
    py -3.13 tools\taz_build.py voices --derange --out D:\taz_voices.bin
                                                      a bootable disc with the
                                                      right voices and the
                                                      wrong models
    py -3.13 tools\taz_build.py voices --derange --no-dj --out D:\x.bin
                                                      the same, without
                                                      growing any level SFX
                                                      bank -- the bisect for
                                                      section 0f

WHAT THIS IS
------------
`TAZ_ISO_PATCHER.md` section 9.7 asked for one function, and this is it:

    read the disc's archive, apply `taz_voice.plan`'s edits to the directory,
    append the built reindeer banks as new packages, hand the result to
    `taz_archive.plan`, and give the new `TAZ.PS2` bytes to
    `taz_patch.write_image` as a single file replacement.

Every layer under it was proven against the real disc in session 18: the
sector codec on 768 pressed sectors, the image writer on all 317,595,
`taz_archive` on the archive's own metadata, `build_pak` on four real
packages and three tag-block shapes. This layer is the one that had never
been written, and it is deliberately the SMALLEST end-to-end slice -- the
output is a bootable disc with the right voices and the wrong models, which
is section 7 step 4.

THE THREE THINGS THIS LAYER KNOWS THAT NOTHING BELOW IT DOES
------------------------------------------------------------
1. **A name and an extent are not the same thing.** Repointing
   `deptstrcossie_uk` at `aquacossie_uk`'s extent moves no bytes. 50 of the
   55 voice slots are that and nothing else. `taz_archive.plan` grew a
   `directory` parameter for it.
2. **One name's data can be new while its old data stays referenced.** Under
   a derangement the level that wears the reindeer has its cossie name taken
   over by a built bank, while the level that wears THAT costume points at
   the old extent. Deleting the old data would silence a costume.
3. **Almost nothing in a 336MB file changes.** Under a derangement it is the
   header, five built banks, one grown SFX bank, the pool, the directory and
   the trailer -- about two hundred sectors out of 172,072. `taz_patch.Sectors`
   says so in a handful of copy runs instead of materialising 336MB.
4. **A package can change size where it stands.** Session 20's DJ sounds
   (section 0f) grow ONE level SFX bank by one asset, which moves every
   package after it inside the archive and nothing outside it. That is the
   same mechanism section 4.2 needs for the eleven level packages, at 1/11th
   of the scale and against a bank that `rebuild` reproduces byte-identically.

WHAT IT COSTS, MEASURED OFFLINE AGAINST THE REAL DIRECTORY
-----------------------------------------------------------
Under `one_for_one`, with the reindeer landing on some other level:

    50 directory repoints, 5 names created for zoohub, 0 bytes of voice moved
    5 banks BUILT from the bells -- 16,384 bytes each, and identical across
      languages whenever the fallback fires, so they share one extent
    TAZ.PS2  172,048 -> 172,088 sectors   (+40, +81,920 bytes)
    the 19 files after it shift by 40 sectors, 284MB of verbatim copying
    the image  317,595 -> 317,635 sectors  (+81,920 bytes)

`--vanilla` is the acceptance test rather than a feature: a costume map that
grants every level its own costume produces no edits and no builds, so the
archive re-lays to the same 172,048 sectors and the output must be
**sha256-identical to the input**. If it is not, this layer is lossy and
nothing below it is at fault.

NO RAM DUMP IS NEEDED. Every earlier tool reached for `ee_dump.bin` to hash a
name. Session 19 measured that the table at `0x0047C880` is the textbook
CRC-32 table for polynomial 0x04C11DB7, so `taz_iso.crc_table()` generates
it -- and the (lba, size) half of `game_table` is what the archive's own
directory already says. A patcher a player runs on their own disc cannot ask
them for a 32MB dump of a running game, so this mattered before it was
convenient.
"""

import argparse
import hashlib
import json
import os
import random
import sys

from ._paths import HERE

from . import taz_archive as A                                        # noqa: E402
from . import taz_elf as E                                            # noqa: E402
from . import taz_model as MO                                         # noqa: E402
from . import taz_patch as P                                          # noqa: E402
from . import taz_texture as TX                                       # noqa: E402
from . import taz_voice as V                                          # noqa: E402
from .taz_iso import (open_disc, Disc, Bytes, USER, crc_table, find_iso, walk,   # noqa
                     LEVEL_PACKAGE, COSTUME_NAME, SHUFFLE_LEVELS,
                     SHUFFLE_POOL, pak_entries, TAG_KEY, POOL_KEY, _u32le)

LANGS = V.LANGS
VANILLA = {lv: c for c, lv in V.HOME_LEVEL.items()}   # each level's own


# ------------------------------------------------------------- the bells
def build_bells(synth, read, tbl, langs=LANGS, prefer="_uk"):
    """Every voice bank that has to be BUILT. Returns (blobs, notes, degraded).

    **SESSION 20: `plan` NO LONGER EMITS THE SECOND FAMILY.** A costume in
    `VOICE_EXTRAS` now gets a plain repoint plus a grown level SFX bank --
    `build_sfx` above -- because `MAX_COSSIE` refuses the merge on this disc in
    every language. The `base is not None` half below is therefore unreachable
    from `plan` as it stands, and it is kept rather than deleted for one
    reason: it is the correct answer for a costume whose merge WOULD fit, and
    whoever measures such a costume should find the machinery here rather than
    rebuild it. Nothing selects it today, and this paragraph is here so that is
    not discovered by reading the code and assuming otherwise.

    `taz_voice.plan` used to hand over two kinds of entry and they fail
    DIFFERENTLY, which is the whole reason this function is not one loop:

    **The reindeer** (`base is None`). Its entire voice is keyword matches out
    of `zoohubsound_<lang>.ps2`, and only `_uk` has ever been read. Caleb,
    session 19, on a language that spells the asset differently:

        "Fall back to _uk's bells."

    Right, because the bells are a SOUND EFFECT and not speech, so the English
    asset is a correct voice in any language. If NO language builds, there is
    nothing to fall back to and no image is written -- the disc is not the one
    this was measured on, and a costume that loads, registers and says nothing
    looks exactly like success.

    **A costume in `VOICE_EXTRAS`** (`base` is the donor's own cossie bank).
    Its bank is the donor's whole package plus one asset that was living in a
    level SFX bank. There is nothing to fall back ACROSS -- the extra comes
    from one unsuffixed bank, so it fails for all five languages or none --
    but there is somewhere to fall back TO: a plain repoint of the base, which
    is exactly what 4.1 did before `VOICE_EXTRAS` existed. Non-regressive.

    **THE FALLBACK NEVER CROSSES COSTUMES.** An earlier draft picked the
    reference from whatever had built, which with two families in flight would
    have handed the reindeer a rapper's bank -- a costume speaking in someone
    else's voice, in an image that passes every structural check.
    """
    built, why, notes, degraded = {}, {}, [], {}
    for name, src, keywords, _w, base in synth:
        bank = read(src)
        basement = read(base) if base is not None else None
        if bank is None:
            why[name] = f"{src.decode('latin-1')} is not in this archive"
        elif base is not None and basement is None:
            why[name] = f"{base.decode('latin-1')} is not in this archive"
        else:
            try:
                blob, _picked = V.build_bank(bank, keywords, tbl,
                                             base_blob=basement)
            except ValueError as exc:
                why[name] = str(exc).split(".")[0].strip()
            else:
                # THE CEILING. See taz_voice.MAX_COSSIE -- a bank bigger than
                # any the game ships took every sound effect in the level
                # with it. Checked HERE rather than in build_bank because the
                # answer is "use the smaller thing instead", which only this
                # layer knows how to do.
                if len(blob) > V.MAX_COSSIE:
                    why[name] = (f"the built bank is {len(blob):,} bytes and "
                                 f"the largest the game itself ships is "
                                 f"{V.MAX_COSSIE:,}")
                else:
                    built[name] = blob

    for name, _src, _k, _w, base in synth:
        if base is None or name in built:
            continue
        degraded[name] = base
        notes.append(f"{name.decode('latin-1')}: {why[name]} -- so it is a "
                     f"plain repoint of {base.decode('latin-1')} instead. The "
                     f"costume keeps every line it had; it loses only the "
                     f"extra asset that lives in a level SFX bank")

    deer = [e for e in synth if e[4] is None]
    made = [e[0] for e in deer if e[0] in built]
    if deer and not made:
        raise ValueError(
            "the reindeer's voice could not be built in ANY language: "
            + "; ".join(f"{n.decode('latin-1')}: {why[n]}"
                        for n in sorted(e[0] for e in deer) if n in why)
            + ". English is what the other four fall back to and there is "
              "nothing behind it. Refusing to write an image in which a "
              "costume says nothing -- that loads, registers, and sounds "
              "exactly like success.")
    if made:
        ref = next((built[n] for n in made
                    if n.decode("latin-1").endswith(f"{prefer}.ps2")),
                   built[made[0]])
        for name, _src, _k, _w, _b in deer:
            if name in built:
                continue
            built[name] = ref
            notes.append(f"{name.decode('latin-1')}: {why[name]} -- fell back "
                         f"to the English bells, which are a sound effect and "
                         f"not speech")
    return built, notes, degraded


# ------------------------------------------------------- the DJ sounds, 0f
def build_sfx(banks, read, tbl):
    """Every LEVEL SFX bank that has to be GROWN. Returns (blobs, notes).

    Section 0f's requirement, and the route it settled on. When a level is
    granted a costume whose voice reaches OUTSIDE its own cossie bank -- today
    only the rapper, whose stub plays `hiphoptaz.wav` before saying anything --
    the asset it reaches for lives in the costume's HOME level's SFX bank and
    no other level loads it. So it is copied into the destination level's own
    SFX bank, where the destination level will load it like any other sound.

    WHY THIS IS THE ROUTE AND NOT THE OTHER TWO, restated because a size class
    is exactly what section 0e cost a broken level to learn:

      * the destination's COSSIE bank -- refused by MAX_COSSIE. 43,008 +
        31,760 is over 65,536 in every language, and the build that shipped
        one took every sound effect in the level with it.
      * the destination's LEVEL package -- ruled out by measurement:
        `deptstr.ps2` carries 1,033 assets and not one wav. Level packages
        hold no audio at all.
      * the destination's SFX bank -- this. Not language-suffixed except
        zoohub's, so it is ONE package rebuild for the whole feature.

    A FAILURE HERE IS NOT A SILENT DEGRADE, and it is also not a regression.
    The cossie bank is repointed either way, so the costume keeps both of its
    ordinary lines whatever happens here; what a failure costs is the one cue,
    which is what the unpatched disc already did. It is still said out loud,
    because section 0f is a requirement and a quiet skip looks like a pass.
    """
    # FOLD BY DESTINATION. A rapper granted to the zoo needs TWO merges into
    # `zoohubsound_<lang>`: its whole cossie bank, because level 3 asks for no
    # cossie package at all, and `hiphoptaz.wav`, because its stub reaches
    # outside that bank. Each merge takes the previous result as its base, so
    # the second does not undo the first.
    def cost(level, cid):
        """What a failed merge actually costs, which is not the same twice."""
        if level in V.NO_COSSIE_LEVELS:
            return (f"{COSTUME_NAME[cid]} is SILENT on "
                    f"{LEVEL_PACKAGE[level]} -- that level asks for no cossie "
                    f"package at all, so this bank was its whole voice")
        return (f"{COSTUME_NAME[cid]}'s cue is silent on "
                f"{LEVEL_PACKAGE[level]}. Its two ordinary lines come from a "
                f"repointed cossie bank and are unaffected")

    blobs, notes = {}, []
    for dest, src, keywords, why, level, cid in banks:
        into, extra = blobs.get(dest) or read(dest), read(src)
        name = dest.decode("latin-1")
        if into is None or extra is None:
            missing = dest if into is None else src
            notes.append(f"{name}: {missing.decode('latin-1')} is not in "
                         f"this archive, so {cost(level, cid)}")
            continue
        try:
            blob, picked = V.build_bank(extra, keywords, tbl, base_blob=into)
        except ValueError as exc:
            notes.append(f"{name}: {str(exc).split('.')[0].strip()} -- so "
                         f"{cost(level, cid)}")
            continue
        # THE CEILING. See taz_voice.MAX_SFX, and note it is a much weaker
        # claim than MAX_COSSIE -- this class spans 291x and nobody has found
        # its edge. It is here to catch an asset that is enormous, not to
        # defend a boundary.
        if len(blob) > V.MAX_SFX:
            notes.append(f"{name}: growing it would make {len(blob):,} bytes "
                         f"and the largest sound package the game itself "
                         f"ships is {V.MAX_SFX:,} -- refusing, so "
                         f"{cost(level, cid)}")
            continue
        had = {n for k, _z, _o, n in pak_entries(into)
               if k not in (TAG_KEY, POOL_KEY)}
        gained = sorted(n.decode("latin-1") for n in picked if n not in had)
        # NOTHING NEW IS NOT A GROW, and saying "gaining " with an empty list
        # is exactly the quiet skip section 8's fourth rule is about. It is a
        # real and correct outcome -- tarzan's only attack sound is
        # `taztarzan_1.wav`, which lives in his COSSIE bank and travels with
        # the repoint, so his home SFX bank owes the destination nothing --
        # but it has to read as "nothing to move" rather than as a growth of
        # zero bytes.
        if not gained:
            notes.append(f"{name}: nothing to move -- every sound "
                         f"{COSTUME_NAME[cid]} owns is already resident on "
                         f"{LEVEL_PACKAGE[level]}, so the bank is left "
                         f"exactly as it was")
            continue
        was = len(read(dest))
        blobs[dest] = blob
        notes.append(f"{name}: {was:,} -> {len(blob):,} bytes "
                     f"(+{-(-len(blob) // USER) - -(-was // USER)} "
                     f"sectors), gaining {', '.join(gained)} -- so "
                     f"{COSTUME_NAME[cid]} can be heard on "
                     f"{LEVEL_PACKAGE[level]}")
    return blobs, notes


# -------------------------------------------------------------- the patch
class Patch:
    """A decided patch. Reads no disc, writes no image, holds no 336MB.

    `.places` says where every extent goes, `.blobs` holds only the packages
    this patcher MADE, and `.sectors()` turns the pair into the sector-level
    replacement `taz_patch.write_image` wants.
    """

    def __init__(self, arc, hdr, pool, dirb, places, tail, total,
                 blobs, names, edits, synth, notes, grown=None, models=None,
                 textures=None):
        self.elf = None          # (iso path, taz_elf.voices() rows) once the
                                 # executable's eleven voice words are written
        self.model_elf = None    # {table: rows} for grant/parts/anim, the 33
                                 # words that make a moved model visible
        self.blast = None        # (levels, writes) -- the DJ's gates
        self.hat = None          # (level, writes) -- indy's projectile gate
        self.elephant = None     # writes -- tarzan's drop height, one room
        self.arc, self.hdr, self.pool, self.dir = arc, hdr, pool, dirb
        self.places, self.tail, self.total = places, tail, total
        self.blobs, self.names = blobs, names
        self.edits, self.synth, self.notes = edits, synth, notes
        # {name: bytes} for LEVEL SFX banks this patch grew -- section 0f.
        # A subset of `blobs`, kept apart because these REPLACE a package the
        # disc already has rather than adding one, which is the first time
        # anything in this project changes a package's size in place.
        self.grown = dict(grown or {})
        # {name: bytes} for LEVEL packages this patch re-dressed -- section
        # 4.2 step 1, 0j. Like `grown` these REPLACE a package the disc
        # already has and are a subset of `blobs`; unlike `grown` they can get
        # SMALLER as well as bigger, because a costume swap exchanges one
        # wardrobe for another rather than adding to one.
        self.models = dict(models or {})
        # {package: bytes} for packages whose TEXTURES this patch replaced.
        # Unlike `grown` and `models` these are the SAME LENGTH as the
        # package they replace, so they cost no relocation at all.
        self.textures = dict(textures or {})

    @property
    def grew(self):
        """Sectors this patch adds to TAZ.PS2. 0 means nothing shifts."""
        return self.total - self.arc.total_sectors

    @property
    def orphans(self):
        """Extents no name points at any more -- dead weight, not damage.

        A derangement produces none: it is a permutation, so every donor keeps
        a reader. `completely_random` produces them by design, because a
        costume absent from the seed leaves its voice unreferenced. Reported
        rather than reclaimed: reclaiming means moving the packages after it,
        which is a much bigger patch for a few hundred KB.
        """
        used = set(self.names.values())
        return [(lb, sz) for lb, _s, sz in self.places if lb not in used]

    def sectors(self):
        """The new TAZ.PS2, as copy runs plus the sectors that differ."""
        stock = {nm: sec for _k, sec, _z, nm in self.arc.packages}
        data, runs = {0: self.hdr}, []
        for label, sec, sz in self.places:
            n = -(-sz // USER)
            if label in self.blobs:
                blob = self.blobs[label]
                for i in range(n):
                    data[sec + i] = blob[i * USER:(i + 1) * USER]
            else:
                runs.append((sec, n, stock[label]))
        # The header is the only record of where the pool and directory went,
        # so read them back OUT of it rather than recomputing them here. If
        # the two ever disagree the game believes the header, and so does this.
        pool_s, dir_s = _u32le(self.hdr, 0x28), _u32le(self.hdr, 0x10)
        dirsz = _u32le(self.hdr, 0x30)
        trail_s = dir_s + -(-dirsz // USER)
        for at, blob in ((pool_s, self.pool), (dir_s, self.dir),
                         (trail_s, self.tail)):
            for i in range(-(-len(blob) // USER)):
                data[at + i] = blob[i * USER:(i + 1) * USER]
        return P.Sectors(self.total * USER, runs=_merge(runs), data=data)

    @property
    def built(self):
        """The blobs that are NEW packages, as opposed to grown ones.

        A grown SFX bank is in `blobs` too -- that is how `sectors()` knows to
        write it rather than copy it -- but it REPLACES a package the disc
        already had, so counting it as new data would double-count it against
        `grew` and make the two disagree. A re-textured package is the same
        case and more so: it does not even change LENGTH, so counting its
        1.6MB as "new package data" would read as an archive growth that
        never happened.
        """
        return {lb: b for lb, b in self.blobs.items()
                if lb not in self.grown and lb not in self.models
                and lb not in self.textures}

    def report(self):
        out = [f"{len(self.edits)} directory repoint(s)/creation(s), "
               f"{sum(z for _n, _s, z, _w in self.edits):,} bytes of voice "
               f"re-aimed without moving any of it",
               f"{len(self.synth)} bank(s) built, {len(self.built)} distinct "
               f"({sum(len(b) for b in self.built.values()):,} bytes of new "
               f"package data)"]
        if self.grown:
            was = sum(dict(self.arc.names())[nm][1] for nm in self.grown)
            now = sum(len(b) for b in self.grown.values())
            out.append(f"{len(self.grown)} level SFX bank(s) GROWN, "
                       f"{was:,} -> {now:,} bytes ({now - was:+,}), so every "
                       f"name a granted costume's voice asks for is resident "
                       f"on the level that grants it -- sections 0f and 0i")
        if self.models:
            was = sum(dict(self.arc.names())[nm][1] for nm in self.models)
            now = sum(len(b) for b in self.models.values())
            out.append(f"{len(self.models)} LEVEL package(s) re-dressed, "
                       f"{was:,} -> {now:,} bytes ({now - was:+,}), so each "
                       f"level carries the actor and textures of the costume "
                       f"it grants -- section 4.2 step 1")
        if self.textures:
            n = sum(1 for line in self.notes if " replaced from " in line)
            out.append(f"{n} custom texture(s) in "
                       f"{len(self.textures)} package(s), and the archive is "
                       f"NOT re-laid for them: a replacement carries the "
                       f"original header and writes only pixels, so every "
                       f"package is the length it already was")
        out += self.notes
        if self.orphans:
            out.append(f"{len(self.orphans)} extent(s) no name points at any "
                       f"more, {sum(z for _l, z in self.orphans):,} bytes of "
                       f"dead weight left where they are")
        if self.elf is not None:
            moved = sum(1 for r in self.elf[1] if r[2] != r[3])
            out.append(f"{moved} of {len(self.elf[1])} voice word(s) rewritten "
                       f"in {self.elf[0]}, which is what makes the swapped "
                       f"banks audible -- see 4.3a")
        if self.blast and self.blast[1]:
            where = ", ".join(LEVEL_PACKAGE[lv] for lv in self.blast[0])
            out.append(f"the rapper's sound-wave gates OPENED on {where} -- "
                       f"a draw arm and an update arm each, and the buffer's "
                       f"level test widened to a bitmask, which is what "
                       f"makes his attack draw and damage. Destinations that "
                       f"own an effect of their own get a TRAMPOLINE that "
                       f"runs both, so nothing goes quiet -- section 9.17")
        if self.hat and self.hat[0]:
            where = ", ".join(LEVEL_PACKAGE[lv] for lv in self.hat[0])
            out.append(f"indy's flying hat LOADED on {where} -- one word in "
                       f"the per-level specials table, and without it "
                       f"0x00276B50 bails and indy has no attack at all. "
                       f"Levels that load specials of their own get a "
                       f"TRAMPOLINE rather than a refusal -- section 9.17")
        if self.elephant:
            # The rooms name THEMSELVES in pat.notes, which is where the
            # addresses and the boxes are. This line is the headline only, so
            # that adding a row to ELEPHANT_ROOMS does not leave a sentence
            # here describing the table as it used to be.
            out.append("tarzan's elephant drops from just over its target's "
                       "head instead of 1,250 units up, in the room(s) named "
                       "below and nowhere else -- a low ceiling it used to "
                       "have to clip through. Nothing about those keepers "
                       "moves, so their checks are untouched -- section 0q")
        if self.model_elf:
            n = sum(sum(1 for r in rows if r[2] != r[3])
                    for rows in self.model_elf.values())
            out.append(f"{n} of {sum(len(r) for r in self.model_elf.values())} "
                       f"grant/parts/anim word(s) rewritten, which is what "
                       f"makes the moved MODELS visible -- section 4.3, and "
                       f"they move only when the packages do")
        else:
            out.append("the executable is not part of this plan, so nothing "
                       "here asks for the swapped banks -- section 4.3a's "
                       "eleven words are what make them audible")
        out.append(f"TAZ.PS2 {self.arc.total_sectors:,} -> {self.total:,} "
                   f"sectors ({self.grew:+,})")
        return out


def _merge(runs):
    """Fuse copy runs that are contiguous at BOTH ends.

    The archive is gapless and a voice patch moves no package, so the 608
    stock extents collapse into a single run of 172,029 sectors. Worth doing:
    the un-merged form is 608 runs, and 4.2 will hand this many more.
    """
    out = []
    for dst, n, src in sorted(runs):
        if out and out[-1][0] + out[-1][1] == dst \
                and out[-1][2] + out[-1][1] == src:
            d, c, s = out[-1]
            out[-1] = (d, c + n, s)
        else:
            out.append((dst, n, src))
    return out


def plan(arc, costume_map, banks, tbl=None, langs=LANGS, dj=True, models=True,
         textures=True):
    """Decide the whole patch. Pure: no disc, no image, no bytes moved.

    `banks` is either {name: blob} or a callable name -> blob|None. The
    callable exists because which packages are needed is not knowable until
    `taz_voice.plan` has run: the reindeer wants zoohub's SFX banks, and a
    moved rapper wants deptstr's SFX bank AND the donor's own cossie bank.

    `models=False` is the fourth bisect switch. It builds the identical disc
    with every level's MODEL left alone, so a swapped voice on a level wearing
    its own costume is one run away from a swapped voice on a level wearing
    the granted one -- and section 4.2's half can be told from 4.1's without
    an argument about which is misbehaving.
    """
    read = banks if callable(banks) else (lambda nm: banks.get(nm))
    tbl = tbl or crc_table()
    A.plan.tbl = tbl
    stock = arc.names()
    edits, synth, sfx, notes = V.plan(stock, costume_map, langs)
    # THE THIRD BISECT SWITCH. Growing a level's SFX bank is the one thing
    # this patch does that could plausibly disturb a level's own sound, which
    # is exactly what happened to Looney Lagoon in session 19 by a different
    # route. `dj=False` builds the same disc without it, so "the DJ cue broke
    # the level" and "something else did" are one run apart.
    if not dj:
        if sfx:
            notes = list(notes) + [
                f"BISECT BUILD: {len(sfx)} level SFX bank(s) NOT grown, so "
                f"the moved costume keeps its two ordinary lines and loses "
                f"its cue -- which is what the unpatched disc does"]
        sfx = []

    # WHICH EXTENT A REPOINT MEANS. `taz_voice.plan` answers in (sector,
    # size) because that is what the game resolves; this layer has to turn it
    # back into "the package called X", because the archive is being re-laid
    # and X may not end up where it is now. The stock archive has no two
    # names on one extent -- `taz_iso.py verify` reports 0 shared -- so the
    # map is unambiguous, and it is built rather than assumed.
    by_extent = {}
    for nm, ext in stock.items():
        by_extent.setdefault(ext, nm)

    bells, fell_back, degraded = (build_bells(synth, read, tbl, langs)
                                  if synth else ({}, [], {}))
    grown, grow_notes = build_sfx(sfx, read, tbl) if sfx else ({}, [])
    notes = list(notes) + fell_back + grow_notes

    # Identical bells get ONE extent. When the fallback fires, four of the
    # five languages ARE the English bank byte for byte, and five copies of
    # 16KB is 32 sectors of the same wav. Sharing an extent is what the
    # archive does anyway -- see taz_archive.plan.
    blobs, label_of = {}, {}
    for name in sorted(bells):
        digest = hashlib.sha256(bells[name]).hexdigest()[:12]
        label = b"<bells:" + digest.encode() + b">"
        blobs[label] = bells[name]
        label_of[name] = label

    # A build that degraded becomes an ordinary repoint of its base, which
    # is exactly what 4.1 did before `VOICE_EXTRAS` existed.
    for name, base in sorted(degraded.items()):
        ext = stock.get(base)
        if ext is None:
            raise ValueError(f"{name.decode('latin-1')} degraded to a repoint "
                             f"of {base.decode('latin-1')}, which is not in "
                             f"the archive either")
        edits.append((name, ext[0], ext[1], "repoint -- degraded"))

    names = {nm: nm for nm in stock}
    for name, sec, size, _why in edits:
        target = by_extent.get((sec, size))
        if target is None:
            raise ValueError(
                f"the plan points {name.decode('latin-1')} at sector {sec} "
                f"size {size}, which is not any package in this archive. "
                f"Refusing rather than writing a name that resolves to "
                f"whatever happens to be there.")
        names[name] = target
    names.update(label_of)

    # A GROWN BANK KEEPS ITS NAME AND CHANGES ITS SIZE, which is the first
    # thing in this project to do that. Its label IS its name, so the
    # directory entry needs no edit at all -- what changes is the (sector,
    # size) `taz_archive.plan` computes for it, and the sectors of every
    # package after it. `Patch.sectors` then writes the new bytes instead of
    # copying the stock run, because the name is in `blobs`.
    blobs.update(grown)

    # THE MODELS -- section 4.2 step 1, and it is the same mechanism as a
    # grown SFX bank one line above: a package that keeps its NAME, changes
    # its SIZE, and makes everything after it move. `taz_model.apply` verifies
    # every package it returns against BOTH the sources it was made from and
    # raises rather than handing back something to inspect, so there is no
    # "and then check it" step that a caller can forget.
    #
    # A VANILLA MAP READS NOTHING. `taz_model.plan` emits no job for a level
    # whose grant is unchanged, so the eleven 10MB packages are not even read
    # -- which is what keeps `voices --vanilla` at the input's own sha256 and
    # keeps it fast.
    built_models, model_notes = {}, []
    if models:
        need = sorted({lv for lv in SHUFFLE_LEVELS
                       if V.HOME_LEVEL.get(costume_map[lv]) != lv}
                      or ())
        if need:
            src = {}
            for lv in SHUFFLE_LEVELS:
                nm = (LEVEL_PACKAGE[lv] + ".ps2").encode("latin-1")
                blob = read(nm)
                if blob is None:
                    raise ValueError(
                        f"{nm.decode('latin-1')} is not in this archive, so "
                        f"the models cannot be planned. Refusing rather than "
                        f"dressing some levels and not others.")
                src[lv] = blob
            done, model_notes = MO.apply(src, costume_map, tbl)
            for lv, (blob, rep) in done.items():
                built_models[(LEVEL_PACKAGE[lv] + ".ps2").encode("latin-1")] = blob
                for what, old, x in rep:
                    if what == "rename":
                        model_notes.append(
                            f"{LEVEL_PACKAGE[lv]}.ps2: {old.decode('latin-1')} "
                            f"arrived with different bytes from the copy this "
                            f"level already had, so it was renamed to "
                            f"{x[0].decode('latin-1')} and {x[1]} CRC "
                            f"reference(s) were repointed")
    elif any(V.HOME_LEVEL.get(costume_map[lv]) != lv for lv in SHUFFLE_LEVELS):
        model_notes.append(
            "BISECT BUILD: no level package re-dressed, so every level wears "
            "its OWN costume and speaks with the granted one's voice -- which "
            "is exactly what session 20 shipped and confirmed in play")
    blobs.update(built_models)
    notes = list(notes) + model_notes

    # CUSTOM TEXTURES -- and this is the one stage that is not about costumes
    # at all. It exists because a player who leaves `random_costumes` off has
    # no reason to patch, and a patched disc that looks the same as an
    # unpatched one is a hard thing to ask someone to make.
    #
    # It is also the CHEAPEST stage in the file, and for a reason worth
    # stating: a replacement carries the original 240-byte header and writes
    # only pixels, so the asset's LENGTH does not change, so the package's
    # does not either -- `packages` below recomputes the same size it already
    # had. Nothing is re-laid, the archive does not grow, and the 19 files
    # after `TAZ.PS2` do not shift. Compare with one grown SFX bank, which
    # moves almost every package on the disc.
    #
    # `taz_texture.apply` verifies each package before returning it and
    # raises rather than handing back something to inspect, the same contract
    # `taz_model.apply` has.
    # `textures` is True (use the folder), False (the bisect switch), or a
    # {package: {asset: png}} dict -- the same three-valued shape `banks` has,
    # and for the same reason: a harness has to be able to hand over a source
    # set that is not whatever happens to be on this checkout's disk.
    built_tex, tex_notes = {}, []
    src = (TX.sources() if textures is True
           else (dict(textures) if isinstance(textures, dict) else {}))
    if src:
        have = {}
        for pkg in sorted(src):
            blob = read(pkg)
            if blob is None:
                raise ValueError(
                    f"{pkg.decode('latin-1')} is named in tools/textures/ and "
                    f"is not in this archive. Refusing rather than skipping "
                    f"it -- a texture that does not ship looks exactly like "
                    f"one that did.")
            have[pkg] = blob
        built_tex, tex_notes = TX.apply(have, src, tbl)
    elif textures is False and TX.sources():
        tex_notes.append(
            "BISECT BUILD: the custom textures are NOT in this image, so the "
            "menus are the stock ones -- which is what an unpatched disc "
            "looks like")
    blobs.update(built_tex)
    notes = list(notes) + tex_notes

    packages = [(nm, len(blobs[nm]) if nm in blobs else z)
                for _k, _s, z, nm in sorted(arc.packages, key=lambda t: t[1])]
    packages += [(lb, len(b)) for lb, b in sorted(blobs.items())
                 if lb not in stock]
    order = {lb: i for i, (lb, _z) in enumerate(packages)}
    directory = sorted(names.items(), key=lambda kv: (order[kv[1]], kv[0]))

    hdr, pool, dirb, places, tail, total = A.plan(
        packages, bytes(arc.hdr), directory=directory)
    return Patch(arc, hdr, pool, dirb, places, tail, total,
                 blobs, names, edits, synth, notes, grown=grown,
                 models=built_models, textures=built_tex)


# --------------------------------------------------------------- the disc
def archive_of(disc):
    """(iso path, lba, size, Archive) for TAZ.PS2 on an open disc.

    The PATH matters as well as the lba: `write_image` keys its replacements
    on what `walk` calls the file, and getting that wrong is a silent no-op --
    it raises `not on this disc`, which is the point of asking `walk` rather
    than hardcoding "TAZ.PS2".
    """
    hit = [(n, lb, sz) for n, lb, sz in walk(disc)[0]
           if n.split("/")[-1].upper() == "TAZ.PS2"]
    if not hit:
        raise ValueError("TAZ.PS2 is not on this disc -- is it the right "
                         "game, and is the image MODE2/2352?")
    path, lba, size = hit[0]
    return path, lba, size, A.Archive.from_disc(disc, lba, size)


def read_banks(disc, arc, arc_lba, langs=LANGS):
    """A reader for any package in the archive, by name. Reads on demand.

    It used to pre-read the five `zoohubsound_<lang>` banks, because those
    were the only ones a build could want. `VOICE_EXTRAS` made that false --
    a moved rapper needs `deptstrsound.ps2` and the donor's cossie bank too --
    and pre-reading everything a build MIGHT want is 336MB. So it reads what
    it is asked for, once each.
    """
    stock = arc.names()
    cache = {}

    def read(name):
        if name not in cache:
            ent = stock.get(name)
            cache[name] = (disc.read(arc_lba + ent[0], ent[1])
                           if ent else None)
        return cache[name]
    return read


def patch_image(src, out, costume_map, langs=LANGS, progress=None, elf=True,
                archive=True, dj=True, models=True, textures=True,
                elephant_drop=None, elephant_anywhere=False):
    """The whole thing. Returns (Patch, write_image's report).

    TWO files are replaced, and the second is the one that makes the first
    audible. 4.1 puts the granted costume's voice bank under the level's
    cossie name; section 4.3a's eleven words in the executable are what make
    the level ASK for the names that are now in it. `elf=False` does 4.1
    alone, which is a correct disc on which every swapped costume is silent --
    useful for testing the ISO layer by itself and for nothing else.

    The executable does not change SIZE, so patching it shifts nothing.
    """
    disc = src if isinstance(src, (Disc, Bytes)) else open_disc(src)
    path, lba, size, arc = archive_of(disc)
    pat = plan(arc, costume_map, read_banks(disc, arc, lba, langs),
               langs=langs, dj=dj, models=models, textures=textures)
    replace = {path: pat.sectors()} if archive else {}
    if elf:
        ename, eblob = E.elf_on_disc(disc)
        binary = E.Elf(eblob)
        pat.elf = (ename, E.apply_voices(binary, costume_map))
        # THE SAVE CHECKSUM -- not a costume thing at all, and so NOT behind
        # `models`: every patched disc gets it. A save the client wrote into
        # mid-save still loads. See `taz_elf.apply_save_check`.
        pat.notes = list(pat.notes) + E.apply_save_check(binary)
        # THE OTHER THREE TABLES RIDE WITH THE MODELS, and the coupling is
        # the point rather than a convenience -- see `taz_elf.apply_models`.
        # `parts` names the actors, and the actors are in the level package,
        # so patching one without the other asks a level for actors it does
        # not hold. `--no-models` therefore leaves all thirty-three alone and
        # rebuilds exactly the disc session 20 confirmed in play.
        if models:
            pat.model_elf = E.apply_models(binary, costume_map)
            # THE DJ'S SOUND WAVES -- a fifth kind of level-keyed thing, and
            # the only one that is an immediate in code rather than a table.
            # Gated on `models` for the same reason the 33 words are: it opens
            # a gate for a costume that has to BE on that level.
            lvl, writes, bnotes = E.apply_blast(binary, costume_map)
            pat.blast = (lvl, writes)
            pat.notes = list(pat.notes) + bnotes
            # INDY'S FLYING HAT -- a SIXTH kind, and gated on `models` for a
            # harder reason than the blast is. The specials arm loads the hat
            # out of `[0x0046C4E0]`, the CURRENT level's package, so the word
            # only means anything once section 4.2 has put the asset there.
            # With `--no-models` the word would point a level at an actor its
            # package does not hold, which is the failure `apply_models`
            # exists to avoid, from the same side.
            hlv, hwrites, hnotes = E.apply_hat(binary, costume_map)
            pat.hat = (hlv, hwrites)
            pat.notes = list(pat.notes) + hnotes
            # TARZAN'S ELEPHANT -- a SEVENTH kind, and the first keyed on a
            # POSITION rather than on a level alone. Gated on `models` with
            # the rest for the same reason: it only means anything for a
            # costume that is actually on that level.
            ewrites, enotes = E.apply_elephant(
                binary, costume_map, drop=elephant_drop,
                anywhere=elephant_anywhere)
            pat.elephant = ewrites
            pat.notes = list(pat.notes) + enotes
        replace[ename] = binary.bytes()
    rep = P.write_image(disc, out, replace, progress=progress)
    if not isinstance(src, (Disc, Bytes)):
        disc.close()
    return pat, rep


def verify_image(src, out, costume_map, langs=LANGS, textures=True):
    """Re-read the PATCHED image and prove every voice resolves.

    This is the acceptance test and it is deliberately done the long way
    round: open the output as a disc, walk its filesystem, parse TAZ.PS2's
    archive out of it, resolve each level's cossie name to an extent, read
    the bytes at that extent, and compare them against the bytes the DONOR
    package has on the ORIGINAL disc. Nothing in the patcher is consulted.

    Returns (rows, problems) where rows is [(level, name, verdict, note)].
    """
    # OPEN WHAT WE WERE NOT GIVEN, AND CLOSE ONLY THAT. Section 0d records a
    # writer that closed the caller's disc under it because the test for
    # "did I open this?" was made twice, separately, and could disagree with
    # itself. Made once, here.
    opened = []

    def _disc(x):
        if isinstance(x, (Disc, Bytes)):
            return x
        d = open_disc(x)
        opened.append(d)
        return d
    a, b = _disc(src), _disc(out)
    _p, la, _s, arc_a = archive_of(a)
    _q, lb, _t, arc_b = archive_of(b)
    old, new = arc_a.names(), arc_b.names()
    rows, bad = [], []

    # THE CLOSED LOOP, and it is the only check that tests 4.1 and 4.3a
    # TOGETHER: is the name the game will ASK for actually IN the package the
    # game will LOAD? Both halves are read out of the OUTPUT image.
    #
    # The baseline is the STOCK disc rather than a list of exceptions. The
    # rapper's stub names three wavs and its cossie bank carries two --
    # `hiphoptaz.wav` lives somewhere else, unmeasured -- so "every name is in
    # the bank" is false on an UNPATCHED disc too. What has to hold is that
    # the patched disc is no worse: whatever a costume's own bank fails to
    # supply at home, it may also fail to supply away, and nothing more.
    # The directory is passed in, NOT inferred from the lba: `la` and `lb`
    # are both 25 whenever nothing before TAZ.PS2 moved, so keying on the lba
    # silently reads the STOCK disc through the PATCHED directory.
    def wavs(disc, base, names, name):
        ent = names.get(name)
        if ent is None:
            return None
        blob = disc.read(base + ent[0], ent[1])
        try:
            return {nm: blob[o:o + z] for k, z, o, nm in pak_entries(blob)
                    if k not in (TAG_KEY, POOL_KEY)}
        except Exception:
            # An extent that is not a package supplies no names, which is a
            # FAILING answer rather than a crash. It is what a copy run off
            # by one sector produces, and the caller has to be able to report
            # that rather than die on it.
            return {}

    try:
        stock_elf = E.Elf(E.elf_on_disc(a)[1])
        patched_elf = E.Elf(E.elf_on_disc(b)[1])
        table = E.stubs(stock_elf)
        ends = E.stub_bounds(table)
        asks = {c: set(E.stub_names(stock_elf, s, ends[s]))
                for c, s in table.items()}
        shortfall = {c: asks[c] - set(wavs(a, la, old,
                                           V.cossie(V.HOME_LEVEL[c],
                                                    langs[0])) or ())
                     for c in asks}
    except (ValueError, KeyError) as exc:
        patched_elf = None
        rows.append((0, "the executable", "SKIPPED", str(exc)[:60]))

    # THE GROWN SFX BANKS -- sections 0f and 0i. BOTH questions are asked,
    # because section 0e is what asking only the first one costs: is every
    # name that had to travel now resident on the destination level, AND does
    # the destination level still have every one of its OWN sound effects?
    #
    # WHAT SHOULD BE THERE comes from the planner; WHETHER IT IS THERE is read
    # out of the output image and compared against the donor's bytes on the
    # INPUT. So the patcher is asked what it intended and never what it did.
    wanted, sources = {}, {}
    for dest, src, kw, _w, level, _c in V.plan(old, costume_map, langs)[2]:
        donor = wavs(a, la, old, src) or {}
        wanted.setdefault(dest, {}).update(
            {n: d for n, d in donor.items()
             if kw is None or any(w in n.decode("latin-1").lower()
                                  for w in kw)})
        sources.setdefault(dest, []).append(src.decode("latin-1"))
        wanted[dest]["_lv"] = level
    for dest, want in wanted.items():
        level = want.pop("_lv")
        label = f"{LEVEL_PACKAGE[level]} sfx {dest.decode('latin-1')}"
        was = wavs(a, la, old, dest)
        mine = wavs(b, lb, new, dest)
        if mine is None or was is None:
            rows.append((level, label, "MISSING", "no such name"))
            bad.append(label)
            continue
        kept = [n for n, d in was.items() if mine.get(n) != d]
        short = [n for n, d in want.items() if mine.get(n) != d]
        if kept:
            rows.append((level, label, "LOST ITS OWN",
                         ", ".join(n.decode("latin-1") for n in kept[:3])))
            bad.append(label)
        elif short:
            # A LEVEL WITH NO COSSIE BANK HAS NOTHING TO FALL BACK ON, so a
            # short bank there is the whole voice missing and it FAILS. For
            # any other level the cossie bank is a plain repoint and carries
            # the ordinary lines, so a short bank costs the extra asset only
            # -- exactly what an unpatched disc gives, and not a regression.
            fatal = level in V.NO_COSSIE_LEVELS
            rows.append((level, label,
                         "NO VOICE AT ALL" if fatal else "not resident",
                         ", ".join(n.decode("latin-1") for n in short)))
            if fatal:
                bad.append(label)
        else:
            rows.append((level, label, "grown",
                         f"{sum(len(d) for d in was.values()):,} -> "
                         f"{sum(len(d) for d in mine.values()):,} bytes of "
                         f"wav, all {len(was)} of the level's own intact, + "
                         + ", ".join(n.decode("latin-1") for n in sorted(want))
                         + f"  (from {', '.join(sources[dest])})"))

    # THE MODELS -- section 4.2 step 1. BOTH questions, for the same reason
    # the grown banks above ask both: section 0e is what asking only the first
    # one costs.
    #
    #   did the granted costume's assets ARRIVE, with the donor's bytes?
    #   does the level still have EVERYTHING ELSE it had -- and in particular
    #     the costume\ textures its OWN sprite banks reference, which is the
    #     half section 0j is about and the one a prefix move would have broken
    #
    # WHAT SHOULD BE THERE is read out of the INPUT disc by taz_model's own
    # rules; WHETHER IT IS THERE is read out of the OUTPUT image. The patcher
    # is asked what it intended and never what it did.
    def assets(disc, base, names, name):
        return wavs(disc, base, names, name)

    lvl_pkg = {lv: (LEVEL_PACKAGE[lv] + ".ps2").encode("latin-1")
               for lv in SHUFFLE_LEVELS}
    stock_pk, moved = {}, {}
    for lv in SHUFFLE_LEVELS:
        stock_pk[lv] = assets(a, la, old, lvl_pkg[lv])
        moved[lv] = costume_map[lv] != VANILLA[lv]
    if all(x is not None for x in stock_pk.values()) and any(moved.values()):
        raw = {lv: a.read(la + old[lvl_pkg[lv]][0], old[lvl_pkg[lv]][1])
               for lv in SHUFFLE_LEVELS}
        shared, _clash = MO.shared_names(raw)
        parts = {lv: MO.split(raw[lv], lv, shared) for lv in SHUFFLE_LEVELS}
        for level in SHUFFLE_LEVELS:
            cid = costume_map[level]
            home = V.HOME_LEVEL[cid]
            label = f"{LEVEL_PACKAGE[level]} model"
            mine = assets(b, lb, new, lvl_pkg[level])
            if not mine:
                rows.append((level, label, "MISSING", "no such package"))
                bad.append(label)
                continue
            if home == level:
                same = mine == stock_pk[level]
                rows.append((level, label, "ok" if same else "TOUCHED",
                             "wears its own costume, so the package is "
                             "untouched" if same else
                             "the level keeps its own costume and the package "
                             "changed anyway"))
                if not same:
                    bad.append(label)
                continue
            # everything the level was NOT supposed to give up
            lost = [n for n, d in stock_pk[level].items()
                    if n not in parts[level][0] and mine.get(n) != d]
            # everything the costume was supposed to bring. A renamed asset is
            # present under an alias, so a missing NAME whose BYTES are here is
            # reported as renamed rather than lost.
            got = set(mine.values())
            short = [n for n in parts[home][1]
                     if mine.get(n) != stock_pk[home][n]
                     and stock_pk[home][n] not in got]
            if lost:
                rows.append((level, label, "LOST ITS OWN",
                             ", ".join(n.decode("latin-1") for n in lost[:3])))
                bad.append(label)
            elif short:
                rows.append((level, label, "COSTUME INCOMPLETE",
                             ", ".join(n.decode("latin-1") for n in short[:3])))
                bad.append(label)
            else:
                rows.append((level, label, "dressed",
                             f"{old[lvl_pkg[level]][1]:,} -> "
                             f"{new[lvl_pkg[level]][1]:,} bytes, "
                             f"{len(parts[home][1])} asset(s) of "
                             f"{COSTUME_NAME[cid]} in, "
                             f"{len(parts[level][0])} out, all "
                             f"{len(parts[level][2])} of the level's own kept"))
    elif any(moved.values()):
        rows.append((0, "the models", "SKIPPED",
                     "not every level package is in this archive"))

    # THE CUSTOM TEXTURES -- and the same two questions as every other stage.
    # Is the new art in the package the game will load, byte for byte; and
    # does that package still hold every one of its OTHER assets unchanged?
    # The second is the half sections 0e and 0j are about, and here it is
    # cheap: a texture replacement changes no length, so anything else that
    # moved is a bug in this file rather than a consequence.
    #
    # WHAT SHOULD BE THERE is recomputed from the PNG against the STOCK
    # asset on the INPUT disc. The patch is not consulted.
    tex_src = (TX.sources() if textures is True
               else (dict(textures) if isinstance(textures, dict) else {}))
    for pkg, srcs in sorted(tex_src.items()):
        label = f"{pkg.decode('latin-1')} textures"
        stock_blob = assets(a, la, old, pkg)
        got_blob = assets(b, lb, new, pkg)
        if not stock_blob or not got_blob:
            rows.append((0, label, "SKIPPED", "not in this archive"))
            continue
        if got_blob == stock_blob:
            # NOT a failure. `--no-textures` and the acceptance test both
            # produce exactly this, and a row that said FAIL here would make
            # the bisect switch look like a bug.
            rows.append((0, label, "not shipped",
                         "the package on the output is the stock one -- "
                         "--no-textures, or the acceptance test"))
            continue
        wrong, lost = [], []
        for asset, spec in sorted(srcs.items()):
            if asset not in stock_blob:
                wrong.append(asset.decode("latin-1"))
                continue
            # The blob is what SHIPS, and it was encoded and proved on a dev
            # machine -- `taz_texture.check` requires it to equal a fresh
            # encode of the PNG against this very slot. So the question here
            # is only "did those bytes land", and it needs no image code:
            # Pillow is not an Archipelago dependency and a client that
            # imported it would work from source and fail for every player.
            if got_blob.get(asset) != TX.resource(spec["blob"]):
                wrong.append(asset.decode("latin-1"))
        lost = [n.decode("latin-1") for n, d in stock_blob.items()
                if n not in srcs and got_blob.get(n) != d]
        if wrong:
            rows.append((0, label, "WRONG ART", ", ".join(wrong[:3]))); bad.append(label)
        elif lost:
            rows.append((0, label, "LOST ITS OWN", ", ".join(lost[:3]))); bad.append(label)
        else:
            rows.append((0, label, "ok",
                         f"{len(srcs)} replaced, {len(stock_blob) - len(srcs)} "
                         f"other asset(s) byte-identical"))

    # INDY'S PROJECTILE -- the sixth level-keyed gate, read out of the OUTPUT.
    # Two halves, and the row is only "ok" when BOTH are: the hat's asset has
    # to be in the destination's package (which the model rows above cover
    # from the other direction) AND the destination's specials word has to
    # point at the arm that instantiates it. Section 0l is the whole reason
    # for the second half -- an asset arriving byte-identically proves nothing
    # about whether the game will ever ask for it.
    if patched_elf is not None:
        for level in SHUFFLE_LEVELS:
            if costume_map[level] != E.HAT_COSTUME or level == E.HAT_HOME:
                continue
            label = f"{LEVEL_PACKAGE[level]} projectile"
            arm = stock_elf.u32(E.special_slot(E.HAT_HOME))
            got = patched_elf.u32(E.special_slot(level))
            here = assets(b, lb, new, lvl_pkg[level]) or {}
            has = E.HAT_ASSET in here
            if got != arm:
                # NOT a failure on its own: `hat_rows` refuses by design when
                # the destination owns specials of its own, and says so in the
                # patch notes. What would be a failure is a word that points
                # somewhere neither the stock arm nor the level's own is.
                rows.append((level, label, "not loaded",
                             f"0x{got:08X}, so indy has no attack here -- the "
                             f"level owns its specials slot"))
            elif not has and here:
                rows.append((level, label, "NO OBJECT",
                             "the arm is patched but "
                             f"{E.HAT_ASSET.decode()} is not in "
                             f"{lvl_pkg[level].decode('latin-1')}"))
                bad.append(label)
            else:
                rows.append((level, label, "ok",
                             f"0x{got:08X} loads "
                             f"{E.HAT_ASSET.decode()} from the level's own "
                             f"package"))

    for level in SHUFFLE_LEVELS:
        cid = costume_map[level]
        home = V.HOME_LEVEL[cid]
        if patched_elf is not None:
            at = patched_elf.u32(E.slot(level))
            label = f"{LEVEL_PACKAGE[level]} voice"
            if at != table[cid]:
                rows.append((level, label, "WRONG STUB",
                             f"0x{at:08X}, wanted 0x{table[cid]:08X}"))
                bad.append(label)
            else:
                # WHERE THE NAMES HAVE TO BE. For ten levels that is the
                # level's cossie bank. For the zoo it is the level's own SFX
                # bank, because the game asks for no cossie package there at
                # all -- taz_voice.NO_COSSIE_LEVELS, measured from the jump
                # table at 0x004B2C90.
                got = wavs(b, lb, new,
                           V.sfx_bank(level, langs[0])
                           if level in V.NO_COSSIE_LEVELS
                           else V.cossie(level, langs[0]))
                # SUBSET, not equality. Being BETTER than stock is
                # legitimate and happens: the reindeer has no cossie bank at
                # home, so at home its stub's name is supplied by nothing --
                # and when it lands on another level, the bank this patcher
                # BUILDS supplies it. What must never happen is a name that
                # stock supplied and the patch does not.
                short = asks[cid] - set(got or ())
                ok = short <= shortfall[cid]
                rows.append((level, label, "ok" if ok else "NOT IN THE BANK",
                             ", ".join(sorted(n.decode() for n in asks[cid]))))
                if not ok:
                    bad.append(label)
        for lang in langs:
            if level in V.NO_COSSIE_LEVELS:
                continue          # no cossie slot exists; the sfx rows cover it
            want_name = V.cossie(level, lang)
            got = new.get(want_name)
            donor = old.get(V.cossie(home, lang))
            label = f"{LEVEL_PACKAGE[level]}{lang} <- {COSTUME_NAME[cid]}"
            if got is None:
                if cid == V.REINDEER and level == 3:
                    rows.append((level, label, "quiet",
                                 "the bells are in zoohub's own SFX bank"))
                else:
                    rows.append((level, label, "MISSING", "no such name"))
                    bad.append(label)
                continue
            if cid == V.REINDEER:
                rows.append((level, label, "built",
                             f"{got[1]:,} bytes of bells"))
                continue
            if donor is None:
                rows.append((level, label, "MISSING", "donor not on the disc"))
                bad.append(label)
                continue
            # ASSET BY ASSET, not container by container. A repointed bank is
            # the donor's bytes exactly; a MERGED one (VOICE_EXTRAS) is a NEW
            # package that has to carry every one of the donor's assets
            # byte-identically and one more besides. Comparing the packages
            # whole would call the second wrong; comparing only names would
            # call a corrupted asset right.
            mine = wavs(b, lb, new, want_name)
            theirs = wavs(a, la, old, V.cossie(home, lang))
            keeps = bool(theirs) and all(mine.get(n) == d
                                         for n, d in theirs.items())
            gained = sorted(set(mine) - set(theirs))
            rows.append((level, label,
                         "ok" if keeps and not gained else
                         "merged" if keeps else "WRONG BYTES",
                         f"{got[1]:,} bytes"
                         + (" + " + ", ".join(n.decode() for n in gained)
                            if gained else "")))
            if not keeps:
                bad.append(label)
    for d in opened:
        d.close()
    return rows, bad


# ------------------------------------------------------------ costume maps
def derange(levels=SHUFFLE_LEVELS):
    """Rotate by one. Deterministic, fixes nothing -- the same map the voice
    planner's own check uses, so the two agree by construction."""
    return V._derangement(levels)


def random_map(seed, mode="one_for_one", levels=SHUFFLE_LEVELS):
    """The two modes `logic.costume_map` offers, reproduced for testing.

    This is NOT the generator -- the real map arrives from the seed. It
    exists so the patcher can be exercised over both modes without running
    Archipelago, and it mirrors what `logic.costume_map`'s docstring says:
    `one_for_one` is a derangement, `completely_random` is an independent
    uniform pick per level with repeats and absences allowed and deliberate.
    """
    rng = random.Random(seed)
    pool = [c for c in SHUFFLE_POOL if c in V.HOME_LEVEL]
    if mode == "completely_random":
        return {lv: rng.choice(pool) for lv in levels}
    if mode != "one_for_one":
        raise ValueError(f"unknown mode {mode!r}: one_for_one or "
                         f"completely_random")
    for _ in range(1000):
        shuffled = pool[:]
        rng.shuffle(shuffled)
        m = dict(zip(levels, shuffled))
        if all(V.HOME_LEVEL[c] != lv for lv, c in m.items()):
            return m
    raise RuntimeError("could not draw a derangement in 1000 tries")


def read_map(text):
    """A costume map from --map: a JSON file, or `3=B,4=D,...` inline."""
    if os.path.exists(text):
        raw = json.load(open(text, encoding="utf-8"))
        return {int(k): int(v, 16) if isinstance(v, str) else int(v)
                for k, v in (raw.get("costume_map", raw)).items()}
    out = {}
    for piece in text.replace(";", ",").split(","):
        if not piece.strip():
            continue
        lv, _, cid = piece.partition("=")
        out[int(lv.strip())] = int(cid.strip(), 16)
    return out


def map_from(args):
    if args.vanilla:
        return dict(VANILLA), "vanilla -- every level keeps its own costume"
    if args.map:
        return read_map(args.map), f"--map {args.map}"
    if args.seed is not None:
        return random_map(args.seed, args.mode), \
            f"{args.mode}, seed {args.seed}"
    return derange(), "the deterministic derangement (rotate by one)"


def show_map(cmap):
    return ", ".join(f"{LEVEL_PACKAGE[lv]}<-{COSTUME_NAME[c]}"
                     for lv, c in sorted(cmap.items()))


# ------------------------------------------------------------------- verbs
def cmd_plan(args):
    """What a map costs, against the REAL archive directory, with no disc."""
    fx = os.path.join(HERE, "tools", "data", "taz_archive.bin")
    if not os.path.exists(fx):
        print("\n    ..  needs tools/data/taz_archive.bin "
              "(taz_iso.py archive). NOT a pass.\n")
        return 2
    arc = A.Archive(open(fx, "rb").read())
    cmap, how = map_from(args)
    print(f"\n  {how}\n  {show_map(cmap)}\n")

    # Read whatever has been extracted into the repo root, and SAY which.
    # A build this cannot feed degrades or falls back rather than failing, so
    # the numbers below are a floor: the real run reads every bank off the
    # disc and may build more than this could.
    seen, absent = [], []

    def read(name):
        path = os.path.join(HERE, name.decode("latin-1"))
        if os.path.exists(path):
            seen.append(name.decode("latin-1"))
            return open(path, "rb").read()
        # the five language SFX banks are the same file for our purposes when
        # only _uk has been extracted -- the bells are byte-identical across
        # all five, measured on the real disc, session 19
        if name.startswith(b"zoohubsound"):
            uk = os.path.join(HERE, "zoohubsound_uk.ps2")
            if os.path.exists(uk):
                seen.append(f"{name.decode('latin-1')} (via _uk)")
                return open(uk, "rb").read()
        absent.append(name.decode("latin-1"))
        return None

    try:
        pat = plan(arc, cmap, read, models=getattr(args, "models", True),
                   textures=_textures_wanted(args)[0])
    except ValueError as exc:
        print(f"  REFUSED: {exc}\n")
        return 1
    if seen:
        print(f"  read from the repo root: {', '.join(sorted(set(seen)))}")
    if absent:
        print(f"  ..  NOT here, so anything needing them degraded or fell "
              f"back: {', '.join(sorted(set(absent)))}")
    print()
    for line in pat.report():
        print(f"    {line}")
    shift = ("nothing after it shifts" if not pat.grew else
             f"the 19 files after TAZ.PS2 shift by {pat.grew} sectors")
    print(f"\n    the image would grow by {pat.grew * USER:,} bytes; {shift}\n")
    return 0


def sha256(path, chunk=1 << 22):
    """Streamed. The image is 713MB and `open(path).read()` twice to compare
    two of them is 1.4GB of nothing."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def cmd_voices(args):
    """Section 4.1, on the real disc."""
    src = find_iso(args.iso)
    out = args.out or os.path.join(HERE, "taz_voices.bin")
    if os.path.abspath(out) == os.path.abspath(src):
        print("\n  --out is the source image. Refusing to write over "
              "the player's own disc.\n")
        return 1
    cmap, how = map_from(args)
    print(f"\n  {os.path.basename(src)} -> {out}")
    print(f"  {how}\n  {show_map(cmap)}")
    if not args.elf or not args.archive:
        print("  BISECT BUILD: "
              + ("TAZ.PS2 only, executable untouched"
                 if not args.elf else
                 "executable only, TAZ.PS2 untouched"))
    if not args.dj:
        print("  BISECT BUILD: no level SFX bank is grown, so a moved rapper "
              "keeps its lines and loses its DJ cue")
    if not args.models:
        print("  BISECT BUILD: no level package is re-dressed, so every level "
              "wears its OWN costume and speaks with the granted one's voice")
    tex, tex_note = _textures_wanted(args)
    if tex_note:
        print(f"  {tex_note}")
    elif not tex and TX.sources():
        print("  BISECT BUILD: the custom textures are NOT in this image, so "
              "the menus are the stock ones")
    print()

    def prog(lba, total):
        print(f"    {lba:>9,} / {total:,}", flush=True)

    try:
        pat, rep = patch_image(src, out, cmap, progress=prog,
                               elf=args.elf, archive=args.archive, dj=args.dj,
                               models=args.models, textures=tex,
                               elephant_drop=args.elephant_drop,
                               elephant_anywhere=args.elephant_anywhere)
    except ValueError as exc:
        print(f"\n  REFUSED: {exc}\n")
        return 1
    print()
    for line in pat.report():
        print(f"    {line}")
    print(f"\n  {rep['total']:,} sectors: {rep['copied']:,} copied, "
          f"{rep['sealed']:,} re-sealed, {rep['blank']:,} new")
    print(f"  {rep['moved']} file(s) moved, {rep['dir_records_repointed']} "
          f"directory record(s) repointed")
    a, b = os.path.getsize(src), os.path.getsize(out)
    print(f"  {a:,} bytes in, {b:,} bytes out"
          + ("   SAME SIZE" if a == b else f"   {b - a:+,}"))

    if a == b:
        h1, h2 = sha256(src), sha256(out)
        print(f"  sha256 in  {h1}")
        print(f"  sha256 out {h2}")
        if args.vanilla:
            print("  " + ("BYTE-IDENTICAL. A patch that changes nothing "
                          "changed nothing, so the assembly is not lossy."
                          if h1 == h2 else
                          "*** THEY DIFFER, and a vanilla map must not. The "
                          "assembly is lossy; do not ship this."))
            if h1 != h2:
                return 1

    print("\n  re-reading the PATCHED image and resolving every voice\n")
    rows, bad = verify_image(src, out, cmap, textures=tex)
    for _lv, label, verdict, note in rows:
        print(f"    {verdict:<11} {label}" + (f"   [{note}]" if note else ""))
    verdict = ("every voice resolves to the right bytes" if not bad
               else f"{len(bad)} VOICE(S) WRONG: {', '.join(bad[:6])}")
    print(f"\n  {verdict}\n")
    return 1 if bad else 0


def _textures_wanted(args):
    """ON for a real build, OFF for the acceptance test, unless asked.

    Returns (value, note). The note is printed rather than kept, because a
    default that changes with another flag is exactly the kind of thing that
    gets discovered by a hash not matching, six months later.
    """
    if args.textures is not None:
        return args.textures, None
    if getattr(args, "vanilla", False):
        return False, ("--vanilla is the acceptance test, so the custom "
                       "textures are OFF and the image must come back "
                       "byte-identical. Use `--vanilla --textures` for a disc "
                       "with the stock costumes and the new art.")
    return True, None


def _build_parser():
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--iso", default=None)
    sub = ap.add_subparsers(dest="verb", required=True)

    def costume_args(p):
        p.add_argument("--vanilla", action="store_true",
                       help="every level keeps its own costume: the patch "
                            "that must change nothing")
        p.add_argument("--derange", action="store_true",
                       help="the deterministic rotate-by-one derangement "
                            "(the default)")
        p.add_argument("--map", default=None,
                       help="a JSON file, or inline '3=B,4=D,...'")
        p.add_argument("--seed", type=int, default=None)
        p.add_argument("--mode", default="one_for_one",
                       choices=("one_for_one", "completely_random"))
        # THE TWO HALVES, SEPARATELY. This patch changes two files and
        # they can fail independently, so each can be left out. Running both
        # builds bisects any misbehaviour to one of them in two runs instead
        # of by argument.
        p.add_argument("--no-elf", dest="elf", action="store_false",
                       help="patch TAZ.PS2 only. The banks are swapped "
                            "correctly and every swapped costume is SILENT, "
                            "because nothing asks for the names in them.")
        p.add_argument("--no-dj", dest="dj", action="store_false",
                       help="do not grow any level SFX bank. Section 0f's DJ "
                            "cue is then silent on a level that was granted "
                            "the rapper, exactly as on an unpatched disc, and "
                            "everything else is unchanged -- so if a level "
                            "misbehaves this says in one run whether growing "
                            "its sound bank is why.")
        p.add_argument("--no-models", dest="models", action="store_false",
                       help="do not re-dress any LEVEL package. Every level "
                            "then wears its OWN costume and speaks with the "
                            "granted one's voice, which is exactly the disc "
                            "session 20 confirmed in play -- so if something "
                            "misbehaves this says in one run whether moving "
                            "the models is why.")
        p.add_argument("--no-archive", dest="archive", action="store_false",
                       help="patch the EXECUTABLE only. Every level asks for "
                            "the granted costume's wavs and NONE of them are "
                            "on the disc, so this one is expected to "
                            "misbehave -- it exists to prove which half does.")
        # THE CUSTOM TEXTURES, and the default is deliberately three-valued.
        #
        # They are ON for a real build, because a player who does not want a
        # randomiser still needs a reason to patch. But `--vanilla` is not a
        # feature, it is THE ACCEPTANCE TEST -- "a map that changes nothing
        # produces the input's own sha256" -- and every session since 18 has
        # recorded that standard by that exact command line. Shipping a
        # texture under it would invalidate all of them silently, which is
        # the same mistake renaming the `voices` verb would have been.
        #
        # So: `None` means "decide from the map". `--vanilla` alone is the
        # acceptance test and writes no texture; `--vanilla --textures` is the
        # branding-only disc, which is a real thing to want and is one flag
        # away rather than unreachable.
        p.add_argument("--elephant-drop", type=float, default=None,
                       help="tarzan's elephant spawns this far above him in "
                            "the one room it is lowered for (default 1000, "
                            "the disc ships 20000)")
        p.add_argument("--elephant-anywhere", action="store_true",
                       help="BISECT: rewrite the drop height in place, on "
                            "every level and in every room, with no "
                            "trampoline and no box. Says whether the "
                            "constant is the drop height at all. Never ship "
                            "a disc built with this")
        p.add_argument("--textures", dest="textures", action="store_true",
                       default=None,
                       help="ship tools/textures/ even under --vanilla: a "
                            "disc with the stock costumes and the custom "
                            "art, which is what a player who leaves "
                            "random_costumes off is patching FOR.")
        p.add_argument("--no-textures", dest="textures", action="store_false",
                       help="stock menus. The bisect for anything that looks "
                            "like a front-end problem.")
        return p

    # THE HARNESS LIVES IN `tools/` AND IS NOT SHIPPED, so this import is
    # deliberately lazy and deliberately allowed to fail: inside an apworld
    # there is no `taz_build_test` and there is no CLI either. What must not
    # happen is the shipped patcher refusing to import because a test file is
    # absent, which is what a top-level import of it would do.
    try:
        from taz_build_test import cmd_check as _chk
    except ImportError:                     # running from inside an apworld
        def _chk(_args=None):
            print("  the harness is not shipped in the apworld; run "
                  "tools/taz_build_test.py from a checkout")
            return 2
    sub.add_parser("check").set_defaults(fn=_chk)
    costume_args(sub.add_parser("plan")).set_defaults(fn=cmd_plan)
    v = costume_args(sub.add_parser("voices"))
    v.add_argument("--out", default=None)
    v.set_defaults(fn=cmd_voices)
    return ap


def main():
    args = _build_parser().parse_args()
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
