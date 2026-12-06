"""
What the table looks like right now (Table) and where everything sits on the canvas (Layout).
No Tk here. The GUI draws from a Table; animations change the Table step by step and
finish by sync()ing it to the authoritative state from the server.
"""

CARD_ASPECT = 178 / 126      # sprite height / width


class Shift:
	"""Horizontal offset of one seat's hand, tweened to slide the remaining card when the hand size changes."""
	def __init__(self):
		self.dx = 0.0


class Num:
	"""A number an animation can tween (a flash that fades out, ...)."""
	def __init__(self, v=0.0):
		self.v = v


class Table:
	def __init__(self):
		self.me = None
		self.names = {}
		self.colors = {}       # pid -> "#rrggbb"
		self.alive = {}
		self.protected = {}
		self.shown_points = {} # what the scoreboard shows: moves up when a "+1" lands on it, not before
		self.flash = {}        # pid -> Num, 1 when that player's score has just gone up, fades to 0
		self.turn = None
		self.deck = 0
		self.points_to_win = None   # shown above the scoreboard
		self.hands = {}        # pid -> [card value or "back"]
		self.discards = {}     # pid -> [card value]
		self.shift = {}        # pid -> Shift
		self.aside = 0         # face-down pile set aside at the start of the round (burned card, plus 3 removed in a 2 player game)
		self.aside_used = 0    # taken off the top of it since the round started
		self.aside_incoming = 0  # cards flying to the pile right now, so each one lands on its own layer
		self.in_lobby = False  # waiting for the game to start: seats and a full deck, no points yet
		self.showdown = False  # the round is over and the cards are being turned over: protection no longer matters
		self.shield_fade = {}  # pid -> Num 0..1: a shield that is fading in as the Handmaid is played, before the real state says protected
		self.board_rank = []   # scoreboard order as last shown, so players who tie keep the order they were in

	def _copy_public(self, public, me):
		self.me = me
		self.names = dict(public.names)
		self.colors = dict(public.colors)
		self.alive = dict(public.alive)
		self.protected = dict(public.protected)
		self.shown_points = dict(public.points)
		self.flash = {p: Num() for p in public.names}
		self.turn = public.turn_player_id
		self.deck = public.cards_remaining
		self.points_to_win = public.points_to_win
		self.shift = {p: Shift() for p in self.names}

	def lobby(self, players, me, deck_total, colors=None, points_to_win=None):
		"""The table before the game starts: a seat per player in join order, the full deck in place.
		The lobby only knows names, so those stand in for player ids until the round starts."""
		self.__init__()
		self.in_lobby = True
		self.points_to_win = points_to_win
		self.me = me
		self.names = {n: n for n in players}
		self.colors = {n: (colors or {}).get(n) for n in players}      # the lobby message gives colours by name
		self.alive = {n: True for n in players}
		self.protected = {n: False for n in players}
		self.shown_points = {n: 0 for n in players}
		self.flash = {n: Num() for n in players}
		self.deck = deck_total
		self.hands = {n: [] for n in players}
		self.discards = {n: [] for n in players}
		self.shift = {n: Shift() for n in players}

	def sync(self, public, hand, me):
		"""Snap to the real state (what the server says is true)."""
		self.in_lobby = False
		self._copy_public(public, me)
		self.discards = {p: list(public.discards_by_player.get(p, [])) for p in self.names}
		self.hands = {}
		for p in self.names:
			if not self.alive.get(p, True):
				self.hands[p] = []
			elif p == me:
				self.hands[p] = [c.value for c in hand]
			else:
				self.hands[p] = ["back"] * (2 if self.turn == p else 1)
		self.aside = max(0, (4 if len(self.names) == 2 else 1) - self.aside_used)

	def begin_round(self, public, me, deck_total):
		"""Empty table with a full deck, ready for the deal animation."""
		self.in_lobby = False
		self.showdown = False
		self._copy_public(public, me)
		self.turn = None
		self.deck = deck_total
		self.discards = {p: [] for p in self.names}
		self.hands = {p: [] for p in self.names}
		self.aside = 0
		self.aside_used = 0
		self.aside_incoming = 0
		for p in self.names:       # nobody is out or protected until the deal is over
			self.alive[p] = True
			self.protected[p] = False

	def order(self):
		"""Player ids with the viewer first, then turn order."""
		ids = list(self.names)
		if self.me in ids:
			i = ids.index(self.me)
			ids = ids[i:] + ids[:i]
		return ids


