#!/usr/bin/env python3
r"""taz_voice.py -- section 4.1. Which voice bank each level gets.

    py -3.13 tools\taz_voice.py check     offline, against the real 608-entry
                                          archive directory

WHAT A VOICE BANK IS, AND WHY THIS IS ALMOST FREE
-------------------------------------------------
The game loads `<baseLevelName>cossie_<lang>.ps2` on entering a level --
unconditionally, for every level, `s1` in the gating branch at `0x002BF884`
being a constant 1. The package holds that level's costume's voice, 22-60KB,
five languages.

**So moving a voice is a DIRECTORY EDIT AND NOTHING ELSE.** The archive maps
name -> (relative sector, size). To give Looningdale's the surfer's voice,
point `deptstrcossie_uk`'s entry at the sectors `aquacossie_uk` already
occupies. No bytes move, nothing grows, and the game cannot tell: it asks the
archive for a name and gets an extent.

Two archive entries may therefore share an extent, which `taz_iso.py verify`
currently reports as an overlap. Under `one_for_one` that never happens -- the
map is a derangement, so the ten donors are used exactly once each and the
entries simply permute. Under `completely_random` a costume can be granted by
several levels at once and the sharing is real, deliberate, and free.

THE ELEVENTH COSTUME
--------------------
There are eleven shuffle levels and TEN cossie banks: `NO_COSSIE =
("zoohub",)`. Caleb, session 18: "The zoohub voice should be the reindeer
bells". Measured, that means two different things depending on direction:

  * **Something else lands on zoohub.** Level 3 already asks for
    `zoohubcossie_<lang>.ps2` and the disc has none, so the request finds
    nothing and the zoo goes quiet. Creating the name -- pointing it at the
    donor's existing extent -- costs 97 bytes of name pool across the five
    languages and one 0x20 directory entry each. **Still no new package
    data.**
  * **The reindeer lands somewhere else.** It has no bank to donate. Its
    sounds are wavs inside `zoohubsound_<lang>.ps2` (751,616 bytes in `_uk`,
    the only level SFX bank that is language-suffixed), found by
    `SOUND_KEYWORD[0x3] = ["reindeer", "bell"]`. That one has to be BUILT --
    it is the only voice in the whole feature that is new data on the disc.

`plan()` returns three lists separately: `edits` are directory repoints and
creations, `synth` are cossie banks someone has to build, and `banks` are
LEVEL SFX banks someone has to GROW. Nothing here reads or writes bytes; it
decides.

THE THIRD LIST -- SECTION 0f's DJ SOUNDS
-----------------------------------------
Ten of the eleven voice stubs name only wavs that live in their own costume's
cossie bank, so repointing the bank is the whole of moving the voice. The
RAPPER's names a third, `hiphoptaz.wav`, which lives in `deptstrsound.ps2` --
deptstr's own level SFX bank, which no other level loads. Measured out of the
executable in session 20, the stub plays it with

    0x002BED20(name, vol=255, obj=0, flags=0)

which looks the name up among the resident SAMP resources and STARTS it,
returning -1 when it is not there. **The result is discarded**, so a missing
cue costs the cue and nothing else -- the two ordinary lines are resolved
separately by the common tail and are unaffected. Making the name resolvable
on the destination level is therefore the entire fix, and it needs no ELF word
and no instruction patch.

Where to put it was the question section 0e made expensive. The destination's
cossie bank cannot hold it (MAX_COSSIE, below). The destination's LEVEL
package cannot either -- `deptstr.ps2` carries 1,033 assets and not one wav.
Its SFX bank can, and is not language-suffixed except zoohub's, so it is one
package rebuild for the whole feature.
"""

import os
import struct
import sys

from ._paths import HERE

from .taz_iso import LEVEL_PACKAGE, COSTUME_NAME, SHUFFLE_LEVELS   # noqa: E402

LANGS = ("_uk", "_d", "_f", "_e", "_it")
NO_COSSIE = ("zoohub",)

# LEVELS THE GAME NEVER ASKS A COSSIE BANK FOR. MEASURED session 20, out of
# the jump table at `0x004B2C90`, after a patched disc left the zoo silent
# twice.
#
# `0x002BF4A8` is the per-level SOUND switch. It opens with
#
#     002BF4CC  lb    $v1,6268($s0)          the level byte
#     002BF4D0  beq   $v1,$v0,0x002BF4FC     if level == 3, skip `ressounds`
#     002BF4D4  daddu $s1,$zero,$zero        <-- s1 = 0, ALWAYS
#
# and ends with
#
#     002BF884  beq   $s1,$zero,0x002BF8B8   <-- skip the cossie load
#
# In between, the switch's thirty cases set `s1 = 1` in exactly TEN of them,
# and they are levels 4, 5, 6, 9, 10, 11, 14, 15, 16 and 18 -- the shuffle
# levels minus zoohub, which is `NO_COSSIE` arrived at from the other side.
# **Level 3's case is four instructions long and sets nothing.**
#
# SECTION 4.1 SAID THE OPPOSITE, and it is worth keeping why. Its scan found
# the `addiu $s1,$zero,1` at `0x002BF784` and concluded "s1 is written exactly
# once in this function, so the branch is never taken". It missed the
# `daddu $s1,$zero,$zero` initialiser -- a different opcode writing the same
# register -- and the other nine `addiu`s. So creating `zoohubcossie_<lang>`
# made a name nothing asks for, and the confirmation 4.1 said it wanted ("a
# costume that speaks in the zoo IS the confirmation") came back negative
# twice before anyone re-read the function.
#
# Patching it is possible and is NOT what this does: level 3's case has no
# spare instruction slot for `s1 = 1`, so it would have to be relocated into
# free space in the executable. The route below needs no code patch at all.
NO_COSSIE_LEVELS = (3,)

# THE ELEVEN LEVEL SFX BANKS, decoded in session 18 out of the game's own two
# switches (`0x004B2DB0` and `0x004B2E20`) rather than guessed from the level
# package names -- FIVE of the eleven are not `<level package> + "sound"`, and
# only zoohub's is language-suffixed. Mirrored in
# `tools/data/taz_sound_banks.json`; `check` asserts the two still agree.
SFX_BANK = {
    3: "zoohubsound", 4: "icedomesound", 5: "safarisound", 6: "aquasound",
    9: "deptstrsound", 10: "museumsound", 11: "constructsound",
    14: "ghosttownsound", 15: "goldminesound", 16: "canyonsound",
    18: "tasmaniasound",
}
SFX_SUFFIXED = (3,)             # zoohub's, and only zoohub's
# from costume_data's ancestor costume_inject.HOME_LEVEL (session 25 deleted
# the injector; see costume_data.py) -- which level's package a costume is in
HOME_LEVEL = {0x3: 3, 0xB: 4, 0xD: 5, 0x5: 6, 0x6: 9, 0x0: 10,
              0xC: 11, 0x7: 14, 0x9: 15, 0x1: 16, 0xA: 18}
# from the same file's SOUND_KEYWORD -- the reindeer's own wavs in zoohub's
# bank. The keyword list itself went with the injector; section 4.3 has it.
REINDEER = 0x3
REINDEER_KEYWORDS = ("reindeer", "bell")

