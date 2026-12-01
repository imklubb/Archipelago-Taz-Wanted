"""
Taz Wanted -- Archipelago world.

The logic lives in four modules that know nothing about Archipelago and can be
run on their own: taz_data (locations), taz_items (the pool), taz_rules (the
region graph) and taz_options (the yaml). This file is the adapter between them
and the generator, so the rules can be tested without a server and the client
can share exactly the same code.
"""

import json
import os
import zipfile
from typing import Any, ClassVar, Dict, List

import settings
from BaseClasses import ItemClassification as IC, Region, Tutorial
from worlds.AutoWorld import WebWorld, World
from worlds.Files import APAutoPatchInterface
from worlds.LauncherComponents import (Component, SuffixIdentifier, Type,
                                       components, launch_subprocess)

# icon_paths arrived in a later Archipelago than the rest of this API. Missing
# it should cost the client its picture, not stop the world loading.
try:
    from worlds.LauncherComponents import icon_paths
except ImportError:
    icon_paths = None

from . import logic as D
from . import logic as TI
from . import logic as TO
from . import logic as TR
from .Items import (ITEM_BASE_ID, TazItem, classification, item_def,
                    item_groups, item_table)
from .Locations import (CATCHERS, TazLocation, location_def,
                        location_groups, location_table, locations_for)
from .Options import TazOptions, option_groups, slot_data, to_dict


PATCH_SUFFIX = ".apTAZ"


def launch_client(*args):
    """Open the client, optionally on a patch file.

    The launcher passes the double-clicked path through as `args[0]`, so the
    whole "double-click the .apTAZ" flow is this line plus the
    `file_identifier` below. It is forwarded rather than read here: the
    client owns patching, and this module is imported during GENERATION,
    where nothing should be able to touch a disc.
    """
    from .TazClient import launch_client as launch
    launch_subprocess(launch, name="TazClient", args=tuple(args))


# The launcher looks icons up by name, so the file is registered before the
# component that refers to it.
#
# BOTH SPELLINGS OF THE SUFFIX. `SuffixIdentifier` compares with
# `str.endswith` and does not fold case, while Windows hands a path back in
# whatever case the file has -- so a `.apTAZ` that arrived as `.aptaz`
# through a browser or a zip tool would open no client and say nothing.
_ident = SuffixIdentifier(PATCH_SUFFIX, PATCH_SUFFIX.lower())
if icon_paths is not None:
    icon_paths["taz_client_logo"] = f"ap:{__name__}/TazClient_Logo.png"
    components.append(Component("Taz Wanted Client", func=launch_client,
                                component_type=Type.CLIENT,
                                file_identifier=_ident, cli=True,
                                icon="taz_client_logo"))
else:
    components.append(Component("Taz Wanted Client", func=launch_client,
                                component_type=Type.CLIENT,
                                file_identifier=_ident, cli=True))


def _as_id(value: Any) -> int:
    """A costume ID, from either an ID or the generator's ITEM NAME.

    **THE GENERATOR AND THE PATCHER SPEAK DIFFERENT LANGUAGES ABOUT THE SAME
    ELEVEN THINGS**, and session 24 shipped a `generate_output` that assumed
    otherwise: `logic.costume_map` returns `{level: item name}` -- "Adventurer",
    "SWAT Officer" -- because that is what the item pool and the logic rules
    are written in, while the patcher wants the game's own costume id (0x9,
    0xC), because that is what the ELF's jump tables are indexed by. `int()`
    on "Adventurer" is where that assumption came apart.

    The translation is `logic.COSTUME_ID_BY_NAME`, which is DERIVED from
    `logic.COSTUME_LEVELS` rather than typed here -- the same table the item
    pool, the rules and the tracker all read. So there is one statement of
    which costume is which, and `tools/taz_client_test.py` asserts it against
    the patcher's own `HOME_LEVEL` on all eleven: two readings out of two
    files, which is the arrangement that has caught real errors in this
    project twice.
    """
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    try:
        return D.COSTUME_ID_BY_NAME[value]
    except (KeyError, TypeError):
        raise ValueError(
            f"{value!r} is not a costume this world knows. The map must hold "
            f"either the game's costume ids or the item names in "
            f"logic.COSTUME_LEVELS "
            f"({', '.join(sorted(D.COSTUME_ID_BY_NAME))}).") from None