class Layout:
	PLATE_HALF = 92      # half the width reserved for a seat's name plate
	PLATE_HH = 25        # half its height
	def __init__(self, W, H, ids, me, points=None, rank=None):
		self.W, self.H, self.ids, self.me = W, H, ids, me
		self.rank = rank if rank is not None else []   # the scoreboard order of the last draw, updated by board_order()
		self.points = points or {}   # what the scoreboard shows, it sorts on it
		n = len(ids)
		# the right edge is kept for the deck (middle), the set-aside pile (top) and the scoreboard (bottom)
		self.side = 210
		table_w = W - self.side

		# Every card on the table is the same size: hands (mine too), discard stacks, the deck, the set-aside pile.
		# The size follows the window so mats never meet. A mat reaches from its hand to the far end of its discard
		# pile, which sits halfway to the middle, so the piles of two neighbours get close:
		#   rows:     gap = H - 4 * card_h - 160       (needs to stay above ~40 with the mats' padding)
		#   columns:  gap = rx - 2.36 * card_w         with rx at most half the table less the half width of a seat
		#             (a hand, or the name plate when that is wider), so card_w <= (table_w / 2 - 54) / 3.44, or with
		#             the plate the wider one: card_w <= (table_w / 2 - 124) / 2.36
		card_h = min(H * 0.17, (H - 200) / 4)
		if n > 2:
			card_h = min(card_h, min((table_w / 2 - 54) / 3.44, (table_w / 2 - (self.PLATE_HALF + 54)) / 2.36) * CARD_ASPECT)
		self.card_h = max(50, min(220, card_h))
		self.disc_w = self.card_w = self.card_h / CARD_ASPECT

		# top and bottom seats keep room for their name plates, the rest of the table is spread between them
		top = self.card_h / 2 + 64
		bottom = H - (self.card_h / 2 + 64)
		self.cx, self.cy = table_w / 2, (top + bottom) / 2
		rx, ry = table_w * 0.38, (bottom - top) / 2
		# The seats form a square (2 x 2), filled clockwise: you bottom left, the 1st other player above you,
		# the 2nd to the right of them, the 3rd to the right of you. With only 2 players it is one centred column.
		if n <= 2:
			slots = [(0.0, 1.0), (0.0, -1.0)]
		else:
			slots = [(-1.0, 1.0), (-1.0, -1.0), (1.0, -1.0), (1.0, 1.0)]
			rx = min(table_w * 0.36, table_w / 2 - max(1.08 * self.card_w, self.PLATE_HALF) - 14)    # as far apart as the window allows
		self.seat = {}
		self.aim = {}            # where a seat's discards and big cards head for: the middle of the table
		self.plate_below = set() # seats on the bottom row put the name plate under the hand
		for k, pid in enumerate(ids):
			fx, fy = slots[min(k, len(slots) - 1)]
			self.seat[pid] = (self.cx + rx * fx, self.cy + ry * fy)
			self.aim[pid] = (self.cx, self.cy)
			if fy == 1.0:
				self.plate_below.add(pid)

	def play_zone(self, pid):
		"""The strip of a seat's mat above its hand (where the discard pile sits): clicking it plays the lifted card."""
		x0, y0, x1, y1 = self.mat(pid)
		sy = self.seat[pid][1]
		return x0 - 10, y0 - 10, x1 + 10, sy - self.card_h / 2 - 12

	def hand_h(self, pid):
		return self.card_h if pid == self.me else self.card_h

	def hand_xy(self, pid, idx, count):
		sx, sy = self.seat[pid]
		gap = self.hand_h(pid) / CARD_ASPECT * 1.08
		return sx + (idx - (count - 1) / 2) * gap, sy

	def plate_xy(self, pid):
		sx, sy = self.seat[pid]
		h = self.hand_h(pid)
		gap = self.PLATE_HH + 3
		return sx, (sy + h / 2 + gap) if pid in self.plate_below else (sy - h / 2 - gap)

	def disc_center(self, pid):
		# a card height and a bit in front of the hand (towards the middle), and sideways halfway to the middle,
		# so a pile never touches its own hand
		sx, sy = self.seat[pid]
		ax, ay = self.aim[pid]
		return sx + (ax - sx) * 0.5, sy + (self.card_h + 16 if ay > sy else -(self.card_h + 16))

	DISC_SLOTS = 5

	def mat(self, pid):
		"""The seat's backdrop. Fixed (hand room for 2 cards, a 5 card pile, a two line name plate), so it is
		the same size for every player and never changes with what is in it."""
		sx, sy = self.seat[pid]
		h, w = self.card_h, self.card_w
		xs = [self.hand_xy(pid, 0, 2)[0] - w / 2, self.hand_xy(pid, 1, 2)[0] + w / 2,
			self.disc_xy(pid, 0)[0] - w / 2, self.disc_xy(pid, self.DISC_SLOTS - 1)[0] + w / 2]
		px, py = self.plate_xy(pid)
		xs += [px - self.PLATE_HALF, px + self.PLATE_HALF]
		dy = self.disc_center(pid)[1]
		ys = [sy - h / 2 - 12, sy + h / 2, dy - h / 2, dy + h / 2, py - self.PLATE_HH, py + self.PLATE_HH]
		return min(xs), min(ys), max(xs), max(ys)

	def mat_center(self, pid):
		"""The middle of a seat's mat: where a card hovers when it is shown off to the table (Priest peek, Guard
		accusation). It may cover the hand and the pile, it is only there for a moment."""
		x0, y0, x1, y1 = self.mat(pid)
		return (x0 + x1) / 2, (y0 + y1) / 2

	def disc_step(self):
		return self.disc_w * 0.34

	def disc_xy(self, pid, idx):
		# fixed slots, so a new card never moves the ones already there (a stack of 5 is centred)
		x, y = self.disc_center(pid)
		return x + (idx - (self.DISC_SLOTS - 1) / 2) * self.disc_step(), y

	# scoreboard, bottom right: a title and a row per player (same order as the seats)
	BOARD_ROW = 26
	BOARD_HEAD = 30

	def board_box(self):
		h = self.BOARD_HEAD + self.BOARD_ROW * len(self.ids) + 10
		return self.W - 14 - (self.side - 28), self.H - 14 - h, self.W - 14, self.H - 14

	def board_order(self):
		"""Players on the scoreboard, highest score first. Players who tie keep the order they had on the board
		before (new ones go last, in seat order). Follows the shown points, so a row moves up when its +1 lands."""
		base = [p for p in self.rank if p in self.ids] + [p for p in self.ids if p not in self.rank]
		order = sorted(base, key=lambda pid: -self.points.get(pid, 0))     # stable
		self.rank[:] = order
		return order

	def board_row_y(self, pid):
		x0, y0, x1, y1 = self.board_box()
		return y0 + self.BOARD_HEAD + self.BOARD_ROW * (self.board_order().index(pid) + 0.5)

	def board_score_xy(self, pid):
		"""Where a player's score is on the scoreboard (the right edge of its row)."""
		return self.board_box()[2] - 26, self.board_row_y(pid)

	STACK_STEP = 1.0        # px each card in a stack sits up and left of the one under it

	def stack_top(self, base, count):
		"""Where the top card of a stack of `count` cards is, for a stack whose bottom card is at `base`."""
		off = self.STACK_STEP * max(0, count - 1)
		return base[0] - off, base[1] - off

	def deck_xy(self):
		return self.W - 16 - max(self.disc_w, self.card_h / CARD_ASPECT) / 2, self.cy

	def aside_xy(self):
		return self.W - 16 - max(self.disc_w, self.card_h / CARD_ASPECT) / 2, 16 + self.card_h / 2


class Sprite:
	"""A card that is moving around on top of the table. ws is the width scale, used for flips."""
	def __init__(self, key, x, y, h):
		self.key, self.x, self.y, self.h, self.ws = key, x, y, h, 1.0
		self.badge = None     # "accuse" (a ?) or "wrong" (an X) drawn over the card, None for nothing


class TextSprite:
	"""Text floating over the table, like the "+1" that flies to the scoreboard."""
	def __init__(self, text, x, y, size, color="#f2c14e"):
		self.text, self.x, self.y, self.size, self.color = text, x, y, size, color
