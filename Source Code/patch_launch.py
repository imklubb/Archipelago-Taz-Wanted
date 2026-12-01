"""Turn a `.apTAZ` into a playable disc and start it. The client's half of
`TAZ_ISO_PATCHER.md` section 6.

THE FLOW, and the second run is the one that matters
-----------------------------------------------------
Double-clicking `P1_Klubb_<seed>.apTAZ`:

    the playable .bin is already beside it      ->  just launch it
    it is not                                   ->  ask for PCSX2 (once ever)
                                                    ask for the vanilla .bin
                                                      (once ever)
                                                    prove the vanilla .bin is
                                                      THE disc
                                                    patch, with a progress bar
                                                    write a .cue beside it
                                                    launch it

"Once ever" is Archipelago's doing, not ours: a required `settings.UserFilePath`
opens a file browser when the file is missing and writes the answer into
`host.yaml`. So the popups Caleb asked for are the FIRST run, and every run
after it has none.

...PROVIDED HOST.YAML IS ACTUALLY WRITTEN, which is what `remember()` is for.
Caleb, session 25: "if I click the same exact one after I've already told it,
it shouldn't ask again." Archipelago's `Group.__getattribute__` browses,
`setattr`s the answer and sets `_changed` -- and then the ONLY thing that ever
puts it on disk is an `atexit`-registered `autosave()` in `settings.py`. A
client that is closed with the window's X, taken down with the emulator, or
killed any of the other ways a game client ends, never runs its atexit
handlers, so the answer the player typed goes nowhere and the browser opens
again next time. `remember()` writes it the moment it is known instead.

WHY THE HASH IS A REFUSAL AND NOT A WARNING
-------------------------------------------
Every address, table, extent and jump-table index this project has ever
measured came out of ONE disc. A different revision would put the eleven
voice words, the specials arm and the costume packages at offsets that are
merely plausible, and the result would boot -- which is the failure genre
this whole document exists to record. So a `.bin` that is not
`d1393e19...ebb00e` is refused BY NAME, with the sha256 it does have, rather
than patched into something that looks fine.
"""

import asyncio
import hashlib
import os
import subprocess
import sys

from CommonClient import logger


# The message the player has to see, and the one thing in this file that is
# about the SERVER rather than the disc. See `TazClient` for the gate that
# enforces it: the client refuses to call itself ready until the connection
# is live, because a slot that connects after the language screen has already
# missed the state the world sets up there.
CONNECT_FIRST = (
    "The game is starting. CONNECT TO THE ARCHIPELAGO SERVER NOW, in this "
    "client, BEFORE you choose English on the Choose Language screen. "
    "Connecting after that screen means the client has already missed its "
    "chance to set the slot up, and the run has to be restarted from a cold "
    "boot.")

CUE = ('FILE "{name}" BINARY\n'
       '  TRACK 01 MODE2/2352\n'
       '    INDEX 01 00:00:00\n')


def remember() -> None:
    """Put host.yaml on disk NOW, rather than hoping for a clean exit.

    Idempotent and never fatal. `Settings.save()` is a no-op's worth of work
    when nothing changed, and a launch that worked must not be undone by a
    settings file that could not be written -- the player would simply be
    asked again, which is exactly where they started.
    """
    try:
        import Utils
        Utils.get_settings().save()
    except Exception as exc:                                # noqa: BLE001
        logger.debug("could not write host.yaml: %s", exc)


def pcsx2(settings_group) -> str:
    """Where PCSX2 is -- asked at most once ever, and remembered at once."""
    exe = str(settings_group.pcsx2_path)
    remember()
    return exe


def vanilla(settings_group) -> str:
    """The player's own Taz dump -- same deal. It is never modified."""
    src = str(settings_group.vanilla_bin)
    remember()
    return src


