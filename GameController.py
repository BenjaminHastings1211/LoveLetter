import random
from copy import deepcopy
from dataclasses import dataclass, field, replace
from typing import Dict, List, Optional, Tuple

from Deck import init_deck
from HumanLogic import Human
from AgentLogic import Agent

HUMAN = 0
AGENT = 1

MIN_PLAYERS = 2
MAX_PLAYERS = 4

# game states
LOBBY = 0        # players may join / leave, no round has been played
PLAYING = 1      # a round is in progress, waiting on current_pid to play()
ROUND_OVER = 2   # round finished, call start_round() for the next one
GAME_OVER = 3    # someone reached the point threshold


class GameError(Exception):
	pass


class IllegalAction(GameError):
	pass


# A single move: which card (index into the hand), plus target / guess if the card needs them
@dataclass(frozen=True)
class Action:
	card_index: int
	target: Optional[int] = None
	guess: Optional[int] = None


@dataclass
class Event:
	pid: Optional[int] = None
	target_pid: Optional[int] = None
	card_value: Optional[int] = None
	guessed_value: Optional[int] = None
	guess_correct: Optional[bool] = None
	discard: Optional[int] = None
	discard_by: Optional[int] = None
	revealed_value: Optional[int] = None
	point_for: Optional[int] = None         # the player this very play gave a point to (a Guard hit), not the round win
	shown_to_target: Optional[int] = None   # Baron: the card of the player who played it, only the target gets to see it
	swap: bool = False
	eliminated: Optional[int] = None

	# only the player that played the card may see what it revealed (revealed_value), and only the player
	# it was played on may see shown_to_target. returns a copy, the original is never mutated.
	def redacted_for(self, viewer_pid):
		out = self
		if out.revealed_value is not None and viewer_pid != out.pid:
			out = replace(out, revealed_value=None)
		if out.shown_to_target is not None and viewer_pid != out.target_pid:
			out = replace(out, shown_to_target=None)
		return out


@dataclass
class RoundResult:
	winners: List[int]
	reason: str                                   # last_standing | high_card | discard_sum | shared | none
	showdown: Dict[int, int] = field(default_factory=dict)  # pid -> card value of every hand still held when the round ended
	game_winner: Optional[int] = None


# everything a single player is allowed to see when making a decision
@dataclass(frozen=True)
class PlayerView:
	pid: int
	hand: Tuple
	public: "PublicGameState"
	legal_actions: Tuple[Action, ...]


# everything in this obj is free game for people to use for decision making
class PublicGameState:
	def __init__(self):
		self.cards_remaining = 0
		self.turn_player_id = None
		self.players_remaining = 0
		self.points_to_win = None  # the score that wins the game, set by the controller

		self.alive = {}          # pid -> bool
		self.protected = {}      # pid -> bool
		self.points = {}         # pid -> int
		self.names = {}
		self.colors = {}         # pid -> "#rrggbb", set by the server, survives rounds

		self.discards_by_player = {}  # pid -> [card_type,...]
		self.discard_pile = []        # [card_type,...]

	def reset_round(self, players_ids, player_name_map, point_map, deck_size):
		self.cards_remaining = deck_size
		self.turn_player_id = None
		self.alive.clear()
		self.protected.clear()
		self.points.clear()
		self.names.clear()
		self.discards_by_player.clear()
		self.discard_pile.clear()

		for pid in players_ids:
			self.alive[pid] = True
			self.protected[pid] = False
			self.points[pid] = point_map[pid]
			self.names[pid] = player_name_map[pid]
			self.discards_by_player[pid] = []
		self.players_remaining = len(players_ids)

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

	# independent copy, safe to hand to players / clients
	def snapshot(self):
		return deepcopy(self)


