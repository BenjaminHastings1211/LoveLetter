import random

class Card:
	def __init__(self, name, value, action_function):
		self.name = name
		self.value = value
		self.action_function = action_function


	def use(self, player_id):
		return self.action_function(player_id)

	def __str__(self):
		return "(%d) %s"%(self.value, self.name)

	def __eq__(self, other):
		return isinstance(other, Card) and self.value == other.value

	def __lt__(self, other):
		if not isinstance(other, Card):
			raise "%s is not a Card Object"%(other)
		return self.value < other.value

	def __le__(self, other):
		if not isinstance(other, Card):
			raise TypeError("Not a Card Object")
		return self.value <= other.value

class Deck:
	def __init__(self):
		self.current_deck = []
		self.complete_deck = []
		self.current_size = 0
		self.complete_size = 0

	def shuffle(self):
		self.current_deck = self.complete_deck.copy()
		self.current_size = self.complete_size
		random.shuffle(self.current_deck)

	def init(self):
		self.complete_size = len(self.complete_deck)
		self.shuffle()

	def draw(self):
		if self.current_size == 0:
			return None
		return self.current_deck.pop()

	def add_card(self, card):
		if self.complete_size:
			print("Cannot add cards to initalized deck")
			return
		self.complete_deck.append(card);

	def __len__(self):
		return self.current_size


'''
card call back functions should be made up of 'callback functions'
things like
	- select player
	- ...

there should be a game handler

GAME HANDLER
	- game states
	- players interactions
	- deck interactions
	- where card action functions are executed??

PLAYER
	- has cards
	- has some states (is protected, etc)
	-

'''

def init_deck(callbacks):
	if len(callbacks) != 8:
		return None
	deck = Deck()
	cards = [
		(5, ("Batman", 	 	1,	callbacks[0])),
		(2, ("Catwomen",	2,	callbacks[1])),
		(2, ("Bane", 	 	3,	callbacks[2])),
		(2, ("Robin", 		4,	callbacks[3])),
		(2, ("Poison Ivy",	5,	callbacks[4])),
		(1, ("Two Face", 	6,	callbacks[5])),
		(1, ("Harley Quinn",7,	callbacks[6])),
		(1, ("Joker",		8,	callbacks[7])),
	]

	for count, card_info in cards:
		name, value, callback = card_info
		for _ in range(count):
			deck.add_card(Card(name, value, callback))

	deck.init()

	return deck

DECK_SIZE = 16
if __name__ == '__main__':
	deck = init_deck()

	c = deck.draw()
	c2 = deck.draw()
	print(c, c2, c > c2)