class TazContainer(APAutoPatchInterface):
    """The `.apTAZ` a player downloads. IT CONTAINS NO GAME DATA.

    Section 6 of `TAZ_ISO_PATCHER.md` is the rule this obeys: generation
    emits a patch and the client applies it to the player's OWN dump. So what
    is in here is the costume pairing this seed rolled, the slot name, the
    seed, and nothing else -- about a kilobyte. The custom art is not here
    either: it is the same on every seed, so it ships inside the apworld and
    the patch stays small.

    IT IS AN `APAutoPatchInterface` AND NOT A PLAIN `APPlayerContainer`, AND
    THAT IS WHAT MAKES IT DOWNLOADABLE FROM AN AP HOST. Session 24 shipped
    the plain one and the file generated correctly, arrived in the seed zip,
    and never appeared on the website. `WebHostLib/upload.py` sorts the zip's
    members like this:

        handler = AutoPatchRegister.get_handler(file.filename)
        ...
        elif handler:                       # A PATCH: the player comes from
            player = ...archipelago.json    # the MANIFEST
        ...
        else:                               # anything else: the player is
            _, _, slot_id, *_ = ...         # PARSED OUT OF THE FILENAME
            files[int(slot_id[1:])] = data

    `get_handler` only knows endings that were registered by the
    `AutoPatchRegister` metaclass, which `APPlayerContainer` does not use. So
    `.apTAZ` fell to the last branch, `P1_Klubb_06089101212155954173` split
    into three fields instead of four, and the patch was filed under player
    6,089,101,212,155,954,173 -- a number that matches no slot, so the file
    was dropped WITHOUT AN ERROR. It parsed. It just parsed into nonsense.

    Registering fixes it at the root rather than at the symptom: the host
    reads the player out of the manifest and **the filename stops mattering**,
    so `P<n>_<slot>_<seed>` is kept rather than bent into
    `AP_<seed>_P<n>_<slot>` to satisfy a `str.split`.
    """

    game = "Taz Wanted"
    patch_file_ending: str = PATCH_SUFFIX
    result_file_ending: str = ".bin"
    # Bumped whenever what is written here changes shape. The client refuses a
    # patch it does not understand rather than half-reading it, because a
    # costume map read from the wrong layout is a disc that boots and is
    # quietly wrong -- which is this project's whole failure genre.
    zip_version: int = 1

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.costume_map = kwargs.pop("costume_map", {}) or {}
        self.seed_name = kwargs.pop("seed_name", "")
        super().__init__(*args, **kwargs)

    def write_contents(self, opened_zipfile: zipfile.ZipFile) -> None:
        super().write_contents(opened_zipfile)
        # STR KEYS, because this is JSON and JSON has no integer keys. The
        # same decision `fill_slot_data` makes, for the same reason: a silent
        # str/int mismatch on the way back gives a costume map that reads fine
        # and pairs nothing.
        opened_zipfile.writestr(
            "costume_map",
            json.dumps({str(k): _as_id(v) for k, v in self.costume_map.items()},
                       sort_keys=True),
            compress_type=zipfile.ZIP_DEFLATED)
        opened_zipfile.writestr("zip_version",
                                self.zip_version.to_bytes(1, "little"),
                                compress_type=zipfile.ZIP_STORED)
        opened_zipfile.writestr("seed_name", self.seed_name.encode("utf-8"),
                                compress_type=zipfile.ZIP_STORED)

    @classmethod
    def read_costume_map(cls, opened_zipfile: zipfile.ZipFile) -> Dict[int, int]:
        """{level: costume id} out of a patch file, with int keys restored."""
        raw = json.loads(opened_zipfile.read("costume_map").decode("utf-8"))
        return {int(k): int(v) for k, v in raw.items()}

    @classmethod
    def check_version(cls, opened_zipfile: zipfile.ZipFile) -> bool:
        if "zip_version" not in opened_zipfile.namelist():
            return False
        return int.from_bytes(opened_zipfile.read("zip_version"),
                              "little") == cls.zip_version

    def read_contents(self, opened_zipfile: zipfile.ZipFile) -> Dict[str, Any]:
        manifest = super().read_contents(opened_zipfile)
        if not self.check_version(opened_zipfile):
            raise ValueError(
                "this .apTAZ was made by a different version of the world "
                "than the client reading it. Update whichever is older; "
                "reading it anyway would give a costume map from the wrong "
                "layout, which is a disc that boots and is quietly wrong.")
        self.costume_map = self.read_costume_map(opened_zipfile)
        return manifest

    def patch(self, target: str, *, vanilla: str = "", progress=None,
              check_progress=None) -> None:
        """Write the playable image at `target`. THE ONLY PATCHING PATH.

        `APAutoPatchInterface` requires this, Archipelago's own `Patch.py`
        calls it with nothing but a target, and the client calls it with a
        progress hook -- so the hash check and the verification live in HERE
        rather than in the client. A second entry point that skipped either
        of them would be a way to produce an unchecked disc, and this project
        has spent enough sessions on discs that boot and are wrong.

        The extra arguments are keyword-only and optional, so the signature
        AP calls is untouched.
        """
        from .patch_launch import check_vanilla, write_cue
        from .patcher import patch as _patch, verify

        if not self.costume_map:
            self.read()                    # patch() called on an unread file
        src = vanilla or str(TazWorld.settings.vanilla_bin)
        # HASHED HERE AND NOWHERE ELSE. A caller that had already checked and
        # asked this to skip would be a way to reach the writer with an
        # unverified disc, so there is no such argument -- only a hook to
        # show the 713MB going by.
        check_vanilla(src, check_progress)
        _patch(src, target, self.costume_map, progress=progress)
        _rows, bad = verify(src, target, self.costume_map)
        if bad:
            raise ValueError(
                "the image was written and did not verify: "
                + ", ".join(bad[:6])
                + ". It has NOT been launched -- this is the check that "
                  "exists so a wrong disc is never played.")
        write_cue(target)


