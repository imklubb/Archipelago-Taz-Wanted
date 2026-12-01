#!/usr/bin/env python3
"""
taz_client.py -- the Archipelago client for Taz Wanted (PS2).

Sits above taz_game, which owns the memory. This owns the connection, what has
been sent, what has been received, and what all of it means.

THE CLIENT IS THE SOURCE OF TRUTH

  Nothing here infers progress from the save file. What the player owns comes
  from the server's received-items list; what has been sent is recorded here.
  On connect -- or after a save state, or a reload, or a switch to a different
  file -- every granted item is applied again from scratch.

  That is what makes reloading safe. A save state from before an item arrived
  cannot lose it, and a save file that already shows a level complete cannot
  send a check that was never earned.

SENDING ONCE

  A location is sent when it first appears satisfied and never again. The
  record lives with the seed, so quitting and coming back does not resend
  everything the save file happens to show.

WHAT RUNS EACH TICK

  read the world, evaluate locations, send anything new, apply every granted
  item, run the sandwich spoof, watch for deaths, and keep the on-screen text
  in step with what the player still needs.
"""

import argparse
import json
import os
import sys
import time
from collections import deque

from . import _imports
from . import logic as D
from . import logic as O
from . import game as G
from . import health as H
from . import notify as N

# The layout and the text helpers live in game.py too. They need pine, which a
# generation server does not have, so every use is guarded.
T = G
S = G

TICK = 0.1
# Data that ships inside the world is read through _imports.data, which works
# whether the world is a folder or a .apworld zip. Paths built from __file__
# point inside the archive in the zip case, so open() fails and every file
# silently goes missing.
SPAWN_FILE = "taz_spawns.json"
CATCHER_FILE = "taz_catchers.json"

# The record of what has been sent belongs with the player's own files rather
# than inside the world. One per seed, in a folder of its own: they used to
# sit loose in the Archipelago root next to the launcher, and they accumulate.
#
# These are NOT logs. Each one holds which locations have been sent, which
# catchers are banked and the void-out count -- delete one and that seed
# re-derives from scratch, which re-sends checks and loses the void tally.
STATE_FILE = "taz_client_state.json"
LEGACY_STATE_DIR = "taz_wanted_states"

# Bumped when a FIELD in the state file has been written wrongly by a shipped
# build, so `load_state` knows to distrust that one field and keep the rest. A
# version is not a format marker here -- the format has only ever grown, and an
# older client reading a newer file simply ignores keys it does not know.
#
#   1 -> 2   `last_file` could hold the executable's shipped 0, latched off
#            the attract-mode demo as though the player had chosen file 1.
STATE_VERSION = 2


def _state_dir():
    """WHERE THE SEED FILES GO, and it has to be an ABSOLUTE path.

    THE BUG THIS EXISTS FOR, Caleb session 25, on the first tick after loading
    a save:

        FileNotFoundError: [Errno 2] No such file or directory:
        'taz_wanted_states\\taz_client_state_07665750354297437311_1.json'

    `STATE_DIR` was the bare string `"taz_wanted_states"`, which is a path
    relative to the CLIENT'S WORKING DIRECTORY -- and nothing has ever
    promised what that is. Launched from the Archipelago Launcher it is the
    install root and the folder appears where it was meant to; started by
    DOUBLE-CLICKING a `.apTAZ`, which is the whole point of session 24, the
    working directory is whatever the shell handed the association, and on
    Windows that is routinely a place the client may not create a folder in.
    `save_state` then did `makedirs(...)` inside a bare `except: pass`, so the
    refusal was swallowed and the `open()` two lines later raised instead --
    a message about a missing file when the real answer was a missing folder
    in a directory nobody chose.

    `Utils.user_path` is Archipelago's own answer to exactly this: the user
    data directory, absolute, and the same one `logs/` already goes to. In a
    source checkout it IS the install root, so nothing moves for anyone who
    was already working; in a frozen build it is the per-user folder, which is
    the case that was broken.

    The fallback is for `client.py main()` run headlessly with no Archipelago
    on the path -- resolved to an absolute path HERE, at import, rather than
    left relative to be resolved later against a working directory that may
    have changed in between.
    """
    try:
        import Utils
        return Utils.user_path(LEGACY_STATE_DIR)
    except Exception:                                       # noqa: BLE001
        return os.path.abspath(LEGACY_STATE_DIR)


STATE_DIR = _state_dir()

# Written by taz_pad.py once the shoulder-button address has been measured.
# Absent, the in-game hotkey is simply inactive and everything else works.
PAD_FILE = "taz_pad.json"

# Item name -> what it grants.
LEVEL_UNLOCK_OF = {f"{name} Unlock": lid for lid, name in D.LEVELS}
BOSS_UNLOCK_OF = {
    "Elephant Pong Unlock": 7, "Gladiatoons Unlock": 12,
    "Dodge City Unlock": 17, "Disco Volcano Unlock": 19,
    "The Hindenbird Unlock": 20,
}
BONUS_UNLOCK_OF = {f"{name} Bonus Game Unlock": lid for lid, name in D.LEVELS
                   if lid not in D.NO_BONUS}

SANDWICH_UNLOCK_OF = {f"{name} - Sandwich Unlock": lid
                      for lid, name in D.LEVELS}

WANTED_POSTER = "Wanted Poster"
HINDENBIRD_TICKET = "Hindenbird Ticket"

# Said in the game's own subtitle box when a level's sandwiches come unlocked
# while the player is standing in it.
#
# The game builds a level's collectables when the level loads, so there is no
# way to put them back into one that is already running -- and the client just
# spent that level's entry making sure they were not there. Telling the player
# to walk out and back in is not an apology for a limitation, it IS the
# instruction: the trip is what spawns them.
SANDWICH_UNLOCK_TEXT = ("You've unlocked sandwiches for this level! To make "
                        "them spawn, leave the level and come back!")

# Shown on a boss door that has been granted while its hub was already loaded.
# 38 characters -- Dodge City's vanilla line is the shortest slot at 42, and
# the table is packed, so anything longer eats the next entry.
BOSS_RELOAD_TEXT = "Reload the hub to challenge this boss!"
# THE HINDENBIRD'S VERSION OF THE SAME PROBLEM. Its arena door is decided when
# Tazland is built, so requirements met while the player is already standing
# in Tazland leave the door shut until they reload it. It is not in
# `BOSS_DOOR` and cannot be: that table is for doors with an advice line, and
# the Hindenbird has none -- its NAME slot is what the player reads in
# Tazland, which is where `hindenbird_goal_text` already puts the missing
# count. So the reload advice goes in the same slot.
HINDENBIRD_RELOAD_TEXT = "Reload Hub to face Tweety"
# Said once per seed, on the tick the requirements come true.
GO_MODE_TEXT = "YOU'RE IN GO MODE!"
TAZLAND_LEVEL = 18
HINDENBIRD_LEVEL = 20

TAZLAND = 18

# How long to distrust everything after the attract-mode demo stops. Generous
# on purpose: a check sent by the demo cannot be taken back.
DEMO_SETTLE = 10.0

EFFECT_ITEMS = {
    "Raised Bounty": "bounty", "Chili Pepper": "pepper",
    "Burp Can": "burp", "Invisibility": "invisibility",
    "Bubble Gum": "bubblegum",
    "Dynamite Trap": "dynamite", "Electrocute Trap": "electrocute",
    "Squash Trap": "squash", "Slippery Trap": "slippery",
    "Hiccup Trap": "hiccup", "No Spinning Trap": "no_spin",
    "Costume Strip Trap": "lose_costume",
}

# Messages starting with this are logged as errors, which the client GUI
# renders in red.
ERROR_PREFIX = "!!"

DIFFICULTY_WARNING = (
    "WARNING! You forgot to set your difficulty to the setting matching your "
    "yaml.\n  Please return to the title screen and start a new file with the "
    "proper difficulty in place.\n  Otherwise some of your checks may never "
    "send.")


def load_json(path, default=None):
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return default


