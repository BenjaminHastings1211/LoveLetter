"""
Animation recipes for the Love Letter table. No Tk here.

Each recipe returns an anim.Anim. They work on the Table the GUI draws from: a card that
is in the air is taken out of its source list when it leaves and added to its destination
when it lands, and the last step is on_commit(), which snaps the Table to the real state,
so whatever the recipes inferred can never leave the screen out of sync with the server.

Adding a new effect = write a method here that returns a Seq/Par of fly() and friends.
"""

from anim import Seq, Par, Wait, Tween, Call, Lazy, ease_in_out, ease_out
from table import Sprite, CARD_ASPECT

FLY = 0.6        # seconds for one card to cross the table
STAGGER = 0.22   # gap between cards in the deal
PAUSE = 0.3      # breather between steps of a turn


def ease_in(t):
	return t ** 3


class Scenes:
	def __init__(self, table, sprites, layout_fn, on_commit):
		self.t = table
		self.sprites = sprites          # live Sprites, drawn on top of the table by the GUI
		self.layout = layout_fn
		self.on_commit = on_commit

	# ------------------------------------------------------------ building blocks

	def flip(self, s, key_to, dur=0.3):
		"""Turn a card over where it is."""
		def turn():
			s.key = key_to
		return Seq(Tween(s, {"ws": 0.0}, dur / 2, ease_in), Call(turn), Tween(s, {"ws": 1.0}, dur / 2, ease_out))

	def move(self, s, key_to, dst, h_to, dur=FLY):
		"""Move an existing Sprite to dst and resize it. If key_to differs from its face it flips over half way.
		The face is looked at when the move starts, not when it is built, so a flip earlier in the same
		scene is taken into account."""
		def build():
			parts = [Tween(s, {"x": dst[0], "y": dst[1], "h": h_to}, dur, ease_in_out)]
			if key_to != s.key:
				parts.append(Seq(Wait(dur * 0.3), self.flip(s, key_to, dur * 0.4)))
			return Par(*parts)
		return Lazy(build)

	def fly(self, key_from, key_to, src, dst, h_from, h_to, on_land=None, dur=FLY):
		"""One card from src to dst, gone from the air once it lands."""
		s = Sprite(key_from, src[0], src[1], h_from)

		def land():
			self.sprites.remove(s)
			if on_land:
				on_land()
		return Seq(Call(lambda: self.sprites.append(s)), self.move(s, key_to, dst, h_to, dur), Call(land))

	def _hand_index(self, pid, value):
		hand = self.t.hands.get(pid) or []
		if not hand:
			return None
		if pid == self.t.me and value in hand:
			return hand.index(value)
		return len(hand) - 1

	# ------------------------------------------------------------ single moves

	def to_discard(self, pid, value):
		"""A card leaves pid's hand and lands face up on their discard pile."""
		def build():
			t, L = self.t, self.layout()
			hand = t.hands.get(pid) or []
			idx = self._hand_index(pid, value)
			if idx is None:       # nothing visible to move, just show the card
				return Call(lambda: t.discards[pid].append(value))
			count = len(hand)
			shift = t.shift[pid]
			sx, sy = L.hand_xy(pid, idx, count)
			src = (sx + shift.dx, sy)
			key_from = hand[idx]
			slide = Wait(0)
			if count == 2:        # the card that stays slides to the middle of the hand
				old_x = L.hand_xy(pid, 1 - idx, 2)[0] + shift.dx
				shift.dx = old_x - L.hand_xy(pid, 0, 1)[0]
				slide = Tween(shift, {"dx": 0.0}, FLY, ease_in_out)
			else:
				shift.dx = 0.0
			hand.pop(idx)
			dst = L.disc_xy(pid, len(t.discards[pid]))
			return Par(self.fly(key_from, value, src, dst, L.hand_h(pid), L.disc_h, lambda: t.discards[pid].append(value)), slide)
		return Lazy(build)

	def _empty_hand(self, pid):
		self.t.hands[pid] = []
		self.t.shift[pid].dx = 0.0

	def draw(self, pid, face=None, source=None):
		"""A card flies from the deck (or the top of the set-aside pile, if the deck is dry) into pid's hand.
		face is the value the viewer sees when pid is the viewer."""
		def build():
			t, L = self.t, self.layout()
			hand = t.hands[pid]
			count = len(hand)
			src_kind = source or ("deck" if t.deck > 0 else "aside")
			if src_kind == "deck":
				t.deck = max(0, t.deck - 1)
				src, h_from = L.deck_xy(), L.pile_h
			else:
				t.aside = max(0, t.aside - 1)
				t.aside_used += 1
				src, h_from = L.aside_xy(), L.disc_h
			key_to = face if (pid == t.me and face is not None) else "back"
			shift = t.shift[pid]
			slide = Wait(0)
			if count == 1:        # the card already there slides over to make room
				slide = Tween(shift, {"dx": shift.dx + L.hand_xy(pid, 0, 2)[0] - L.hand_xy(pid, 0, 1)[0]}, FLY, ease_in_out)
			dst = L.hand_xy(pid, count, count + 1)

			def land():
				hand.append(key_to)
				shift.dx = 0.0
			return Par(self.fly("back", key_to, src, dst, h_from, L.hand_h(pid), land), slide)
		return Lazy(build)

	def swap(self, a, b, new_hand):
		"""King: the two single cards trade places."""
		def build():
			t, L = self.t, self.layout()
			ha, hb = t.hands.get(a) or [], t.hands.get(b) or []
			if not ha or not hb:
				return Wait(0)
			ka, kb = ha.pop(), hb.pop()
			t.shift[a].dx = t.shift[b].dx = 0.0

			def leg(src_pid, dst_pid, key):
				to_key = new_hand[0].value if (dst_pid == t.me and new_hand) else "back"
				return self.fly(key, to_key, L.hand_xy(src_pid, 0, 1), L.hand_xy(dst_pid, 0, 1), L.hand_h(src_pid), L.hand_h(dst_pid),
					lambda: t.hands[dst_pid].append(to_key))
			return Par(leg(a, b, ka), leg(b, a, kb))
		return Lazy(build)

	def compare(self, a, b, ev):
		"""Baron: both hand cards go to the middle (face up only if it is yours), grow, then the loser's
		card turns over and goes to their discard pile and the winner's goes back to their hand."""
		def build():
			t, L = self.t, self.layout()
			ha, hb = t.hands.get(a) or [], t.hands.get(b) or []
			if not ha or not hb:
				return Wait(0)
			cards = []
			for pid, hand, side in ((a, ha, -1), (b, hb, 1)):
				key = hand.pop()
				t.shift[pid].dx = 0.0
				x, y = L.hand_xy(pid, 0, 1)
				cards.append({"pid": pid, "key": key, "side": side, "s": Sprite(key, x, y, L.hand_h(pid))})
			mid_h = L.disc_h * 1.15
			big_h = mid_h * 1.3
			gap = big_h / CARD_ASPECT * 0.62
			cx, cy = L.cx, L.cy

			def to_middle(c):
				return self.move(c["s"], c["key"], (cx + c["side"] * gap, cy), mid_h)

			def grow(c):
				return Tween(c["s"], {"h": big_h}, 0.35, ease_out)

			def leave(c):
				pid, s = c["pid"], c["s"]
				if ev.discard_by == pid:       # the loser: turns face up and goes on their pile
					value, dst, h = ev.discard, L.disc_xy(pid, len(t.discards[pid])), L.disc_h
					def land():
						self.sprites.remove(s)
						t.discards[pid].append(value)
					return Seq(self.move(s, value, dst, h), Call(land))
				def back():                    # the winner (or both, on a tie) go back to the hand
					self.sprites.remove(s)
					t.hands[pid].append(c["key"])
				return Seq(self.move(s, c["key"], L.hand_xy(pid, 0, 1), L.hand_h(pid)), Call(back))

			return Seq(
				Call(lambda: self.sprites.extend(c["s"] for c in cards)),
				Par(*[to_middle(c) for c in cards]),
				Wait(0.15),
				Par(*[grow(c) for c in cards]),
				Wait(0.7),
				Par(*[leave(c) for c in cards]))
		return Lazy(build)

	def peek(self, target, ev):
		"""Priest: the target's card goes to the middle and grows. Only the player who played the Priest is
		told what it is (ev.revealed_value), for them it turns face up; everyone else sees it stay face down."""
		def build():
			t, L = self.t, self.layout()
			hand = t.hands.get(target) or []
			if not hand:
				return Wait(0)
			key = hand.pop()
			t.shift[target].dx = 0.0
			x, y = L.hand_xy(target, 0, 1)
			s = Sprite(key, x, y, L.hand_h(target))
			mid = (L.cx, L.cy)
			big_h = L.disc_h * 1.15 * 1.3
			steps = [Call(lambda: self.sprites.append(s)),
				self.move(s, key, mid, L.disc_h * 1.15),
				Wait(0.15),
				Tween(s, {"h": big_h}, 0.35, ease_out)]
			if ev.revealed_value is not None:
				steps += [Wait(0.15), self.flip(s, ev.revealed_value, 0.3), Wait(1.2)]
			else:
				steps.append(Wait(0.7))

			def back():
				self.sprites.remove(s)
				hand.append(key)
			steps += [self.move(s, key, L.hand_xy(target, 0, 1), L.hand_h(target)), Call(back)]
			return Seq(*steps)
		return Lazy(build)

	def showdown(self, result, public, hand, me):
		"""The deck is out and the hands are compared. In seat order each card grows over its owner's seat and
		turns face up, then the losing cards go to their piles, the winner's card hangs a bit longer, moves to
		the middle to show who won, and finally goes to its pile too."""
		shown = result.showdown
		winners = set(result.winners)

		def build():
			t, L = self.t, self.layout()
			order = [p for p in t.order() if p in shown]
			cards = {}
			big_h = L.disc_h * 1.5

			def spot(pid):
				sx, sy = L.seat[pid]
				return sx + (L.cx - sx) * 0.3, sy + (L.cy - sy) * 0.3

			def reveal(pid):
				def b():
					hand_ = t.hands.get(pid) or []
					key = hand_.pop() if hand_ else "back"
					t.shift[pid].dx = 0.0
					x, y = L.hand_xy(pid, 0, 1)
					s = Sprite(key, x, y, L.hand_h(pid))
					cards[pid] = s
					self.sprites.append(s)
					return self.move(s, shown[pid], spot(pid), big_h, 0.7)
				return Lazy(b)

			def to_pile(pid):
				def b():
					s = cards[pid]

					def land():
						self.sprites.remove(s)
						t.discards[pid].append(shown[pid])
					return Seq(self.move(s, shown[pid], L.disc_xy(pid, len(t.discards[pid])), L.disc_h), Call(land))
				return Lazy(b)

			win = [p for p in order if p in winners]
			lose = [p for p in order if p not in winners]
			gap = big_h / CARD_ASPECT * 1.3

			def to_middle(i, pid):
				return Lazy(lambda: self.move(cards[pid], shown[pid], (L.cx + (i - (len(win) - 1) / 2) * gap, L.cy), big_h * 1.2, 0.8))

			steps = []
			for p in order:
				steps += [reveal(p), Wait(0.55)]
			steps.append(Wait(0.6))
			if lose:
				steps.append(Par(*[to_pile(p) for p in lose]))
			if win:
				steps += [Wait(0.9), Par(*[to_middle(i, p) for i, p in enumerate(win)]), Wait(1.5), Par(*[to_pile(p) for p in win])]

			def finish():
				self.on_commit(public, hand, me)
				# the real state has no record of the compared cards, keep them on the piles until the next round
				for pid, value in shown.items():
					t.discards[pid].append(value)
					t.hands[pid] = []
			steps.append(Call(finish))
			return Seq(*steps)
		return Lazy(build)

	def to_aside(self):
		"""A face down card from the deck onto the set-aside pile (burned card, or one of the removed cards)."""
		def build():
			t, L = self.t, self.layout()
			t.deck = max(0, t.deck - 1)
			return self.fly("back", "back", L.deck_xy(), L.aside_xy(), L.pile_h, L.disc_h, lambda: setattr(t, "aside", t.aside + 1))
		return Lazy(build)

	# ------------------------------------------------------------ whole scenes

	def deal(self, public, hand, me):
		"""Start of a round: the set-aside pile (1 card, 4 in a 2 player game), one card each, then the first player's draw."""
		ids = list(public.names)
		extras = 3 if len(ids) == 2 else 0
		first = public.turn_player_id
		total = public.cards_remaining + len(ids) + 1 + extras + (1 if first is not None else 0)

		cards = [self.to_aside() for _ in range(1 + extras)]
		for pid in ids:
			cards.append(self.draw(pid, hand[0].value if (pid == me and hand) else None, "deck"))

		steps = [Call(lambda: self.t.begin_round(public, me, total)),
			Par(*[Seq(Wait(i * STAGGER), c) for i, c in enumerate(cards)])]
		if first is not None:
			steps += [Wait(PAUSE), self.draw(first, hand[-1].value if (first == me and hand) else None, "deck")]
		steps.append(Call(lambda: self.on_commit(public, hand, me)))
		return Seq(*steps)

	def play(self, ev, public, hand, me):
		"""A card is played: it flies to the pile and turns face up, then whatever it did
		(swap, Priest peek, Baron comparison, forced discard, replacement draw), then the next player draws.
		public/hand are the state after the event."""
		steps = [self.to_discard(ev.pid, ev.card_value)]
		if ev.swap and ev.target_pid is not None:
			steps += [Wait(PAUSE), self.swap(ev.pid, ev.target_pid, hand)]
		if ev.card_value == 2 and ev.target_pid is not None:
			steps += [Wait(PAUSE), self.peek(ev.target_pid, ev)]
		if ev.card_value == 3 and ev.target_pid is not None:
			steps += [Wait(PAUSE), self.compare(ev.pid, ev.target_pid, ev)]    # also puts the loser on their pile
		elif ev.card_value == 8:
			# playing the Joker: the server reports the Joker itself as the discard, it is already on the pile.
			# Whatever else the player held is thrown away unseen, drop it from the hand now (not a second discard).
			steps.append(Call(lambda: self._empty_hand(ev.pid)))
		elif ev.discard_by is not None and ev.discard is not None:
			steps += [Wait(PAUSE), self.to_discard(ev.discard_by, ev.discard)]
			if ev.card_value == 5 and ev.eliminated is None and ev.target_pid is not None:
				steps += [Wait(PAUSE), self.draw(ev.target_pid, hand[0].value if (ev.target_pid == me and hand) else None)]
		nxt = public.turn_player_id
		if nxt is not None:
			steps += [Wait(PAUSE), self.draw(nxt, hand[-1].value if (nxt == me and hand) else None, "deck")]
		steps.append(Call(lambda: self.on_commit(public, hand, me)))
		return Seq(*steps)