class TazWantedSettings(settings.Group):
    """The two paths the client needs, remembered in host.yaml.

    A REQUIRED `UserFilePath` opens a file browser the first time it is read
    and the file is not there, and Archipelago writes the answer back. That
    is the whole of "ask once and never again": the popups Caleb specified
    are the first run, and there is no second-run prompt to suppress because
    the value is already on disk.
    """

    class Pcsx2Path(settings.UserFilePath):
        """Where PCSX2 is installed."""
        description = "your PCSX2 executable"
        is_exe = True

    class VanillaBin(settings.UserFilePath):
        """Your own dump of Taz: Wanted (USA). It is never modified."""
        # THE PROMPT IS THE ONLY PLACE A PLAYER LEARNS WHAT IS ACCEPTED.
        # Archipelago renders this as "Select <description>." in the file
        # dialog's title bar, and until session 27 it said ".bin" -- so a
        # player holding an ISO of exactly the right game read the title,
        # believed they had the wrong kind of file, and either went looking
        # for a dump they did not have or picked the ISO and got refused.
        # Both halves of that were true when it was written and neither is
        # now. A gate that accepts two things has to SAY it accepts two
        # things; the code being right is not the same as the player being
        # told.
        description = "your Taz Wanted (USA) disc image -- .bin or .iso"

        # ...AND THE DIALOG'S FILTER, which is the half that actually stopped
        # people. Archipelago's `FilePath.browse` builds the filter from the
        # SETTING'S OWN VALUE when it is not given one:
        #
        #     ext = os.path.splitext(self)[1]        # "Taz Wanted.bin" -> ".bin"
        #     name = ext[1:] if ext else "File"
        #     filetypes = [(name, [ext])]
        #
        # So the default `VanillaBin("Taz Wanted.bin")` produced a `.bin`-only
        # filter and a player holding a perfectly good `.iso` could not even
        # SEE it in the file browser -- the refusal they eventually hit was
        # the second obstacle, not the first. Renaming the default would not
        # fix it either: once host.yaml holds a real path the filter comes
        # from THAT, so it would follow whatever they picked last time.
        #
        # Passed as a keyword rather than positionally so that a future
        # Archipelago adding a parameter in front does not silently hand this
        # list to something else.
        def browse(self, filetypes=None, **kwargs):
            if not filetypes:
                filetypes = [("Taz Wanted disc image", [".bin", ".iso"])]
            return super().browse(filetypes=filetypes, **kwargs)

        @classmethod
        def validate(cls, path: str) -> None:
            """Refuse the wrong disc IN THE BROWSER, before it is remembered.

            The client checks the hash again before patching -- this one is
            here so that picking the wrong file is corrected while the file
            picker is still open, rather than remembered in host.yaml and
            complained about on every future run.
            """
            import hashlib
            import os
            from .patcher import known_disc, wrong_disc
            h = hashlib.sha256()
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 22), b""):
                    h.update(chunk)
            # EITHER FORM OF THE ONE DISC. `known_disc` accepts the raw
            # MODE2/2352 dump and the 2048-byte ISO of the SAME disc, and
            # nothing else -- the ISO's hash is derived from the .bin rather
            # than blessed separately, so this is still one disc and not two.
            if known_disc(h.hexdigest(), os.path.getsize(path),
                          path=path) is None:
                # ONE WORDING, in the patcher, so the browser and the client
                # cannot tell a player two different stories about one file.
                raise ValueError(wrong_disc(path, h.hexdigest()))

    pcsx2_path: Pcsx2Path = Pcsx2Path("pcsx2-qt.exe")
    # A DEFAULT IS A PROMPT, NOT A GUESS. This name is never matched against
    # anything -- the hash is what decides whether a file is the right disc --
    # so its only job is to be the name in the file browser's box when the
    # player is asked. `Taz - Wanted (USA) (En,Fr,De,Es,It).bin` was the name
    # of the dump this project measured, which told the player their own file
    # was wrong when it was merely named differently. The short name reads as
    # "your Taz Wanted dump, whatever you called it".
    #
    # STILL `.bin` AFTER SESSION 27, deliberately. The setting's NAME is
    # `vanilla_bin` and it is written into host.yaml, so changing it would
    # silently orphan every existing host.yaml and ask everybody again --
    # for a string nothing reads. The extension here is a suggestion in a
    # dialog box; `description` above is what actually tells the player, and
    # `known_disc` is what decides.
    vanilla_bin: VanillaBin = VanillaBin("Taz Wanted.bin")