class GameController:
	"""
	Pure game logic, no I/O. Flow:

		game.start_round()
		while game.state == PLAYING:
			pid = game.current_pid
			view = game.view_for(pid)           # what that player may see
			events = game.play(pid, action)     # action must be in view.legal_actions
		game.round_result                       # set once the round is over
	"""

	def __init__(self, point_threshold=7, rng=None):
		self.point_threshold = point_threshold
		self.rng = rng if rng is not None else random.Random()

		self.players = []        # pids in seat order
		self.players_map = {}    # pid -> Player
		self._taken_names = set()
		self._next_pid = 0

		self.deck = init_deck(self.rng)
		self.burned_card = None

		self.turn_index = 0
		self.current_pid = None
		self.state = LOBBY
		self.public_state = PublicGameState()
		self.public_state.points_to_win = point_threshold
		self.round_result = None
		self.game_winner = None

		self._handlers = {
			1: self._play_1, 2: self._play_2, 3: self._play_3, 4: self._play_4,
			5: self._play_5, 6: self._play_6, 7: self._play_7, 8: self._play_8,
		}

	@property
	def player_count(self):
		return len(self.players)

	# ------------------------------------------------------------------ lobby

	def add_player(self, player_name, type=HUMAN):
		if self.state != LOBBY:
			raise GameError("Cannot add player once the game has started")
		if self.player_count >= MAX_PLAYERS:
			raise GameError("Too many players, MAX = %d" % MAX_PLAYERS)
		if player_name in self._taken_names:
			raise GameError("Player '%s' already exists" % player_name)

		if type == HUMAN:
			player = Human(player_name, self._next_pid)
		else:
			player = Agent(player_name, self._next_pid)

		self._next_pid += 1  # ids are never reused
		self._taken_names.add(player_name)
		self.players_map[player.id] = player
		self.players.append(player.id)

		return player

	def remove_player(self, player_id):
		if self.state != LOBBY:
			raise GameError("Cannot remove player once the game has started")
		if player_id not in self.players_map:
			raise GameError("Player '%s' not at table" % player_id)

		player = self.players_map.pop(player_id)
		self._taken_names.discard(player.name)
		self.players.remove(player_id)

	# ------------------------------------------------------------------ rounds

	def start_round(self):
		if self.state not in (LOBBY, ROUND_OVER):
			raise GameError("Cannot start a round right now")
		if self.player_count < MIN_PLAYERS:
			raise GameError("Too few players to start, MIN = %d" % MIN_PLAYERS)

		for player in self.players_map.values():
			player.round_init()

		self.deck.shuffle()

		# the first burned card is kept aside, it is what a Poison Ivy draws if the deck runs dry
		self.burned_card = self.deck.draw()
		if self.player_count == 2:
			for _ in range(3):
				self.deck.draw()

		for pid in self.players:
			self.players_map[pid].deal_card(self.deck.draw())

		names = {pid: self.players_map[pid].name for pid in self.players}
		points = {pid: self.players_map[pid].points for pid in self.players}
		self.public_state.reset_round(self.players, names, points, len(self.deck))

		self.round_result = None
		self.state = PLAYING

		# start one seat before the random starter, _begin_turn advances onto them
		self.turn_index = (self.rng.randrange(self.player_count) - 1) % self.player_count
		self._begin_turn()

	def _round_is_over(self):
		return self.public_state.players_remaining <= 1 or len(self.deck) == 0

	def _begin_turn(self):
		if self._round_is_over():
			self._finish_round()
			return

		# next living player in seat order (at least 2 are alive here)
		while True:
			self.turn_index = (self.turn_index + 1) % self.player_count
			pid = self.players[self.turn_index]
			if self.public_state.alive[pid]:
				break

		self.current_pid = pid
		self.players_map[pid].deal_card(self.deck.draw())
		self.public_state.update_turn(pid, len(self.deck))

	def _finish_round(self):
		ps = self.public_state
		ps.cards_remaining = len(self.deck)
		alive = [pid for pid in self.players if ps.alive[pid]]
		showdown = {}

		if len(alive) <= 1:
			winners = alive
			reason = "last_standing" if alive else "none"
			# the cards still held are turned over at the end of every round, also when nobody is left to compare with
			showdown = {pid: self.players_map[pid].hand[0].value for pid in alive if self.players_map[pid].hand}
		else:
			# highest card in hand wins
			showdown = {pid: self.players_map[pid].hand[0].value for pid in alive}
			best = max(showdown.values())
			winners = [pid for pid in alive if showdown[pid] == best]
			reason = "high_card"

			if len(winners) > 1:
				# then highest sum of discards
				sums = {pid: sum(ps.discards_by_player[pid]) for pid in winners}
				best_sum = max(sums.values())
				winners = [pid for pid in winners if sums[pid] == best_sum]
				reason = "discard_sum" if len(winners) == 1 else "shared"

		for pid in winners:
			self.players_map[pid].points += 1
			ps.points[pid] = self.players_map[pid].points

		self.game_winner = self._get_winner()
		self.round_result = RoundResult(winners, reason, showdown, self.game_winner)
		self.current_pid = None
		ps.turn_player_id = None
		self.state = GAME_OVER if self.game_winner is not None else ROUND_OVER

	# pid of the player with the most points at/over the threshold, None if nobody or a tie
	def _get_winner(self):
		best = max(p.points for p in self.players_map.values())
		if best < self.point_threshold:
			return None
		leaders = [p.id for p in self.players_map.values() if p.points == best]
		return leaders[0] if len(leaders) == 1 else None

	# ------------------------------------------------------------------ queries

	def public_snapshot(self):
		return self.public_state.snapshot()

	def view_for(self, pid):
		return PlayerView(
			pid=pid,
			hand=tuple(self.players_map[pid].hand),
			public=self.public_snapshot(),
			legal_actions=tuple(self.legal_actions(pid)),
		)

	def legal_actions(self, pid):
		if self.state != PLAYING or pid != self.current_pid:
			return []

		ps = self.public_state
		hand = self.players_map[pid].hand
		values = [card.value for card in hand]

		# Harley Quinn must be played if you also hold Poison Ivy or Two Face
		forced_7 = 7 in values and (5 in values or 6 in values)

		# every card in hand is offered, also when both are the same value (either one can be picked)
		actions = []
		for idx, card in enumerate(hand):
			if forced_7 and card.value != 7:
				continue

			if card.value in (1, 2, 3, 6):
				targets = ps.get_targetable_players(False)
			elif card.value == 5:
				targets = ps.get_targetable_players(True)  # may target yourself
			else:
				targets = []

			# no valid target: the card is still played, it just does nothing
			if not targets:
				actions.append(Action(idx))
			elif card.value == 1:
				for target in targets:
					for guess in range(2, 9):  # cannot guess Batman
						actions.append(Action(idx, target, guess))
			else:
				for target in targets:
					actions.append(Action(idx, target))

		return actions

	# ------------------------------------------------------------------ playing

	def play(self, pid, action):
		if self.state != PLAYING:
			raise GameError("No round in progress")
		if pid != self.current_pid:
			raise IllegalAction("It is not player %s's turn" % pid)
		if action not in self.legal_actions(pid):
			raise IllegalAction("Illegal action %s" % (action,))

		player = self.players_map[pid]
		card = player.hand.pop(action.card_index)

		event = Event(pid=pid, card_value=card.value)
		self.public_state.use_card(pid, card.value)
		self._handlers[card.value](pid, action, event)

		if self._round_is_over():
			self._finish_round()
		else:
			self._begin_turn()

		return [event]

	# ------------------------------------------------------------------ helpers

	# remove the card a player is holding and put it on the public discard
	def _discard_hand(self, pid, event):
		hand = self.players_map[pid].hand
		if not hand:
			return
		value = hand.pop().value
		self.public_state.use_card(pid, value)
		event.discard = value
		event.discard_by = pid

	def _eliminate(self, pid, event):
		self._discard_hand(pid, event)
		event.eliminated = pid
		self.public_state.alive[pid] = False
		self.public_state.players_remaining -= 1

	def _draw_replacement(self):
		card = self.deck.draw()
		self.public_state.cards_remaining = len(self.deck)   # the public count must follow every draw, not just the turn draw
		if card is None:
			# deck ran dry, take the card burned at the start of the round
			card = self.burned_card
			self.burned_card = None
		return card

	# ------------------------------------------------------------------ cards

	def _play_1(self, pid, action, event):
		if action.target is None:  # no target
			return

		target = self.players_map[action.target]
		event.target_pid = action.target
		event.guessed_value = action.guess

		targets_value = target.hand[0].value
		event.guess_correct = action.guess == targets_value
		if event.guess_correct:
			self._eliminate(action.target, event)
			# give point if not 4
			if targets_value != 4:
				self.players_map[pid].points += 1
				self.public_state.points[pid] = self.players_map[pid].points
				event.point_for = pid

	def _play_2(self, pid, action, event):
		if action.target is None:
			return

		event.target_pid = action.target
		event.revealed_value = self.players_map[action.target].hand[0].value

	def _play_3(self, pid, action, event):
		if action.target is None:
			return

		event.target_pid = action.target
		target_value = self.players_map[action.target].hand[0].value
		player_value = self.players_map[pid].hand[0].value

		# both players get to see the other's card, nobody else does (the loser's card is public anyway,
		# it is discarded)
		event.revealed_value = target_value
		event.shown_to_target = player_value

		if player_value > target_value:
			self._eliminate(action.target, event)
		elif player_value < target_value:
			self._eliminate(pid, event)
		# tie: nothing happens

	def _play_4(self, pid, action, event):
		self.public_state.protected[pid] = True

	def _play_5(self, pid, action, event):
		if action.target is None:
			return

		target_id = action.target
		event.target_pid = target_id

		self._discard_hand(target_id, event)
		if event.discard == 8:
			# discarding the Joker eliminates you, and you do not draw
			self._eliminate(target_id, event)
		else:
			self.players_map[target_id].deal_card(self._draw_replacement())

	def _play_6(self, pid, action, event):
		if action.target is None:
			return

		event.target_pid = action.target
		event.swap = True

		player = self.players_map[pid]
		target = self.players_map[action.target]
		player.hand, target.hand = target.hand, player.hand

	def _play_7(self, pid, action, event):
		pass

	def _play_8(self, pid, action, event):
		# playing it eliminates you, like any elimination you discard the card you still hold (the played card
		# is already on the pile, so event.discard is that other card)
		event.target_pid = pid
		self._eliminate(pid, event)
