"""
Belief tracker: what do the other players probably hold?

One Belief per bot per round. It keeps a pool of weighted "worlds" (particles). A world is one complete guess of the
card every living opponent holds. Worlds are always consistent with the cards that are still unseen (the full deck
minus the public discards minus your own hand), so the opponents' distributions stay coupled: if two Guards are
accounted for, no world gives a third player a Guard that does not exist. Each game event edits the pool:

	Priest / Baron you took part in   the revealed card is certain, drop the worlds that disagree
	Guard miss                        drop the worlds where the target holds the guessed value
	any discard that is shown         the owner's hand was exactly that card, drop the worlds that disagree
	Prince                            after the discard the target holds a fresh draw (the one true reset)
	King                              swap the two players' cards in every world (you learn one side for sure)
	Baron you only watched            the loser's card is public, the winner holds more; a tie means equal cards
	a play                            the player drew a card and kept one of {old, new}. Both possibilities are kept,
	                                  weighted by how likely they were to play that card from that pair. So a known
	                                  card fades towards the prior instead of being forgotten.

Use:
	belief = Belief(my_pid)
	belief.start_round(hand, public)                 # "round_start" message
	belief.on_turn(hand, public)                     # "turn" message (hand has the drawn card)
	belief.on_event(event, public, hand)             # "event" message, event already redacted for you
	belief.distribution(pid)                         # {value: probability}

Known simplification: a drawn card is modelled as coming from every unseen card that is not in an opponent's hand,
which includes the one card set aside at the start of the round. That is a small error, not worth the bookkeeping.
"""

import random
from collections import Counter

from Deck import CARD_DISTRIBUTION

FULL_DECK = Counter({value: count for value, count in enumerate(CARD_DISTRIBUTION, 1)})

GUARD, PRIEST, BARON, HANDMAID, PRINCE, KING, COUNTESS, PRINCESS = range(1, 9)

PLAY_LOWER = 0.7        # holding two different cards, how often a typical player plays the lower one
PLAY_PRINCESS = 0.02    # ... and how often they throw away the Princess (the Joker) on purpose


# chance that a player holding exactly the cards a and b plays a card of value `played`
def play_likelihood(a, b, played):
	if played not in (a, b):
		return 0.0
	if a == b:
		return 1.0
	if COUNTESS in (a, b) and (PRINCE in (a, b) or KING in (a, b)):
		return 1.0 if played == COUNTESS else 0.0   # forced by the rules
	other = b if played == a else a
	if played == PRINCESS:
		return PLAY_PRINCESS
	if other == PRINCESS:
		return 1.0 - PLAY_PRINCESS
	return PLAY_LOWER if played < other else 1.0 - PLAY_LOWER


def _values(hand):
	return [getattr(card, "value", card) for card in hand]


def _unseen(public, hand):
	return FULL_DECK - Counter(public.discard_pile) - Counter(_values(hand))