class TazWeb(WebWorld):
    theme = "jungle"
    # The categories from the options document, so the yaml and the website
    # read the way they were designed rather than as one flat list.
    option_groups = option_groups
    tutorials = [Tutorial(
        "Multiworld Setup Guide",
        "A guide to playing Taz Wanted with Archipelago.",
        "English", "setup_en.md", "setup/en",
        ["imklubb"],
    )]


class TazWorld(World):
    """Taz is loose in Sam's theme parks, and the levels, costumes and bonus
    games are scattered across the multiworld."""

    game = "Taz Wanted"
    web = TazWeb()
    # The client reads these; the generator never does. They live on the world
    # because that is where Archipelago puts host.yaml settings, and the
    # section it writes is named by `settings_key`.
    settings: ClassVar[TazWantedSettings]
    settings_key = "tazwanted_options"
    options_dataclass = TazOptions
    options: TazOptions

    item_name_to_id = item_table
    location_name_to_id = location_table
    item_name_groups = item_groups
    location_name_groups = location_groups

    # --- Universal Tracker ------------------------------------------------
    #
    # UT rebuilds the multiworld to work out what is reachable. By default it
    # needs the player's original yaml, which nobody keeps. Declaring this and
    # implementing interpret_slot_data lets it rebuild from the slot data the
    # server already has, so the tracker works with nothing but a connection.
    ut_can_gen_without_yaml = True

    def interpret_slot_data(self, slot_data: Dict[str, Any]) -> Dict[str, Any]:
        """Restore this world's options from what the server sent.

        The slot data is the already-normalised option dict, so nothing has to
        be re-derived or re-clamped -- that is the reason for sending the
        normalised form rather than the raw yaml.

        `_from_slot_data` matters: the tracker regenerates the world and runs
        generate_early afterwards, which would otherwise read the untouched
        option objects and overwrite all of this with the defaults. The seed
        would then rebuild as a default Open seed regardless of what the player
        actually rolled.
        """
        self.opt = dict(slot_data)
        self.locs = locations_for(self.opt)
        self.starting_levels = slot_data.get("starting_levels_granted", [])
        # JSON keys are strings; the rest of the world works in level ints.
        raw = slot_data.get("costume_map") or {}
        self.costumes = ({int(k): v for k, v in raw.items()} if raw
                         else dict(TR.LEVEL_COSTUME_NAME))
        # Which sandwich parts this seed asked for, and which are decoys.
        # Restored rather than re-rolled for the same reason the costumes are:
        # a second draw would name different parts and the tracker would gate
        # every sandwich check in the seed on items the player was never sent.
        self.hitlist = list(slot_data.get("sandwich_hitlist") or [])
        self.decoys = list(slot_data.get("sandwich_decoys") or [])
        self._from_slot_data = True
        return slot_data

    def __init__(self, multiworld, player):
        super().__init__(multiworld, player)
        self.opt: Dict[str, Any] = {}
        self.locs: List[dict] = []
        self.pool: Dict[str, list] = {}
        self.starting_levels: List[str] = []
        self.costumes: Dict[int, str] = dict(TR.LEVEL_COSTUME_NAME)
        self.hitlist: List[str] = []
        self.decoys: List[str] = []
        self._from_slot_data = False

    # ---------------------------------------------------------------- setup

    def generate_early(self) -> None:
        # Universal Tracker regenerates the world and hands the original slot
        # data back through multiworld.re_gen_passthrough. Reading it HERE is
        # what makes the difference: interpret_slot_data alone is not enough,
        # because generate_early runs first and would otherwise rebuild the
        # seed from untouched option objects -- which is why the tracker was
        # evaluating Open rules for a Linear seed.
        passthrough = getattr(self.multiworld, "re_gen_passthrough", None)
        if passthrough and self.game in passthrough:
            self.interpret_slot_data(passthrough[self.game])
            # The starting levels still have to be precollected. Returning
            # here without doing so gave the tracker a world where the player
            # begins with nothing, so it judged things unreachable that the
            # real seed reaches perfectly well -- which is exactly the
            # "expected to be in logic but weren't" it reported.
            #
            # They are taken from the slot data rather than rolled again: a
            # fresh shuffle would pick different levels and disagree just as
            # badly, only less obviously.
            for name in self.starting_levels:
                self.multiworld.push_precollected(self.create_item(name))
            return
        if getattr(self, "_from_slot_data", False):
            return

        self.opt = to_dict(self.options)

        # THIS SEED'S COSTUME PAIRING. Rolled here, before create_regions,
        # because location_rules needs it -- and carried in slot data rather
        # than re-rolled, for the same reason starting_levels_granted is: the
        # tracker regenerates the world and a fresh shuffle would disagree
        # with the seed the player is actually playing.
        self.costumes = TR.costume_map(
            self.opt.get("random_costumes", "off"), self.random)

        # THIS SEED'S HITLIST, on the same terms. Rolled before create_regions
        # because location_rules asks the options dict for it, which is why it
        # goes back INTO self.opt rather than only onto self: every later
        # reader -- the rules, the pool, the slot data -- takes it from there
        # and none of them can end up with a different answer.
        #
        # roll_hitlist does not touch the rng at all unless this seed is a
        # hitlist seed, so a start_unlocked or level_unlocks seed draws exactly
        # what 1.1.1 drew, in the same order.
        self.hitlist, self.decoys = TR.roll_hitlist(self.opt, self.random)
        self.opt["sandwich_hitlist"] = self.hitlist
        self.opt["sandwich_decoys"] = self.decoys

        # The pairing goes into the options dict for the same reason: the item
        # pool has to know which costumes this seed's booths actually give.
        # Completely Random can leave one out entirely, and one nobody's booth
        # gives is an item that gates nothing. Str keys, exactly as slot data
        # carries them, so generation and the client read one shape.
        self.opt["costume_map"] = {str(k): v for k, v in self.costumes.items()}

        self.locs = locations_for(self.opt)

        # A yaml can ask for something impossible -- a goal above the poster
        # pool, or a destruction start the difficulty does not allow. Those are
        # corrected rather than refused, and said out loud so the player knows
        # the seed is not quite what they asked for.
        for w in self.opt.get("warnings", []):
            print(f"Taz Wanted ({self.player_name}): {w}")

        # Starting levels come out of the pool as precollected, so the run does
        # not open on a single choice.
        if self.opt["mode"] == "open":
            n = int(self.opt.get("starting_levels", 0))
            if n:
                names = [f"{name} Unlock" for _, name in D.LEVELS]
                self.random.shuffle(names)
                self.starting_levels = names[:n]
                for name in self.starting_levels:
                    self.multiworld.push_precollected(self.create_item(name))
            else:
                self.starting_levels = []
        else:
            self.starting_levels = []

    # -------------------------------------------------------------- regions

    def create_regions(self) -> None:
        mode = self.opt["mode"]
        diff = self.opt["difficulty"]
        graph = TR.regions(mode)

        made: Dict[str, Region] = {}
        for name in graph:
            r = Region(name, self.player, self.multiworld)
            made[name] = r
            self.multiworld.regions.append(r)

        rules = TR.entrance_rules(mode, self.opt)

        menu = made[TR.MENU]

        # A region that is another's target is reached THROUGH it, not from
        # the menu. Connecting both ways let Tazland's always-open entrance
        # act as a second, unguarded route into the level itself, so the whole
        # place was in logic from the start.
        inner = {t for name, targets in graph.items() if name != TR.MENU
                 for t in targets if t in made}

        for name, targets in graph.items():
            if name == TR.MENU:
                continue
            if name not in inner:
                rule = rules.get(name)
                menu.connect(made[name], f"To {name}",
                             self._wrap(rule) if rule else None)
            for t in targets:
                if t not in made:
                    continue
                # The rule belongs on this edge: it is the only way in.
                rule = rules.get(t)
                made[name].connect(made[t], f"{name} to {t}",
                                   self._wrap(rule) if rule else None)

        extra = TR.location_rules(mode, self.opt, diff, CATCHERS,
                                  costumes=self.costumes)
        start_sand = int(self.opt.get("starting_sandwiches", 0))
        for loc in self.locs:
            region = made.get(TR.region_of(loc, mode, diff, start_sand))
            if region is None:
                continue
            l = TazLocation(self.player, loc["name"], loc["id"], region)
            rule = extra.get(loc["name"])
            if rule:
                l.access_rule = self._wrap(rule)
            # A boss's second check IS the ticket, so it is placed here rather
            # than shuffled. It stays a real check the player sends -- it just
            # always pays out the same thing, which makes "defeat N bosses"
            # and "hold N tickets" the same sentence.
            if loc.get("type") == "ticket":
                l.place_locked_item(self.create_item(TR.HINDENBIRD_TICKET))
            region.locations.append(l)

        # In Linear each hub waits on the boss before it, so every boss
        # leaves an event behind saying it was beaten. Placed in the boss's
        # own region, so having it means having reached and cleared it.
        if mode == "linear":
            for bid, ev in TR.BEATEN_EVENT.items():
                region = made.get(
                    TR.BOSS_UNLOCK[bid].replace(" Unlock", ""))
                if region is None:
                    continue
                l = TazLocation(self.player, ev, None, region)
                l.place_locked_item(
                    TazItem(ev, IC.progression, None, self.player))
                region.locations.append(l)

        # Beating Tweety is the goal, so it is an EVENT location: it appears
        # in trackers, becomes reachable exactly when the run is winnable --
        # which is what "go mode" means -- and hands out nothing, because
        # there is nothing left to use an item for.
        #
        # An event has no address, so it is never a check the player sends.
        # That is the difference between showing the goal and rewarding it.
        hb = made.get("The Hindenbird")
        if hb is not None:
            victory = TazLocation(self.player, "BOSS 5: Tweety Defeated",
                                  None, hb)
            victory.access_rule = self._wrap(TR.goal_rule(mode, self.opt))
            victory.place_locked_item(
                TazItem("Victory", IC.progression, None, self.player))
            hb.locations.append(victory)

        self.multiworld.completion_condition[self.player] = \
            lambda state: state.has("Victory", self.player)

    def _wrap(self, rule):
        """Adapt a rule written against a plain dict to a CollectionState.

        The rules are deliberately written without importing Archipelago, so
        they can be tested on their own; this is the only place that knows
        about CollectionState.
        """
        player = self.player

        class _Counts:
            __slots__ = ("state",)

            def __init__(self, state):
                self.state = state

            def get(self, item, default=0):
                return self.state.count(item, player)

        return lambda state: rule(_Counts(state))

    # ----------------------------------------------------------------- items

    def create_item(self, name: str) -> TazItem:
        return TazItem(name, classification(name, progression=True),
                       item_table[name], self.player)

    def create_items(self) -> None:
        mode = self.opt["mode"]
        # A location that already holds something is not a vacancy. Each
        # boss's ticket check is filled in create_regions, so sizing the pool
        # to every location would leave one surplus item per boss with nowhere
        # to go and fail the fill.
        locked = sum(1 for l in self.locs if l.get("type") == "ticket")
        vacancies = len(self.locs) - locked
        pool = TI.build_pool(mode, self.opt, vacancies)
        self.pool = pool

        items: List[TazItem] = []

        prog = list(pool["progression"])
        for name in self.starting_levels:
            if name in prog:
                prog.remove(name)

        for name in prog:
            items.append(TazItem(name, classification(name, True),
                                 item_table[name], self.player))
        for name in pool["useful"]:
            items.append(TazItem(name, classification(name, False),
                                 item_table[name], self.player))

        filler = list(pool["filler"])
        # Precollecting starting levels leaves a gap; fill it rather than
        # letting the counts drift apart.
        short = vacancies - len(items) - len(filler)
        filler += [TI.FALLBACK_FILLER] * max(0, short)

        keep, send = self._split_filler(filler, vacancies, len(items))
        for name in send:
            items.append(TazItem(name, classification(name),
                                 item_table[name], self.player))

        # The counts still balance: every item kept here is one fewer in the
        # pool AND one fewer free location, because it is placed before the
        # fill rather than alongside it.
        self.multiworld.itempool += items
        self._place_local_filler(keep)

    # How much room to leave for progression when Local Filler is on.
    #
    # The filler is locked down BEFORE the fill runs, so whatever is left is
    # everything the fill has to work with -- and it has to put this slot's own
    # progression somewhere logically reachable. Leaving exactly as many free
    # locations as there are progression items is arithmetically correct and
    # would still fail, because the free ones could all be behind the very
    # items waiting to be placed. Four times over is slack enough that the
    # random spread always includes early locations.
    LOCAL_FILLER_HEADROOM = 4

    def _split_filler(self, filler, vacancies, reserved):
        """(kept in this world, sent to the multiworld).

        Traps always travel. A trap nobody else can receive is not a trap, and
        keeping them would quietly turn the trap percentage into a setting
        about this slot only.
        """
        if not self.opt.get("local_filler"):
            return [], filler
        room = vacancies - reserved * self.LOCAL_FILLER_HEADROOM
        if room <= 0:
            # A seed with no sandwich or destruction checks is nearly all
            # progression, so there is no spare filler to keep and the option
            # correctly does nothing.
            return [], filler
        keep, send = [], []
        for name in filler:
            if name not in TI.TRAPS and len(keep) < room:
                keep.append(name)
            else:
                send.append(name)
        return keep, send

    def _place_local_filler(self, names):
        """Lock this slot's own filler into its own locations before the fill.

        The spots are RESERVED rather than the shared pool being constrained
        with local_items. That constraint overflows when a slot has far more
        checks than the ones it is sharing with: its own progression crowds
        its world, leaving fewer open locations than it has filler items --
        which are then forbidden from going anywhere else either.
        """
        if not names:
            return
        free = [l for l in self.multiworld.get_locations(self.player)
                if l.address is not None and l.item is None and not l.locked]
        self.multiworld.random.shuffle(free)
        for name, loc in zip(names, free):
            loc.place_locked_item(TazItem(name, classification(name),
                                          item_table[name], self.player))

    def get_filler_item_name(self) -> str:
        return TI.FALLBACK_FILLER

    # ------------------------------------------------------------- slot data

    def fill_slot_data(self) -> Dict[str, Any]:
        d = slot_data(self.options)
        d["starting_levels_granted"] = self.starting_levels
        # str keys: this goes through JSON, which has no integer keys, and a
        # silent str/int mismatch on the way back is exactly the kind of thing
        # that makes a tracker disagree with the seed.
        d["costume_map"] = {str(k): v for k, v in self.costumes.items()}
        # The client's Sandwich Hitlist tab and the tracker's counter both
        # read these, and so does the client's despawn: without them it cannot
        # tell an unlocked seed from a locked one it has not finished.
        d["sandwich_hitlist"] = list(self.hitlist)
        d["sandwich_decoys"] = list(self.decoys)
        return d

    # ------------------------------------------------------------- the patch

    def generate_output(self, output_directory: str) -> None:
        """Write this player's `.apTAZ`.

        ALWAYS, even when `random_costumes` is off. A player who never turns
        the randomiser on still gets the custom art (section 0n), and that is
        the whole reason they would patch at all -- emitting nothing for them
        would leave the feature reachable only by people who did not want it.

        THE NAME IS `AP_<seed>_P<n>_<slot>` AND IT HAS TO BE, even though the
        file a player downloads is called `P<n>_<slot>_<room>`. Those are two
        different files and only the first one is ours.

        `WebHostLib/upload.py` decides which slot a patch belongs to by asking
        `AutoPatchRegister.get_handler(name)` and, if that answers None, by
        SPLITTING THE FILENAME. On a public host like archipelago.gg the
        answer is always None -- the site runs stock Archipelago and has never
        heard of this apworld, so no amount of registering on our side can
        make it recognise `.apTAZ`. The filename is the only channel there is,
        and `multiworld.get_out_file_name_base` is the shape that channel
        parses:

            AP_<seed>_P1_Klubb  ->  ['AP', '<seed>', 'P1', 'Klubb']  ->  1
            P1_Klubb_<seed>     ->  ['P1', 'Klubb', '<seed>']        ->  the
                                    SEED, read as a player number, matching no
                                    slot, and dropped without an error

        **The player never sees this name.** `WebHostLib/downloads.py` builds
        its own on the way out --
        `f"P{player_id}_{player_name}_{suuid(room_id)}{ending}"` -- so what
        lands in their downloads folder is `P1_Klubb_<room>.apTAZ` regardless,
        which is the format that was asked for and is the host's doing rather
        than ours.

        The client derives the playable `.bin` from whatever the file is
        actually called, so both names work and the second double-click finds
        the first one's output either way.
        """
        base = self.multiworld.get_out_file_name_base(self.player)
        patch = TazContainer(
            path=os.path.join(output_directory, base + PATCH_SUFFIX),
            player=self.player,
            player_name=self.player_name,
            # NAMES IN, IDS OUT. `self.costumes` is what the logic and the
            # item pool use; the disc is indexed by costume id. Converted here
            # rather than in the client, so a patch file always holds ids and
            # the client never has to know the world's item names.
            costume_map={lv: _as_id(v) for lv, v in self.costumes.items()},
            seed_name=self.multiworld.seed_name,
        )
        patch.write()