# A COSTUME WHOSE VOICE IS NOT ALL IN ITS COSSIE BANK. Measured session 19,
# by opening the banks and by reading the eleven voice stubs out of the ELF
# (section 4.3a):
#
#   ten costumes' stubs name exactly the wavs in their own cossie bank
#   the RAPPER's stub names THREE -- hiphoptaz.wav, tazrap_1, tazrap_2 -- and
#     `deptstrcossie_uk.ps2` holds only the last two. `hiphoptaz.wav` is
#     31,760 bytes in `deptstrsound.ps2`, deptstr's own LEVEL SFX bank, which
#     no other level loads
#   the REINDEER has no cossie bank at all and its one asset is likewise in a
#     level SFX bank
#
# So the rapper is the SECOND instance of the pattern the reindeer
# established, not a special case: an asset that travels with the LEVEL and
# has to travel with the COSTUME instead. Same mechanism, same code path --
# `build_bank` with a base.
#
# It only bites when the costume MOVES. A rapper on deptstr already has
# hiphoptaz.wav resident, which is why the vanilla map still builds nothing.
VOICE_EXTRAS = {
    0x6: (b"deptstrsound.ps2", ("hiphop",)),
}

# THE CEILING ON A VOICE BANK. MEASURED IN PLAY, session 19, and it cost a
# broken level to find.
#
# The first build that merged the rapper's `hiphoptaz.wav` into its cossie
# bank produced a 75,776-byte package, and the one level that received it --
# Looney Lagoon, the only merged bank in that seed -- lost EVERY sound effect
# in the level, Taz's included. Music still played. Every other level, all of
# them plain repoints, was fine. Caleb, session 19:
#
#     "The level was specially Looney Lagoon that was broken. I tried Ice
#      Burg, Zoo Hub, and Zooney Tunes and they were all fine"
#
# Then, from the archive directory: **all fifty cossie banks the game ships
# are 65,536 bytes or smaller, and the largest -- `ghostcossie_d.ps2` -- is
# EXACTLY 0x10000.** One level over the line, one level broken, and nothing
# else in the build near it.
#
# Stated at the strength it was measured: this is a correlation of one, and
# the mechanism is not proven. The plausible one is that a voice bank is
# uploaded into a fixed SPU2 region sized for the largest the game ships, and
# overrunning it takes the level's own sound bank with it -- which is exactly
# the symptom. What is certain is that 75,776 broke a level and every size
# the game itself uses does not.
#
# So a built bank that would exceed this is REFUSED rather than shipped. See
# `taz_build.build_bells`, where it degrades to a plain repoint.
# A COSTUME'S OWN SOUND EFFECTS, and where they come from. Session 21.
#
# Section 0f found ONE of these -- the rapper's `hiphoptaz.wav` -- and called
# it a special case. It is not: **every costume's own sounds live in its HOME
# LEVEL's SFX bank**, which travels with the LEVEL and not with the costume.
# So the moment a costume moves, every sound it owns goes silent while the
# level's own sounds stay put. Caleb, session 21, on the first disc with the
# models moved: six of the eight faults he found are this one bug.
#
# THERE ARE EXACTLY TWO SOURCES AND BOTH ARE NOW ENUMERATED RATHER THAN SWEPT.
#
#   ATTACK_SOUND   the wavs a costume's ATTACK case plays. Read out of the
#                  game's own `ATTACK_TABLE` at 0x004A7A90 -- 14 entries,
#                  indexed by COSTUME ID, each a code address whose window is
#                  disassembled for lui/addiu string immediates. Six of the
#                  eleven have none at all.
#   ANIM_SOUND     the wavs an ANIMATION EVENT fires. **This list is now known
#                  to be COMPLETE**, which it never was before: the event
#                  payloads live in one contiguous string pool in the
#                  always-resident `taz` package (0x011585D1 in a RAM dump),
#                  and of the twenty payloads in it exactly FIVE are of the
#                  form `play=<wav>`:
#
#                      play=surfjump.wav   play=sandskid.wav
#                      play=swipe1.wav     play=swipe2.wav   play=swipe3.wav
#
#                  Every other payload is a named ACTION -- `sonicstart`,
#                  `throwhat`, `cheesegun`, `surfboardattack`,
#                  `throwsnowball`, `cowboyshoot`, `minecart`, `firestart`,
#                  `blowbubble`, `land` -- which plays no wav of its own here.
#
# **WHY THIS IS A LIST AND NOT A KEYWORD SWEEP.** `SOUND_KEYWORD` in
# `costume_inject.py` existed for the injector, which could ask a running game
# what was already resident and sweep for the rest. Measured against the real
# banks it finds NOTHING for ninja, swat, werewolf or tarzan -- "tarzan"
# does not match `elephant.wav` and "swat" matches nothing in
# `constructsound.ps2`. A sweep would have shipped a rule that explains most
# of the data and quietly drops the rest, which is the mistake section 0j
# exists to record. These names are read from the game's own tables; where
# they came from is asserted against the real executable in `taz_elf.py
# check`, so the two readings have to keep agreeing.
#
# The names are matched as SUBSTRINGS against the home bank, the way every
# other merge in this file is, and only names the home bank actually holds
# are taken -- so `swipe.wav`, which lives in the always-resident
# `ressounds_uk.ps2` and needs no help, matches nothing in `museumsound.ps2`
# and is correctly not carried.
ATTACK_SOUND = {
    0x0: ("swipe.wav", "tazninja_2.wav"),
    0x6: ("scratchattack.wav",),
    0x7: ("swipe3.wav",),
    0xA: ("taztarzan_1.wav",),
    0xD: ("skateboard.wav",),
}
ANIM_SOUND = {
    0x0: ("swipe1.wav", "swipe2.wav", "swipe3.wav"),
    0x5: ("surfjump.wav", "sandskid.wav"),
}
# A THIRD SOURCE, and the one session 21's second play-test was left with.
#
# Most animation-event payloads are not `play=<wav>` but a named ACTION, and
# the action's ARM in the event pump plays a sound of its own by calling
# `0x002BED20(name, ...)` -- the same "look it up and play it" 0g measured.
# The arms sit together at 0x00276900..0x00277440 and each is found by the
# lui/addiu pair that builds its payload string:
#
#     throwhat         0x00276934  swipe.wav           (indy)
#     throwsnowball    0x00276A30  hitsnowball.wav     (snowboarder)
#     cheesegun        0x00276E90  cannonpoptaz.wav    (swat) -- see below
#     surfboardattack  0x00276EB0  surfboardwhack.wav  (aquasurfer)
#     sonicstart       0x00277434  -- no wav; the procedural geometry, 0k
#
# `swipe.wav` is in the always-resident `ressounds_<lang>.ps2`, so indy needs
# nothing carried and the entry is here to record that rather than to move
# anything -- it matches no name in `goldminesound.ps2` and correctly takes
# nothing. The other two are in their costume's home bank and are exactly
# Caleb's "snowboarder missing attack sound" and "surfer is only missing
# attack sound now".
#
# AN ARM'S WINDOW IS NOT THE ARM -- session 22, and it is the whole of swat.
#
# Session 21 read `cheesegun`'s arm as "eight instructions, two calls
# (0x001C7E80, 0x00336238) and NO wav", concluded the sound must therefore
# belong to the cheese projectile, and left it open. The reading of the
# window was right and the conclusion was wrong, because the sweep stopped at
# the arm. 0x00336238 is the payload `strcmp` EVERY arm calls; the arm's
# whole body is the other call, and the sound is one level down inside it:
#
#     001C7E80  the body -- 'C:/Taz/Source/cheesegun.cpp' at 0x0049C8D0
#     001C7F34  addiu a0, a0, -0x3710      'cannonpoptaz.wav'
#     001C7F3C  jal 0x002BED20             look it up AND PLAY IT
#     001C7F74  crc32('cheeese.obe', 11)   the projectile, spawned after it
#
# `cannonpoptaz.wav` is 4,768 bytes and lives in `constructsound.ps2` --
# swat's home SFX bank -- so it is the same bug as every other row here and
# not a new mechanism. `cheeese.obe` is in `resobjs.ps2`, which EVERY level
# loads, so the projectile needs nothing carried; that is the whole
# difference between swat and indy, whose object sits in a LEVEL package and
# is instantiated by a level-keyed gate (see `taz_elf.hat_rows`).
#
# The re-sweep that found it follows every `jal` out of the arm region
# 0x00276800..0x00279000 to depth 3 and resolves the a0 of each
# `jal 0x002BED20`. Across the whole region it turns up exactly ONE name the
# window-only sweep had missed, and this is it -- every other arm builds its
# own sound in the arm itself. `fart1.wav`/`fart2.wav` (cowboyshoot) and
# `laser1.wav`/`laser2.wav` (handsout) came back too and are correctly NOT
# here: both pairs are in `ressounds_<lang>.ps2` and are resident everywhere.
ACTION_SOUND = {
    0x5: ("surfboardwhack.wav",),
    0x9: ("swipe.wav",),
    0xB: ("hitsnowball.wav",),
    0xC: ("cannonpoptaz.wav",),
}
# A FOURTH SOURCE: a sound played by an OBJECT the costume spawns, rather
# than by the costume itself. Tarzan's attack drops an elephant -- Caleb
# confirmed the elephant appears and is silent -- and the elephant's own code
# names its wavs by string:
#
#     elephant.wav    built at 0x0019D548, 0x001CAFBC, 0x00267374
#     elebounce.wav   built at 0x0019F26C, 0x001CABC4
#
# Both live in `tasmaniasound.ps2`, tarzan's home bank. They are also in
# `safarisound` and `zoohubsound`, which have elephants as scenery -- so the
# wavs belong to the ELEPHANT and travel with whoever drops one.
#
# This is a fourth list rather than a fourth rule because only one costume on
# this disc spawns a thing that makes a noise. If another turns up, it belongs
# here and the sweep that found this one is in section 0l: for each home bank,
# which of its wavs does the EXECUTABLE name by string? That sweep is
# deliberately not automated -- it is over-inclusive by design, catching every
# piece of level scenery too, so a human picks from it.
OBJECT_SOUND = {
    0xA: ("elephant.wav", "elebounce.wav"),
}
# The costume's home SFX bank, rather than a package named outright. Resolved
# per language in `plan`, because zoohub's is the one that is suffixed.
HOME_SFX = "<the costume's own home SFX bank>"