class Belief:
	def __init__(self, my_pid, particles=500, rng=None):
		self.me = my_pid
		self.n = particles
		self.rng = rng if rng is not None else random.Random()
		self.hand = []              # my hand values, as last reported
		self.unseen = Counter()     # values not in my hand and not discarded
		self.worlds = []            # [weight, {pid: value}]

	# ------------------------------------------------------------ messages

	def start_round(self, hand, public):
		self.hand = _values(hand)
		self.unseen = _unseen(public, hand)
		self._reinit(public)

	def on_turn(self, hand, public):
		self.hand = _values(hand)
		self.unseen = _unseen(public, hand)
		self._keep_valid()

	def on_event(self, event, public, hand):
		me, p = self.me, event.pid
		unseen = Counter(self.unseen)
		new_hand = _values(hand)

		# the player drew a card and played `card_value`: what did they keep?
		if p != me and any(p in hands for _, hands in self.worlds):
			self._transition(p, event.card_value, unseen)
		if p != me and unseen[event.card_value] > 0:
			unseen[event.card_value] -= 1

		target = event.target_pid
		card = event.card_value

		if card == GUARD and target is not None and target != me and event.guess_correct is False:
			self._require(target, lambda v: v != event.guessed_value)

		elif card == PRIEST and p == me and event.revealed_value is not None:
			self._require(target, lambda v: v == event.revealed_value)

		elif card == BARON and target is not None:
			if p == me and event.revealed_value is not None:
				self._require(target, lambda v: v == event.revealed_value)
			elif target == me and event.shown_to_target is not None:
				self._require(p, lambda v: v == event.shown_to_target)
			elif p != me and target != me and event.eliminated is None:
				self._require_equal(p, target)       # nobody lost, so the cards tie

		elif card == KING and target is not None:
			self._king(p, target, new_hand)

		if event.discard is not None:
			self._discarded(event, unseen)

		self.hand = new_hand
		self.unseen = _unseen(public, hand)
		self._keep_valid()
		if not self.worlds:
			self._reinit(public)

	# ------------------------------------------------------------ queries

	def distribution(self, pid):
		counts = Counter()
		for weight, hands in self.worlds:
			if pid in hands:
				counts[hands[pid]] += weight
		total = sum(counts.values())
		return {v: w / total for v, w in sorted(counts.items())} if total else {}

	def known(self, pid):
		dist = self.distribution(pid)
		return next((v for v, p in dist.items() if p > 0.999), None)

	def sample_world(self):
		"""one complete guess {pid: value} of everyone's hand, picked by weight (for look-ahead / simulation)"""
		weights = [w for w, _ in self.worlds]
		return dict(self.rng.choices(self.worlds, weights)[0][1]) if self.worlds else {}

	# ------------------------------------------------------------ world edits

	def _reinit(self, public):
		opponents = [pid for pid, alive in public.alive.items() if alive and pid != self.me]
		cards = list(self.unseen.elements())
		self.worlds = []
		for _ in range(self.n):
			if len(cards) < len(opponents):
				break
			self.worlds.append([1.0, dict(zip(opponents, self.rng.sample(cards, len(opponents))))])

	def _require(self, pid, test):
		self.worlds = [[w, h] for w, h in self.worlds if pid not in h or test(h[pid])]

	def _require_equal(self, a, b):
		self.worlds = [[w, h] for w, h in self.worlds if a not in h or b not in h or h[a] == h[b]]

	# every world must fit inside the unseen cards, else it is impossible
	def _keep_valid(self):
		def fits(hands):
			return not (Counter(hands.values()) - self.unseen)
		self.worlds = [[w, h] for w, h in self.worlds if fits(h)]

	def _pool(self, hands, unseen):
		return unseen - Counter(hands.values())

	# p played `played`: branch every world on the card they drew, and keep the matching hand
	def _transition(self, p, played, unseen):
		children = []
		for weight, hands in self.worlds:
			if p not in hands:
				children.append([weight, hands])
				continue
			held = hands[p]
			pool = self._pool(hands, unseen)
			total = sum(pool.values())
			for drawn, count in pool.items():
				chance = play_likelihood(held, drawn, played)
				if not chance:
					continue
				kept = drawn if held == played else held   # played the old card, keep the draw, or the other way round
				children.append([weight * count / total * chance, {**hands, p: kept}])
		self.worlds = self._resample(children)

	def _resample(self, worlds):
		total = sum(w for w, _ in worlds)
		if not worlds or total <= 0:
			return []
		if len(worlds) <= self.n and total ** 2 / sum(w * w for w, _ in worlds) > len(worlds) / 2:
			return worlds    # still plenty of independent samples
		weights = [w for w, _ in worlds]
		picks = self.rng.choices(worlds, weights, k=self.n)
		return [[1.0, dict(h)] for _, h in picks]

	def _king(self, p, target, new_hand):
		me = self.me
		if p == me and new_hand and len(self.hand) == 2:
			kept = list(self.hand)
			kept.remove(KING)           # what I held back is what the target holds now
			self._require(target, lambda v: v == new_hand[0])
			self.worlds = [[w, {**h, target: kept[0]}] for w, h in self.worlds if target in h]
		elif target == me and new_hand and len(self.hand) == 1:
			self._require(p, lambda v: v == new_hand[0])
			self.worlds = [[w, {**h, p: self.hand[0]}] for w, h in self.worlds if p in h]
		elif me not in (p, target):
			for _, hands in self.worlds:
				if p in hands and target in hands:
					hands[p], hands[target] = hands[target], hands[p]

	# a hand was turned over onto the pile: Guard hit, Baron loss, Prince discard
	def _discarded(self, event, unseen):
		owner, value = event.discard_by, event.discard
		if owner != self.me:
			self._require(owner, lambda v: v == value)

		if event.card_value == BARON and event.target_pid is not None and event.eliminated is not None:
			winner = event.pid if event.eliminated == event.target_pid else event.target_pid
			if winner != self.me:
				self._require(winner, lambda v: v > value)   # the winner's card beat the loser's

		if event.eliminated is not None:
			for _, hands in self.worlds:
				hands.pop(event.eliminated, None)
		elif event.card_value == PRINCE and owner != self.me:
			if unseen[value] > 0:
				unseen[value] -= 1
			children = []
			for weight, hands in self.worlds:
				if owner not in hands:
					children.append([weight, hands])
					continue
				rest = {k: v for k, v in hands.items() if k != owner}
				pool = self._pool(rest, unseen)
				if sum(pool.values()):
					drawn = self.rng.choices(list(pool), list(pool.values()))[0]
					children.append([weight, {**rest, owner: drawn}])
			self.worlds = children
