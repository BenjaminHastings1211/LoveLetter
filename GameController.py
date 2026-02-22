from Deck import init_deck, DECK_SIZE
from HumanLogic import Human
from AgentLogic import Agent
from random import randint

HUMAN = 0
AGENT = 1

MIN_PLAYERS = 2
MAX_PLAYERS = 4

PRE_ROUND = 0
PLAYING = 1
GAME_OVER = 2


# everything in this obj is free game for people to use for decision making
class PublicGameState:
	def __init__(self):
		self.cards_remaining = 0
		self.turn_player_id = None
		self.players_remaining = 0

		self.alive = {}          # pid -> bool
		self.protected = {}      # pid -> bool
		self.tokens = {}         # pid -> int
		self.names = {}

		self.discards_by_player = {}  # pid -> [card_type,...]
		self.discard_pile = []        # [card_type,...]

	def reset_round(self, players_ids, player_name_map, tokens_map, deck_size):
		self.cards_remaining = deck_size # cards already burned
		self.alive.clear()
		self.protected.clear()
		self.tokens.clear()
		self.discards_by_player.clear()
		self.discard_pile.clear()

		player_count = 0
		for pid in players_ids:
			self.alive[pid] = True
			self.protected[pid] = False
			self.tokens[pid] = tokens_map[pid]
			self.names[pid] = player_name_map[pid]
			self.discards_by_player[pid] = []
			player_count +=  1
		self.players_remaining = player_count

	def update_turn(self, player_id):
		self.turn_player_id = player_id
		self.protected[player_id] = False

	def get_targetable_players(self, inclusive=False):
		targetable = []
		for pid, is_alive in self.alive.items():
			if is_alive and not self.protected[pid] and (inclusive or self.turn_player_id != self.id):
				targetable.append(pid)
		return targetable

class GameController:
	def __init__(self, point_threshold=7):
		self.point_threshold = point_threshold
		self.players = []
		self.players_map = {}
		self.player_count = 0
		self.player_id_indexer = 0
		self.deck = init_deck([self.resolve_card_1, self.resolve_card_2, self.resolve_card_3, self.resolve_card_4, self.resolve_card_5, self.resolve_card_6, self.resolve_card_7, self.resolve_card_8])

		self.turn_index = 0
		self.game_state = PRE_ROUND
		self.public_state = PublicGameState()

		self.player_name_dup = {}

	def add_player(self, player_name, type = HUMAN):
		if self.player_count >= MAX_PLAYERS:
			print("Too many players, MAX = %d"%MAX_PLAYERS)
			return None

		if self.game_state != PRE_ROUND:
			print("Cannot add player while game on going")
			return None

		if player_name in self.player_name_dup:
			print("Player '%s' already exists"%player_name)
			return None

		if type == HUMAN:
			player = Human(player_name, self.player_id_indexer)
		else:
			player = Agent(player_name, self.player_id_indexer)

		self.player_name_dup[player_name] = 1
		self.players_map[player.id] = player
		self.players.append(player)
		self.player_count += 1
		self.player_id_indexer += 1

		return player

	def remove_player(self, player_id):
		if self.game_state != PRE_ROUND:
			print("Cannot remove player while game is on going")
			return False

		if player_id not in self.players_map:
			print("Player '%s' not at table"%(player.name))
			return False

		player_index = None
		for p_idx in range(self.player_count):
			if self.players[p_idx] == player:
				player_index = p_idx


		del self.player_name_dup[player_name]
		del self.players_map[player_id]
		self.players.pop(player_index)
		self.player_count -= 1

		return True

	def round_begin(self):
		# we need min players
		if self.player_count < MIN_PLAYERS:
			print("Too few players to start, MIN = %d"%MIN_PLAYERS)
			return False

		# reset players
		for player in self.players:
			player.round_init()

		# reset deck
		self.deck.shuffle()

		# define starting player
		self.turn_index = randint(0, self.player_count)

		self.game_state = PLAYING

		# deal cards 
		# burn top card
		burn_count = 1
		if self.player_count == 2:
			burn_count += 3

		for i in range(burn_count):
			self.deck.draw()

		for player in self.players:
			player.deal_card(self.deck.draw())


		# initalize public state
		tokens = {}
		names = {}
		for pid in self.players:
			names[pid] = self.players_map[pid].name
			tokens[pid] = self.players_map[pid].tokens
		self.public_state.reset(self.players, names, tokens, len(self.deck))

	def handle_next_turn(self):

		self.turn_index = (self.turn_index + 1) % self.player_count
		self.public_state.update_turn()

	def round_end(self):
		self.game_state = PRE_ROUND

		winner = self.get_winner();

	def get_winner(self):
		for player in self.players:
			if player.get_score() >= self.point_threshold:
				return player
		return None

	'''
	we should assume the action
	'''

	def resolve_card_1(self, pid):
		return True

	def resolve_card_2(self, pid):
		return True

	def resolve_card_3(self, pid):
		return True

	def resolve_card_4(self, pid):
		return True

	def resolve_card_5(self, pid):
		return True

	def resolve_card_6(self, pid):
		return True

	def resolve_card_7(self, pid):
		return True

	def resolve_card_8(self, pid):
		return True

if __name__ == '__main__':
	game = GameController(7);

	p1 = game.add_player("Ben", HUMAN)
	p2 = game.add_player("Ryan", HUMAN)

	game.round_begin()
