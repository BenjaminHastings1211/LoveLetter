from Deck import init_deck, CARD_NAMES
from HumanLogic import Human
from AgentLogic import Agent
from random import randint

from TerminalRender import print_board
import os

HUMAN = 0
AGENT = 1

MIN_PLAYERS = 2
MAX_PLAYERS = 4

PRE_ROUND = 0
PLAYING = 1
GAME_OVER = 2

class Event:
	def __init__(self):
		self.pid = None
		self.target_pid = None
		self.card_value = None
		self.guessed_value = None
		self.guess_correct = None
		self.discard = None
		self.discard_by = None
		self.revealed_value = None
		self.swap = False
		self.eliminated = None

# everything in this obj is free game for people to use for decision making
class PublicGameState:
	def __init__(self):
		self.cards_remaining = 0
		self.turn_player_id = None
		self.players_remaining = 0

		self.alive = {}          # pid -> bool
		self.protected = {}      # pid -> bool
		self.points = {}         # pid -> int
		self.names = {}

		self.discards_by_player = {}  # pid -> [card_type,...]
		self.discard_pile = []        # [card_type,...]

	def reset_round(self, players_ids, player_name_map, point_map, deck_size):
		self.cards_remaining = deck_size # cards already burned
		self.alive.clear()
		self.protected.clear()
		self.points.clear()
		self.discards_by_player.clear()
		self.discard_pile.clear()

		player_count = 0
		for pid in players_ids:
			self.alive[pid] = True
			self.protected[pid] = False
			self.points[pid] = point_map[pid]
			self.names[pid] = player_name_map[pid]
			self.discards_by_player[pid] = []
			player_count +=  1
		self.players_remaining = player_count

	def update_turn(self, player_id, deck_size):
		self.turn_player_id = player_id
		self.cards_remaining = deck_size
		self.protected[player_id] = False

	def get_targetable_players(self, inclusive=False):
		targetable = []
		for pid, is_alive in self.alive.items():
			if is_alive and not self.protected[pid] and (inclusive or self.turn_player_id != pid):
				targetable.append(pid)
		return targetable

	def use_card(self, player_id, card_value):
		self.discard_pile.append(card_value)
		self.discards_by_player[player_id].append(card_value)

