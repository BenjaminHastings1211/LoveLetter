class Player:
	type = "Player"

	def __init__(self, name, player_id):
		self.id = player_id
		self.name = name
		self.points = 0
		self.hand = []

	def round_init(self):
		self.hand.clear()

	def deal_card(self, card):
		self.hand.append(card)

	# Decide what to do this turn. `view` is a PlayerView (see GameController):
	#   view.pid, view.hand, view.public, view.legal_actions
	# Must return one of view.legal_actions.
	def decide(self, view):
		raise NotImplementedError

	# Called for every event that happens in the game. The event has already
	# been redacted for this player.
	def process_event(self, game_state, event):
		pass
