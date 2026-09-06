"""Delivery policy — *when* it is safe to change what is on the screen.

Every chat product streams tokens straight to the display because it looks
responsive. For some readers that is not a flourish, it is the failure mode:

  * Magnifier users work at 8x-45x. A viewport that holds a few words at a time
    cannot follow text that reflows under it; the documented result is losing
    your place on every update. This is the single most cited catastrophic
    failure in the evidence base.
  * Screen-reader users get a live region that mutates faster than speech. ARIA
    gives no guarantee for coalescing, so a fast stream produces either a
    stutter of half-sentences or silence.
  * Readers with cognitive or intellectual disabilities are asked to parse text
    that is still changing shape. Reading is not a race the text should win.
  * Switch, gaze and head-pointer users cannot chase a moving target at all.

So this module answers one question deterministically: given the text so far,
what prefix is safe to commit to the screen *right now*? Four policies:

    raw       every token the moment it arrives. The status quo, and the thing
              the conformance suite needs a name for. Never a good default.
    sentence  commit at sentence ends. Responsive, and never mid-clause — a
              half-committed "You do not" inverts before "...need to pay".
    block     commit at blank lines: whole paragraphs, whole lists, whole code
              blocks. A committed unit never changes again.
    complete  nothing until the answer is finished. Slowest to first word,
              and the only one that never moves anything under the reader.

Two invariants, both tested:
  1. Concatenating every committed chunk reproduces the input byte for byte.
     Delivery reshapes timing, never text.
  2. For sentence/block/complete the chunking does not depend on how the input
     arrived. Network jitter must not change what the reader sees. (raw is the
     deliberate exception: its whole nature is to mirror arrival.)

`freeze()` is the model behind a **"Stop updating"** control — which is not the
same thing as "Stop generating". A reader who has found their place needs to
stop the screen moving without killing the answer; today's products only offer
the second, so the only way to hold still is to throw the answer away.

Nothing here decides *how often* to update — that is the client's clock. This
module only decides *where* a cut is safe, which is the part that has to be
identical everywhere and therefore has to be testable.
"""
from __future__ import annotations

import math
import re

RAW = "raw"
SENTENCE = "sentence"
BLOCK = "block"
COMPLETE = "complete"
POLICIES = (RAW, SENTENCE, BLOCK, COMPLETE)

# `complete` stays the default: it is what the proxy already does, it is the
# only policy that never moves text under a reader, and a safer default is not
# a regression to justify. Everything else is opt-in.
DEFAULT_POLICY = COMPLETE

_BLOCK_BREAK = re.compile(r"\n[ \t]*\n")
# A terminator plus any closing quotes/brackets, only when whitespace follows —
# which is also what keeps "1.5" and "example.com" from looking like sentences.
_SENT_END = re.compile(r"[.!?…]+[\"'»”’)\]]*(?=\s)")
_FENCE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})", re.MULTILINE)
# Heading, list item, blockquote: committing half of one leaves a block that
# then grows, and a list that gains items is a list that changed. No `^` here —
# it is used with .match(s, line_start), which already anchors, and a `^`
# without re.MULTILINE would then only ever match at offset 0.
_BLOCK_LINE = re.compile(r"[ \t]{0,3}(?:#{1,6}[ \t]|[-*+][ \t]|\d{1,9}[.)][ \t]|>)")


def _fenced_spans(s: str) -> list[tuple[int, float]]:
    """Character ranges covered by fenced code blocks, closed or still open.

    A blank line inside a code block is not a paragraph break, and a cut inside
    one produces a code block that renders broken and then repairs itself.

    An unclosed fence ends at infinity, not at len(s): it swallows everything
    that has arrived *and* everything still to come. Using the current buffer
    length instead would make a cut legal at the exact end of one packet and
    illegal once the next one landed — the same text delivered two ways.
    """
    spans: list[tuple[int, float]] = []
    open_at: int | None = None
    marker = ""
    for m in _FENCE.finditer(s):
        if open_at is None:
            open_at, marker = m.start(), m.group(1)[0]
        elif m.group(1)[0] == marker:
            spans.append((open_at, s.find("\n", m.end()) + 1 or len(s)))
            open_at = None
    if open_at is not None:
        spans.append((open_at, math.inf))
    return spans


def _inline_open(s: str) -> bool:
    """True if `s` ends inside an unclosed inline construct.

    Best-effort and deliberately cheap: cutting mid-`**bold` or mid-`[link](`
    shows the reader raw markers that then vanish, which is exactly the kind of
    mutation this module exists to prevent.
    """
    if s.count("`") % 2 or s.count("**") % 2:
        return True
    if s.count("[") != s.count("]"):
        return True
    target = s.rfind("](")
    return target != -1 and s.rfind(")") < target


