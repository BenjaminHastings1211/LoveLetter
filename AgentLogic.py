from Player import Player

from random import randint

class Agent(Player):
	def __init__(self, *args, **kwargs):
		super().__init__(*args, **kwargs)
		self.type = "Agent"


	def choose_card(self, game_state):
		# select card randomly
		c_idx = -1
		while c_idx == -1 or self.hand[c_idx] == 8:
			c_idx = randint(0,self.cards_in_hand - 1)

		self.use_card(c_idx)

	def choose_target(self, game_state, reasoning):
		targets = game_state.get_targetable_players(reasoning == 5)
		if len(targets) == 0: return -1
		p_idx = randint(0,len(targets) - 1)
		return targets[p_idx]

	def guess_player_hand(self, game_state, target_pid):
		return randint(1,8)

	def process_event(self, game_state, event):
		pass