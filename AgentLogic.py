from Player import Player

from random import randint

class Agent(Player):
	def __init__(self, *args, **kwargs):
		super().__init__(*args, **kwargs)

	def choose_card(self, game_state):
		# select card randomly
		c_idx = randint(0,self.cards_in_hand)
		card = self.hand.pop(c_idx)

		card.use_card()

	def choose_target(self, game_state, reasoning):
		pass