"""info_tabs.py -- the two reference tabs in the client.

Neither reads memory, neither is interactive, and neither of them appears
unless the seed has something to put in it. They exist because two things a
seed decides are invisible in the game and awkward to hold in your head:

  Sandwich Hitlist    which of the twenty sandwich parts YOUR seed asks for,
                      and which are decoys. Shown in full from the moment you
                      connect -- it is a hitlist, and being told what you are
                      hunting is the whole idea. A decoy is not a secret kept
                      from you; it is a real item travelling the multiworld
                      that happens not to be on your list.
  Costume Locations   which booth gives which costume once they are shuffled.
                      Beating a catcher costs Taz whatever he is wearing, so
                      "which costume do I need for this level's catchers" is a
                      question a shuffled seed asks constantly and the game
                      answers only by walking there.

Guarded the way map_view is: a client that cannot build one of these is still
a perfectly good client, so every failure ends in "no tab" and never in an
exception.
"""

from . import logic as D

# Kivy only exists when the GUI is running. Imported the same way map_view
# imports it, and for the same reason -- see the note over the imports in
# TazClient about kvui winning that race.
try:
    from kivy.uix.boxlayout import BoxLayout
    from kivy.uix.label import Label
    from kivy.uix.scrollview import ScrollView
    KIVY = True
except Exception:                                       # pragma: no cover
    KIVY = False


# The same four colours the map draws with, so a player running both is not
# learning two colour languages. See the note over _rgb in map_view.py.
HAVE = "20ff20"          # green: it has arrived
WANT = "cf1010"          # red: still out there
IDLE = "9a9a9a"          # grey: it does not matter either way


class ListTab:
    """A heading and a scrolling block of text, as one client tab.

    One Label rather than a widget per row. A hundred and twenty Labels is a
    hundred and twenty widgets to lay out every refresh for text nobody can
    click, and this text is never clicked.
    """

    def __init__(self, title, rows):
        self.title = title
        self.rows = rows                # client -> list of lines
        self.label = None
        self._last = None

    def build(self):
        if not KIVY:
            return None
        root = BoxLayout(orientation="vertical", padding=8, spacing=4)
        root.add_widget(Label(text=self.title, bold=True, markup=True,
                              size_hint_y=None, height=26))
        scroll = ScrollView()
        self.label = Label(text="", markup=True, halign="left", valign="top",
                           size_hint_y=None)
        # MONOSPACE, and it is not a style choice. Both tabs are two columns
        # made by padding the first one out with spaces, and in a
        # proportional font a space is narrower than the letters around it --
        # so "Ice Burg" and "Cartoon Strip-Mine" padded to the same COUNT
        # end at different places and the second column comes out ragged.
        #
        # Guarded because the font is Kivy's to provide, not ours: if this
        # build does not carry RobotoMono the tab is still perfectly
        # readable, just untidy, and that is much better than no tab.
        try:
            self.label.font_name = "RobotoMono-Regular"
        except Exception:
            pass
        # Wrap to the width available, and grow to whatever that needs. Kivy
        # will otherwise centre one enormous unwrapped line.
        self.label.bind(
            width=lambda w, v: setattr(w, "text_size", (v, None)))
        self.label.bind(
            texture_size=lambda w, v: setattr(w, "height", v[1]))
        scroll.add_widget(self.label)
        root.add_widget(scroll)
        return root

    def refresh(self, client):
        """Rebuild the text, and only touch the widget when it changed.

        Called from the poll loop, so it runs ten times a second and must not
        do anything ten times a second.
        """
        if self.label is None:
            return
        try:
            text = "\n".join(self.rows(client))
        except Exception:
            return
        if text != self._last:
            self._last = text
            self.label.text = text


def _tint(colour, text):
    return f"[color={colour}]{text}[/color]"


# ------------------------------------------------------------- the hitlist


def wants_hitlist(client):
    return (client.opt.get("sandwich_unlock") == "part_hitlist"
            and bool(client.hitlist))


def hitlist_rows(client):
    got = client.parts_found
    need = list(client.hitlist)
    missing = [p for p in need if p not in got]
    found = len(need) - len(missing)

    out = []
    if missing:
        out.append(f"[b]{found} of {len(need)}[/b] found. Until the list is "
                   f"complete there are no sandwiches in any level.")
    else:
        out.append("[b]The list is complete.[/b] Every level's sandwiches "
                   "have spawned. If you are standing in one right now, "
                   "leave and come back.")
    out.append("")
    out.append("[b]ON YOUR LIST[/b]")
    for part in need:
        state = "found  " if part in got else "missing"
        out.append("  " + _tint(HAVE if part in got else WANT,
                                f"{state}   {part}"))

    # NO STATE ON THE DECOYS. Whether one has arrived is not a fact about the
    # run: it opens nothing, counts toward nothing, and does nothing when it
    # lands. Tracking it would put a column of green ticks next to items that
    # mean nothing, which is a worse lie than saying nothing at all.
    decoys = list(client.decoys)
    if decoys:
        out.append("")
        out.append("[b]NOT ON YOUR LIST[/b] -- real items, no effect")
        for part in decoys:
            out.append("  " + _tint(IDLE, part))
    return out


# ------------------------------------------------------------- the costumes


def wants_costumes(client):
    return client.opt.get("random_costumes", "off") != "off"


# Wide enough for "Tazland A-maze-ment Park" with room after it. The column
# only lines up because the label is monospace -- see ListTab.build.
_PLACE_WIDTH = 28


def costume_rows(client):
    out = ["[b]Which booth gives which costume, this seed[/b]",
           _tint(IDLE, "A level's catchers need that level's costume -- "
                       "beating one costs Taz whatever he is wearing."),
           ""]
    owned = client.costumes                  # costume IDs, not names
    for lid in sorted(client.level_costume,
                      key=lambda l: _place(l).lower()):
        name = client.level_costume[lid]
        have = D.COSTUME_ID_BY_NAME.get(name) in owned
        # The COLOUR says whether it has arrived, and nothing else does.
        # "(not yet)" said the same thing a second time, on eleven rows out
        # of eleven at the start of a run, and pushed the only two columns
        # that carry information into a third one nobody needs.
        out.append(_tint(HAVE if have else WANT,
                         f"  {_place(lid):<{_PLACE_WIDTH}}{name}"))
    return out


def _place(lid):
    """The level's name, or the hub's -- the hub has a booth too.

    Its keeper is a check like any other and the Christmas Reindeer is the
    only thing gating it, so leaving the hub out would hide the one booth
    whose costume nothing else in the seed explains.
    """
    return (D.LEVEL_NAME.get(lid) or D.CATCHER_HUBS.get(lid)
            or f"Level {lid}")


# --------------------------------------------------------------- the tabs


def build(client):
    """[(tab title, root widget, ListTab)] for whatever this seed wants."""
    if not KIVY:
        return []
    out = []
    for title, wanted, rows in (
            ("Sandwich Hitlist", wants_hitlist, hitlist_rows),
            ("Costume Locations", wants_costumes, costume_rows)):
        if not wanted(client):
            continue
        tab = ListTab(title, rows)
        root = tab.build()
        if root is not None:
            out.append((title, root, tab))
    return out
