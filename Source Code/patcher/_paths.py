"""Where this package's own files are, and where the dev fixtures are.

THE TWO ARE NOT THE SAME QUESTION, and conflating them is what breaks a world
that works from source and fails as an `.apworld`.

Archipelago loads an apworld through `zipimport.zipimporter` (worlds/__init__
.py), so at run time `__file__` points INSIDE a zip: `os.path.join` on it
produces a path that looks fine and `open()` on it raises. Anything the
SHIPPED code reads therefore has to go through `pkgutil.get_data`, which the
zip importer implements, and anything that needs to LIST a directory cannot
work at all -- which is why `taz_texture` ships a manifest instead of walking
its folder.

    resource(name)   bytes out of this package. Works from source AND from
                     inside an .apworld. The only way shipped code reads a
                     file it owns.
    DEV_ROOT         the repository root, or None. Fixtures live there --
                     ee_dump.bin, the .ps2 packages, tools/data -- and NOTHING
                     on the patching path may touch it. It is for `check`
                     verbs and CLI defaults, which never run inside an
                     apworld, and it is None there rather than wrong.
"""

import os
import pkgutil

PKG = __name__.rsplit(".", 1)[0]        # worlds.tazwanted.patcher


def resource(name: str) -> bytes:
    """A file this package ships, by package-relative path with forward
    slashes. Raises rather than returning None, because a missing resource is
    a broken build and a quiet None becomes a confusing error three frames up.
    """
    data = pkgutil.get_data(PKG, name)
    if data is None:
        raise FileNotFoundError(f"{name} is not in {PKG} -- the apworld was "
                                f"built without it")
    return data


def _find_dev_root():
    """The repo root, by walking up from this file until `worlds/tazwanted`
    turns up. Returns None inside an apworld, where there is no such thing.

    The check is `isdir`, so a path inside a zip -- which is a string that
    joins happily and exists nowhere -- answers None rather than a directory
    that cannot be read.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    while True:
        if os.path.isdir(os.path.join(here, "worlds", "tazwanted")):
            return here
        parent = os.path.dirname(here)
        if parent == here:
            return None
        here = parent


DEV_ROOT = _find_dev_root()

# Every `os.path.join(HERE, ...)` in this package is a CLI default or a check
# fixture. `""` keeps those joins from raising at import time in an apworld,
# where they are never reached; `DEV_ROOT` is the honest answer and callers
# that care can test it for None.
HERE = DEV_ROOT or ""
