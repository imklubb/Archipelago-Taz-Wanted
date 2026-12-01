"""The Taz: Wanted disc patcher, as it ships inside the .apworld.

Every module here was written and proved as a standalone tool in `tools/` and
moved in when the client needed them -- the code is unchanged apart from its
imports, and the 363 offline checks are the proof of that. `tools/taz_*.py`
are thin shims onto this package so section 9.4's command lines still work.

WHAT THE CLIENT USES, and it is deliberately three names:

    VANILLA_SHA256   the disc every address, table and extent in this project
                     was measured against
    patch()          vanilla .bin + costume map -> a playable .bin
    verify()         re-open the OUTPUT and prove it, without asking the
                     patcher what it did

NOTHING HERE IMPORTS PILLOW ON THE PATCHING PATH. Pillow is not an
Archipelago dependency and `setup.py` excludes it from frozen builds, so the
custom textures ship as blobs that were encoded and verified on a dev machine
-- see `taz_texture`. The image code is still in this package because that is
where its checks live, and it is only reached from a CLI verb.
"""

from ._paths import DEV_ROOT, resource                       # noqa: F401

# The disc. `taz_build.py voices --vanilla` has to reproduce this exactly,
# and it is the only build this project has ever been measured against.
VANILLA_SHA256 = "d1393e19f3edbc707e47b6069e78bfa6bd19b4998957a80e1ed04fcd99ebb00e"
# The same disc, as numbers, so a refusal can say WHICH kind of wrong a file
# is instead of printing two hashes at somebody.
VANILLA_BYTES = 746_983_440         # 317,595 sectors of 2352
VANILLA_SECTORS = 317_595
RAW_SECTOR, USER_SECTOR = 2352, 2048
ISO_BYTES = VANILLA_SECTORS * USER_SECTOR       # the same disc as a 2048 ISO

# THE SAME DISC AS AN ISO, and it is a MEASUREMENT rather than a second
# blessing. Session 27: every sector on this disc is Mode 2 Form 1, so an ISO
# is its user data with the 304 bytes of EDC/ECC and the 24-byte wrapper
# removed and NOTHING else -- which makes this hash a pure function of the
# .bin above. It was derived by running that .bin through `taz_iso.iso_of()`,
# not by hashing some ISO found somewhere, so accepting it grants exactly the
# same disc and not a second one.
#
#     venv\Scripts\python.exe tools\taz_iso.py isohash --iso <the .bin>
#
# None means "not measured yet", and the gate REFUSES rather than waving an
# ISO through -- a half-filled constant must not become a hole in the check
# that every address in this project depends on.
#
# THIS ONE HAD A WITNESS, and it is the reason to trust it beyond the
# derivation. The player whose refusal started session 27 had this in their
# log as the hash their file DID have:
#
#     got    6943f09ffb75efc66c345ac069e3eea1b8991e67aebcfd19d885176d0dc31cd8
#
# `iso_of()` then computed the same value from Caleb's .bin, on a different
# machine, months later. So a conversion tool nobody here wrote, run by
# somebody else, landed on exactly the bytes this code derives -- which is
# the model meeting evidence rather than agreeing with itself. And the census
# that ran alongside it read `mode 2 form 1: 317,595` off the real disc, so
# the premise the whole reader stands on is measured and not quoted.
VANILLA_ISO_SHA256 = \
    "6943f09ffb75efc66c345ac069e3eea1b8991e67aebcfd19d885176d0dc31cd8"


def disc_form(size):
    """('raw'|'iso'|None) for a file of this size -- before opening it."""
    if size % RAW_SECTOR == 0:
        return "raw"
    if size % USER_SECTOR == 0:
        return "iso"
    return None


def known_disc(got, size, path=None, progress=None):
    """Is this THE disc? 'raw' / 'iso' / a variant name / None.

    THREE QUESTIONS, CHEAPEST FIRST, and the order is the whole design.

        1. the whole file hashes to the pressed disc          -- one read
        2. ...or to the 2048 ISO of it                        -- same read
        3. ...or its CONTENTS are the disc's, whatever the     -- a walk and
           image's arrangement                                   a hash per file

    (1) and (2) are exact and answer for almost everybody, so (3) never runs
    for them. (3) exists because session 27 met an image where the game was
    identical and every byte had moved -- a CD-to-DVD conversion, where the
    files are the disc's and the layout is not. Identity by CONTENTS survives
    that; identity by image does not.

    (3) is not weaker. It hashes the same bytes minus the arrangement, and
    the only differences it tolerates are ones that were MEASURED into the
    manifest -- see `taz_iso.cmd_variant`, which refuses to write a row
    unless every changed word is a load of a CD/DVD constant.
    """
    if got == VANILLA_SHA256:
        return "raw"
    if VANILLA_ISO_SHA256 and got == VANILLA_ISO_SHA256:
        return "iso"
    if path:
        from .taz_iso import disc_identity
        what, _notes = disc_identity(path, progress=progress)
        if what:
            return what
    return None


