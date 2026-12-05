"""
What the table looks like right now (Table) and where everything sits on the canvas (Layout).
No Tk here. The GUI draws from a Table; animations change the Table step by step and
finish by sync()ing it to the authoritative state from the server.
"""

import math

CARD_ASPECT = 178 / 126      # sprite height / width


class Shift:
	"""Horizontal offset of one seat's hand, tweened to slide the remaining card when the hand size changes."""
	def __init__(self):
		self.dx = 0.0


class Table:
	def __init__(self):
		self.me = None
		self.names = {}
		self.colors = {}       # pid -> "#rrggbb"
		self.alive = {}
		self.protected = {}
		self.points = {}
		self.turn = None
		self.deck = 0
		self.hands = {}        # pid -> [card value or "back"]
		self.discards = {}     # pid -> [card value]
		self.shift = {}        # pid -> Shift
		self.aside = 0         # face-down pile set aside at the start of the round (burned card, plus 3 removed in a 2 player game)
		self.aside_used = 0    # taken off the top of it since the round started

	def _copy_public(self, public, me):
		self.me = me
		self.names = dict(public.names)
		self.colors = dict(public.colors)
		self.alive = dict(public.alive)
		self.protected = dict(public.protected)
		self.points = dict(public.points)
		self.turn = public.turn_player_id
		self.deck = public.cards_remaining
		self.shift = {p: Shift() for p in self.names}

	def sync(self, public, hand, me):
		"""Snap to the real state (what the server says is true)."""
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
		self._copy_public(public, me)
		self.turn = None
		self.deck = deck_total
		self.discards = {p: [] for p in self.names}
		self.hands = {p: [] for p in self.names}
		self.aside = 0
		self.aside_used = 0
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
	def __init__(self, W, H, ids, me):
		self.W, self.H, self.ids, self.me = W, H, ids, me
		n = len(ids)
		self.my_h = max(80, min(260, H * 0.21))        # my cards
		self.disc_h = self.my_h * 0.72                 # discard stacks
		self.back_h = self.my_h * 0.62                 # opponents' hands
		self.disc_w = self.disc_h / CARD_ASPECT
		self.pile_h = self.disc_h * 0.75               # the deck

		# top and bottom seats keep room for their name plates, the rest of the table is spread between them
		top = self.back_h / 2 + 46
		bottom = H - (self.my_h / 2 + 46)
		self.cx, self.cy = W / 2, (top + bottom) / 2
		rx, ry = W * 0.36, (bottom - top) / 2
		self.seat = {}
		for k, pid in enumerate(ids):
			ang = math.pi / 2 + 2 * math.pi * k / n
			self.seat[pid] = (self.cx + rx * math.cos(ang), self.cy + ry * math.sin(ang))

	def hand_h(self, pid):
		return self.my_h if pid == self.me else self.back_h

	def hand_xy(self, pid, idx, count):
		sx, sy = self.seat[pid]
		gap = self.hand_h(pid) / CARD_ASPECT * 1.08
		return sx + (idx - (count - 1) / 2) * gap, sy

	def plate_xy(self, pid):
		sx, sy = self.seat[pid]
		h = self.hand_h(pid)
		return sx, (sy + h / 2 + 22) if pid == self.me else (sy - h / 2 - 22)

	def disc_center(self, pid):
		sx, sy = self.seat[pid]
		return sx + (self.cx - sx) * 0.55, sy + (self.cy - sy) * 0.55

	def disc_step(self):
		return self.disc_w * 0.34

	def disc_xy(self, pid, idx):
		# fixed slots, so a new card never moves the ones already there (a stack of 5 is centred)
		x, y = self.disc_center(pid)
		return x + (idx - 2) * self.disc_step(), y

	def deck_xy(self):
		return self.cx, self.cy

	def aside_xy(self):
		return 16 + self.disc_w / 2, 16 + self.disc_h / 2


class Sprite:
	"""A card that is moving around on top of the table. ws is the width scale, used for flips."""
	def __init__(self, key, x, y, h):
		self.key, self.x, self.y, self.h, self.ws = key, x, y, h, 1.0
