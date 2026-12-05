"""
Chat bubbles: a white speech bubble that pops up at the top right corner of a player's seat, stays a few
seconds and pops away. Wrapping, timing and placement are plain functions (testable without Tk);
draw() puts one on a canvas.
"""

MAX_CHARS = 120
WRAP_W = 300          # widest a bubble's text gets, px
FONT_SIZE = 16
PAD = 12
TAIL = 12
MARGIN = 6            # keeps a bubble this far inside the canvas
POP_IN = 0.2          # seconds
POP_OUT = 0.35

FILL = "#ffffff"
INK = "#1d2733"
SHADOW = "#0b3a26"


def duration(text):
	return min(8.0, 3.5 + 0.04 * len(text))


def clip(text):
	text = " ".join(text.split())
	return text if len(text) <= MAX_CHARS else text[:MAX_CHARS - 1] + "…"


def wrap(text, measure, width=WRAP_W):
	"""Split text into lines no wider than width (measure(str) -> px). Over long words are cut."""
	lines, line = [], ""
	for word in text.split(" "):
		while measure(word) > width:                 # a word wider than a line
			cut = len(word)
			while cut > 1 and measure(word[:cut]) > width:
				cut -= 1
			if line:
				lines.append(line)
				line = ""
			lines.append(word[:cut])
			word = word[cut:]
		trial = word if not line else line + " " + word
		if line and measure(trial) > width:
			lines.append(line)
			line = word
		else:
			line = trial
	if line:
		lines.append(line)
	return lines or [""]


def color_spans(text, colors):
	"""[(start, end, colour)] for every occurrence of a key of `colors` (names) in text, whole words only, longest first."""
	import re
	if not colors:
		return []
	pattern = re.compile(r"(?<!\w)(?:%s)(?!\w)" % "|".join(re.escape(n) for n in sorted(colors, key=len, reverse=True)))
	return [(m.start(), m.end(), colors[m.group()]) for m in pattern.finditer(text)]


def line_runs(text, lines, spans):
	"""Cut each wrapped line of `text` into runs [(str, colour or None)] following `spans`. wrap() only ever drops the
	spaces at a line break, so the lines can be found again in order."""
	paint = [None] * len(text)
	for a, b, color in spans:
		for i in range(a, b):
			paint[i] = color
	out, pos = [], 0
	for line in lines:
		while pos < len(text) and text[pos] == " " and not line.startswith(" "):
			pos += 1
		runs = []
		for ch, color in zip(line, paint[pos:pos + len(line)] or [None] * len(line)):
			if runs and runs[-1][1] == color:
				runs[-1][0] += ch
			else:
				runs.append([ch, color])
		out.append([(t, c) for t, c in runs])
		pos += len(line)
	return out


def ink_for(color):
	"""A player or card colour darkened so that it reads on the white bubble."""
	return mix(color, "#000000", 0.4)


def _back_out(t):
	c1 = 1.70158
	return 1 + (c1 + 1) * (t - 1) ** 3 + c1 * (t - 1) ** 2


def phase(age, dur):
	"""(scale, fade) for a bubble that is `age` seconds old: pops in with a little overshoot, then shrinks and
	fades into the table at the end. fade 0 = fully white, 1 = gone. Returns None once it is over."""
	if age >= dur:
		return None
	if age < POP_IN:
		return 0.4 + 0.6 * _back_out(age / POP_IN), 0.0
	left = dur - age
	if left < POP_OUT:
		p = 1 - left / POP_OUT
		return 1 - 0.35 * p * p, p
	return 1.0, 0.0


