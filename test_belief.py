"""
Checks the belief tracker against real games.   python3 test_belief.py [games]

Players with a simple "usually play the lower card" habit play full rounds on the real GameController. Seat 0 carries
a Belief, fed exactly what the server would send it (events redacted for that seat). After every event we look at the
true hands (of players that are not mid-turn):
  - the truth must keep a non-zero probability (a zero means an update rule is wrong)
  - the average probability given to the truth should beat what card counting alone gives
"""

import random
import sys

from belief import Belief
from GameController import GameController, PLAYING

ME = 0


def policy(view, rng):
	actions = list(view.legal_actions)
	cards = sorted({a.card_index for a in actions})
	values = [view.hand[i].value for i in cards]
	if len(cards) == 2 and values[0] != values[1]:
		low, high = (cards[0], cards[1]) if values[0] < values[1] else (cards[1], cards[0])
		if max(values) == 8:
			choice = low if rng.random() < 0.98 else high
		else:
			choice = low if rng.random() < 0.7 else high
	else:
		choice = rng.choice(cards)
	return rng.choice([a for a in actions if a.card_index == choice])


def play_round(rng, players, stats):
	game = GameController(7, rng)
	for i in range(players):
		game.add_player("P%d" % i)
	game.start_round()
	belief = Belief(ME, particles=1000, rng=rng)
	belief.start_round(game.players_map[ME].hand, game.public_snapshot())

	while game.state == PLAYING:
		pid = game.current_pid
		if pid == ME:
			belief.on_turn(game.players_map[ME].hand, game.public_snapshot())
		action = policy(game.view_for(pid), rng)
		for event in game.play(pid, action):
			belief.on_event(event.redacted_for(ME), game.public_snapshot(), game.players_map[ME].hand)

		if game.state != PLAYING or not game.public_state.alive[ME]:
			break
		unseen = belief.unseen
		for other in game.players:
			if other == ME or other == game.current_pid or not game.public_state.alive[other]:
				continue
			truth = game.players_map[other].hand[0].value
			prob = belief.distribution(other).get(truth, 0.0)
			stats["checks"] += 1
			stats["zero"] += prob == 0.0
			stats["belief"] += prob
			stats["counting"] += unseen[truth] / sum(unseen.values())
			stats["certain"] += belief.known(other) == truth


def main():
	games = int(sys.argv[1]) if len(sys.argv) > 1 else 200
	rng = random.Random(1)
	for players in (2, 3, 4):
		stats = {"checks": 0, "zero": 0, "belief": 0.0, "counting": 0.0, "certain": 0}
		for _ in range(games):
			play_round(rng, players, stats)
		n = stats["checks"]
		print("%d players: %d checks, truth impossible in %d (%.2f%%), P(truth) belief %.3f vs card counting %.3f, certain & right %d" % (
			players, n, stats["zero"], 100 * stats["zero"] / n, stats["belief"] / n, stats["counting"] / n, stats["certain"]))
		assert stats["zero"] / n < 0.01, "belief often rules out the real hand"
		assert stats["belief"] > stats["counting"], "belief is no better than card counting"
	print("ok")


if __name__ == '__main__':
	main()
