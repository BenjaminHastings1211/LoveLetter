import random

from Player import Player

class Agent(Player):
	type = "Agent"

	def __init__(self, *args, rng=None, **kwargs):
		super().__init__(*args, **kwargs)
		self.rng = rng if rng is not None else random.Random()

	# placeholder: random legal move, but never suicide with the Joker if there is another option
	def decide(self, view):
		safe = [a for a in view.legal_actions if view.hand[a.card_index].value != 8]
		return self.rng.choice(safe or list(view.legal_actions))