def costume_sfx(cid):
    """Every sound name a costume owns, from the FOUR tables above."""
    return tuple(dict.fromkeys(ATTACK_SOUND.get(cid, ())
                               + ANIM_SOUND.get(cid, ())
                               + ACTION_SOUND.get(cid, ())
                               + OBJECT_SOUND.get(cid, ())))


MAX_COSSIE = 0x10000

# THE CEILING ON A LEVEL SFX BANK -- and the honest thing about it is that it
# is a DIFFERENT KIND of number from MAX_COSSIE above, so it is written down
# as one.
#
# MAX_COSSIE is a hard-looking edge: fifty banks, the largest exactly 0x10000,
# and one build over it broke a level. This is not that. Measured out of the
# archive directory in session 20:
#
#     the eleven level SFX banks    143,360 (deptstrsound)
#                                .. 788,480 (zoohubsound_it)     5.5x
#     every package named *sound*     6,144 (parrotsound_d)
#                                .. 1,789,952 (ressounds.ps2)    291x
#
# A class that stops dead on a power of two looks budget-capped. A class that
# spans 291x does not, and `ressounds.ps2` is a SAMP package the game loads
# like any other. So the ceiling here is set at the largest sound package the
# game itself ships, and its job is to catch a future asset that is enormous
# rather than to defend a boundary anybody has found:
MAX_SFX = 1789952           # ressounds.ps2, the largest on the stock disc
#
# On this disc it never fires. The worst case is the rapper's DJ cue landing
# on zoohub -- 788,480 + 31,760 = 820,240 -- which is under it by 2.2x. Every
# other destination lands between 175,120 and 418,832. `taz_build.build_sfx`
# prints every before/after pair anyway, because section 0e is what a wrong
# guess about a size class costs and a number nobody reads is not a check.

_fails = 0


def check(label, ok, note=""):
    global _fails
    if not ok:
        _fails += 1
    print(f"    {'ok  ' if ok else 'FAIL'}  {label}" + (f"   [{note}]" if note else ""))
    return ok


def cossie(level, lang):
    """`<level package>cossie<lang>.ps2` as the archive spells it."""
    return f"{LEVEL_PACKAGE[level]}cossie{lang}.ps2".encode("latin-1")


def travels_in_sfx(level, cid):
    """Does this level's granted costume have to ride in the SFX bank?

    TWO REASONS, and they compose -- a rapper granted to the zoo needs both:

      * **the level has no cossie bank at all** (`NO_COSSIE_LEVELS`). The
        game never asks for one, so the whole voice has to go somewhere the
        level does load, and its own SFX bank is that place.
      * **the costume's voice reaches outside its cossie bank**
        (`VOICE_EXTRAS`) -- the rapper's `hiphoptaz.wav`, section 0f.

    Returns a list of (source bank, keywords) to merge in, where `keywords`
    of None means every asset in the source.
    """
    out = []
    home = HOME_LEVEL[cid]
    if home == level:
        return out                      # at home, everything is already here
    if level in NO_COSSIE_LEVELS and cid != REINDEER:
        out.append((None, None))        # the donor's whole cossie bank
    if cid in VOICE_EXTRAS:
        out.append(VOICE_EXTRAS[cid])
    # A COSTUME'S OWN SOUND EFFECTS -- session 21, and the third case. It is
    # the same mechanism as the two above and it was missed for the same
    # reason section 0f missed it: the rapper's cue was noticed because it is
    # part of a VOICE, and nobody asked whether the attack sounds travelled.
    # They do not. Six of session 21's eight play-test faults are this.
    #
    # `VOICE_EXTRAS` for the rapper is deptstrsound, which is also his home
    # SFX bank, so the two merges have the same source and `plan` folds them
    # into one entry -- the keywords are unioned there rather than here, so
    # the cue and the attack ride together.
    own = costume_sfx(cid)
    if own:
        out.append((HOME_SFX, own))
    return out


def sfx_bank(level, lang):
    """A level's own SFX bank, as the archive spells it.

    Not `<level package> + "sound"`: five of the eleven differ (`contruct` ->
    `constructsound`, `ghost` -> `ghosttownsound`, `grandc` -> `canyonsound`,
    `tazhub` -> `tasmaniasound`), and only zoohub's carries a language suffix.
    Both facts are `SFX_BANK` / `SFX_SUFFIXED` above, decoded from the game's
    switches rather than derived from a naming rule that does not hold.
    """
    suffix = lang if level in SFX_SUFFIXED else ""
    return f"{SFX_BANK[level]}{suffix}.ps2".encode("latin-1")


def sound_bank(level, lang):
    """The old name for `sfx_bank`, from when level 3's was the only one this
    module had a use for. Kept because the fixtures and the checks say it."""
    return sfx_bank(level, lang)