def place(mat, size, canvas, below=False):
	"""Where a bubble of `size` goes for a seat whose mat is `mat` = (x0, y0, x1, y1), inside canvas = (W, H).
	Preferably above the mat's top right corner. If that would leave the canvas it goes beside the corner
	instead. Returns (x0, y0, x1, y1, tip) with tip the point the tail points at (None when the bubble
	had to be pushed over the mat and a tail would point nowhere)."""
	w, h = size
	W, H = canvas
	if below:      # a seat in the top row: the bubble drops from the mat's bottom right corner towards the middle of the table
		ax, ay = mat[2] - 18, mat[3]
		x0, y0 = ax - 22, ay + TAIL
		y1 = y0 + h
		no_room = y1 > H - MARGIN
	else:          # preferably above the top right corner, rising towards the middle
		ax, ay = mat[2] - 18, mat[1]
		x0, y1 = ax - 22, ay - TAIL
		y0 = y1 - h
		no_room = y0 < MARGIN
	tip = (ax, ay)
	if no_room:                                      # beside the corner instead, tail pointing left
		ay = mat[1]
		x0, y0 = mat[2] + TAIL, ay
		tip = (mat[2], ay + min(h / 2, 24))
	x1 = x0 + w
	y1 = y0 + h
	# keep it on screen, it may then sit over a mat
	dx = max(MARGIN - x0, 0) + min(W - MARGIN - x1, 0)
	dy = max(MARGIN - y0, 0) + min(H - MARGIN - y1, 0)
	x0, x1, y0, y1 = x0 + dx, x1 + dx, y0 + dy, y1 + dy
	if dx or dy:
		tip = None
	return x0, y0, x1, y1, tip


def mix(a, b, f):
	"""Blend colour a towards b by f (0..1), colours as '#rrggbb'."""
	return "#" + "".join("%02x" % round(int(a[i:i + 2], 16) * (1 - f) + int(b[i:i + 2], 16) * f) for i in (1, 3, 5))


def _round_rect(c, x0, y0, x1, y1, r, **kw):
	pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
	return c.create_polygon(pts, smooth=True, **kw)


def draw(c, lines, line_h, box, scale, fade, table_color, font_name="Helvetica", font_size=FONT_SIZE, runs=None, measure=None):
	"""Draw one bubble. box is place()'s result; it is scaled about its tail (or its corner) by `scale`."""
	x0, y0, x1, y1, tip = box
	ox, oy = tip if tip else (x0, y1)

	def sx(v): return ox + (v - ox) * scale
	def sy(v): return oy + (v - oy) * scale
	bx0, by0, bx1, by1 = sx(x0), sy(y0), sx(x1), sy(y1)
	fill, ink, shadow = mix(FILL, table_color, fade), mix(INK, table_color, fade), mix(SHADOW, table_color, fade)
	r = 12 * scale
	_round_rect(c, bx0 + 2, by0 + 3, bx1 + 2, by1 + 3, r, fill=shadow, outline="")
	_round_rect(c, bx0, by0, bx1, by1, r, fill=fill, outline="")
	if tip:
		tx, ty = sx(tip[0]), sy(tip[1])
		if y1 <= tip[1]:       # tail down from the bottom edge
			bx = min(max(tip[0], x0 + 14), x1 - 14)
			pts = [sx(bx - 8), by1 - 1, sx(bx + 8), by1 - 1, tx, ty]
		elif y0 >= tip[1]:     # tail up from the top edge (a bubble hanging below its seat)
			bx = min(max(tip[0], x0 + 14), x1 - 14)
			pts = [sx(bx - 8), by0 + 1, sx(bx + 8), by0 + 1, tx, ty]
		else:                  # tail left from the left edge
			by = min(max(tip[1], y0 + 12), y1 - 12)
			pts = [bx0 + 1, sy(by - 8), bx0 + 1, sy(by + 8), tx, ty]
		c.create_polygon(pts, fill=fill, outline="")
	size = round(font_size * scale)
	if size >= 8 and fade < 0.9:
		if runs and measure:       # coloured words: every run is its own text item, a line centred on the bubble
			k = size / font_size
			cx, cy = (bx0 + bx1) / 2, (by0 + by1) / 2
			for i, line in enumerate(runs):
				y = cy + (i - (len(runs) - 1) / 2) * line_h * scale
				x = cx - sum(measure(t) for t, _ in line) * k / 2
				for t, color in line:
					c.create_text(x, y, text=t, anchor="w", fill=mix(ink_for(color), table_color, fade) if color else ink, font=(font_name, size))
					x += measure(t) * k
		else:
			c.create_text((bx0 + bx1) / 2, (by0 + by1) / 2, text="\n".join(lines), fill=ink, font=(font_name, size), justify="center")