def _is_initial(s: str, i: int) -> bool:
    """s[i] is a '.' that belongs to an initial ('А. С. Пушкин', 'J. Smith').

    Splitting there would commit a one-letter fragment as if it were a sentence.
    """
    j = i - 1
    if j < 0 or not s[j].isalpha():
        return False
    return j == 0 or not s[j - 1].isalnum()


def _line_start(s: str, i: int) -> int:
    return s.rfind("\n", 0, i) + 1


class Delivery:
    """Turns a stream of deltas into commits at safe boundaries.

        d = Delivery(BLOCK)
        for delta in upstream:
            if (chunk := d.feed(delta)):
                render(chunk)          # append only; never rewrite what is up
        render(d.close())
    """

    def __init__(self, policy: str = DEFAULT_POLICY) -> None:
        if policy not in POLICIES:
            raise ValueError(f"unknown delivery policy: {policy!r} (expected one of {POLICIES})")
        self.policy = policy
        self.commits = 0          # how many times the screen would have changed
        self._pending = ""
        self._frozen = False

    @property
    def frozen(self) -> bool:
        return self._frozen

    @property
    def pending(self) -> str:
        """Text received but not yet safe (or not yet allowed) to show."""
        return self._pending

    def feed(self, delta: str) -> list[str]:
        """Take a delta; return the units that are now safe to show.

        One entry per boundary the text crossed, never one per delta — that is
        what keeps the result the same whether the answer arrived in one packet
        or a hundred. A client is free to paint the whole list in a single
        update (and should: fewer repaints is the entire point); the split is
        there to say where the stable seams are, not to schedule paints.
        """
        self._pending += delta or ""
        if self._frozen or self.policy == COMPLETE or not self._pending:
            return []
        if self.policy == RAW:
            return [self._take(len(self._pending))]
        out: list[str] = []
        while (cut := self._boundary(self._pending)) > 0:
            out.append(self._take(cut))
        return out

    def close(self) -> str:
        """End of stream: everything left, whatever the policy said.

        Freezing is released here — a frozen screen that never shows the answer
        is a worse failure than a moving one.
        """
        self._frozen = False
        return self._take(len(self._pending))

    def freeze(self) -> None:
        """"Stop updating": hold the screen still. Generation is unaffected."""
        self._frozen = True

    def thaw(self) -> list[str]:
        """Resume updating; return whatever became safe while frozen."""
        self._frozen = False
        return self.feed("")

    # -- internals ------------------------------------------------------------

    def _take(self, cut: int) -> str:
        if cut <= 0:
            return ""
        out, self._pending = self._pending[:cut], self._pending[cut:]
        self.commits += 1
        return out

    def _boundary(self, s: str) -> int:
        """The *earliest* safe cut in `s`, or 0 if there is none yet.

        Earliest, not latest: taking the latest would fold every boundary in a
        large delta into one unit, so a fast connection and a slow one would
        produce different units for identical text.
        """
        unsafe = _fenced_spans(s)
        for i in self._candidates(s):
            # Strictly inside: a cut *at* the offset where a fence opens is the
            # boundary just before it, and a cut at where one ends is the
            # boundary just after. Only the interior is unsafe. (Getting this
            # wrong made a whole code block fuse onto the preceding paragraph
            # whenever it happened to arrive in the same packet.)
            if any(a < i < b for a, b in unsafe):
                continue
            if _inline_open(s[:i]):
                continue
            return i
        return 0

    def _candidates(self, s: str) -> list[int]:
        """Cut offsets, ascending. A cut keeps the boundary itself in the
        committed chunk, so concatenating chunks reproduces the input."""
        cuts = [m.end() for m in _BLOCK_BREAK.finditer(s)]
        if self.policy == BLOCK:
            return cuts
        for m in _SENT_END.finditer(s):
            if s[m.start()] == "." and _is_initial(s, m.start()):
                continue
            # Inside a heading or a list item, the block is the unit, not the
            # sentence: a committed half-item would grow when the rest arrives.
            if _BLOCK_LINE.match(s, _line_start(s, m.start())):
                continue
            cuts.append(m.end())
        return sorted(set(cuts))


def plan(text: str, policy: str = DEFAULT_POLICY, arrival: int = 8) -> list[str]:
    """The chunks `text` would be delivered in — the conformance-suite view.

    `arrival` is how many characters land at a time; for every policy except
    `raw` the result is independent of it, which is the point.
    """
    d = Delivery(policy)
    out: list[str] = []
    for i in range(0, len(text), arrival):
        out.extend(d.feed(text[i:i + arrival]))
    if (last := d.close()):
        out.append(last)
    return out