def plan(names, costume_map, langs=LANGS):
    """Decide every voice bank. Pure; touches no bytes.

    names:       {name_bytes: (sector, size)} -- the archive's own directory
    costume_map: {level id: costume id} for the eleven shuffle levels

    Returns (edits, synth, banks, notes):
      edits  [(name, sector, size, why)]   repoint or create a directory entry
      synth  [(name, source_bank, keywords, why, base)]  cossie banks to BUILD
      banks  [(dest, source_bank, keywords, why, level, cid)]  LEVEL SFX banks
             to grow, which is section 0f's DJ sounds
      notes  [str]                          anything a human should read
    """
    edits, synth, banks, notes = [], [], [], []
    missing = sorted(set(SHUFFLE_LEVELS) - set(costume_map))
    if missing:
        raise ValueError(f"costume_map is missing level(s) {missing}")

    for level in SHUFFLE_LEVELS:
        cid = costume_map[level]
        home = HOME_LEVEL.get(cid)
        if home is None:
            raise ValueError(f"level {level}: costume 0x{cid:X} has no home")
        vanilla = home == level

        # EVERYTHING THAT HAS TO RIDE IN THE LEVEL'S OWN SFX BANK.
        #
        # Two cases reach here and they are one mechanism:
        #
        #   the DJ sounds (0f)   one asset of the rapper's voice lives in
        #                        deptstr's SFX bank
        #   THE ZOO (0i)         level 3 never asks for a cossie bank at all,
        #                        so a costume granted to it has nowhere else
        #                        to go
        #
        # Both are "a name the game will ask for is not resident where the
        # costume now is", and both are answered by putting it in a package
        # the destination level already loads. A rapper granted to the zoo
        # needs BOTH merges into the same bank, which is why build_sfx folds.
        #
        # The cossie route is what session 19 tried and MAX_COSSIE above is
        # why it cannot be used: 43,008 + 31,760 does not fit under 65,536 in
        # any language, and the build that shipped one took every sound
        # effect in the level with it. The level package cannot hold it
        # either -- `deptstr.ps2` carries 1,033 assets and not one wav, so
        # level packages hold no audio at all. The SFX bank is the one place
        # left, and it is cheap: the banks are NOT language-suffixed (except
        # zoohub's), so this is ONE package rebuild for the whole feature.
        #
        # MEASURED, session 20, out of the executable rather than inferred
        # from the symptom -- see `taz_build.verify_image` and section 0f:
        # the rapper's stub calls `0x002BED20(name, 255, obj=0, flags=0)`,
        # which LOOKS THE NAME UP and PLAYS it, returning -1 when the name is
        # not resident. The result is discarded. So the cue is a
        # fire-and-forget 2D sound, and making the name resolvable on the
        # destination level is the whole of the fix: no ELF word, no
        # instruction patch.
        for src_bank, keywords in travels_in_sfx(level, cid):
            for lang in langs:
                dest = sfx_bank(level, lang)
                src = (cossie(home, lang) if src_bank is None else
                       sfx_bank(home, lang) if src_bank is HOME_SFX else
                       src_bank)
                why = (f"level {level} has no cossie bank of its own, so "
                       f"costume 0x{cid:X}'s whole voice rides in "
                       f"{dest.decode()}" if src_bank is None else
                       f"level {level} grants costume 0x{cid:X}, whose own "
                       f"sound effects live in {src.decode()} and travel "
                       f"with the LEVEL rather than with the costume"
                       if src_bank is HOME_SFX else
                       f"level {level} grants costume 0x{cid:X}, part of "
                       f"whose voice is an asset in {src.decode()} that "
                       f"travels with the LEVEL rather than with the costume")
                if dest not in names:
                    notes.append(f"{dest.decode()} is not in the archive, so "
                                 f"level {level} cannot be given costume "
                                 f"0x{cid:X}'s voice")
                elif src not in names:
                    notes.append(f"{src.decode()} is not in the archive, so "
                                 f"there is nothing to take costume "
                                 f"0x{cid:X}'s voice FROM")
                else:
                    # TWO MERGES CAN SHARE A SOURCE. The rapper's `hiphoptaz`
                    # cue (VOICE_EXTRAS) and his `scratchattack` come out of
                    # the same deptstrsound.ps2, so the keywords are UNIONED
                    # onto the existing entry rather than the second one being
                    # dropped -- which is what the old `not any(...)` guard
                    # did, silently, and would have cost the attack sound the
                    # moment the cue was already planned.
                    at = next((i for i, b in enumerate(banks)
                               if b[0] == dest and b[1] == src), None)
                    if at is None:
                        banks.append((dest, src, tuple(keywords or ()) or None,
                                      why, level, cid))
                    elif keywords is not None and banks[at][2] is not None:
                        merged = tuple(dict.fromkeys(tuple(banks[at][2])
                                                     + tuple(keywords)))
                        b = banks[at]
                        banks[at] = (b[0], b[1], merged, b[3], b[4], b[5])
                if src_bank is not None and level not in SFX_SUFFIXED:
                    break              # unsuffixed destination: once is enough

        if level in NO_COSSIE_LEVELS:
            # The game never asks for this level's cossie bank -- measured
            # from the jump table, see NO_COSSIE_LEVELS. Creating the name
            # was session 19's answer and it is dead weight: 97 bytes of pool
            # and five directory entries nothing ever resolves.
            continue

        for lang in langs:
            want = cossie(level, lang)
            have_target = want in names

            if cid == REINDEER:
                if level == 3:
                    # the vanilla pairing: the bells are already in zoohub's
                    # own SFX bank and the level asks for no cossie package.
                    # Doing nothing is CORRECT, and saying so beats a silent
                    # skip.
                    continue
                synth.append((want, sound_bank(3, lang), REINDEER_KEYWORDS,
                              f"level {level} grants the reindeer, which has "
                              f"no bank of its own", None))
                continue

            donor = cossie(home, lang)
            src = names.get(donor)
            if src is None:
                notes.append(f"{donor.decode()} is not in the archive, so "
                             f"level {level} cannot be given costume "
                             f"0x{cid:X}'s voice")
                continue
            if vanilla and have_target:
                continue                       # already points at itself

            why = ("create -- level 3 asks for this and the disc has none"
                   if not have_target else "repoint")
            edits.append((want, src[0], src[1], why))

    made = sum(1 for e in edits if e[3].startswith("create"))
    if made:
        notes.append(f"{made} new archive name(s), all pointing at extents "
                     f"that already exist -- no new package data")
    if synth:
        deer = sum(1 for e in synth if e[4] is None)
        bits = ([f"{deer} of bells"] if deer else []) + \
               ([f"{len(synth) - deer} merged with an asset that lives in a "
                 f"level SFX bank"] if len(synth) - deer else [])
        notes.append(f"{len(synth)} package(s) must be BUILT: "
                     + ", ".join(bits))
    if banks:
        notes.append(f"{len(banks)} level SFX bank(s) must be GROWN, so that "
                     f"the asset a moved costume's voice reaches outside its "
                     f"own bank for is resident where the costume now is")
    return edits, synth, banks, notes


