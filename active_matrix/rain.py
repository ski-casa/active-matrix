"""Built-in rain for character sets cmatrix cannot draw (it has no wide-character support)."""
import argparse
import curses
import locale
import random
import subprocess
import time

# A fan-made recreation of the film's glyphs (mirrored kana, digits, a few
# letters and symbols). It draws them in place of ASCII, so the "matrix" set is
# plain ASCII shown in this font; it has no glyph for @ or `.
MATRIX_FONT = "Matrix Code NFI"

# Japanese uses full-width kana: the half-width forms are one cell wide and at
# small font sizes are indistinguishable from Latin letters and digits.
CHARSETS = {
    "latin": [chr(c) for c in range(0x21, 0x7B)],
    "matrix": [chr(c) for c in range(0x21, 0x7F) if chr(c) not in "@`"],
    "japanese": ([chr(c) for c in range(0x30A1, 0x30FB)]       # katakana
                 + [chr(c) for c in range(0x3041, 0x3097)]),   # hiragana
    "korean": [chr(c) for c in range(0xAC00, 0xD7A4)],         # hangul syllables
}
MIXED = "mixed"   # every character from a random set that an ordinary font can draw

PALETTE = ["green", "red", "blue", "white", "yellow", "cyan", "magenta"]


def pools(charset):
    """The character lists a setting draws from; one is picked at random per character,
    so a large set such as hangul does not crowd out the others in a mix."""
    if charset == MIXED:   # "matrix" is left out: its font would replace the Latin letters
        return [chars for name, chars in CHARSETS.items() if name != "matrix"]
    return [CHARSETS[charset]]


def stream_width(charset):
    """Terminal cells per stream: two fit one kana or hangul and match cmatrix's
    spacing; the film font's glyphs fill a whole cell, so its streams sit side by side."""
    return 1 if charset == "matrix" else 2


def font_available(charset):
    """Whether installed fonts can draw the character set (False only when sure)."""
    if charset == "matrix":
        patterns = [MATRIX_FONT]
    else:
        patterns = [f":charset={ord(pool[0]):x}" for pool in pools(charset)]
    for pattern in patterns:
        try:
            out = subprocess.run(["fc-list", pattern, "family"],
                                 capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            return True
        if out.returncode == 0 and not out.stdout.strip():
            return False
    return True


class Stream:
    """One screen column: drops fall down it, separated by random gaps.

    The column can be taller than the screen: rows `top` to `top + visible` are
    the ones on screen, the rest is rain falling on the monitors above and below.
    """

    def __init__(self, x, rows, width, top, visible):
        self.x = x
        self.blank = " " * width
        self.rows = rows
        self.top = top
        self.visible = visible
        self.chars = [" "] * rows
        self.attrs = [0] * rows
        self.drops = []                        # [head row, length], oldest first
        self.wait = random.randint(1, rows)    # ticks until the next drop starts
        self.period = random.randint(1, 3)     # used by asynchronous scroll


def _put(screen, stream, row, text, attr):
    y = row - stream.top
    if not 0 <= y < stream.visible:
        return
    try:
        screen.addstr(y, stream.x, text, attr)
    except curses.error:
        pass   # curses reports an error after drawing the bottom-right cell


def _step(screen, stream, char_pools, body_attr, head_attr):
    rows = stream.rows
    for drop in stream.drops:
        head = drop[0]
        if 0 <= head < rows:                   # the old head joins the body
            _put(screen, stream, head, stream.chars[head], stream.attrs[head])
        head += 1
        if head < rows:
            stream.chars[head] = random.choice(random.choice(char_pools))
            stream.attrs[head] = body_attr()
            _put(screen, stream, head, stream.chars[head], head_attr)
        tail = head - drop[1]
        if 0 <= tail < rows:
            _put(screen, stream, tail, stream.blank, 0)
        drop[0] = head
    if stream.drops and stream.drops[0][0] - stream.drops[0][1] >= rows:
        stream.drops.pop(0)

    if stream.wait is None:
        newest = stream.drops[-1] if stream.drops else None
        if newest is None or newest[0] - newest[1] >= 0:   # it has left the top row
            stream.wait = random.randint(1, rows)
    else:
        stream.wait -= 1
        if stream.wait <= 0:
            stream.drops.append([-1, random.randint(3, max(3, rows - 3))])
            stream.wait = None


def _draw(screen, opts):
    curses.curs_set(0)
    curses.use_default_colors()
    for number, name in enumerate(PALETTE, start=1):
        curses.init_pair(number, getattr(curses, "COLOR_" + name.upper()), -1)
    pairs = {name: curses.color_pair(n) for n, name in enumerate(PALETTE, start=1)}
    head_attr = pairs["white"] | curses.A_BOLD
    rainbow = [pairs[name] for name in PALETTE if name != "white"]

    def body_attr():
        attr = random.choice(rainbow) if opts.rainbow else pairs[opts.color]
        if opts.bold == "all" or opts.bold == "on" and random.random() < 0.5:
            attr |= curses.A_BOLD
        return attr

    char_pools = pools(opts.chars)
    rows, cols = screen.getmaxyx()
    width = stream_width(opts.chars)
    # Part of a rain that spans monitors: every column also runs through the
    # rows above and below this screen, so drops arrive from the monitor above
    # after falling its height and carry on into the one below.
    top = round(opts.above * rows)
    total = top + rows + round(opts.below * rows)
    streams = [Stream(x, total, width, top, rows) for x in range(0, cols - width + 1, width)]
    delay = (10 - opts.speed) / 100            # the same pacing as cmatrix -u
    tick = 0
    while True:
        started = time.monotonic()
        for stream in streams:
            if not opts.asynchronous or tick % stream.period == 0:
                _step(screen, stream, char_pools, body_attr, head_attr)
        screen.refresh()
        tick += 1
        time.sleep(max(0.0, delay - (time.monotonic() - started)))


def main(argv):
    parser = argparse.ArgumentParser(prog="active-matrix _draw")
    parser.add_argument("--chars", choices=[*CHARSETS, MIXED], required=True)
    parser.add_argument("--speed", type=int, default=4)
    parser.add_argument("--color", choices=PALETTE, default="green")
    parser.add_argument("--bold", choices=["off", "on", "all"], default="on")
    parser.add_argument("--async", dest="asynchronous", action="store_true")
    parser.add_argument("--rainbow", action="store_true")
    parser.add_argument("--above", type=float, default=0.0,
                        help="rain falling above this screen, in screen heights")
    parser.add_argument("--below", type=float, default=0.0)
    opts = parser.parse_args(argv)
    opts.speed = max(1, min(10, opts.speed))
    locale.setlocale(locale.LC_ALL, "")        # lets curses emit wide characters
    try:
        curses.wrapper(_draw, opts)
    except KeyboardInterrupt:
        pass
    return 0