def result_path(patch_file: str, src: str = "") -> str:
    """The playable image for a patch file: same name, the source's form.

    Same directory on purpose. It is what makes "double-click it again and it
    just launches" work with no state kept anywhere -- the answer to "have I
    already patched this seed?" is a file sitting next to the question.

    THE EXTENSION FOLLOWS THE SOURCE, and it is decided by SIZE rather than
    by the source's own extension. Session 27: an ISO in produces an ISO out,
    because the alternative is inventing 304 bytes of EDC/ECC per sector for
    317,595 sectors -- five minutes of Reed-Solomon to rebuild a wrapper the
    emulator discards on the way in. A player who named their ISO `.bin`
    still gets an `.iso`, because the geometry is a fact about the bytes and
    the extension is a fact about a filename.
    """
    from .patcher import disc_form
    ext = ".bin"
    try:
        if src and disc_form(os.path.getsize(src)) == "iso":
            ext = ".iso"
    except OSError:
        pass
    return os.path.splitext(patch_file)[0] + ext


def existing_result(patch_file: str) -> str:
    """An already-patched image beside the patch, in EITHER form.

    Asked separately from `result_path` because the two questions differ once
    there are two forms: "what would I write" needs the source, and "is one
    already here" must not, or a player whose host.yaml has drifted gets told
    to re-patch a seed that is sitting right there.
    """
    base = os.path.splitext(patch_file)[0]
    for ext in (".bin", ".iso"):
        if os.path.exists(base + ext):
            return base + ext
    return ""


def sha256(path: str, progress=None) -> str:
    h = hashlib.sha256()
    total = os.path.getsize(path)
    done = 0
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1 << 22)
            if not chunk:
                break
            h.update(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    return h.hexdigest()


def check_vanilla(path: str, progress=None) -> None:
    """Raise unless this is the disc everything was measured against."""
    if not os.path.exists(path):
        raise FileNotFoundError(
            f"{path} is not there. Point host.yaml's tazwanted_options."
            f"vanilla_bin at your Taz Wanted (USA) .bin, or delete the line "
            f"and the client will ask again.")
    got = sha256(path, progress)
    from .patcher import known_disc
    what = known_disc(got, os.path.getsize(path), path=path,
                      progress=Progress("checking contents", 25))
    if what is None:
        from .patcher import wrong_disc
        raise ValueError(wrong_disc(path, got))
    if what not in ("raw", "iso"):
        # A MEASURED VARIANT, and the player is told which. An image that is
        # the game and not the pressed disc is a thing they should know they
        # are playing -- silence here would be the client deciding on their
        # behalf that a re-master is the same thing as a dump.
        logger.info("This is not the pressed disc, but its contents are: "
                    "recognised as %s. Patching it.", what)


def write_cue(bin_path: str) -> str:
    """A .cue beside the .bin, so PCSX2 is told what it is looking at.

    The stock dump ships one and the track is MODE2/2352; writing the same
    thing for the output costs nothing and removes a whole class of "it will
    not load" that has nothing to do with the patch.

    NOT FOR AN ISO. Session 27 taught the patcher to read and write 2048-byte
    images, and this cue says MODE2/2352 -- beside a 2048 image that is not a
    missing file, it is a file that DESCRIBES IT WRONGLY, which is the worse
    of the two. PCSX2 mounts a bare 2048 image with no cue at all, so the
    right thing to write there is nothing.

    DECIDED BY THE SIZE OF THE FILE, not by its extension. Archipelago's own
    `Patch.py` names the target itself and knows nothing about disc
    geometry, so the extension is whatever a caller chose and the sector
    stride is what the bytes actually are. Returns "" when it wrote nothing.

    THE RULE IS "SUPPRESS ONLY WHEN SURE", not "write only when sure". A cue
    beside a raw image is what every session of this project shipped and what
    the setup doc tells players to expect; a cue beside an ISO is the new and
    narrow mistake. So anything this cannot positively identify as a 2048
    image still gets one, and the change can only ever REMOVE a cue from the
    one case it was written for.
    """
    from .patcher import disc_form
    try:
        iso = disc_form(os.path.getsize(bin_path)) == "iso"
    except OSError:
        # Not written yet. The name is the only evidence left, and a caller
        # asking about a file that does not exist is asking what it INTENDS.
        iso = os.path.splitext(bin_path)[1].lower() == ".iso"
    if iso:
        return ""
    cue = os.path.splitext(bin_path)[0] + ".cue"
    with open(cue, "w", encoding="utf-8") as f:
        f.write(CUE.format(name=os.path.basename(bin_path)))
    return cue


def launch(exe: str, image: str) -> None:
    """Start PCSX2 on the patched image, detached from the client."""
    if not exe or not os.path.exists(exe):
        raise FileNotFoundError(
            f"PCSX2 is not at {exe!r}. Set tazwanted_options.pcsx2_path in "
            f"host.yaml, or delete the line and the client will ask again.")
    args = [exe, image]
    logger.info("Starting PCSX2: %s", " ".join(args))
    # BOOT FROM COLD, NEVER FROM A SAVE STATE -- section 6. Nothing here
    # passes a state to load, and the setup doc says why in the player's own
    # words: a state restored over a rebuilt disc keeps the old archive
    # directory, the old executable and the old SPU2 contents.
    kwargs = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0)
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(args, cwd=os.path.dirname(exe) or None, **kwargs)