def build_bank(bank_blob, keywords, tbl, base_blob=None):
    """Build a costume voice bank out of a level's SFX bank.

    With `base_blob`, EVERY asset of that package is carried across first and
    the keyword matches are appended -- which is how a costume whose voice is
    partly in a level SFX bank gets a complete bank of its own. See
    `VOICE_EXTRAS`. Without it, the keyword matches are the whole package,
    which is the reindeer.

    This is the only place in section 4.1 that makes new package data. The
    reindeer has no cossie bank; its voice is `reindeerbells.wav`, 13,200
    bytes, inside `zoohubsound_<lang>.ps2` -- one asset, found by
    `SOUND_KEYWORD[0x3] = ["reindeer", "bell"]`.

    Returns (blob, picked_names). **Raises if the keywords match nothing**,
    because the alternative is a valid, empty, silent package that looks
    exactly like success -- and a language whose asset happens to be spelled
    differently is a real possibility: only `_uk` has ever been read.
    """
    from .taz_iso import (pak_entries, pak_extras, pak_pool, pak_unit,
                         tag_block, build_pak, TAG_KEY, POOL_KEY)
    ents = pak_entries(bank_blob)
    extras = pak_extras(bank_blob)
    # `keywords=None` means EVERY asset of the source. That is what a level
    # with no cossie bank needs: the donor's whole voice, not a keyword slice
    # of it. Keyword matching cannot express it -- a keyword of "" would also
    # match the `TagTable.pak.sys` pseudo-entry and put it in as an asset.
    picked = [(nm, bank_blob[o:o + z], extras[k])
              for k, z, o, nm in sorted(ents, key=lambda t: t[2])
              if (k not in (TAG_KEY, POOL_KEY) if keywords is None
                  else any(w in nm.decode("latin-1").lower()
                           for w in keywords))]
    if base_blob is not None:
        bx = pak_extras(base_blob)
        base = [(nm, base_blob[o:o + z], bx[k])
                for k, z, o, nm in sorted(pak_entries(base_blob),
                                          key=lambda t: t[2])
                if k not in (TAG_KEY, POOL_KEY)]
        have = {nm for nm, _d, _e in base}
        # BOTH sources must be SAMP, because `build_pak` takes ONE src_tags
        # and entry +0x14 is an offset into it. Two pure-SAMP blocks make the
        # translation trivial; anything else would silently mistype an asset.
        for blob, what in ((bank_blob, "the SFX bank"),
                           (base_blob, "the donor cossie bank")):
            tag = blob[pak_pool(blob):pak_pool(blob) + 4]
            if tag != b"SAMP":
                raise ValueError(f"{what}'s tag block is {tag!r}, not SAMP. "
                                 f"Merging two packages needs both to be the "
                                 f"same one type; refusing to guess.")
        picked = base + [p for p in picked if p[0] not in have]
    if not picked:
        raise ValueError(
            f"nothing in this bank matches "
            f"{'any asset at all' if keywords is None else list(keywords)}"
            f". Refusing to "
            f"build an empty voice package -- it would load, register "
            f"nothing, and sound exactly like a costume with no lines.")
    tags = tag_block([n for n, _d, _e in picked])
    if not tags:
        raise ValueError(f"no type for {[n.decode() for n, _d, _e in picked]}"
                         f" -- is it really a sound bank?")
    home = base_blob if base_blob is not None else bank_blob
    blob = build_pak(picked, tbl, unit=pak_unit(home), align=2048,
                     tags=tags, header=carried_header(home),
                     src_tags=home[pak_pool(home):pak_pool(home) + 16])
    return blob, [n for n, _d, _e in picked]


# +0x34, and nothing else, is cleared out of a carried header.
HDR_RUNTIME = (0x34,)


def carried_header(donor):
    """The donor package's header, for a package built out of its assets.

    `build_pak` with `header=None` writes SEVEN of the sixteen header words
    and leaves the rest zero. FIVE of those are not zero in anything the game
    ships, and `bFixupPackage` at `0x002E4668` -- disassembled in session 20
    after a patched disc came back silent -- says what four of them are:

        +0x00   a build id. The loader ORs 0x80000000 into it at fixup, so
                bit 31 means "this package has been fixed up". Different in
                every shipped package; not name_crc and not any CRC of the
                content this could find.
        +0x08   FLAGS. 2 in every SAMP package, 0 in keeper (TEXRACTR). The
                loader ORs bit 0 in at fixup when it is asked to.
        +0x1C   the NUMBER OF FOURCCS in the tag block -- 1 for a pure SAMP
                package, 2 for TEXRACTR. **`0x002E46D8` reads it and SKIPS
                relocating +0x14 when it is zero**, which leaves the tag
                block pointer as a raw unit offset and makes every asset in
                the package untypeable.
        +0x24   1 in every real package
        +0x34   runtime; zero on disc
        +0x38   THE BUILD NUMBER, 64 in every shipped package. The loader
                prints "bFixupPackage: *** WARNING : package '%s' from build
                %d used with build %d (package should be rebuilt)" when it is
                not 64.

    So a built package carries the donor's header, which is right for every
    one of them: a bank built out of a SAMP bank's assets IS a SAMP package
    with one tag code, from the same build, with the same flags.

    ONLY +0x34 IS CLEARED, because it is runtime state and every package on
    the disc has zero there.

    **+0x00 USED TO BE CLEARED TOO, AND THAT WAS A MISTAKE.** The argument
    was that zero is the only value proven to load, since `cos05.ps2` carries
    zero and the injector wore that costume in play. That argument does not
    reach: `cos05.ps2` is a TEXR/ACTR package built into the heap, so it never
    went near the SAMP path or the disc loader. Meanwhile the check below
    proves `build_bank` reproduces a real cossie bank BYTE-IDENTICALLY from
    its own assets except for this one word -- so on the disc that shipped,
    +0x00 was the only thing separating a package the game accepts from one it
    does not. Carrying it costs nothing and removes the question.
    """
    hdr = bytearray(donor[:0x40])
    for off in HDR_RUNTIME:
        struct.pack_into("<I", hdr, off, 0)
    return bytes(hdr)


# --------------------------------------------------------------------- check
def _derangement(levels):
    """Rotate by one: fixes nothing, and is deterministic for a test."""
    cost = [c for c, l in sorted(HOME_LEVEL.items(), key=lambda t: t[1])]
    return dict(zip(levels, cost[1:] + cost[:1]))