def why_not_disc(path):
    """The content check's own account of a refusal, or []."""
    try:
        from .taz_iso import disc_identity
        _what, notes = disc_identity(path)
        return notes or []
    except Exception as exc:                                  # noqa: BLE001
        return [f"the contents could not be read: {exc}"]


def wrong_disc(path, got, size=None):
    """Why this file is not the disc, in words a player can act on.

    THE HASH ALONE IS NOT A DIAGNOSIS. Session 27 shipped and the first
    report was a player whose `.bin` was refused; the message printed two
    hashes and left them with nothing to do about it. The SIZE says which
    kind of wrong it is, and there are only a few kinds -- so it is worth
    saying which, and worth saying it in the file browser rather than after a
    713MB read.

    A 2048-byte image is the case worth naming out loud: it is the same game,
    and every "convert to ISO" tool produces one. The patcher cannot use it,
    because it writes RAW sectors -- the sync, header, subheader and
    EDC/ECC that a 2048 image throws away -- so it needs the original dump
    rather than something derived from it.
    """
    import os as _os
    if size is None:
        try:
            size = _os.path.getsize(path)
        except OSError:
            size = -1
    if size == VANILLA_BYTES:
        why = ("It is exactly the right SIZE, so this is a different "
               "revision or region of Taz: Wanted -- or a copy that has "
               "already been modified. Every address this patch writes was "
               "read out of the USA (En,Fr,De,Es,It) disc, so a different "
               "one would produce an image that boots and is quietly wrong.")
    elif size == ISO_BYTES:
        why = (f"It is {size:,} bytes, which is {VANILLA_SECTORS:,} sectors "
               f"of {USER_SECTOR} -- a 2048-byte ISO, and this patcher reads "
               f"those. So it is the right SHAPE and the wrong CONTENTS: a "
               f"2048 ISO of Taz - Wanted (USA) would be accepted, and this "
               f"one does not hash as that, which makes it an ISO of a "
               f"different revision, region or game."
               if VANILLA_ISO_SHA256 else
               f"It is {size:,} bytes, which is {VANILLA_SECTORS:,} sectors "
               f"of {USER_SECTOR} -- a 2048-byte ISO. That is almost "
               f"certainly the right game, but this build only reads the raw "
               f"MODE2/2352 dump. Use your original .bin.")
    elif size > 0 and size % USER_SECTOR == 0 and size % RAW_SECTOR:
        why = (f"It is {size:,} bytes, a whole number of 2048-byte sectors, "
               f"so it is an ISO -- but of {size // USER_SECTOR:,} sectors "
               f"against this disc's {VANILLA_SECTORS:,}, so it is an ISO of "
               f"a different disc.")
    elif size > 0 and size % RAW_SECTOR == 0:
        why = (f"It is {size:,} bytes -- {size // RAW_SECTOR:,} raw sectors "
               f"against this disc's {VANILLA_SECTORS:,} -- so it is a raw "
               f"dump of a different disc.")
    elif size >= 0:
        why = (f"It is {size:,} bytes, which is not a whole number of CD "
               f"sectors either way, so it is not a disc image this can "
               f"read at all.")
    else:
        why = "It could not be read."
    detail = ""
    if path and size not in (VANILLA_BYTES,) and disc_form(size):
        # It is at least a disc image, so the content check ran and has
        # something specific to say. A player whose image is nearly right
        # deserves the file list, not just two hashes.
        try:
            notes = why_not_disc(path)
        except Exception:                                     # noqa: BLE001
            notes = []
        if notes:
            detail = "\n" + "\n".join("  " + n for n in notes[:8])
    return (f"That is not the disc this patcher was measured against.\n"
            f"  wanted {VANILLA_SHA256}\n"
            f"  got    {got}\n"
            f"{why}\n"
            + (f"It needs to be Taz - Wanted (USA) (En,Fr,De,Es,It), either "
               f"as the raw dump ({VANILLA_BYTES:,} bytes, MODE2/2352) or as "
               f"a 2048-byte ISO of it ({ISO_BYTES:,} bytes)."
               if VANILLA_ISO_SHA256 else
               f"It needs to be Taz - Wanted (USA) (En,Fr,De,Es,It), "
               f"{VANILLA_BYTES:,} bytes, MODE2/2352.")
            + detail)


def patch(vanilla, out, costume_map, progress=None, textures=True):
    """Write a playable image. Returns (Patch, write report).

    Imported lazily so that `worlds.tazwanted` loads -- and generation runs --
    without dragging the whole patcher in. Generation never patches; only the
    client does.
    """
    from . import taz_build as B
    return B.patch_image(vanilla, out, costume_map, progress=progress,
                         textures=textures)


def verify(vanilla, out, costume_map, textures=True):
    """Re-read the OUTPUT and prove it. Returns (rows, problems)."""
    from . import taz_build as B
    return B.verify_image(vanilla, out, costume_map, textures=textures)


def vanilla_map():
    """Every level keeps its own costume -- the branding-only disc."""
    from . import taz_build as B
    return dict(B.VANILLA)
