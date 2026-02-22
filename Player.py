IN_ROUND = 0
ELIMINATED = 1

class Player:
	def __init__(self, name, player_id):
		self.id = player_id
		self.name = name
		self.points = 0
		self.hand = []
		self.hand_history = []
		self.cards_played = 0
		self.cards_in_hand = 0
		self.state = IN_ROUND

	def round_init(self):
		self.cards_in_hand = 0
		self.cards_played = 0
		self.state = IN_ROUND
		self.hand_history.clear()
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

		success = card.use(self.player_id)

		if success:
			card = self.hand.pop(idx);
			self.cards_in_hand -= 1
			self.cards_played += 1
			self.hand_history.append(card)

		return success


	def reveal_hand(self):
		if self.cards_in_hand == 0:
			return None
		return self.hand[0]

	def get_score(self):
		return self.points

	def reveal_hand_history(self):
		return self.hand_history

	def eliminate(self, by_player):
		self.state = ELIMINATED

		# remove card from hand and add it to history
		if self.cards_in_hand == 1:
			self.hand_history.append(self.hand.pop())

	def is_in_round(self):
		return self.state == IN_ROUND

	def __eq__(self, other):
		return isinstance(other, Player) and self.player_id == other.player_id


'''
the 'game state', that players should base their decisions on is
- players (hand history, state, etc) (for humans this is easy)
- cards left?

'''

