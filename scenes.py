"""
Animation recipes for the Love Letter table. No Tk here.

Each recipe returns an anim.Anim. They work on the Table the GUI draws from: a card that
is in the air is taken out of its source list when it leaves and added to its destination
when it lands, and the last step is on_commit(), which snaps the Table to the real state,
so whatever the recipes inferred can never leave the screen out of sync with the server.

Adding a new effect = write a method here that returns a Seq/Par of fly() and friends.
"""

from anim import Seq, Par, Wait, Tween, Call, Lazy, ease_in_out, ease_out
from table import Sprite, TextSprite, Num, CARD_ASPECT

FLY = 0.6        # seconds for one card to cross the table
STAGGER = 0.22   # gap between cards in the deal
PAUSE = 0.3      # breather between steps of a turn
GATHER_SEAT_GAP = 0.3   # gathering the cards back to the deck: seconds between one seat's cards starting and the next seat's
GATHER_CARD_GAP = 0.06  # ... and between the cards of one seat
SHOWN_H = 1.5    # height, in card heights, of a card hovering over the middle of a mat (peek, accusation)


def ease_in(t):
	return t ** 3


class Scenes:
	def __init__(self, table, sprites, layout_fn, on_commit, log=None, say=None):
		self.t = table
		self.sprites = sprites          # live Sprites, drawn on top of the table by the GUI
		self.layout = layout_fn
		self.on_commit = on_commit
		self.log = log or (lambda text: None)   # a line for the log, written when the scene gets to it
		self.say = say or (lambda msg: None)    # a chat message that belongs to a play, shown when the scene gets to it
		self.parked = {}                # pid -> (Sprite, face): a winner's card left in the middle by a play that ended the round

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

	def to_discard(self, pid, value, index=None):
		"""A card leaves pid's hand and lands face up on their discard pile. `index` says which card in the
		hand when the caller knows (two cards of the same value)."""
		def build():
			t, L = self.t, self.layout()
			hand = t.hands.get(pid) or []
			idx = index if (index is not None and index < len(hand)) else self._hand_index(pid, value)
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
			return Par(self.fly(key_from, value, src, dst, L.hand_h(pid), L.card_h, lambda: t.discards[pid].append(value)), slide)
		return Lazy(build)

	def to_hand(self, pid, value, index):
		"""The opposite of to_discard: the card on top of pid's discard pile goes back into their hand at `index`
		(a play that was only previewed on this screen is taken back)."""
		def build():
			t, L = self.t, self.layout()
			pile = t.discards.get(pid) or []
			if not pile or pile[-1] != value:
				return Wait(0)
			src = L.disc_xy(pid, len(pile) - 1)
			pile.pop()
			hand = t.hands[pid]
			count = len(hand)
			idx = min(index, count)
			shift = t.shift[pid]
			slide = Wait(0)
			if count == 1:        # the card that stayed makes room
				slide = Tween(shift, {"dx": shift.dx + L.hand_xy(pid, 1 - idx, 2)[0] - L.hand_xy(pid, 0, 1)[0]}, FLY, ease_in_out)
			dst = L.hand_xy(pid, idx, count + 1)

			def land():
				hand.insert(idx, value)
				shift.dx = 0.0
			return Par(slide, self.fly(value, value, src, dst, L.card_h, L.hand_h(pid), land))    # slide first: land() resets the offset, it must run last
		return Lazy(build)

	def draw(self, pid, face=None, source=None):
		"""A card flies from the deck (or the top of the set-aside pile, if the deck is dry) into pid's hand.
		face is the value the viewer sees when pid is the viewer."""
		def build():
			t, L = self.t, self.layout()
			hand = t.hands[pid]
			count = len(hand)
			src_kind = source or ("deck" if t.deck > 0 else "aside")
			# the card leaves from the top of its stack, which then gets one card shorter
			if src_kind == "deck":
				src, h_from = L.stack_top(L.deck_xy(), t.deck), L.card_h
				t.deck = max(0, t.deck - 1)
			else:
				src, h_from = L.stack_top(L.aside_xy(), t.aside), L.card_h
				t.aside = max(0, t.aside - 1)
				t.aside_used += 1
			key_to = face if (pid == t.me and face is not None) else "back"
			shift = t.shift[pid]
			slide = Wait(0)
			if count == 1:        # the card already there slides over to make room
				slide = Tween(shift, {"dx": shift.dx + L.hand_xy(pid, 0, 2)[0] - L.hand_xy(pid, 0, 1)[0]}, FLY, ease_in_out)
			dst = L.hand_xy(pid, count, count + 1)

			def land():
				hand.append(key_to)
				shift.dx = 0.0
			return Par(slide, self.fly("back", key_to, src, dst, h_from, L.hand_h(pid), land))     # slide first: land() resets the offset, it must run last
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

	def release_parked(self):
		"""Drop a card left in the middle when the showdown that should have picked it up is not going to happen."""
		for sprite, _ in self.parked.values():
			if sprite in self.sprites:
				self.sprites.remove(sprite)
		self.parked.clear()

	def face_off(self, who, known, losers, winners, staged, home, sequential, park=False, secret=(), grow_winners=True):
		"""Cards are turned over and compared: the one place Baron and the end of the round share.

		who         player ids whose single hand card is shown, in order
		known       {pid: value} the values this viewer gets to see; a card that is not here (or None) stays face
		            down, except one that is already face up in the viewer's own hand
		losers      their cards, face up, go onto their own discard pile
		winners     their cards grow and move to the middle, stay a while, then go home
		staged      "middle" (side by side in the middle) or "seats" (big, over their own seat) for the first showing
		home        "pile": the winners' cards go to their discard pile too; "hand": back to their hand
		sequential  turn them over one at a time, in order, to build up suspense
		park        the play that this is part of has ended the round: the winners' cards are left in the middle
		            (self.parked) for the end-of-round showdown to pick up, instead of going home
		secret      pids whose card stays face down in the middle even though it is in `known`; it turns over on its
		            way to the pile (a Baron the viewer only watches: compared in secret, the loser's card is shown when it goes)
		grow_winners  False: once the losers are gone the winners' cards just go home, without the extra showing in the
		            middle (a Baron that does not end the round)
		A lone card (the last player standing) goes straight to the middle: face up, big, held, then home.
		"""
		def build():
			t, L = self.t, self.layout()
			big_h = L.card_h * 1.5
			gap = big_h / CARD_ASPECT * 1.3
			n = len(who)
			single = n == 1
			cards = {}       # pid -> (sprite, face it had in the hand)

			def stage(i, pid):
				if staged == "seats":      # over the middle of their own mat, like a peek or an accusation
					return L.mat_center(pid)
				return L.cx + (i - (n - 1) / 2) * gap, L.cy

			def value_of(pid):
				v = known.get(pid)
				if v is None:
					key = cards[pid][1]
					v = key if isinstance(key, int) else None     # my own card is already face up
				return v

			def lift(i, pid):
				def b():
					if pid in self.parked:       # already out on the table from the play that ended the round
						s, key = self.parked.pop(pid)
						cards[pid] = (s, key)
					else:
						hand = t.hands.get(pid) or []
						key = hand.pop() if hand else "back"
						t.shift[pid].dx = 0.0
						x, y = L.hand_xy(pid, 0, 1)
						s = Sprite(key, x, y, L.hand_h(pid))
						cards[pid] = (s, key)
						self.sprites.append(s)
					v = value_of(pid)
					face = v if v is not None and pid not in secret else s.key
					return self.move(s, face, stage(i, pid), big_h * (1.2 if single and staged != "seats" else 1), 0.7)
				return Lazy(b)

			def to_pile(pid):
				def b():
					s = cards[pid][0]
					v = value_of(pid)
					face = v if v is not None else s.key

					def land():
						self.sprites.remove(s)
						t.discards[pid].append(face)
					return Seq(self.move(s, face, L.disc_xy(pid, len(t.discards[pid])), L.card_h), Call(land))
				return Lazy(b)

			def to_middle(i, pid):
				# also the moment a card nobody has seen yet gets turned over (a Baron winner's, for the others)
				def b():
					v = value_of(pid)
					s = cards[pid][0]
					return self.move(s, v if v is not None else s.key, (L.cx + (i - (len(winners) - 1) / 2) * gap, L.cy), big_h * 1.2, 0.8)
				return Lazy(b)

			def go_home(pid):
				def b():
					s, key = cards[pid]
					if home == "pile":
						return to_pile(pid)

					def back():
						self.sprites.remove(s)
						t.hands[pid].append(key)
					return Seq(self.move(s, key, L.hand_xy(pid, 0, 1), L.hand_h(pid)), Call(back))
				return Lazy(b)

			steps = []
			if single:
				# the last one standing: no building up, straight to the middle and held there
				steps += [lift(0, who[0]), Wait(1.5)]
				steps.append(Par(*[go_home(p) if p in winners else to_pile(p) for p in who]))
				return Seq(*steps)
			if sequential:
				for i, pid in enumerate(who):
					steps += [lift(i, pid), Wait(0.55)]
			else:
				steps += [Par(*[lift(i, pid) for i, pid in enumerate(who)]), Wait(0.55)]
			steps.append(Wait(0.6))
			if losers:
				steps.append(Par(*[to_pile(p) for p in losers]))
			if winners and park:
				# the round is over: the winner's card stays where it is, the showdown carries on from here
				def leave_out():
					for p in winners:
						self.parked[p] = cards[p]
				steps += [Wait(0.4), Call(leave_out)]
			elif winners and grow_winners:
				steps += [Wait(0.9), Par(*[to_middle(i, p) for i, p in enumerate(winners)]), Wait(1.5), Par(*[go_home(p) for p in winners])]
			elif winners:
				steps += [Wait(0.3), Par(*[go_home(p) for p in winners])]
			return Seq(*steps)
		return Lazy(build)

	def compare(self, a, b, ev, park=False):
		"""Baron: both cards go to the middle and turn over (the ones this viewer is allowed to see; between two other
		players both stay face down), the loser's goes to their pile (turning over on the way), the winner's grows and stays in the middle a while and then goes back to their hand.
		The two players involved see each other's card, everybody else only sees the loser's."""
		known = {}
		if ev.revealed_value is not None:
			known[b] = ev.revealed_value
		if ev.shown_to_target is not None:
			known[a] = ev.shown_to_target
		if ev.discard_by is not None:
			known[ev.discard_by] = ev.discard
		loser = ev.discard_by
		winners = [p for p in (a, b) if p != loser]      # a tie has no loser: both cards stay and go back
		# a Baron between two others is compared in secret: both cards stay face down in the middle, the loser's
		# turns over as it goes to the pile
		secret = [loser] if loser is not None and self.t.me not in (a, b) else []
		return self.face_off([a, b], known, [loser] if loser is not None else [], winners, "middle", "hand", False, park, secret, grow_winners=False)

	def peek(self, target, ev):
		"""Priest: the target's card goes over the mat of the player looking at it and grows. Only the player who played the Priest is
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
			big_h = L.card_h * SHOWN_H * 1.15
			# hovers over the middle of the mat of the player looking at it, so everyone can see who is peeking
			spot = L.mat_center(ev.pid)
			steps = [Call(lambda: self.sprites.append(s)),
				self.move(s, key, spot, L.card_h * SHOWN_H),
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

	def accuse(self, ev):
		"""Guard: the accused player's card rises over their own mat with a ? on it, a suspenseful pause, and then
		the guess is judged. Right: the card turns over and goes to their discard pile. Wrong: a red X lands on it
		and it goes back to their hand."""
		target = ev.target_pid

		def build():
			t, L = self.t, self.layout()
			mine = target == t.me      # no ? or X for me, I already know
			hand = t.hands.get(target) or []
			if not hand:
				return Wait(0)
			key = hand.pop()
			t.shift[target].dx = 0.0
			x, y = L.hand_xy(target, 0, 1)
			s = Sprite(key, x, y, L.hand_h(target))
			up_h = L.card_h * SHOWN_H
			steps = [Call(lambda: self.sprites.append(s)),
				self.move(s, key, L.mat_center(target), up_h),
				Call(lambda: setattr(s, "badge", "accuse") if not mine else None), Wait(1.4)]

			if ev.guess_correct:
				value = ev.guessed_value

				def land():
					self.sprites.remove(s)
					t.discards[target].append(value)
				# my own card is already face up, so it is not turned over, but it waits as long as it would for a watcher
				steps += [Call(lambda: setattr(s, "badge", None)), Wait(0.4) if mine else self.flip(s, value, 0.4), Wait(0.7),
					Lazy(lambda: self.move(s, value, L.disc_xy(target, len(t.discards[target])), L.card_h)), Call(land)]
			else:
				def back():
					self.sprites.remove(s)
					hand.append(key)
				steps += [Call(lambda: setattr(s, "badge", "wrong") if not mine else None), Wait(1.1), Call(lambda: setattr(s, "badge", None)),
					self.move(s, key, L.hand_xy(target, 0, 1), L.hand_h(target)), Call(back)]
			return Seq(*steps)
		return Lazy(build)

	def showdown(self, result, public, hand, me):
		"""The round is over. In seat order each remaining card grows over its owner's seat and turns face up, then the
		losing cards go to their piles, the winner's grows, stays in the middle a while and goes to its pile too."""
		shown = result.showdown
		winners = set(result.winners)

		def build():
			t = self.t
			order = [p for p in t.order() if p in shown]
			steps = [self.fade_out(list(t.protected)),               # protection is over, its shields fade away
				Call(lambda: setattr(t, "showdown", True)),
				self.face_off(order, shown, [p for p in order if p not in winners], [p for p in order if p in winners], "seats", "pile", True),
				Wait(PAUSE), self.award_all(public=public)]

			def finish():
				self.on_commit(public, hand, me)
				# the real state has no record of the compared cards, keep them on the piles until the next round
				for pid, value in shown.items():
					t.discards[pid].append(value)
					t.hands[pid] = []
			steps.append(Call(finish))
			return Seq(*steps)
		return Lazy(build)

	def protect(self, pid):
		"""Handmaid: the shield fades in over the player's mat while the card is played."""
		def build():
			t = self.t
			fade = Num(0.0)
			t.shield_fade[pid] = fade
			t.protected[pid] = True
			return Seq(Tween(fade, {"v": 1.0}, 0.8, ease_out), Call(lambda: t.shield_fade.pop(pid, None)))
		return Lazy(build)

	def fade_out(self, pids):
		"""The shields of these players fade away (those that are not showing one are skipped), then they are unprotected."""
		def build():
			t = self.t
			steps = []
			for pid in pids:
				if not t.protected.get(pid) or not t.alive.get(pid, True):     # no shield on screen, nothing to fade
					continue
				fade = Num(1.0)
				t.shield_fade[pid] = fade

				def done(pid=pid):
					t.protected[pid] = False
					t.shield_fade.pop(pid, None)
				steps.append(Seq(Tween(fade, {"v": 0.0}, 0.6, ease_in), Call(done)))
			return Par(*steps) if steps else Wait(0)
		return Lazy(build)

	def fade_lost(self, public):
		"""fade_out for everyone the server no longer calls protected."""
		return Lazy(lambda: self.fade_out([p for p in self.t.protected if not public.protected.get(p, False)]))

	def award(self, pid, slot=0):
		"""One point: a "+1" grows over the player's mat, glides to their row on the scoreboard, and the score
		goes up when it arrives. `slot` shifts where it starts so several for the same player do not sit on top
		of each other."""
		def build():
			t, L = self.t, self.layout()

			def add_point():
				t.shown_points[pid] = t.shown_points.get(pid, 0) + 1

			if pid not in L.seat:
				return Call(add_point)
			x0, y0, x1, y1 = L.mat(pid)
			sx, sy = (x0 + x1) / 2 + slot * 46, (y0 + y1) / 2
			ex, ey = L.board_score_xy(pid)
			sp = TextSprite("+1", sx, sy, 14)
			flash = t.flash[pid]

			def land():
				self.sprites.remove(sp)
				add_point()
			return Seq(
				Call(lambda: self.sprites.append(sp)),
				Tween(sp, {"size": 52, "y": sy - 36}, 0.45, ease_out),        # pops up big over the mat
				Wait(0.2),
				Tween(sp, {"x": ex, "y": ey, "size": 24}, 0.8, ease_in_out),  # glides over to the scoreboard
				Call(land),
				Tween(flash, {"v": 1.0}, 0.12, ease_out),                     # the score flashes as it goes up
				Tween(flash, {"v": 0.0}, 0.5))
		return Lazy(build)

	def award_all(self, awards=None, public=None):
		"""Points as separate +1s: one after the other for the same player (so they never pile up) and slightly
		staggered between players. awards = {pid: how many}; if it is not given, whatever public.points is
		ahead of the scoreboard (looked at when this is reached, so earlier +1s are already counted)."""
		def build():
			t = self.t
			got = awards if awards is not None else {p: v - t.shown_points.get(p, 0) for p, v in public.points.items()}
			steps = []
			for i, (pid, n) in enumerate([(p, n) for p, n in got.items() if n > 0]):
				steps.append(Seq(Wait(i * 0.25), *[Seq(self.award(pid, k), Wait(0.3)) for k in range(n)]))
			return Par(*steps) if steps else Wait(0)
		return Lazy(build)

	def to_aside(self):
		"""A face down card from the deck onto the set-aside pile (burned card, or one of the removed cards)."""
		def build():
			t, L = self.t, self.layout()
			src = L.stack_top(L.deck_xy(), t.deck)
			t.deck = max(0, t.deck - 1)
			# lands on top of the pile, counting the cards still on their way so each gets its own layer
			dst = L.stack_top(L.aside_xy(), t.aside + t.aside_incoming + 1)
			t.aside_incoming += 1

			def land():
				t.aside += 1
				t.aside_incoming -= 1
			return self.fly("back", "back", src, dst, L.card_h, L.card_h, land)
		return Lazy(build)

	# ------------------------------------------------------------ whole scenes

	def gather(self):
		"""Before a new round: every card left on the table (discard piles, the set-aside pile, anything still in a
		hand) runs back to the draw pile, turning face down on the way. The deck count goes up as each lands.
		Nothing to do, and nothing shown, when the table is already empty (the first round of a game)."""
		def build():
			t, L = self.t, self.layout()
			groups = []       # one list per seat, in seat order (clockwise from the viewer), the set-aside pile last: (key it has now, where it is, size)
			for pid in t.order():
				cards = []
				for j, v in enumerate(t.discards.get(pid) or []):
					cards.append((v, L.disc_xy(pid, j), L.card_h))
				hand = t.hands.get(pid) or []
				for j, key in enumerate(hand):
					cards.append((key, L.hand_xy(pid, j, len(hand)), L.hand_h(pid)))
				if cards:
					groups.append(cards)
			aside = t.aside
			if aside:
				groups.append([("back", L.stack_top(L.aside_xy(), aside - k), L.card_h) for k in range(aside)])
			if not groups:
				return Wait(0)
			cards = [(key, src, h, g * GATHER_SEAT_GAP + j * GATHER_CARD_GAP) for g, group in enumerate(groups) for j, (key, src, h) in enumerate(group)]
			# they are all in the air now, so take them off the table
			for pid in list(t.discards):
				t.discards[pid] = []
			for pid in list(t.hands):
				t.hands[pid] = []
				t.shift[pid].dx = 0.0
			t.aside = 0
			base = t.deck

			def landed():
				t.deck += 1
			flights = []
			for i, (key, src, h, delay) in enumerate(cards):
				dst = L.stack_top(L.deck_xy(), base + i + 1)       # each one lands on top of the last
				# the card is taken off the table above, so it is put in the air at once: one that waits its turn to fly
				# (the set-aside card is the last) stays where it was instead of vanishing and popping back
				s = Sprite(key, src[0], src[1], h)
				self.sprites.append(s)

				def land(s=s):
					self.sprites.remove(s)
					landed()
				flights.append(Seq(Wait(delay), self.move(s, "back", dst, L.card_h), Call(land)))
			return Seq(Par(*flights), Wait(0.3))
		return Lazy(build)

	def deal(self, public, hand, me):
		"""Start of a round: the set-aside pile (1 card, 4 in a 2 player game), one card each, then the first player's draw."""
		ids = list(public.names)
		extras = 3 if len(ids) == 2 else 0
		first = public.turn_player_id
		total = public.cards_remaining + len(ids) + 1 + extras + (1 if first is not None else 0)

		cards = [self.to_aside() for _ in range(1 + extras)]
		for pid in ids:
			cards.append(self.draw(pid, hand[0].value if (pid == me and hand) else None, "deck"))

		steps = [Call(self.release_parked), self.gather(), Call(lambda: self.t.begin_round(public, me, total)),
			Par(*[Seq(Wait(i * STAGGER), c) for i, c in enumerate(cards)])]
		if first is not None:
			steps += [Wait(PAUSE), self.draw(first, hand[-1].value if (first == me and hand) else None, "deck")]
		steps.append(Call(lambda: self.on_commit(public, hand, me)))
		return Seq(*steps)

	def play(self, ev, public, hand, me, text=None, skip_play=False, say=None):
		"""A card is played: it flies to the pile and turns face up, then whatever it did
		(swap, Priest peek, Baron comparison, forced discard, replacement draw). Then its line goes in the log
		(`text`), a point it earned flies to the scoreboard, and the next player draws.
		public/hand are the state after the event."""
		# skip_play: this screen already showed the card going to the pile when it was played (see the GUI's preview)
		steps = [] if skip_play else [self.to_discard(ev.pid, ev.card_value)]
		if ev.swap and ev.target_pid is not None:
			steps += [Wait(PAUSE), self.swap(ev.pid, ev.target_pid, hand)]
		if ev.card_value == 2 and ev.target_pid is not None:
			steps += [Wait(PAUSE), self.peek(ev.target_pid, ev)]
		# a Baron that leaves one player standing ends the round: its winner's card is not sent home, the showdown
		# that follows carries on with it
		ends_round = ev.card_value == 3 and ev.discard_by is not None and public.players_remaining <= 1
		if ev.card_value == 1 and ev.target_pid is not None and ev.guessed_value is not None:
			# the card is on the pile: now the player says what they think, then the accusation plays out
			steps += [Wait(PAUSE)] + ([Call(lambda: self.say(say))] if say else []) + [self.accuse(ev)]      # accuse also puts a correctly guessed card on its owner's pile
		elif ev.card_value == 3 and ev.target_pid is not None:
			steps += [Wait(PAUSE), self.compare(ev.pid, ev.target_pid, ev, park=ends_round)]    # also puts the loser on their pile
		elif ev.discard_by is not None and ev.discard is not None:
			steps += [Wait(PAUSE), self.to_discard(ev.discard_by, ev.discard)]
			if ev.card_value == 5 and ev.eliminated is None and ev.target_pid is not None:
				steps += [Wait(PAUSE), self.draw(ev.target_pid, hand[0].value if (ev.target_pid == me and hand) else None)]
		if ev.card_value == 4:       # Handmaid: protection starts as the card lands
			steps += [Wait(0.1), self.protect(ev.pid)]
		# the action has played out: now say what happened, and score it
		if text:
			steps.append(Call(lambda: self.log(text)))
		if ev.point_for is not None:      # a Guard hit; the round win (if this ended the round) comes with the showdown
			steps += [Wait(PAUSE / 2), self.award_all({ev.point_for: 1})]
		nxt = public.turn_player_id
		# a shield whose protection ends now (the Handmaid's player is up again) fades out as their turn begins
		if nxt is not None:
			steps += [Wait(PAUSE), Par(self.fade_lost(public), self.draw(nxt, hand[-1].value if (nxt == me and hand) else None, "deck"))]
		else:
			steps.append(self.fade_lost(public))

		def commit():
			t = self.t
			if ends_round:
				# a card is parked in the middle: snapping the hands to the real state now would put it back in
				# its owner's hand too, so only take what is not on show (who is out, whose turn); the showdown
				# right after commits everything
				t.alive.update(public.alive)
				t.protected.update(public.protected)
				t.turn = public.turn_player_id
				return
			# the real points may already include the round win, the scoreboard waits for the showdown to show it
			keep = dict(t.shown_points)
			self.on_commit(public, hand, me)
			t.shown_points = keep
		steps.append(Call(commit))
		return Seq(*steps)
