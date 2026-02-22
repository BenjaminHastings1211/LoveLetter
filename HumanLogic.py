from Player import Player


def parse_input(options):
	for i, option in enumerate(options):
		print("(%d) - %s"%(i, option))
	selection = -1
	while not (selection >= 0 and selection < len(options)):
		try:
			selection = int(input("Select Option: "))
		except:
			continue

	return selection

class Human(Player):
	def __init__(self, *args, **kwargs):
		super().__init__(*args, **kwargs)

	# this picks a card and actually consumes it, triggering the action
	def choose_card(self, game_state):
		print("Pick a card to play")
		card_idx = parse_input(self.hand)

		resp = self.use_card(card_idx)

	# this simply returns the target pid based on reasoning
	def choose_target(self, game_state, reasoning):
		# only show alive and not protected players
		targetable_players = game_state.get_targetable_players(reasoning == 5)
		names = [game_state.names[pid] for pid in targetable_players]

		# nobody to target
		if len(targetable_players) == 0:
			return -1

		player_idx = parse_input(names)

		return targetable_players[player_idx]
