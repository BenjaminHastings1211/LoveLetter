"""
Monte Carlo move search ("determinized rollouts").

For a decision we repeat many times:
  1. sample a world from the Belief: a complete guess of everyone's hand, and a shuffled deck made of the rest
  2. build a real GameController in that position (it is the same rules engine the server runs)
  3. play the candidate action, then play the rest of the round with a fast, cheap policy for everyone
  4. count the points I gained this round (a round win, plus the point for a Guard hit)
The action with the best average wins. The same sampled worlds are used for every action, so actions are compared
on equal terms, and weak actions are dropped early (successive halving) so the time goes to the contenders.

Everything is rebuilt from what the bot is allowed to know (its view and its Belief), so it cannot cheat.
"""

import copy
import random
import time
from collections import Counter

from Deck import Card, CARD_DISTRIBUTION
from GameController import Action, GameController, GameError, PLAYING
from Player import Player

FULL = Counter({v: n for v, n in enumerate(CARD_DISTRIBUTION, 1)})
BUDGET = 1.2          # seconds a decision may take
FIRST_BATCH = 8       # worlds every candidate is tried in first
PLAY_LOWER = 0.7      # rollout players play the lower of two cards this often
KEEP_AT_LEAST = 3     # the search never drops below this many candidates until time is up


def build_game(view, world, unseen, rng):
	"""A GameController positioned at my turn, with the guessed hands. None if the guess does not fit."""
	pub = copy.deepcopy(view.public)
	pids = list(pub.names)
	game = GameController(point_threshold=10 ** 6, rng=rng)
	game.players = pids
	game.players_map = {pid: Player(pub.names[pid], pid) for pid in pids}
	game._taken_names = set(pub.names.values())

	pool = Counter(unseen)
	for pid in pids:
		player = game.players_map[pid]
		player.points = pub.points[pid]
		if pid == view.pid:
			player.hand = list(view.hand)
		elif pub.alive[pid]:
			value = world.get(pid)
			if value is None or pool[value] <= 0:
				return None
			pool[value] -= 1
			player.hand = [Card(value, "")]

	cards = [Card(v, "") for v in pool.elements()]
	rng.shuffle(cards)
	if len(cards) < pub.cards_remaining:
		return None
	game.deck._cards = cards[:pub.cards_remaining]
	game.burned_card = cards[pub.cards_remaining] if len(cards) > pub.cards_remaining else None
	game.public_state = pub
	game.state = PLAYING
	game.current_pid = view.pid
	game.turn_index = pids.index(view.pid)
	return game


def rollout_action(game, pid, rng):
	"""The cheap policy everyone follows in a rollout: usually play the lower card, never throw the Joker away,
	aim Princes at others, and guess with the Guard in proportion to the cards that are still out there."""
	actions = game.legal_actions(pid)
	hand = game.players_map[pid].hand
	values = [c.value for c in hand]
	cards = sorted({a.card_index for a in actions})
	if len(cards) == 2 and values[cards[0]] != values[cards[1]]:
		low, high = (cards[0], cards[1]) if values[cards[0]] < values[cards[1]] else (cards[1], cards[0])
		if values[high] == 8:
			choice = low
		else:
			choice = low if rng.random() < PLAY_LOWER else high
	else:
		choice = rng.choice(cards)

	acts = [a for a in actions if a.card_index == choice]
	played = values[choice]
	if played == 5:
		others = [a for a in acts if a.target != pid]
		acts = others or acts
	elif played == 1 and acts[0].target is not None:
		target = rng.choice(sorted({a.target for a in acts}))
		seen = Counter(game.public_state.discard_pile) + Counter(values)
		guesses = list(range(2, 9))
		weights = [max(FULL[g] - seen[g], 0) + 0.05 for g in guesses]
		return Action(choice, target, rng.choices(guesses, weights)[0])
	return rng.choice(acts)


def rollout(game, me, action, rng):
	"""Play `action`, then the rest of the round. Returns the points I gained."""
	start = game.players_map[me].points
	game.play(me, action)
	while game.state == PLAYING:
		pid = game.current_pid
		game.play(pid, rollout_action(game, pid, rng))
	return game.players_map[me].points - start


def choose_action_mc(belief, view, budget=BUDGET, rng=None):
	rng = rng if rng is not None else random.Random()
	actions = list(view.legal_actions)
	if len(actions) == 1:
		return actions[0]

	deadline = time.monotonic() + budget
	base = rng.randrange(1 << 30)
	totals = {a: 0.0 for a in actions}
	counts = {a: 0 for a in actions}
	alive = list(actions)
	worlds = []          # sampled lazily, shared by every action

	def evaluate(action, i):
		while len(worlds) <= i:
			worlds.append(belief.sample_world())
		world_rng = random.Random(base + i)
		game = build_game(view, worlds[i], belief.unseen, world_rng)
		if game is None:
			return
		try:
			totals[action] += rollout(game, view.pid, action, world_rng)
			counts[action] += 1
		except GameError:
			pass

	done = 0
	step = FIRST_BATCH
	while time.monotonic() < deadline:
		for i in range(done, done + step):
			for action in alive:
				evaluate(action, i)
		done += step
		step = min(step * 2, 64)
		if len(alive) > KEEP_AT_LEAST:   # drop the worse half
			alive.sort(key=lambda a: totals[a] / counts[a] if counts[a] else -1, reverse=True)
			alive = alive[:max(KEEP_AT_LEAST, (len(alive) + 1) // 2)]

	best = [a for a in alive if counts[a]]
	if not best:
		return rng.choice(actions)
	return max(best, key=lambda a: (totals[a] / counts[a], rng.random()))