class Progress:
    """A one-line progress bar for a long job, logged rather than drawn.

    Caleb measured a real patch at about thirty seconds, so this is here so
    the player can see it is working, not because it is slow. It prints on
    whole percents only: the writer calls back per sector and 317,595 log
    lines would be its own kind of failure.
    """

    def __init__(self, label: str, every: int = 5):
        self.label, self.every, self.last = label, every, -1

    def __call__(self, done: int, total: int) -> None:
        if not total:
            return
        pct = int(done * 100 / total)
        if pct >= self.last + self.every:
            self.last = pct - (pct % self.every)
            bar = "#" * (self.last // 5) + "-" * (20 - self.last // 5)
            logger.info("  %s [%s] %3d%%", self.label, bar, self.last)


def _patch_blocking(container, out, vanilla):
    """The patch itself, through the container's own `patch()`.

    ONE PATCHING PATH, and this is not tidiness. The hash check and the
    verification live inside `TazContainer.patch`, so anything that reaches a
    disc goes through both -- including Archipelago's own `Patch.py`, which
    calls `patch(target)` and knows nothing about this client. A copy of the
    steps here would be a second way to produce an unchecked image.

    Runs in a worker thread; see `patch_and_run`.
    """
    mb = max(1, os.path.getsize(vanilla) // (1 << 20)) if os.path.exists(vanilla) else 713
    logger.info("Checking your Taz Wanted dump, then patching. The patch "
                "rewrites the whole %dMB image, so it needs that much free "
                "space.", mb)
    container.patch(out, vanilla=vanilla, progress=Progress("patching"),
                    check_progress=Progress("checking", 25))
    logger.info("Verified: every voice, model, texture and gate resolves out "
                "of the written image.")
    return out


async def patch_and_run(ctx, patch_file: str, settings_group) -> str:
    """The whole double-click. Returns the path that was launched.

    Everything that touches a disc happens in a worker thread: hashing 713MB
    and writing 713MB would both block the event loop, and a client whose
    server connection stalls for the length of a patch cannot obey its own
    "connect first" instruction.
    """
    from . import TazContainer                       # local: avoids a cycle

    # BEFORE the "already patched?" branch on purpose: PCSX2 is needed either
    # way, so asking here means the question is asked once for both paths --
    # and `pcsx2()` writes the answer to host.yaml before anything downstream
    # gets a chance to fail and take the session down with it unsaved.
    exe = pcsx2(settings_group)

    done = existing_result(patch_file)
    if done:
        logger.info("%s is already here, so nothing needs patching.",
                    os.path.basename(done))
        launch(exe, done)
        return done

    container = TazContainer(path=patch_file)
    container.read()                     # refuses a version it cannot read
    src = vanilla(settings_group)
    out = result_path(patch_file, src)
    await asyncio.to_thread(_patch_blocking, container, out, src)
    logger.info("Done: %s", out)
    launch(exe, out)
    return out