class GameController:
	def __init__(self, point_threshold=7):
		self.point_threshold = point_threshold
		self.players = []
		self.players_map = {}
		self.player_count = 0
		self.player_id_indexer = 0
		self.deck = init_deck(self.resolve_card_action)

		self.turn_index = 0
		self.game_state = PRE_ROUND
		self.public_state = PublicGameState()

		self.player_name_dup = {}

		self.card_handlers = [self.resolve_card_1,self.resolve_card_2,self.resolve_card_3,self.resolve_card_4,self.resolve_card_5,self.resolve_card_6,self.resolve_card_7,self.resolve_card_8]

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
		self.players.append(player.id)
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
		for player in self.players_map.values():
			player.round_init()

		# reset deck
		self.deck.shuffle()

		# define starting player
		self.turn_index = randint(0, self.player_count - 1)

		self.game_state = PLAYING

		# deal cards 
		# burn top card
		burn_count = 1
		if self.player_count == 2:
			burn_count += 3

		for i in range(burn_count):
			self.deck.draw()

		for player in self.players_map.values():
			player.deal_card(self.deck.draw())


		# initalize public state
		points = {}
		names = {}
		for pid in self.players:
			names[pid] = self.players_map[pid].name
			points[pid] = self.players_map[pid].points
		self.public_state.reset_round(self.players, names, points, len(self.deck))

	def handle_next_turn(self):
		if self.public_state.players_remaining <= 1 or len(self.deck) == 0:
			return True

		current_pid = -1
		turn_index = self.turn_index
		while current_pid == -1:
			turn_index = (turn_index + 1) % self.player_count
			current_pid = self.players[turn_index]
			if not self.public_state.alive[current_pid]:
				current_pid = -1

		self.turn_index = turn_index

		# get the card to play which in turn should do the action
		current_pid = self.players[self.turn_index]
		player = self.players_map[current_pid]


		player.deal_card(self.deck.draw())


		self.public_state.update_turn(self.turn_index, len(self.deck))



		# os.system('clear')
		if (player.type == "Human"):
			print_board(self.public_state, viewer_pid=current_pid, viewer_hand=player.hand)

		player.choose_card(self.public_state)

		# this will return after the card and all required actions have been properly handled

		return False

	def round_end(self):
		self.game_state = PRE_ROUND

		winners = []

		if self.public_state.players_remaining == 1:
			# win by remainder
			for pid, is_alive in self.public_state.alive.items():
				if is_alive:
					winners.append(pid)
					break
		else:
			# win by highest card
			print("out of cards, tie breaker")
			pid_and_card = []
			best_card_value = 0
			for pid, is_alive in self.public_state.alive.items():
				if is_alive:
					hand = self.players_map[pid].hand
					if self.players_map[pid].cards_in_hand:
						print(pid, "has a cards")
						card_value = hand.pop()
						best_card_value = max(best_card_value, card_value.value)
						pid_and_card.append((pid, card_value.value))

			tied_pid = []
			for pid, hand in pid_and_card:
				if best_card_value == hand:
					tied_pid.append(pid)
			print("%d players tied on cards in hand"%len(tied_pid))
			if len(tied_pid) == 1:
				winners.append(tied_pid[0])
			else:
				# more tie breaker
				sums = []
				best_sum = 0
				for pid in tied_pid:
					card_sum = 0
					for card in self.public_state.discards_by_player[pid]:
						card_sum += card
					best_sum = max(card_sum, best_sum)
					sums.append((pid, card_sum))

				tied_pid = []
				for pid, card_sum in sums:
					if card_sum == best_sum:
						tied_pid.append(pid)
				print("%d players tied on discard sum"%len(tied_pid))
				if len(tied_pid) == 1:
					winners.append(tied_pid[0])

				else:
					#many winners
					for pid in tied_pid:
						winners.append(pid)

		# give all winners points
		for winner_pid in winners:
			print("%s Won the round!"%self.public_state.names[winner_pid])
			self.players_map[winner_pid].points += 1
			self.public_state.points[winner_pid] = self.players_map[winner_pid] 

		# determine round winner
		game_winner = self.get_winner()
		if game_winner is not None:
			print(game_winner.name, "Wins the game")
			return True

		return False

	def get_winner(self):
		for player in self.players_map.values():
			if player.points >= self.point_threshold:
				return player
		return None

	'''
	we should assume the action
	'''

	def resolve_card_action(self, pid, card_value):
		# add to discard
		event = Event()
		event.pid = pid
		event.card_value = card_value

		# TODO: i need to return true or false weather the action is allowed, cause if you can make a legal play you must
		# so return false if no target?

		# discard card in public state
		# remove it from players hand
		self.public_state.use_card(pid, card_value);


		# call card resolving function

		self.card_handlers[card_value - 1](pid, event)

		# check if 8 was discarded and nobody was eliminated, in this case eliminated them
		if event.discard and event.discard == 8 and event.eliminated is None:
			event.eliminated = event.discard_by
			self.public_state.alive[event.discard_by] = False
			self.public_state.players_remaining -= 1

		# alert all players of the event
		revealed_value = event.revealed_value
		for player_id, player in self.players_map.items():
			# if there is a revealed card only share it with the pid who played relevant card
			if revealed_value is not None and player_id != pid:
				event.revealed_value = None
				player.process_event(self.public_state, event)
				event.revealed_value = revealed_value
			else:
				player.process_event(self.public_state, event)



	def resolve_card_1(self, pid, event):
		target_id = self.players_map[pid].choose_target(self.public_state, 1)
		if target_id == -1: # no target
			return True
		guess_value = self.players_map[pid].guess_player_hand(self.public_state, target_id)

		event.target_pid = target_id
		event.guessed_value = guess_value

		# check their hand
		targets_value = self.players_map[target_id].hand[0].value
		event.guess_correct = guess_value == targets_value
		if event.guess_correct:
			# batman wins
			# target_id eliminated
			self.public_state.alive[target_id] = False
			event.eliminated = target_id
			self.public_state.players_remaining -= 1
			# move card to discard
			event.discard = targets_value
			event.discard_by = target_id
			self.public_state.discard_pile.append(targets_value)
			self.public_state.discards_by_player[target_id].append(targets_value)
			self.players_map[target_id].hand.clear()
			# give point if not 4
			if targets_value != 4:
				self.players_map[pid].points += 1
				self.public_state.points[pid] = self.players_map[pid].points

		return True

	def resolve_card_2(self, pid, event):
		target_id = self.players_map[pid].choose_target(self.public_state, 2);
		if target_id == -1: # no target
			return True

		event.target_pid = target_id
		event.revealed_value = self.players_map[target_id].hand[0].value
		return True

	def resolve_card_3(self, pid, event):
		target_id = self.players_map[pid].choose_target(self.public_state, 3);
		if target_id == -1: # no target
			return True

		event.target_pid = target_id

		target_value = self.players_map[target_id].hand[0].value
		player_value = self.players_map[pid].hand[0].value

		if player_value > target_value:
			# player wins
			event.discard = target_value
			event.discard_by = target_id
			event.eliminated = target_id
			self.public_state.alive[target_id] = False
			self.public_state.players_remaining -= 1

			self.public_state.discard_pile.append(target_value)
			self.public_state.discards_by_player[target_id].append(target_value)
			self.players_map[target_id].hand.clear()

		elif player_value < target_value:
			# target wins
			event.discard = player_value
			event.discard_by = pid
			event.eliminated = pid

			self.public_state.alive[pid] = False
			self.public_state.players_remaining -= 1

			self.public_state.discard_pile.append(player_value)
			self.public_state.discards_by_player[pid].append(player_value)
			self.players_map[pid].hand.clear()


		return True

	def resolve_card_4(self, pid, event):
		self.public_state.protected[pid] = True
		return True

	def resolve_card_5(self, pid, event):
		target_id = self.players_map[pid].choose_target(self.public_state, 5);
		if target_id == -1: # no target
			return True

		target_value = self.players_map[target_id].hand[0].value
		self.players_map[target_id].cards_in_hand -= 1
		self.players_map[target_id].hand.pop()

		event.discard = target_value
		event.discard_by = target_id
		event.target_pid = target_id

		self.public_state.discard_pile.append(target_value)
		self.public_state.discards_by_player[target_id].append(target_value)

		# draw
		self.players_map[target_id].deal_card(self.deck.draw())

		return True

	def resolve_card_6(self, pid, event):
		target_id = self.players_map[pid].choose_target(self.public_state, 6);
		if target_id == -1: # no target
			return True

		# swap hands
		event.target_pid = target_id
		event.swap = True

		# do the card swapping
		target_player = self.players_map[target_id]
		player = self.players_map[pid]

		target_player_hand = target_player.hand.pop()
		player_hand = player.hand.pop()

		target_player.hand.append(player_hand)
		player.hand.append(target_player_hand)

		return True

	def resolve_card_7(self, pid, event):
		return True

	def resolve_card_8(self, pid, event):
		# eliminate self
		event.eliminated = pid
		event.target_pid = pid
		event.discard_by = pid
		event.discard = 8
		self.public_state.alive[pid] = False
		self.public_state.players_remaining -= 1
		return True

if __name__ == '__main__':
	game = GameController(7);

	p1 = game.add_player("Ben", HUMAN)
	p2 = game.add_player("Holdcraft", HUMAN)
	# # p2 = game.add_player("Ryan", HUMAN)
	# # p3 = game.add_player("Bob", HUMAN)
	# game.add_player("Ryan", AGENT)
	# game.add_player("Holdcraft", AGENT)
	# game.add_player("Mitch", AGENT)

	has_winner = False
	while not has_winner:
		os.system('clear')
		game.round_begin()
		is_over = False
		while not is_over:
			is_over = game.handle_next_turn()
		has_winner = game.round_end()
		input()