class Client:
    def __init__(self, options, seed="local"):
        self.opt = O.normalise(options)
        self.seed = seed
        self.mode = self.opt["mode"]
        self.game = G.Game()

        cat = _imports.data(CATCHER_FILE) or {}
        self.catcher_table = cat
        self.locations = D.all_locations(catchers=cat,
                                         **O.location_args(self.opt))
        self.by_id = {l["id"]: l for l in self.locations}

        # THIS SEED'S COSTUME PAIRING, out of slot data. `normalise` keeps
        # keys it does not recognise, so `costume_map` arrives here intact --
        # the same route `starting_levels_granted` takes. JSON has no integer
        # keys, so it comes back as strings and is converted once, here.
        #
        # Falling back to the vanilla table matters: a 1.0.1 seed has no
        # costume_map at all, and the client must keep behaving exactly as it
        # did for those.
        raw_map = self.opt.get("costume_map") or {}
        self.level_costume = ({int(k): v for k, v in raw_map.items()}
                              if raw_map else dict(D.LEVEL_COSTUME_NAME))
        bad = D.costume_map_problems(
            self.level_costume, self.opt.get("random_costumes", "off"))
        if bad:
            # Do not run on a mapping we cannot make sense of -- a hand-edited
            # slot file is a real thing, and a wrong pairing silently locks the
            # wrong booths for the whole seed.
            N.log.warning("costume_map is not usable (%s); "
                          "falling back to the unshuffled pairing", "; ".join(bad))
            self.level_costume = dict(D.LEVEL_COSTUME_NAME)
        self.level_costume_id = {
            lid: D.COSTUME_ID_BY_NAME[nm]
            for lid, nm in self.level_costume.items()
            if nm in D.COSTUME_ID_BY_NAME}
        self.spawns = _imports.data(SPAWN_FILE) or {}

        # THIS SEED'S SANDWICH HITLIST, out of slot data by the same route the
        # costume map takes. Empty on every seed that is not a hitlist seed,
        # and on every seed rolled before 1.2.0.
        self.hitlist = list(self.opt.get("sandwich_hitlist") or [])
        self.decoys = list(self.opt.get("sandwich_decoys") or [])
        if (self.opt.get("sandwich_unlock") == "part_hitlist"
                and not self.hitlist):
            # A hitlist seed whose hitlist did not arrive. There is no honest
            # way to decide what to lock, and the two ways to be wrong are not
            # equal: locking wrongly hides content the player has earned and
            # can cost them checks, while unlocking wrongly costs them
            # nothing they cannot get back. So it fails OPEN, and says so.
            N.log.warning("this seed says Sandwich Part Hitlist but sent no "
                          "hitlist; leaving every level's sandwiches "
                          "unlocked rather than guessing")

        # What the server has given us, and what we have told it about.
        self.received = []              # item names, in order
        self.sent = set()               # location ids
        self.catcher_kills = set()      # (level, index)
        self.completed = set()          # level ids seen complete

        # location id -> (item name, receiving player), for the three checks
        # the game announces with its own message boxes. Filled by the client
        # from Archipelago's LocationScouts; empty until those come back, and
        # bonus_line falls back to wording that says nothing it cannot know.
        self.bonus_scouts = {}

        # Derived from `received`; rebuilt from scratch whenever it changes, so
        # a reload can never leave it half applied.
        self.levels = set()
        self.bosses = set()
        self.boss_needs_reload = set()  # granted, but its hub predates it
        # The Hindenbird's own version, which is a bool rather than a set
        # because there is one of it -- see HINDENBIRD_RELOAD_TEXT.
        self.hindenbird_needs_reload = False
        self._hb_departed = False       # left Tazland since it came true
        self._go_prev_lid = None
        self._goal_was_ready = None     # None = not yet observed this session
        self._go_mode_said = False
        self.bonus = set()
        self.costumes = set()
        self.sandwich_unlocks = set()   # levels, from "<Level> - Sandwich Unlock"
        self.parts_found = set()        # hitlist and decoy parts alike
        self.posters = 0
        self.tickets = 0
        # The level the sandwich message is currently about, whether this
        # visit to it began with the sandwiches taken away, and whether the
        # player has already been told. Reset together when the level changes.
        self._sandwich_lid = None
        self._sandwich_emptied = False
        self._sandwich_said = False

        self.effect_queue = deque()
        self.active_traps = {}
        self._effect_after = 0.0
        self.boss_loss_until = 0.0
        self._demo_until = 0.0
        self.last_death_kind = None
        self.last_death_skipped = None
        self.deaths_pending = 0
        self.void_seen = 0
        self._last_level = None
        self._warned_difficulty = False
        self._last_text = None
        self._seeded = False
        # message -> how many times update_text has hit it. See `_text_fault`.
        self._text_faults = {}

        self.load_state()

        # In-game notification text. The yaml sets the starting mode; a
        # hotkey change is remembered per seed and wins next time.
        mode = N.MODE_FROM_OPTION.get(
            str(self.opt.get('in_game_text', 'progressive')), N.PROGRESSION)
        if self._saved_text_mode in (N.OFF, N.PROGRESSION, N.ALL):
            mode = self._saved_text_mode
        self.notify = N.Notifier(mode)
        # A flight recorder. Read-only, and it must never be able to stop the
        # client: a diagnostic that takes the session down with it is worse
        # than no diagnostic.
        self.health = H.make(G.mem, self.state_path())
        N.configure_pad(PAD_FILE)

        self.rebuild()
        self.game.start_catchers(cat)
        self.game.load_exits()
        if not self.game.load_gates():
            self._gate_warning = ("no taz_gates.json found -- the pushback "
                                  "zones are inactive")
        else:
            self._gate_warning = None

    # ---------------------------------------------------------------- state

    def state_name(self):
        return f"{STATE_FILE.rsplit('.', 1)[0]}_{self.seed}.json"

    def state_path(self):
        return os.path.join(STATE_DIR, self.state_name())

    def legacy_state_paths(self):
        """Everywhere a seed's file may already be, oldest arrangement last.

        TWO of them now, because the folder moved as well as being created.
        Before the `_state_dir` fix these went to `taz_wanted_states/` under
        the WORKING DIRECTORY, and before the folder existed at all they sat
        loose beside it. Both were the Archipelago root for anyone launching
        from the Launcher, which is everyone who has played this so far, so
        both have to be looked at or their sent-lists are lost and every check
        in the seed is re-sent.
        """
        return [os.path.abspath(os.path.join(LEGACY_STATE_DIR,
                                             self.state_name())),
                os.path.abspath(self.state_name())]

    def migrate_state(self):
        """Move an old state file into the folder, once.

        Moved rather than copied, so there is exactly one file and no
        question later about which of two is authoritative. If the move
        fails -- a permission problem, a file in use -- the old path is
        returned and read in place, because losing a seed's sent-list to
        tidiness would be a bad trade.
        """
        new = self.state_path()
        if os.path.exists(new):
            return new
        old = next((p for p in self.legacy_state_paths()
                    if p != new and os.path.exists(p)), None)
        if old is None:
            return new
        try:
            os.makedirs(STATE_DIR, exist_ok=True)
            os.replace(old, new)
            return new
        except Exception:
            return old

    def load_state(self):
        d = load_json(self.migrate_state(), {})
        self.sent = set(d.get("sent", []))
        self.catcher_kills = {tuple(x) for x in d.get("catchers", [])}
        self.completed = set(d.get("completed", []))
        self.void_seen = d.get("void_seen", 0)
        # Once per SEED. A client restart is not a new go mode.
        self._go_mode_said = bool(d.get("go_mode_said", False))
        # The player's own hotkey changes outrank the yaml from then on.
        self._saved_text_mode = d.get("in_game_text")
        # Which save file this seed was last played on, so the prompt can
        # name it instead of asking for a file the player already chose.
        # Per-seed, because the state file is per-seed.
        #
        # DROPPED FROM ANY STATE FILE WRITTEN BEFORE THE PHANTOM WAS FIXED.
        # Builds before this one could latch the executable's shipped 0 as
        # "the player chose file 1" -- see `save_file_prompt` for the
        # measurement -- and a wrong answer here is asked of the player by
        # name on every visit to the title screen for the rest of the seed.
        # There is no way to tell a latched phantom from a real choice after
        # the fact, so every pre-`STATE_VERSION` file forgets this ONE field
        # and re-learns it the moment a file is actually loaded.
        #
        # Nothing else is touched, and that is the point of doing it per
        # field rather than by discarding the file: `sent` is the record of
        # which locations have gone to the server, and throwing it away would
        # re-send every check in the seed to fix a cosmetic prompt.
        if d.get("v", 1) >= STATE_VERSION:
            self.last_file = d.get("last_file")
        else:
            self.last_file = None
            if d.get("last_file") is not None:
                N.diag.debug("state file predates the phantom-file fix; "
                             "forgetting last_file=%r and keeping everything "
                             "else", d.get("last_file"))
        self._file_prompt = None
        # Deliberately not saved with the rest: "have we seen the menu this
        # session" and "has the game taken ownership of the file byte" are
        # both about this run of the client, not about this seed.
        self._menu_seen = False
        self._file_live = False
        # The card-operation count as of this client's first look -- set by
        # save_file_prompt, so only a load or save seen from here on counts.
        self._file_ops = None

    def save_state(self):
        # NOT SWALLOWED, and that is the second half of the `_state_dir` fix.
        # It used to be `except: pass`, which turned "the folder could not be
        # created" into "the file is not there" one line later -- a message
        # naming the wrong thing entirely, and the reason session 25 started
        # by looking for a missing file rather than a missing directory.
        # A failure here is fatal to the save either way; the only question is
        # whether it says what actually happened.
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(self.state_path(), "w", encoding="utf-8") as f:
            json.dump({"v": STATE_VERSION,
                       "sent": sorted(self.sent),
                       "catchers": sorted(self.catcher_kills),
                       "completed": sorted(self.completed),
                       "void_seen": self.void_seen,
                       "go_mode_said": self._go_mode_said,
                       "in_game_text": getattr(
                           getattr(self, "notify", None), "mode", None),
                       "last_file": getattr(self, "last_file", None),
                       }, f, indent=2)

    def rebuild(self):
        """Recompute everything owned from the received-items list.

        Deliberately from scratch rather than incrementally: an incremental
        update is only correct if every item was seen exactly once, which a
        reconnect cannot promise.
        """
        self.levels, self.bosses, self.bonus, self.costumes = \
            set(), set(), set(), set()
        self.sandwich_unlocks, self.parts_found = set(), set()
        self.posters = self.tickets = 0

        # Starting levels are precollected at generation, so the server never
        # sends them as items -- the client would otherwise believe the player
        # owns nothing and geofence them out of every door, including the
        # levels they are supposed to begin with.
        for name in self.opt.get("starting_levels_granted", []):
            if name in LEVEL_UNLOCK_OF:
                self.levels.add(LEVEL_UNLOCK_OF[name])

        for name in self.received:
            if name in LEVEL_UNLOCK_OF:
                self.levels.add(LEVEL_UNLOCK_OF[name])
            elif name in BOSS_UNLOCK_OF:
                self.bosses.add(BOSS_UNLOCK_OF[name])
            elif name in BONUS_UNLOCK_OF:
                self.bonus.add(BONUS_UNLOCK_OF[name])
            elif name in G.COSTUME_BY_NAME:
                self.costumes.add(G.COSTUME_BY_NAME[name])
            elif name in SANDWICH_UNLOCK_OF:
                self.sandwich_unlocks.add(SANDWICH_UNLOCK_OF[name])
            elif name in D.SANDWICH_PARTS:
                # Decoys are counted too. What a part IS depends on this
                # seed's hitlist, not on the name, and sandwich_locked is the
                # one place that decides -- so this only records arrival.
                self.parts_found.add(name)
            elif name == WANTED_POSTER:
                self.posters += 1
            elif name == HINDENBIRD_TICKET:
                self.tickets += 1

    def receive(self, names, replay=False, details=None):
        """Take the server's full item list and re-derive from it.

        `details` is the parallel (name, sender, flags) list, used only for
        the on-screen notifications. It is optional so a caller that does
        not have it still works.
        """
        first = len(self.received)
        new = names[first:]
        self.received = list(names)
        self.rebuild()
        # Filler and traps are moments, not possessions. A reconnect replays
        # the whole item list to rebuild what the player OWNS, and firing
        # every pepper and every trap again along the way is not that.
        if not replay:
            # Which poster this is counts from everything already received,
            # not from this batch, or a reconnect would restart at one.
            poster_n = sum(1 for x in names[:first] if x == WANTED_POSTER)
            for i, n in enumerate(new):
                if n in EFFECT_ITEMS:
                    self.effect_queue.append(EFFECT_ITEMS[n])
                # A reconnect replays the whole list to rebuild what the
                # player owns; announcing all of it again would bury them.
                d = None
                if details is not None and first + i < len(details):
                    d = details[first + i]
                sender = d[1] if d else None
                flags = d[2] if d else N.FLAG_PROGRESSION
                if n == WANTED_POSTER:
                    poster_n += 1
                    self.notify.push(N.poster_line(poster_n, sender),
                                     N.ALWAYS)
                else:
                    self.notify.push(
                        N.item_line(n, sender, own=not sender), flags)
        return new

    # ----------------------------------------------------------- sandwiches

    def hitlist_missing(self):
        """The parts on this seed's hitlist that have not arrived yet."""
        return [p for p in self.hitlist if p not in self.parts_found]

    def sandwich_levels_unlocked(self):
        """The levels whose sandwiches are there to be picked up.

        One rule per mode and nothing else in it, so that the answer to "why
        are there no sandwiches in here" is always one line long.
        """
        mode = self.opt.get("sandwich_unlock", "start_unlocked")
        if mode == "level_unlocks":
            return set(self.sandwich_unlocks)
        if mode == "part_hitlist" and self.hitlist:
            # All ten at once, or none of them. The list is the gate; there is
            # nothing level-shaped about which part opens what.
            return (set(D.LEVEL_ORDER) if not self.hitlist_missing()
                    else set())
        # start_unlocked, a pre-1.2.0 seed, or a hitlist seed that did not
        # send its hitlist -- all of which mean the game as it shipped.
        return set(D.LEVEL_ORDER)

    def sandwich_locked(self):
        """The levels whose sandwiches must not be allowed to exist."""
        return set(D.LEVEL_ORDER) - self.sandwich_levels_unlocked()

    # ---------------------------------------------------------------- goal

    def goal_remaining(self):
        o = self.opt
        posters = max(0, int(o.get("goal_posters", 0)) - self.posters) \
            if o["posters_in_goal"] else 0
        bosses = max(0, int(o.get("goal_bosses", 0)) - self.tickets) \
            if o["bosses_in_goal"] else 0
        unlock = o["unlock_in_goal"] and 20 not in self.bosses
        return posters, bosses, unlock

    def hindenbird_requirements_met(self):
        """Is the last fight open?

        Deliberately NOT goal_met(): that also asks whether Tweety has been
        beaten, which is the thing the open door is for.

        In Open the unlock is an item only when the player made it part of
        their goal. When they did not, no such item exists in the seed at all,
        so asking "has the unlock arrived" would keep the fight shut for the
        whole run. What the player chose is what opens it -- which is exactly
        what goal_remaining already works out.
        """
        p, b, u = self.goal_remaining()
        return p == 0 and b == 0 and not u

    def granted_bosses(self):
        """self.bosses, plus the Hindenbird once its requirements are met."""
        out = set(self.bosses)
        if self.mode == "open" and self.hindenbird_requirements_met():
            out.add(20)
        return out

    def goal_ready(self):
        """The requirements that OPEN the Hindenbird are met.

        NOT `goal_met`, which is Tweety BEATEN -- the run being over. This is
        the run being winnable, and the two are several minutes apart. Two
        things hang off this one and both were wrong before it existed: the
        GO MODE announcement, and whether Tazland's arena door was built
        before or after the player qualified.
        """
        p, b, u = self.goal_remaining()
        return p == 0 and b == 0 and not u

    def goal_met(self):
        """The run is won when Tweety is beaten.

        The requirements are what OPENS the fight; beating it is what wins.
        Checking only the requirements marked the run complete the moment a
        player qualified, which is not what the goal says and would end their
        seed without the final boss.
        """
        p, b, u = self.goal_remaining()
        if not (p == 0 and b == 0 and not u):
            return False
        return self.game.hindenbird_beaten()

    def linear_open_levels(self):
        """Which levels Linear allows, from the poster gates.

        The geofences need this as well as the access fields: Tazland is
        natively open and guarded only by its bridge, so without it the bridge
        blocks forever in Linear.
        """
        open_bosses = self.linear_open_bosses()
        out = {4, 5, 6}
        if 7 in open_bosses:
            out |= {9, 10, 11}
        if 12 in open_bosses:
            out |= {14, 15, 16}
        if 17 in open_bosses:
            out.add(18)
        return out

    def linear_open_bosses(self):
        """Which bosses the poster count has unlocked, in Linear.

        RECEIVED Wanted Posters, not the ones broken in game. They are two
        completely different numbers and this used to ask for the wrong one.

        The generator requires the items -- entrance_rules and goal_rule in
        Linear are `_has(s, "Wanted Poster", n)`, and a Linear pool carries
        one poster per gate as PROGRESSION. Opening the boss on posters the
        player smashed themselves instead means the seed's own logic describes
        a game nobody is playing: the gates come open on their own, and the
        items that were supposed to open them do nothing.

        Breaking a poster is still what SENDS the check. It is just not what
        opens the door.
        """
        o = self.opt
        have = self.posters
        out = set()
        # The Hindenbird shares Disco Volcano's gate: one leads straight into
        # the other, so a separate number would be meaningless.
        for boss, key in ((7, "gate_elephant_pong"), (12, "gate_gladiatoons"),
                          (17, "gate_dodge_city"), (19, "gate_disco_volcano"),
                          (20, "gate_disco_volcano")):
            if have >= int(o.get(key, 0)):
                out.add(boss)
        return out

    # ---------------------------------------------------------------- text

    def _text_fault(self, where, exc, out):
        """Say a text failure ONCE, and count the rest.

        THE FLOOD, session 25. Caleb connected before the Choose Language
        screen -- which is now what the client tells every player to do -- and
        his window filled with the same line ten times a second:

            boss door text failed: RuntimeError('string 1263 points at
            0x00000000, which is neither the shipping 0x006BAF40 nor our
            scratch')

        `update_text` runs on every tick and every one of its six blocks
        appended on failure, so any fault that lasts longer than a tick was
        never one message -- it was a message per tick for as long as the
        condition held. The cause of that particular one is fixed in
        `game.boss_door_text`, but the SHAPE is the bug: a repeating fault
        must not be able to bury the log it is trying to appear in.

        Once in the window, then silence. The count is kept and written to the
        diary at 1, 10, 100, 1000 -- which is the difference between a blip on
        one tick and something wrong for the whole session, and is exactly the
        question a single line cannot answer. Not rate-limited by time: a
        fault that comes and goes is the same fault, and saying it again every
        thirty seconds is a slower flood rather than not one.
        """
        line = f"{where} failed: {exc!r}"
        n = self._text_faults[line] = self._text_faults.get(line, 0) + 1
        if n == 1:
            out.append(line)
        if n in (1, 10, 100, 1000) or n % 10000 == 0:
            N.diag.debug("%s   [seen %d time(s)]", line, n)

    def update_text(self):
        """Text lives outside the save region, so it is safe on the title
        screen -- which is the only place some of it is seen.

        Errors are reported rather than swallowed. A blanket except here meant
        a wrong offset or a missing name looked identical to the text simply
        not needing an update, which is how three separate text problems went
        unnoticed at once.

        Reported through `_text_fault`, which says each distinct one once --
        see there for what happened when they were appended raw.
        """
        if S is None or not self.game.alive():
            return []
        out = []
        lid = self.game.level_id()

        # Locked names.
        #
        # Open: every slot, since the levels and bosses are all items. The
        # Hindenbird is excluded because its slot carries the goal summary.
        #
        # Linear: the levels label themselves, but the bosses are gated on a
        # poster count the game knows nothing about, so those still need it.
        try:
            if self.mode == "open":
                for slot_id, slot in S.LEVEL_NAMES.items():
                    if slot_id == 20:
                        continue
                    addr, original = slot[0], slot[1]
                    granted = (slot_id in self.levels
                               or slot_id in self.bosses)
                    want = original if granted else S.LOCKED_TEXT
                    if S.read_w(addr) != want:
                        S.write_w(addr, want, len(original))
            else:
                open_bosses = self.linear_open_bosses()
                for boss_id in (7, 12, 17, 19, 20):
                    slot = S.LEVEL_NAMES.get(boss_id)
                    if not slot:
                        continue
                    addr, original = slot[0], slot[1]
                    want = (original if boss_id in open_bosses
                            else S.LOCKED_TEXT)
                    if S.read_w(addr) != want:
                        S.write_w(addr, want, len(original))
        except Exception as e:
            self._text_fault("level name text", e, out)

        # The Hindenbird's goal line renders correctly only in Tazland, and it
        # overruns into strings other screens use, so it goes on there and
        # comes back off everywhere else.
        try:
            # THREE STATES, and it used to have two. Not qualified yet ->
            # what is still missing. Qualified but standing in the Tazland
            # that was built before it -> the door is shut and reloading is
            # the only thing that opens it. Otherwise -> the game's own name,
            # which is the right answer once the fight is actually available.
            if self.mode == "open" and lid == TAZLAND_LEVEL:
                if not self.goal_ready():
                    p, b, u = self.goal_remaining()
                    S.set_hindenbird_text(S.hindenbird_goal_text(p, b, u))
                elif self.hindenbird_needs_reload:
                    S.set_hindenbird_text(HINDENBIRD_RELOAD_TEXT)
                elif S.hb_backup_taken():
                    S.restore_hindenbird()
            elif S.hb_backup_taken():
                S.restore_hindenbird()
        except Exception as e:
            self._text_fault("Hindenbird text", e, out)

        # The game's own three message boxes -- 100 sandwiches, the
        # destruction bonus, the Golden Sam Statue. Each fires when the player
        # completes something that is now an AP check, so each was announcing
        # a bonus game or a bounty the seed may have replaced with somebody
        # else's item. The sandwich one was the worst of the three: it appears
        # whether or not a portal was ever granted.
        #
        # Written on entering a level rather than when the check fires. The
        # renderer resolves a subtitle's id once, at raise time, so by the
        # moment the check goes off the box is already up saying the old words.
        try:
            if lid != getattr(self, "_bonus_text_level", None):
                self._bonus_text_level = lid
                for kind in N.BONUS_MSG:
                    N.set_bonus_text(
                        kind, N.bonus_line(kind, self.bonus_scout(lid, kind)))
        except Exception as e:
            self._text_fault("bonus message text", e, out)

        # The advice on each boss door. Only rewritten while the player is in
        # that boss's hub -- the same rule as the Hindenbird's goal line, and
        # for the same reason: the text is only visible there, and leaving it
        # changed elsewhere disturbs screens that share the region.
        # The advice on each boss door.
        #
        # Both modes go through the same path now. A door has FIVE lines and
        # the game picks between them by which level the player was in last
        # (see BOSS_DOOR in game.py), so all five are set together -- writing
        # one of them, which is what this did, put the text somewhere the
        # player almost never saw. That is why Linear never showed a poster
        # count, and why Open only worked once its levels were finished.
        #
        # Re-asserted every tick against what is actually in the table, not
        # against what we last wanted. The old guard compared the message to
        # the previous message, so anything the game did afterwards stood.
        try:
            out += self._watch_go_mode(lid)
            self._track_hub_reload(lid)
            for boss_id, door in S.BOSS_DOOR.items():
                want = (self._door_message(boss_id)
                        if door["hub"] == lid else None)
                out += self.game.boss_door_text(boss_id, want)
        except Exception as e:
            self._text_fault("boss door text", e, out)

        # The title screen: "Start Game" becomes "Start AP", and the blurb
        # underneath becomes the version banner. Each entry carries its own
        # capacity, so they are written the same way rather than one by hand --
        # writing only the version is why "Start AP" never appeared.
        try:
            for slot, (addr, original, new, cap) in S.MENU_TEXT.items():
                if S.read_w(addr) != new:
                    S.write_w(addr, new, cap)
        except Exception as e:
            self._text_fault("menu text", e, out)

        return out

    def _watch_go_mode(self, lid):
        """Notice the moment the Hindenbird's requirements come true.

        TWO THINGS HANG OFF ONE TRANSITION, so it is decided in one place:
        the GO MODE announcement, and whether Tazland's arena door was built
        before the player qualified -- in which case it is shut and reloading
        the hub is the only thing that opens it.

        Cleared the same way `_track_hub_reload` clears a boss: by standing in
        the arena, which proves the door opened, or by leaving Tazland and
        coming back, which is a rebuild. The arrival that STARTED it does not
        count -- the requirements came true while the player was already
        inside, so the Tazland they are standing in is the one built before
        it.

        Returns lines for the client window.
        """
        out = []
        prev, self._go_prev_lid = self._go_prev_lid, lid
        if prev is None:
            prev = lid
        ready = self.goal_ready()

        if prev != lid and self.hindenbird_needs_reload:
            if lid == HINDENBIRD_LEVEL:
                self.hindenbird_needs_reload = False    # the door plainly
                self._hb_departed = False               # opened
            elif prev == TAZLAND_LEVEL:
                self._hb_departed = True
            elif lid == TAZLAND_LEVEL and self._hb_departed:
                self.hindenbird_needs_reload = False
                self._hb_departed = False

        # FIRST OBSERVATION IS NOT A TRANSITION. Connecting to a seed that is
        # already in go mode must not announce it again, and must not decide
        # the door was built too early -- nothing was observed happening.
        if self._goal_was_ready is None:
            self._goal_was_ready = ready
            return out
        if ready and not self._goal_was_ready:
            if lid == TAZLAND_LEVEL:
                # Flagged, and NOT said in the client window. The Hindenbird's
                # own name slot says "Reload Hub to face Tweety" a few feet
                # from the door, which is where the player is looking; a
                # second copy in the client is the same fact twice.
                self.hindenbird_needs_reload = True
                self._hb_departed = False
            if not self._go_mode_said:
                self._go_mode_said = True
                self.notify.push(GO_MODE_TEXT, N.ALWAYS)
                out.append(GO_MODE_TEXT)
        self._goal_was_ready = ready
        return out

    def _track_hub_reload(self, lid):
        """Notice a boss unlock that arrived while its hub was already built.

        The door is decided when the hub is constructed, so an unlock landing
        afterwards does not open it. Walking out to one of that hub's own
        levels and back does not rebuild it either -- which is the case that
        caught this: the unlock arrived in the Samsonian Museum, the door was
        still shut on the way out, and the line above it had already gone back
        to the vanilla advice.

        Cleared by entering the arena, which proves the door opened, or by
        any real rebuild of the hub. A rebuild is an arrival that FOLLOWS a
        departure taken after the unlock landed -- walking back into a level
        and out again is enough, and is how a player fixes it in practice.
        The arrival that started this does not count: the unlock landed while
        the player was already inside the Museum, so the hub they walked out
        into was the one they left behind before it.
        """
        departed = getattr(self, "_boss_departed", None)
        if departed is None:
            departed = self._boss_departed = set()

        prev = getattr(self, "_prev_lid", lid)
        self._prev_lid = lid

        # Bosses already flagged, handled BEFORE anything new is flagged. A
        # departure only counts if it was taken after the unlock landed, and
        # one taken in the same tick the unlock arrives was not -- the player
        # was already on their way out when it came in.
        if prev != lid:
            for boss_id in list(self.boss_needs_reload):
                hub = S.BOSS_HINT_HUB.get(boss_id)
                if hub is None:
                    continue
                if lid == boss_id:
                    # Standing in the arena: the door plainly opened.
                    self.boss_needs_reload.discard(boss_id)
                    departed.discard(boss_id)
                elif prev == hub and lid != hub:
                    # Left the hub after the unlock, so whatever gets built
                    # when the player returns is built from the current flags.
                    departed.add(boss_id)
                elif lid == hub and boss_id in departed:
                    self.boss_needs_reload.discard(boss_id)
                    departed.discard(boss_id)

        seen = getattr(self, "_bosses_seen", None)
        if seen is None:
            seen = set(self.bosses)
        for boss_id in self.bosses - seen:
            hub = S.BOSS_HINT_HUB.get(boss_id)
            if hub is None:
                continue
            if lid == hub or lid in D.HUB_LEVELS.get(hub, ()):
                self.boss_needs_reload.add(boss_id)
                departed.discard(boss_id)
        self._bosses_seen = set(self.bosses)

    def _door_message(self, boss_id):
        """What this boss's door should say, or None to leave the game's own.

        None matters as much as the text does: once the player can actually
        fight the boss, the game's own line is better advice than anything
        here -- it tells them to jump in the snowblower.
        """
        hub = S.BOSS_DOOR[boss_id]["hub"]
        if self.mode == "linear":
            # Linear has no unlock items; the poster gates are the lock, so
            # the only thing worth saying is how many are still missing.
            gate = self._gate_for(hub)
            if gate is None:
                return None
            # Received, exactly as linear_open_bosses counts it. The number on
            # the door has to be the number the door is actually waiting for,
            # or it tells the player to go and do the wrong thing.
            left = max(0, gate - self.posters)
            if left:
                return S.gate_message("linear", left, "hub_boss")
        elif boss_id not in self.bosses:
            return S.BOSS_HINT[boss_id]["locked"]
        # Granted, or the gate is met -- but if this hub was built before that
        # happened, the door in it is still shut, and telling the player to
        # jump in the cement mixer is advice that cannot work.
        if boss_id in self.boss_needs_reload:
            return BOSS_RELOAD_TEXT
        return None

    def _gate_for(self, lid):
        return {3: int(self.opt.get("gate_elephant_pong", 0)),
                8: int(self.opt.get("gate_gladiatoons", 0)),
                13: int(self.opt.get("gate_dodge_city", 0)),
                18: int(self.opt.get("gate_disco_volcano", 0))}.get(lid)

    # ---------------------------------------------------------------- deaths

    def boss_loss_tick(self):
        """Losing a boss fight, if the player asked for it to count.

        The master switch is checked here as well as the source toggle. It was
        not, which would have sent boss losses to a multiworld with DeathLink
        turned off entirely -- and the option text promises otherwise.
        """
        o = self.opt
        if not o.get("death_link") or not o.get("death_link_boss_losses"):
            return False
        return self.game.boss_lost()

    def on_death(self, kind):
        """Should this death be sent?

        Void deaths have an amnesty, so a player who falls a lot is not
        constantly killing the rest of the multiworld.
        """
        o = self.opt
        if not o["death_link"]:
            # NOT a skip reason, deliberately. The reasons below are worth
            # printing because the player asked for DeathLink and is owed an
            # explanation when a death does not go out. This one is not: they
            # turned it off, and being told so on every single death is the
            # client talking about a feature that is not in use.
            self.last_death_skipped = None
            return False
        # Three independent toggles now, rather than one three-way choice --
        # boss losses do not fit on the captures/voids axis at all.
        if kind == "captures" and not o.get("death_link_captures", True):
            self.last_death_skipped = "captures are not a source"
            return False
        # Drowning and falling are one thing to the yaml; only the message
        # tells them apart.
        if kind in ("void_out", "drown"):
            if not o.get("death_link_void_outs", True):
                self.last_death_skipped = "void outs are not a source"
                return False
            self.void_seen += 1
            need = int(o.get("void_out_amnesty", 1))
            if self.void_seen < need:
                self.last_death_skipped = (
                    f"amnesty: {self.void_seen} of {need} void deaths")
                self.save_state()
                return False
            self.void_seen = 0
        self.save_state()
        return True

    def can_apply_death(self):
        """Is this a moment an incoming DeathLink can be acted on?

        Not while Taz is the mouse or the ball. Those are Taz: Haunted's own
        transformations, and teleporting one of them to the level start lands
        a shape that has no business being there -- the ball cannot use a door
        and cannot be spun out by the player, so it is a soft lock rather than
        a death. The link is HELD, not dropped: the moment he is himself again
        it is applied.
        """
        return self.game.taz_state() not in G.TRANSFORM_STATES

    def apply_death(self):
        """An incoming DeathLink.

        Back to the start of the level -- or, in a boss arena, losing the
        fight, because there is no level start to go back to.
        """
        g = self.game
        if g.is_boss():
            until = g.start_boss_loss()
            if until:
                self.boss_loss_until = until
                return True
            return False
        lid = g.level_id()
        rec = self.spawns.get(str(lid))
        if rec:
            return g.teleport_to(rec["pos"])
        return False

    # ---------------------------------------------------------------- tick

    def save_file_prompt(self, g):
        """Tell the player what they have to do before anything happens.

        Said once per change, never once per tick -- this runs on the title
        screen, which is exactly where a player sits reading the log.

        The first time on a seed there is nothing to name, so it asks for a
        file. After that the chosen file is remembered per seed, and the
        prompt names it -- loading a DIFFERENT file would hand this seed's
        items to a save that has never seen them.
        """
        picked = g.file_selected()
        # THE PHANTOM FILE 1. Caleb, session 25, on his first real playthrough:
        # "It wrongly told me to load file 1 to continue even though this was
        # my first playthrough and I've never used file 1."
        #
        # MEASURED, and it is not a race or a bad read. `CURRENT_FILE`
        # (0x003FF2F0) lives in the executable's INITIALISED .data, and
        # SLUS_202.36 SHIPS A ZERO THERE. The game writes -1 for "no file
        # chosen" only once it gets round to it, so from the instant the ELF
        # is loaded until then the byte reads a well-formed 0 -- which is
        # exactly what the player choosing file 1 also reads. There is no way
        # to tell them apart by looking at the byte.
        #
        # `in_world()` was supposed to be the guard and is not enough: the
        # ATTRACT-MODE DEMO plays real levels by itself, with no file loaded
        # and that shipped 0 still sitting there. Sit on the front end long
        # enough -- which the connect-first rule now asks every player to do
        # -- and the demo starts, `in_world()` goes true, and a file nobody
        # picked is latched and WRITTEN TO THE SEED'S STATE FILE. From then on
        # the client names it on every visit to the title screen, for the rest
        # of the seed. That is what Caleb saw.
        #
        # Two conditions now, and each covers a case the other does not:
        #
        #   ready()      is in_world() AND NOT demo_running(). The demo is the
        #                mechanism above, and the game already knows about it.
        #   _file_live   have we ever seen this byte hold something the ELF
        #                does not ship? Anything but 0 -- the -1 the game
        #                writes at the file screen, or a 1 or a 2 -- proves
        #                the game has taken ownership of it. Until then a 0 is
        #                the executable's, not the player's.
        #
        # `_file_live` is the exact statement of the measurement, so it holds
        # for any path to a level that the demo check does not cover. The cost
        # is that a client attached mid-level to file 1, having never seen the
        # front end, declines to remember it -- and says "Select Save File to
        # Begin" rather than naming a file. That is the honest answer: the
        # client genuinely cannot tell, and naming the wrong file confidently
        # is the failure being fixed.
        #
        # AND A THIRD, 1.2.1. Caleb, relaunching a seed he had just started on
        # File 2: "Select Save File" the first time, correctly -- then "Load
        # File 3 to Continue" on the second launch. The state file said File 2
        # again by the time anyone looked, because loading File 2 re-latched
        # it. So somewhere between boot and the menu, the byte read 2 while
        # ready() was true, and that was written down as the player's choice.
        # The byte is only ever the slot of the last menu entry the game acted
        # on, and nothing guarantees it belongs to the player until they have
        # actually loaded something.
        #
        # Which is the whole fix: a file is only REMEMBERED once a memory card
        # operation has finished since this client started. Choosing a file on
        # the Load screen reads the card; a new file is written to it. The
        # demo, the boot, a stale byte from a previous file, a savestate --
        # none of them touch the card, so none of them can be latched. What
        # does not change is the part that only stops the prompt: standing in
        # a file still silences it, latched or not.
        if picked != 0:
            self._file_live = True
        ops = g.card_ops()
        if getattr(self, "_file_ops", None) is None:
            self._file_ops = ops        # the baseline: nothing before now
        if picked is not None and g.ready() and getattr(
                self, "_file_live", False):
            self._file_prompt = None
            self._menu_seen = False
            if ops > self._file_ops:
                self._file_ops = ops
                if picked != getattr(self, "last_file", None):
                    self.last_file = picked
                    self.save_state()
            return []

        # Not before the menu is on screen. The same connect instructions put
        # the player on the Choose Language screen, so this used to be the
        # first thing said in the session -- told to pick a save file several
        # screens before there are any save files to pick from, and then not
        # told again once there were, because the prompt is said once per
        # change and nothing had changed.
        #
        # Nothing is remembered while waiting: _file_prompt stays as it was,
        # so the message is still pending and fires on the tick the menu
        # appears.
        if not g.at_main_menu():
            return []
        if not getattr(self, "_menu_seen", False):
            self._menu_seen = True
            N.diag.debug("front end reached -- save file prompt now allowed")

        last = getattr(self, "last_file", None)
        want = ("Select Save File to Begin" if last is None else
                f"Load File {last + g.FILE_DISPLAY_BASE} to Continue")
        if want == getattr(self, "_file_prompt", None):
            return []
        self._file_prompt = want
        return [want]

    def tick(self):
        """One pass. Split by what is safe where.

        Two different kinds of work happen here, and conflating them was a
        mistake: the title screen has no save file, so anything that writes to
        the save region has to wait, but the text on screen and the difficulty
        check are exactly the things a player needs BEFORE they start a file.
        Returning early when no file is loaded skipped both.
        """
        out = []
        g = self.game
        if not g.alive():
            return out

        # Polled HERE, before anything can return early, so no card operation
        # goes unseen: the demo checks below return for up to DEMO_SETTLE
        # seconds, and a player who presses Start on the demo can be on the
        # Load screen well inside that. save_file_prompt counts these.
        card_busy = g.card_busy()

        # FIRST, before the demo checks and before the save-file gate.
        #
        # The bonus gate decides whether a police box is CONSTRUCTED, and it
        # decides it once, while the map is being built. So it has to be
        # patched before the first map load of the session -- not after.
        #
        # It used to sit below the in_world() gate, which meant it could not
        # run until a level was already loaded. Boot the game, pick a file,
        # walk into Yosemite Zoo: the hub was built by the SHIPPING gate,
        # which answers from the sandwich count, so every level sitting at
        # 100 sandwiches got a police box regardless of what the server had
        # granted. The patch then landed a tick later and could not un-build
        # them. The ten-second DEMO_SETTLE window made it worse, because it
        # covers exactly the moment a player picks a file.
        #
        # Safe this early: it writes seven words of game code and nine bytes
        # of scratch at 0x01F00A00. It never touches the save region, which
        # is the only thing the title screen cannot tolerate.
        out += g.bonus_gate_tick(self.bonus)

        # Vitals, before anything can return early -- a freeze or a stuck
        # slow-motion does not wait for a save file to be loaded.
        if self.health is not None:
            try:
                out += self.health.tick()
            except Exception as exc:
                N.diag.debug("health: %s", exc)

        # The attract-mode demo plays real levels by itself, and the save
        # data it leaves behind is still there for a moment after it ends --
        # which is how returning to the title screen sent every Zooney Tunes
        # check at once.
        #
        # So it is not enough to skip while the demo runs; nothing is trusted
        # for a while after it stops either.
        if g.demo_running():
            self._demo_until = time.time() + DEMO_SETTLE
            return out
        if time.time() < getattr(self, "_demo_until", 0.0):
            return out

        lid = g.level_id()
        if lid != self._last_level:
            self._last_level = lid
            if self._gate_warning:
                out.append(self._gate_warning)
                self._gate_warning = None
            # On the title screen and again on every level change, so a
            # mismatch is noticed before it costs the player any checks.
            out += self.check_difficulty()
            self._seeded = False

        # --- safe anywhere, including the title screen --------------------
        out += self.update_text()

        # In-game notifications. They wait until the player actually has
        # control -- GAME_STATE 1 with a file loaded, the attract demo
        # already handled above -- so nothing lands on a loading screen,
        # a cutscene or the pause menu; the queue just holds.
        #
        # Wrapped because this is cosmetic: a notification that goes wrong
        # must never stop checks being sent.
        try:
            was = self.notify.mode
            self.notify.tick(
                g.game_state() == T.STATE_ACTIVE and g.in_world())
            if self.notify.mode != was:
                self.save_state()
        except Exception as exc:
            # Cosmetic: it must never interrupt checks, and it must never
            # talk to the player -- the box on screen is the whole point.
            N.diag.debug("in-game text: %s", exc)

        # --- hands off while the memory card is in use --------------------
        #
        # Everything below here writes the save region, and a write that lands
        # while the game is saving goes onto the card outside its checksum --
        # the file then refuses to load. See SaveWatch in game.py. So the whole
        # pass waits; every write below is re-derived on the next tick, so
        # skipping one loses nothing.
        #
        # Below the bonus gate and the text on purpose: those write game code
        # and string tables, never the save region, and the gate in particular
        # has to be in before the first hub is built -- which is right after a
        # file LOADS, the other time this holds.
        if card_busy:
            return out

        # --- everything below needs a loaded save file --------------------
        #
        # Two conditions, and they are not the same thing. in_world() only
        # says a real level is loaded. file_selected() says the player has
        # actually chosen a file -- which used to be unaskable, because a
        # u32 read of the signed -1 the title screen holds came back as 255
        # and was reported as file 0.
        #
        # Nothing is handed over until both are true. An item written into
        # the save region before a file exists is written into somebody's
        # file 0.
        out += self.save_file_prompt(g)
        if g.file_selected() is None or not g.in_world():
            return out

        g.refresh_save_file()

        # Read before anything writes to the completion flags: they double as
        # the boss gate in Open, so enforce_access clears the ones the player
        # has not earned and the check would never see them.
        self.completed |= g.read_completions()

        # Outside the once-per-file seeding, because true_sandwiches needs it
        # on every session and not only the one that did the seeding.
        g.starting_sandwiches = int(self.opt.get("starting_sandwiches", 0))
        if not self._seeded:
            g.seed_sandwiches(int(self.opt.get("starting_sandwiches", 0)))
            self._seeded = True

        # Every granted item, applied fresh. Cheap, and it means a reload or a
        # save state cannot leave the world half configured.
        if self.mode == "open":
            g.enforce_access(self.levels, self.granted_bosses(), "open")
        else:
            open_bosses = self.linear_open_bosses()
            g.enforce_access(open_bosses, open_bosses, "linear")
            g.enforce_linear_gate(open_bosses)
        g.enforce_costumes(self.costumes, self.level_costume_id)

        # Disco Volcano runs straight into The Hindenbird, so its exit is
        # pointed back at the hub while the Hindenbird is locked.
        if self.mode == "open":
            g.enforce_flow(self.hindenbird_requirements_met())

        if self.boss_loss_until:
            if time.time() < self.boss_loss_until:
                g.hold_boss_loss()
            else:
                self.boss_loss_until = 0.0
        self._demo_until = 0.0
        self.last_death_kind = None
        self.last_death_skipped = None
        # Doors that cannot be locked through the access field are held by
        # position instead.
        # Geofences are an Open-mode mechanism and must not run in Linear.
        #
        # They exist because some doors cannot be locked through the access
        # field: Zooney Tunes has to stay marked as a hub or hub 1's other two
        # doors do not render at all, and Tazland is natively open. Standing in
        # front of one and being pushed away is the workaround.
        #
        # Linear has no such problem -- the game locks its own doors -- so
        # running them there just walls the player out of levels they are
        # entitled to.
        if self.mode == "open":
            out += g.enforce_gates(self.levels, self.granted_bosses(),
                                   self.spawns)
            # Tazland's completion flag is only set by entering Disco Volcano,
            # and Open mode blocks that door -- so the check would be
            # unreachable. Walking into it with all seven posters destroyed is
            # the same accomplishment, so it counts.
            #
            # Linear needs none of this: the door is not blocked there, so the
            # player walks in and the game sets the flag itself.
            if (g.touched_disco_volcano and TAZLAND not in self.completed
                    and g.posters_done(TAZLAND)):
                self.completed.add(TAZLAND)
                self.save_state()

        # Catchers are identified by where they stand, not by a saved flag, so
        # they have to be watched while playing rather than read afterwards.
        # The banked set goes in so keepers already checked can be despawned.
        for kill in g.catcher_tick(self.catcher_kills):
            if kill in self.catcher_kills:
                # Correct, and the last place a takedown could vanish without
                # a word: this check has already been sent, so there is
                # nothing to send. Worth saying anyway, because from the
                # player's side "I beat it and nothing happened" looks
                # identical whether the reason is this or a bug -- and a
                # banked catcher is normally despawned before they can even
                # reach it, so getting here at all is mildly odd.
                said = (f"{D.LEVEL_NAME.get(kill[0], kill[0])} catcher "
                        f"{kill[1] + 1} was already checked -- nothing to "
                        f"send. (It should have been despawned; if you are "
                        f"still fighting it, say so.)")
                if said != getattr(self, "_already_said", None):
                    self._already_said = said
                    out.append(said)
                continue
            refused = self.catcher_refused(kill[0])
            if refused:
                # THE LOG, NOT THE CLIENT, and in red least of all. This is
                # the rules working: the level's costume has not arrived, so
                # the fight was never winnable and there is no check to send.
                # Saying so in the client reads as a fault -- something went
                # wrong, a check was lost -- when nothing did, and it says it
                # every time the player walks past that keeper.
                #
                # The map already shows the pin out of logic and the Booth
                # Costumes row already shows which costume is missing, so the
                # player has two better answers than this one. It stays in
                # logs/ for the case where a check really is missing and
                # somebody needs to know why.
                N.diag.debug("catcher: %s not sent -- %s",
                             D.CATCHER_LEVEL_NAME.get(kill[0], kill[0]),
                             refused)
                # The judge banks an index the moment it fires, so without
                # this it goes on believing that catcher is done and beating
                # it again -- after the costume finally arrives -- produces
                # nothing at all, for the rest of the session.
                g.uncredit_catcher(*kill)
                continue
            self.catcher_kills.add(kill)
            self.save_state()

        # THE LOG, NOT THE CLIENT. Both of these are diagnostics: they say
        # why the judge did not credit something, and every one of them is a
        # sentence about the client's own reasoning rather than about the
        # game. That was worth putting in front of the player while catchers
        # were unreliable and a missing check needed explaining. They are
        # reliable now, so it is noise -- and one of these lines, repeating
        # once a minute, is what prompted moving them.
        #
        # Nothing is lost. `logs/` keeps them, timestamped, and they read
        # better there anyway: several in a row with the trace between them
        # tells you far more than one a minute in a chat window.
        #
        # If a catcher genuinely stops sending, these are the first thing to
        # read. The rate limit is gone with the move -- a log can take it.
        for lid, idx, why in g.catcher_lost:
            if (lid, idx) in self.catcher_kills:
                continue
            N.log.warning("catcher: a takedown in %s was not counted: %s",
                          D.CATCHER_LEVEL_NAME.get(lid, lid), why)
        for lid, said in g.catcher_blind:
            N.log.warning("catcher: in %s, %s",
                          D.CATCHER_LEVEL_NAME.get(lid, lid), said)
        if g.catcher_why:
            N.diag.debug("catcher: %s", " | ".join(g.catcher_why))
        # The bonus game portals, decided from the granted list instead of
        # from a sandwich count -- see the comment above BONUS_GATE in
        # game.py. This runs FIRST so the table is current before anything
        # else can trigger a load, and it never raises: a gate that will not
        # patch leaves the game exactly as it shipped, and the sandwich spoof
        # below still makes the portals appear.
        # Zooney Tunes and Looningdale's show a prompt book on Standard that
        # no other difficulty shows. Held off, so Standard reads the same as
        # the rest -- one word, and the game's own switch for it.
        out += g.prompt_gate_set(bool(self.opt.get("hide_standard_hints",
                                                   True)))
        g.sandwich_tick(self.bonus)
        # AFTER the spoof, always. Both write the same field and they want
        # different numbers in it: the spoof is arranging for a hub to build
        # portals, the lock is arranging for a level to empty itself. The lock
        # touches only levels this seed has not unlocked, and for those the
        # spoof has nothing to be right about -- so the last write wins and it
        # should be this one.
        locked = self.sandwich_locked()
        # Read by Game.satisfied, which is what stops a despawn ever being
        # mistaken for a hundred collected sandwiches. Assigned every tick
        # rather than when it changes, so a resync cannot leave it stale.
        g.sandwich_locked = locked
        out += g.sandwich_lock_tick(locked)
        self._sandwich_message(g, locked)
        # Holds the slow motion off a bounty banner the client raised. Does
        # nothing at all unless one is up, and never touches the game's own.
        g.bounty_tick()
        # The completion flags need the same protection, and for the same
        # reason: the client writes them, so the field is not evidence.
        g.completion_tick()

        # Filler and traps. One at a time: they share the powerup fields, so
        # two at once means the second overwrites the first's bookkeeping and
        # neither ends cleanly.
        for finished in g.hold_traps(self.active_traps):
            self.active_traps.pop(finished, None)
            if finished in g.POWERUPS:
                g.end_powerup(finished)
            elif finished == "squash":
                # The squash ends by putting a bit back, not by clearing a
                # powerup -- it is not one.
                g.end_squash()
            elif finished == "slippery":
                # Nothing is written. Not pinning the ice timer any more IS
                # the ending -- the state times out 0.3s later and leaves
                # through the game's own exit. See Game.end_slippery.
                if g.end_slippery():
                    N.diag.debug("slippery: released the ice, it times out now")
        # One at a time, and not instantly one after another: see EFFECT_GAP.
        # And not while the last one -- or anything like it -- is still
        # playing out in the game: see Game.effect_running, and the gum.
        if (self.effect_queue and not self.active_traps
                and time.time() >= self._effect_after
                and not g.effect_running()):
            effect = self.effect_queue[0]
            until = g.grant_effect(effect)
            if until == "defer":
                pass          # mid-spin, or on a rollercoaster; try again
            else:
                self.effect_queue.popleft()
                self._effect_after = time.time() + G.Game.EFFECT_GAP
                if until:
                    self.active_traps[effect] = until

        # Dying as the ball leaves Taz as the ball. death_tick arms the
        # recovery; this keeps asking for the spin until it takes.
        said = g.unball_tick()
        if said:
            out.append(said)

        kind = g.death_tick()
        if kind:
            self.last_death_skipped = None
        if kind and self.on_death(kind):
            self.deaths_pending += 1
            self.last_death_kind = kind
        elif kind and self.last_death_skipped:
            out.append(f"{ERROR_PREFIX}Death not sent ({kind}): "
                       f"{self.last_death_skipped}")
        if self.boss_loss_tick():
            self.deaths_pending += 1
            self.last_death_kind = "boss loss"

        # Checks are announced by Archipelago itself, so naming them here
        # would print each one twice.
        self.new_checks()
        return out

    def _sandwich_message(self, g, locked):
        """Tell the player to walk out, when that is the thing they need.

        The message is only true of ONE situation: this visit began with the
        level emptied, and the unlock arrived while they were still in it.
        Every other way of ending up in an unlocked level -- walking into one
        that was already unlocked, or coming back after the unlock -- has the
        sandwiches lying there, and saying it then would be wrong rather than
        merely noisy.

        So it is not "did the set change", it is "was THIS visit emptied".
        Everything resets when the level does, which is also the trip that
        makes the message untrue.
        """
        if self.opt.get("sandwich_unlock", "start_unlocked") == \
                "start_unlocked":
            return
        lid = g.level_id()
        if lid != self._sandwich_lid:
            self._sandwich_lid = lid
            self._sandwich_emptied = False
            self._sandwich_said = False
        if lid not in D.LEVEL_ORDER:
            return
        if lid in locked:
            self._sandwich_emptied = True
            return
        if self._sandwich_said or not self._sandwich_emptied:
            return
        if g.game_state() != T.STATE_ACTIVE:
            # The Notifier holds the queue until the player has control
            # anyway; this is so the message is not spent during a load, when
            # the level id is briefly whatever we just left.
            return
        self._sandwich_said = True
        self.notify.always(SANDWICH_UNLOCK_TEXT)
        N.log.info("%s: sandwiches unlocked while you are standing in it -- "
                   "leave and come back to make them spawn",
                   D.LEVEL_NAME[lid])

    def bonus_message_locations(self):
        """The location ids behind the game's three own message boxes.

        At most one of each per level, and only the ones this seed actually
        contains: a sandwich check at 100 exists at every interval, but the
        destruction check the game announces is the one at the Daffy-culty's
        target, which is not there at all if destruction checks are off.
        """
        goal = D.DESTRUCTION_GOAL.get(self.opt.get("difficulty"), 50)
        out = {}
        for loc in self.locations:
            lid, t = loc.get("level"), loc.get("type")
            if t == "sandwich" and loc.get("threshold") == D.SANDWICH_GOAL:
                out[(lid, "sandwich")] = loc["id"]
            elif t == "destruction" and loc.get("threshold") == goal:
                out[(lid, "destruction")] = loc["id"]
            elif t == "statue":
                out[(lid, "statue")] = loc["id"]
        self._bonus_ids = out
        return sorted(set(out.values()))

    def bonus_scout(self, lid, kind):
        """(item, player) for one of those, or None.

        None is the ordinary case early on -- the scouts arrive a moment after
        connecting -- and also the right answer when the seed has no such
        check in this level at all.
        """
        if not hasattr(self, "_bonus_ids"):
            self.bonus_message_locations()
        loc = self._bonus_ids.get((lid, kind))
        return self.bonus_scouts.get(loc) if loc is not None else None

    def catcher_refused(self, lid):
        """Why a catcher check in this level must not be sent, or None.

        A last line of defence, and deliberately outside the detection: even
        a perfect judge is reading a game that can be interrupted, and these
        two facts are known here for certain rather than inferred from memory.

        THE COSTUME. Beating a keeper costs Taz whatever he is wearing, so a
        catcher cannot be beaten without the level's costume. That is already
        the generator's logic rule, which means a check sent without the
        costume is not merely early -- it is out of logic, and it happened: a
        Cartoon Strip Mine catcher sent for a costume that had not arrived.

        THE LEVEL. In Open mode the doors are ours to lock, so a check from a
        level the player cannot enter is equally impossible. Linear gets no
        such test: it has no level unlock items at all, and asking for one
        there would refuse every catcher in the seed.

        The unlock test is limited to levels that HAVE an unlock. Yosemite Zoo
        is a hub with a keeper in it, and hubs are never items -- testing it
        the same way would have refused that check for the whole seed.
        """
        costume = self.level_costume.get(lid)
        # Only a costume that is actually in the pool. The hub's Christmas
        # Reindeer is, so the hub keeper is covered too.
        if costume and costume in D.COSTUMES:
            if G.COSTUME_BY_NAME.get(costume) not in self.costumes:
                return f"the {costume} costume has not arrived"
        if (self.mode == "open" and lid in D.LEVEL_ORDER
                and lid not in self.levels):
            return f"{D.LEVEL_NAME.get(lid, lid)} is not unlocked"
        return None

    def new_checks(self):
        """Locations satisfied now that have not been sent."""
        done = self.game.satisfied(self.locations, self.catcher_kills)
        # Completion is remembered rather than read, because the flag is put
        # straight back to zero.
        done |= {l["id"] for l in self.locations
                 if l["type"] == "completion" and l["level"] in self.completed}
        new = sorted(done - self.sent)
        if new:
            self.sent |= set(new)
            self.save_state()
        return new

    def check_difficulty(self):
        """A mismatch is returned marked, so the client can log it as an error.

        The message is prefixed rather than logged here: this layer has no
        logger, and the prefix lets the caller choose the level -- which is
        what makes it red in the client.
        """
        want = self.opt["difficulty"]
        have = self.game.difficulty()
        if have is None or have == want:
            self._warned_difficulty = False
            return []
        self._warned_difficulty = True
        return [f"{ERROR_PREFIX}{DIFFICULTY_WARNING}\n"
                f"  yaml: {want}, game: {have}"]

    # ---------------------------------------------------------------- run

    def run(self):
        if not self.game.connect():
            print("  could not reach PCSX2 -- is it running with PINE on?")
            return
        print(f"\n  {self.mode} mode, {len(self.locations)} location(s)")
        print(f"  {len(self.sent)} already sent\n")
        try:
            while True:
                time.sleep(TICK)
                for line in self.tick():
                    print(f"  {line}")
        except KeyboardInterrupt:
            self.save_state()
            print("\n  stopped; state saved.\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--yaml", help="a json file of option overrides")
    ap.add_argument("--seed", default="local")
    ap.add_argument("--dry", action="store_true",
                    help="show what a seed would contain and exit")
    a = ap.parse_args()

    raw = load_json(a.yaml, {}) if a.yaml else {}
    c = Client(raw, a.seed)

    if a.dry:
        print()
        print(O.summary(c.opt))
        print(f"  locations       {len(c.locations)}")
        for w in c.opt["warnings"]:
            print(f"  ! {w}")
        print()
        return
    c.run()


if __name__ == "__main__":
    main()
