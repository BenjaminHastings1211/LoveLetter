IN_ROUND = 0
ELIMINATED = 1

class Player:
	def __init__(self, name, player_id):
		self.id = player_id
		self.name = name
		self.points = 0
		self.hand = []
		self.cards_in_hand = 0
		self.type = type

	def round_init(self):
		self.cards_in_hand = 0
		self.hand.clear()

	def deal_card(self, card):
		self.hand.append(card)
		self.cards_in_hand += 1

	def use_card(self, hand_index):
		# use card by value (if we have two of the same its whatever)

		if not (hand_index >= 0 and hand_index < self.cards_in_hand):
			# you dont have the card
			print("invalid card index")
			return False

		# we have the card
		#	- remove it from hand
		#	- add it to history
		#	- do the action
		#	- ...
		card = self.hand[hand_index]
		card = self.hand.pop(hand_index);
		self.cards_in_hand -= 1

		success = card.use(self.id)

		return success

	def get_playable_cards(self):
		pass
		# hand = []

		# for card in self.hand:
		# 	if card.value == 7:


	def __eq__(self, other):
		return isinstance(other, Player) and self.player_id == other.player_id


'''
the 'game state', that players should base their decisions on is
- players (hand history, state, etc) (for humans this is easy)
- cards left?

'''

