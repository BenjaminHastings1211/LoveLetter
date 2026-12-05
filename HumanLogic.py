from Player import Player
from Deck import CARD_NAMES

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
		self.type = "Human"

	# this picks a card and actually consumes it, triggering the action
	def choose_card(self, game_state):
		print("Pick a card to play")
		card_idx = parse_input(self.hand)

		resp = self.use_card(card_idx)

	# this simply returns the target pid based on reasoning
	def choose_target(self, game_state, reasoning):
		print("Select a player to target with %s"%CARD_NAMES[reasoning])
		# only show alive and not protected players
		targetable_players = game_state.get_targetable_players(reasoning == 5)
		names = [game_state.names[pid] for pid in targetable_players]

		# nobody to target
		if len(targetable_players) == 0:
			return -1

		player_idx = parse_input(names)

		return targetable_players[player_idx]

	def guess_player_hand(self, game_state, target_pid):
		print("Guess %s's hand"%game_state.names[target_pid])
		card_names = []
		for value, name in CARD_NAMES.items():
			card_names.append("%d %s"%(value,name))

		card_idx = parse_input(card_names)

		return card_idx + 1

	def process_event(self, game_state, event):
		if event.card_value == 1:
			if event.target_pid is None:
				print("%s played %s on nobody"%(game_state.names[event.pid],CARD_NAMES[1]))
			else:
				print("%s played %s on %s and guessed %s, he was %s"%(game_state.names[event.pid],CARD_NAMES[1], game_state.names[event.target_pid], CARD_NAMES[event.guessed_value], "RIGHT" if event.guess_correct else "WRONG"))

		elif event.card_value == 2:
			if event.target_pid is None:
				print("%s played %s on nobody"%(game_state.names[event.pid],CARD_NAMES[2]))
			else:
				if event.revealed_value:
					print("%s revealed that %s has %s"%(CARD_NAMES[2], game_state.names[event.target_pid], CARD_NAMES[event.revealed_value]))
				else:
					print("%s played %s on %s"%(game_state.names[event.pid], CARD_NAMES[2], game_state.names[event.target_pid]))

		elif event.card_value == 3:
			if event.target_pid is None:
				print("%s played %s on nobody"%(game_state.names[event.pid],CARD_NAMES[3]))
			else:
				if event.discard_by is None:
					print("%s played %s on %s, it was a tie"%(game_state.names[event.pid], CARD_NAMES[3], game_state.names[event.target_pid]))
				else:
					print("%s played %s on %s, %s lost and discarded %s"%(game_state.names[event.pid], CARD_NAMES[3], game_state.names[event.target_pid],game_state.names[event.discard_by], CARD_NAMES[event.discard]))

		elif event.card_value == 4:
			print("%s played %s"%(game_state.names[event.pid], CARD_NAMES[4]))

		elif event.card_value == 5:
			if event.target_pid is None:
				print("%s played %s on nobody"%(game_state.names[event.pid],CARD_NAMES[5]))
			else:
				print("%s played %s on %s, forcing %s to discard %s"%(game_state.names[event.pid], CARD_NAMES[5],game_state.names[event.target_pid],game_state.names[event.discard_by], CARD_NAMES[event.discard]))

		elif event.card_value == 6:
			if event.target_pid is None:
				print("%s played %s on nobody"%(game_state.names[event.pid],CARD_NAMES[6]))
			else:
				print("%s played %s and swapped hands with %s"%(game_state.names[event.pid], CARD_NAMES[6], game_state.names[event.target_pid]))

		elif event.card_value == 7:
			print("%s played %s"%(game_state.names[event.pid], CARD_NAMES[7]))

		elif event.card_value == 8:
			print("%s discarded %s and lost"%(game_state.names[event.pid], CARD_NAMES[event.discard]))

		input()
