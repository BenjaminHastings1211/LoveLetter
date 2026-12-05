import random
from dataclasses import dataclass, field


# Cards are plain immutable data. All card behaviour lives in GameController,
# so cards can be copied, compared, hashed and serialized freely.
@dataclass(frozen=True, order=True)
class Card:
	value: int
	name: str = field(compare=False)

	def __str__(self):
		return "(%d) %s" % (self.value, self.name)

	def __repr__(self):
		return self.__str__()


class Deck:
	def __init__(self, cards, rng=None):
		self._all_cards = tuple(cards)
		self._cards = []
		self.rng = rng if rng is not None else random.Random()
		self.shuffle()

	def shuffle(self):
		self._cards = list(self._all_cards)
		self.rng.shuffle(self._cards)

	# returns None when the deck is empty
	def draw(self):
		if not self._cards:
			return None
		return self._cards.pop()

	def __len__(self):
		return len(self._cards)


CARD_NAMES = {
	1 : "Batman",
	2 : "Cat Women",
	3 : "Bane",
	4 : "Robin",
	5 : "Poison Ivy",
	6 : "Two Face",
	7 : "Harley Quinn",
	8 : "Joker"
}

CARD_DISTRIBUTION = [ 5, 2, 2, 2, 2, 1, 1, 1 ]

def init_deck(rng=None):
	cards = []
	for i, count in enumerate(CARD_DISTRIBUTION):
		for _ in range(count):
			cards.append(Card(i + 1, CARD_NAMES[i + 1]))

	return Deck(cards, rng)