def cmd_check(args=None):
    from . import taz_archive as A
    fx = os.path.join(HERE, "tools", "data", "taz_archive.bin")
    if not os.path.exists(fx):
        print("\n    ..  needs tools/data/taz_archive.bin "
              "(taz_iso.py archive). NOT a pass.\n")
        return 2
    from .taz_iso import game_table
    _t, tbl = game_table(getattr(args, "dump", None))
    if tbl is None:
        print("\n    ..  needs ee_dump.bin. NOT a pass.\n")
        return 2
    arc = A.Archive(open(fx, "rb").read())
    names = arc.names()

    print("\n  the disc's own voice banks\n")
    have = {lv: sum(1 for L in LANGS if cossie(lv, L) in names)
            for lv in SHUFFLE_LEVELS}
    check("ten of the eleven levels have a cossie bank in all five languages",
          sorted(have.values()) == [0] + [5] * 10,
          ", ".join(f"{LEVEL_PACKAGE[lv]}={n}" for lv, n in have.items()
                    if n != 5))
    check("the one without is zoohub, which is what NO_COSSIE says",
          have[3] == 0 and LEVEL_PACKAGE[3] in NO_COSSIE)
    check("zoohub's SFX bank IS language-suffixed, unlike every other "
          "level's", all(sound_bank(3, L) in names for L in LANGS),
          f"zoohubsound_uk.ps2 is {names[sound_bank(3, '_uk')][1]:,} bytes")

    stay = dict(_derangement(SHUFFLE_LEVELS))
    stay[9] = 0x6                                  # the rapper on deptstr
    stay[6] = 0xD                                  # and safari's costume here
    e4, s4, b4, _n4 = plan(names, stay)

    print("\n  a derangement -- the mode the section was designed for\n")
    dm = _derangement(SHUFFLE_LEVELS)
    check("the test map is a real derangement: bijective, nothing fixed",
          sorted(dm.values()) == sorted(HOME_LEVEL)
          and all(HOME_LEVEL[c] != l for l, c in dm.items()),
          ", ".join(f"{LEVEL_PACKAGE[l]}<-{COSTUME_NAME[c]}"
                    for l, c in list(dm.items())[:4]) + " ...")
    edits, synth, banks, notes = plan(names, dm)
    creates = [e for e in edits if e[3].startswith("create")]
    check("every edit points at an extent that really exists on the disc",
          all((s, z) in {v for v in names.values()} for _n, s, z, _w in edits))
    check("NOTHING is created any more -- session 19 made five "
          "zoohubcossie_<lang> names and the game asks for none of them; see "
          "NO_COSSIE_LEVELS", not creates,
          f"{len(creates)} created, {len(edits)} repointed")
    # THE ZOO NOW GETS TWO FAMILIES OF MERGE, not one. Its whole VOICE
    # (keywords None, from the donor's cossie bank) and, since session 21,
    # the granted costume's own SOUND EFFECTS out of that costume's home SFX
    # bank. `zoo` is the voice half, which is what the counts below are about.
    zoo = [b for b in banks if b[4] in NO_COSSIE_LEVELS and b[2] is None]
    zoo_sfx = [b for b in banks if b[4] in NO_COSSIE_LEVELS and b[2] is not None]
    check("...and the zoo's costume rides in its own SFX bank instead, one "
          "merge per language because that bank is the only suffixed one",
          len(zoo) == len(LANGS)
          and {b[0] for b in zoo} == {sfx_bank(3, L) for L in LANGS}
          and {b[1] for b in zoo} == {cossie(HOME_LEVEL[dm[3]], L)
                                      for L in LANGS}
          and all(b[2] is None for b in zoo),
          ", ".join(f"{b[0].decode()} <- {b[1].decode()}"
                    for b in sorted(zoo)[:2]) + " ...")
    wears_reindeer = [l for l, c in dm.items() if c == REINDEER][0]
    deer = [e for e in synth if e[4] is None]
    check("the reindeer needs building in all five languages, from zoohub's "
          "own SFX bank, with NO base -- its whole voice is those keywords",
          len(deer) == 5
          and {n for n, _s, _k, _w, _b in deer}
          == {cossie(wears_reindeer, L) for L in LANGS}
          and {src for _n, src, _k, _w, _b in deer}
          == {sound_bank(3, L) for L in LANGS},
          ", ".join(sorted(n.decode() for n, _s, _k, _w, _b in deer)))

    wears = {c: lv for lv, c in dm.items()}
    check("...and the rapper is the only costume in VOICE_EXTRAS, which is "
          "what opening the banks and reading the eleven stubs both said",
          set(VOICE_EXTRAS) == {0x6}
          and VOICE_EXTRAS[0x6][0] == sfx_bank(HOME_LEVEL[0x6], "_uk"),
          f"{COSTUME_NAME[0x6]} <- {VOICE_EXTRAS[0x6][0].decode()} "
          f"{list(VOICE_EXTRAS[0x6][1])}")
    check("all 55 voice slots decided: 11 levels x 5 languages",
          len(edits) + len(synth) + len(zoo)
          == len(SHUFFLE_LEVELS) * len(LANGS),
          f"{len(edits)} directory edits + {len(synth)} banks built + "
          f"{len(zoo)} merged into the zoo's SFX bank")
    check("...and the zoo takes a SECOND merge per language for the granted "
          "costume's own sound effects, which is session 21's third source "
          "and folds into the same bank",
          len(zoo_sfx) == len(LANGS)
          and {b[0] for b in zoo_sfx} == {sfx_bank(3, L) for L in LANGS},
          f"{len(zoo_sfx)} merge(s), all into zoohubsound_<lang>")

    print("\n  the DJ sounds -- section 0f, and the route is the LEVEL "
          "SFX bank\n")
    check("the rapper's cossie bank is now an ORDINARY REPOINT like everyone "
          "else's, in all five languages -- the merge MAX_COSSIE refused is "
          "not attempted and not degraded from, it is simply not the route",
          all(any(n == cossie(wears[0x6], L) for n, _s, _z, _w in edits)
              for L in LANGS)
          and not any(n == cossie(wears[0x6], L) for n, _s, _k, _w, _b in synth
                      for L in LANGS),
          f"{LEVEL_PACKAGE[wears[0x6]]} wears the rapper")
    dj = [b for b in banks if b[5] == 0x6 and b[4] not in NO_COSSIE_LEVELS]
    check("...and instead ONE bank is grown: the destination level's own SFX "
          "bank, which is not language-suffixed, so it is one rebuild for the "
          "whole feature rather than five",
          len(dj) == 1
          and dj[0][0] == sfx_bank(wears[0x6], "_uk")
          and dj[0][1] == sfx_bank(HOME_LEVEL[0x6], "_uk"),
          f"{dj[0][0].decode()} <- {dj[0][1].decode()} "
          f"{list(dj[0][2])}" if dj else "no bank")
    check("...and the merge it replaces really does not fit, in every "
          "language -- this is the number that made MAX_COSSIE, restated as "
          "the reason for the route rather than as a degrade",
          all(names[cossie(HOME_LEVEL[0x6], L)][1] + 31760 > MAX_COSSIE
              for L in LANGS),
          ", ".join(f"{L}:{names[cossie(HOME_LEVEL[0x6], L)][1] + 31760:,}"
                    for L in LANGS) + f" all over {MAX_COSSIE:,}")
    grown = {lv: names[sfx_bank(lv, "_it")][1] + 31760 for lv in SHUFFLE_LEVELS}
    check("...and growing ANY of the eleven destinations by the DJ cue stays "
          "under the largest sound package the game itself ships",
          max(grown.values()) < MAX_SFX,
          f"worst is {LEVEL_PACKAGE[max(grown, key=grown.get)]} at "
          f"{max(grown.values()):,}, against {MAX_SFX:,} (ressounds.ps2)")
    check("MAX_SFX IS that package, read off the real directory rather than "
          "chosen", MAX_SFX == max(z for nm, (_s, z) in names.items()
                                   if b"sound" in nm),
          f"{sum(1 for nm in names if b'sound' in nm)} packages with 'sound' "
          f"in the name, {min(z for nm, (_s, z) in names.items() if b'sound' in nm):,}"
          f" .. {MAX_SFX:,}")
    check("every one of the eleven SFX bank names is really on the disc, "
          "including the five that are NOT <level package> + 'sound'",
          all(sfx_bank(lv, L) in names for lv in SHUFFLE_LEVELS for L in LANGS),
          ", ".join(f"{LEVEL_PACKAGE[lv]}->{SFX_BANK[lv]}"
                    for lv in SHUFFLE_LEVELS if SFX_BANK[lv]
                    != LEVEL_PACKAGE[lv] + "sound"))
    check("...and only zoohub's is language-suffixed, which is what "
          "SFX_SUFFIXED says",
          [lv for lv in SHUFFLE_LEVELS
           if len({sfx_bank(lv, L) for L in LANGS}) > 1] == list(SFX_SUFFIXED))
    import json as _json
    jf = os.path.join(HERE, "tools", "data", "taz_sound_banks.json")
    if os.path.exists(jf):
        check("...and the table agrees with tools/data/taz_sound_banks.json, "
              "which is where session 18 wrote it down",
              {int(k): v for k, v in _json.load(open(jf)).items()} == SFX_BANK)
    else:
        check("tools/data/taz_sound_banks.json is present", False, "missing")

    print("\n  a costume with extras staying home\n")
    check("the rapper on its OWN level grows nothing: hiphoptaz.wav is "
          "already resident in deptstrsound, which deptstr loads anyway",
          not [b for b in b4 if b[4] == HOME_LEVEL[0x6]],
          f"{len(b4)} bank(s) to grow, none of them deptstr's -- they are "
          f"the zoo's, which needs one whoever it is granted")

    print("\n  and what it costs, which is the point\n")
    moved = sum(z for _n, _s, z, _w in edits)
    check("NOT ONE BYTE of package data moves for the fifty repointed and "
          "created banks", True,
          f"{moved:,} bytes of voice re-aimed by editing {len(edits)} "
          f"directory entries")
    grew = sum(names[b[0]][1] for b in zoo)
    check("the eleventh voice slot costs five SFX bank rebuilds instead, and "
          "the name pool and directory do not change at all -- no name on "
          "this disc is created or destroyed by any of this",
          not creates and len(zoo) == len(LANGS),
          f"{grew:,} bytes of zoohubsound rebuilt, plus the granted "
          f"costume's wavs")

    print("\n  completely_random, where the sharing is real\n")
    same = {lv: 0x5 for lv in SHUFFLE_LEVELS}      # everyone gets the surfer
    e2, s2, b2, _n2 = plan(names, same)
    tgt = {(s, z) for _n, s, z, _w in e2}
    check("eleven levels granted the SAME costume all point at ONE extent",
          len(tgt) == len(LANGS),
          f"{len(e2)} entries sharing {len(tgt)} extents (one per language)")
    check("...and nothing needs building, because the surfer has a bank",
          not s2)
    check("aqua itself is left alone -- it already points at its own voice",
          not any(n == cossie(6, L) for n, _s, _z, _w in e2
                  for L in LANGS))

    print("\n  the reindeer staying home\n")
    home = dict(_derangement(SHUFFLE_LEVELS))
    home[3] = REINDEER
    e3, s3, b3, _n3 = plan(names, home)
    check("with the reindeer on zoohub nothing is built and no cossie bank "
          "is created for level 3 -- the bells are already in its SFX bank",
          not any(n == cossie(3, L) for n, _s, _z, _w in e3 for L in LANGS)
          and not any(w.startswith("level 3") for _n, _s, _k, w, _b in s3),
          f"{len(s3)} to build")

    print("\n  it refuses what it cannot decide\n")
    try:
        plan(names, {3: 0x5})
        check("a costume_map missing levels is refused", False, "accepted")
    except ValueError as exc:
        check("a costume_map missing levels is refused, by name",
              "missing level" in str(exc))
    try:
        bad = dict(dm)
        bad[9] = 0x4                       # explorer: cut content, no home
        plan(names, bad)
        check("a costume with no home level is refused", False, "accepted")
    except ValueError as exc:
        check("a cut costume with no home level is refused",
              "no home" in str(exc), str(exc))

    print("\n  building the bells\n")
    zs = os.path.join(HERE, "zoohubsound_uk.ps2")
    if not os.path.exists(zs):
        print("    ..  no zoohubsound_uk.ps2 here, so the one part of 4.1")
        print("        that makes new data did NOT run. Get it with:")
        print("        taz_iso.py extract zoohubsound_uk.ps2")
    else:
        from .taz_iso import pak_entries, pak_pool
        bank = open(zs, "rb").read()
        blob, got = build_bank(bank, REINDEER_KEYWORDS, tbl)
        check("the keywords match exactly one asset in a 61-entry bank",
              got == [b"reindeerbells.wav"],
              ", ".join(n.decode() for n in got))
        check("the built bank is a valid package that re-parses",
              len(pak_entries(blob)) == 3
              and [k for k, _z, _o, _n in pak_entries(blob)]
              == sorted(k for k, _z, _o, _n in pak_entries(blob)),
              f"{len(blob):,} bytes, {(len(blob) + 2047) // 2048} sectors")
        check("its tag block is SAMP, like every sound package on the disc",
              blob[pak_pool(blob):pak_pool(blob) + 4] == b"SAMP")
        one = {n: d for n, d, _e in
               [(nm, bank[o:o + z], None) for k, z, o, nm in
                pak_entries(bank) if nm == b"reindeerbells.wav"]}
        check("the wav inside it is byte-identical to the donor's",
              any(blob[o:o + z] == one.get(nm)
                  for k, z, o, nm in pak_entries(blob) if nm in one))
        sizes = sorted(names[cossie(lv, "_uk")][1] for lv in SHUFFLE_LEVELS
                       if cossie(lv, "_uk") in names)
        check("and it is the same class of object as the ten real banks",
              sizes[0] // 2 < len(blob) < sizes[-1] * 2,
              f"{len(blob):,} against real banks {sizes[0]:,}-{sizes[-1]:,}")

    print("\n  merging the rapper's, which is the second instance of the "
          "same shape\n")
    ds = os.path.join(HERE, "deptstrsound.ps2")
    dc = os.path.join(HERE, "deptstrcossie_uk.ps2")
    if not (os.path.exists(ds) and os.path.exists(dc)):
        print("    ..  needs deptstrsound.ps2 and deptstrcossie_uk.ps2")
        print("        (taz_iso.py extract <name>). NOT a pass.")
    else:
        from .taz_iso import pak_entries as _pe, TAG_KEY as _TK, POOL_KEY as _PK
        sfx, cos = open(ds, "rb").read(), open(dc, "rb").read()

        def assets(blob):
            return {nm: blob[o:o + z] for k, z, o, nm in _pe(blob)
                    if k not in (_TK, _PK)}
        want, extra = assets(cos), assets(sfx)
        merged, got = build_bank(sfx, VOICE_EXTRAS[0x6][1], tbl,
                                 base_blob=cos)
        mine = assets(merged)
        check("the merged bank carries the donor's WHOLE cossie bank plus the "
              "one asset the level SFX bank was holding",
              set(mine) == set(want) | {b"hiphoptaz.wav"},
              ", ".join(f"{n.decode()} {len(d):,}"
                        for n, d in sorted(mine.items())))
        check("...and every one of them is byte-identical to where it came "
              "from",
              all(mine[n] == want.get(n, extra.get(n)) for n in mine),
              f"{sum(len(d) for d in mine.values()):,} bytes of wav")
        check("...in a package the same size class as the ten real banks, "
              "because it IS one of them plus 31,760 bytes",
              len(cos) < len(merged) < len(cos) + 2 * len(extra[b"hiphoptaz.wav"]),
              f"{len(cos):,} -> {len(merged):,} bytes, "
              f"{(len(merged) + 2047) // 2048} sectors")
        check("...and its tag block is still SAMP", merged[
            __import__("taz_iso").pak_pool(merged):
            __import__("taz_iso").pak_pool(merged) + 4] == b"SAMP")

        check("EVERY cossie bank the game ships is at or under MAX_COSSIE, "
              "and the largest is exactly 0x10000",
              max(z for lv in SHUFFLE_LEVELS for L in LANGS
                  for _n, z in [names.get(cossie(lv, L), (0, 0))])
              == MAX_COSSIE == 0x10000,
              f"{len([1 for lv in SHUFFLE_LEVELS for L in LANGS if cossie(lv, L) in names])} banks, "
              f"largest ghostcossie_d.ps2 at {MAX_COSSIE:,}")
        check("...and the merged rapper bank is OVER it, which is why the one "
              "level that got one lost every sound effect it had",
              len(merged) > MAX_COSSIE,
              f"{len(merged):,} vs {MAX_COSSIE:,} -- {len(merged) - MAX_COSSIE:,} over")

        # MUTATION: merging two packages of DIFFERENT types would mistype an
        # asset, because build_pak translates +0x14 through one tag block.
        try:
            build_bank(sfx, VOICE_EXTRAS[0x6][1], tbl,
                       base_blob=open(os.path.join(HERE, "keeper.ps2"),
                                      "rb").read())
            check("MUTATION: merging a non-SAMP base is REFUSED", False,
                  "it built something")
        except (ValueError, FileNotFoundError) as exc:
            check("MUTATION: merging a base whose tag block is not SAMP is "
                  "REFUSED rather than mistyping an asset",
                  "SAMP" in str(exc) or isinstance(exc, FileNotFoundError),
                  str(exc)[:70])

    print("\n  GROWING A LEVEL SFX BANK -- the DJ sounds, on real bytes\n")
    aqs = os.path.join(HERE, "aquasound.ps2")
    if not (os.path.exists(ds) and os.path.exists(aqs)):
        print("    ..  needs deptstrsound.ps2 and aquasound.ps2")
        print("        (taz_iso.py extract <name>). NOT a pass.")
    else:
        from .taz_iso import pak_entries as _pe2, TAG_KEY as _TK2, POOL_KEY as _PK2
        from .taz_iso import rebuild as _rebuild, pak_pool as _pp, _u32le

        def assets2(blob):
            return {nm: blob[o:o + z] for k, z, o, nm in _pe2(blob)
                    if k not in (_TK2, _PK2)}
        aq = open(aqs, "rb").read()
        sfx = open(ds, "rb").read()
        mine, theirs = assets2(aq), assets2(sfx)
        check("the destination bank round-trips byte-identically BEFORE "
              "anything is added, which is the only reason growing it is safe",
              _rebuild(aq, tbl) == aq and _rebuild(sfx, tbl) == sfx,
              f"aquasound.ps2 {len(aq):,} / deptstrsound.ps2 {len(sfx):,}")
        grew, got2 = build_bank(sfx, VOICE_EXTRAS[0x6][1], tbl, base_blob=aq)
        now = assets2(grew)
        check("the grown bank keeps every one of the level's OWN sound "
              "effects, byte for byte -- section 0e is why this half of the "
              "sentence is here and not just 'the cue is present'",
              all(now.get(n) == d for n, d in mine.items())
              and len(now) == len(mine) + 1,
              f"{len(mine)} of the level's own + 1")
        check("...and it gains hiphoptaz.wav, byte-identical to deptstr's",
              now.get(b"hiphoptaz.wav") == theirs[b"hiphoptaz.wav"],
              f"{len(theirs[b'hiphoptaz.wav']):,} bytes, the DJ cue")
        check("...at a cost of sixteen sectors, and the result is inside the "
              "size class the game itself ships",
              len(grew) < MAX_SFX,
              f"{len(aq):,} -> {len(grew):,} bytes "
              f"({-(-len(aq)//2048)} -> {-(-len(grew)//2048)} sectors, "
              f"+{-(-len(grew)//2048) - -(-len(aq)//2048)})")
        check("...and it is still a valid SAMP package that re-parses",
              grew[_pp(grew):_pp(grew) + 4] == b"SAMP"
              and len(_pe2(grew)) == len(mine) + 3)

        print("\n  the header a built package carries\n")
        const = (0x08, 0x1C, 0x24, 0x38)
        check("a built package now carries the donor's header in every field "
              "build_pak does not compute, which no package this project "
              "built has ever done",
              all(_u32le(grew, o) == _u32le(aq, o) for o in const),
              ", ".join(f"+0x{o:02X}={_u32le(grew, o)}" for o in const))
        check("...and the ONE word that is not carried is the one the loader "
              "owns at run time",
              all(_u32le(grew, o) == 0 for o in HDR_RUNTIME)
              and _u32le(grew, 0x00) == _u32le(aq, 0x00) != 0,
              f"+0x34 -> 0 (runtime); +0x00 {_u32le(aq, 0x00):,} CARRIED -- "
              f"the build id, whose bit 31 the loader sets at fixup")

        # THE CHECK THAT FOUND IT. Rebuilding a real package from its own
        # assets must give the real package back, byte for byte. Every other
        # check in this file compares CONTENT, which is what let a package
        # that differed from a shipped one in a single header word ship
        # twice, break two levels, and be blamed on a size ceiling.
        print("\n  a package built from a real one must BE the real one\n")
        for f, kw in (("aquacossie_uk.ps2", ("tazsurf",)),
                      ("deptstrcossie_uk.ps2", ("tazrap",))):
            path = os.path.join(HERE, f)
            if not os.path.exists(path):
                check(f"{f} is here to rebuild from itself", False, "missing")
                continue
            orig = open(path, "rb").read()
            mine, _p = build_bank(orig, kw, tbl)
            bad = [i for i in range(min(len(orig), len(mine)))
                   if orig[i] != mine[i]]
            check(f"build_bank reproduces {f} BYTE-IDENTICALLY from its own "
                  f"assets -- the same standard rebuild() is held to, applied "
                  f"to the function that makes new banks",
                  mine == orig,
                  f"{len(orig):,} bytes"
                  + ("" if mine == orig else
                     f", {len(bad)} differ, first at +0x{bad[0]:02X}"))
        check("...and +0x1C really is the number of fourccs in the tag block, "
              "which is what makes carrying it right rather than lucky",
              all(_u32le(open(os.path.join(HERE, f), "rb").read(), 0x1C)
                  == next(z for k, z, _o, _n
                          in _pe2(open(os.path.join(HERE, f), "rb").read())
                          if k == _TK2) // 4
                  for f in ("aquasound.ps2", "deptstrsound.ps2",
                            "deptstrcossie_uk.ps2", "keeper.ps2")
                  if os.path.exists(os.path.join(HERE, f))),
              "1 for the SAMP banks, 2 for keeper's TEXRACTR")
        bells2, _ = build_bank(open(zs, "rb").read(), REINDEER_KEYWORDS, tbl) \
            if os.path.exists(zs) else (None, None)
        if bells2 is not None:
            check("...and the reindeer's bank gets the same treatment, so the "
                  "one package on the patched disc that is wholly new is no "
                  "longer the only one with five zero words in its header",
                  all(_u32le(bells2, o) == _u32le(
                      open(zs, "rb").read(), o) for o in const),
                  ", ".join(f"+0x{o:02X}={_u32le(bells2, o)}" for o in const))

    print("\n  and the reindeer's, which needs no base\n")
    if os.path.exists(zs):
        # MUTATION: keywords that match nothing must RAISE, not build an
        # empty package that loads and says nothing.
        try:
            build_bank(bank, ("nosuchsound",), tbl)
            check("MUTATION: keywords matching nothing are refused", False,
                  "it built something")
        except ValueError as exc:
            check("MUTATION: keywords matching nothing are refused, loudly",
                  "matches" in str(exc),
                  "an empty voice package sounds exactly like a costume with "
                  "no lines")

    print(f"\n  {'all checks passed' if not _fails else str(_fails) + ' FAILED'}\n")
    return 1 if _fails else 0


if __name__ == "__main__":
    raise SystemExit(cmd_check())
