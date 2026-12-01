"""What a costume is made of, recorded once, read by the patcher's checks.

WHY THIS FILE EXISTS AT ALL
---------------------------
It is not a feature and nothing imports it at runtime. It is the surviving
MEASUREMENT out of `costume_inject.py`, which was deleted in session 25 when
the runtime injector was dropped (`TAZ_ISO_PATCHER.md` section 0p): the
patcher does the whole job on the disc, so the injector was ~3.4MB of a
player's heap bought for nothing.

`COSTUME_ROWS` could not go with it. `taz_elf.py check` asserts the four
level-keyed tables in the real SLUS_202.36 against it -- 44 of 44 words --
and that check is only worth having because the two readings come out of two
different files. Deleting the record to delete the feature would have thrown
the check away with it, and a check that agrees with itself forever is not a
check. So the injector went and its measurement stayed.

Everything ELSE `costume_inject.py` held is either machinery the injector
alone needed -- the allocator addresses, the stub arena, the tuning flags --
or a table the patcher already owns its own copy of, checked against
somewhere else:

    HOME_LEVEL, ANIM_SOUND      patcher/taz_voice.py
    LEVEL_PACKAGE, COSTUME_NAME,
    COSTUME_EXTRAS              patcher/taz_iso.py
    NO_COSSIE                   patcher/taz_voice.py (NO_COSSIE_LEVELS)
    the four table BASES        patcher/taz_elf.py TABLES

Those are deliberately NOT copied here. A third copy that nobody reads cannot
fail a suite -- it can only drift and mislead whoever reads it next, which is
the worse of the two outcomes. The prose for all of them is in section 4.3.
"""

# Every live costume has exactly one HOME LEVEL, and that level's row across
# all four level-keyed tables *is* that costume's description. Recorded rather
# than read live, and this is the whole reason the file is here: a level that
# has been DRESSED can no longer describe its own costume, so on a patched
# disc there is nothing left to read it back out of.
#
# The four tables are `grant` 0x0049CAA0, `parts` 0x0049D6B0, `anim`
# 0x004A1B70 and `voice` 0x004A1BE0, all indexed `level - 3`; the bases live
# in `patcher/taz_elf.py` because that is the half that writes them. On a
# stock disc every level grants its own costume, so for every costume
# `table[home(costume) - 3]` must be exactly the word below. That is the
# check: 44 words, two files, no shared ancestor.
#
#              costume:  (grant,      parts,      anim,       voice)
COSTUME_ROWS = {
    0x0: (0x001C9B14, 0x001CBAF0, 0x0021D378, 0x0021DF98),   # ninja
    0x1: (0x001C9B28, 0x001CBD00, 0x0021D36C, 0x0021DFE8),   # cowboy
    0x3: (0x001C9AC4, 0x001CB85C, 0x0021D3C0, 0x0021DECC),   # reindeer
    0x5: (0x001C9B50, 0x001CB9E8, 0x0021D3E4, 0x0021DF08),   # aquasurfer
    0x6: (0x001C9B3C, 0x001CBA6C, 0x0021D3A8, 0x0021DF58),   # rapper
    0x7: (0x001C9B78, 0x001CBBF8, 0x0021D384, 0x0021E038),   # werewolf
    0x9: (0x001C9BA0, 0x001CBC7C, 0x0021D390, 0x0021E010),   # indy
    0xA: (0x001C9AEC, 0x001CBD84, 0x0021D3D8, 0x0021E060),   # tarzan
    0xB: (0x001C9B8C, 0x001CB8E0, 0x0021D3B4, 0x0021DF30),   # snowboarder
    0xC: (0x001C9B64, 0x001CBB74, 0x0021D39C, 0x0021DFC0),   # swat
    0xD: (0x001C9AD8, 0x001CB964, 0x0021D3CC, 0x0021DEE0),   # skater
}
