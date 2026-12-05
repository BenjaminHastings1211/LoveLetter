"""
Smart bot (Belief + strategy) against random players on the real GameController.   python3 test_strategy.py [rounds]
Seat 0 is the smart bot, its seat in the order is rotated by the random starting player. Prints its round win rate
against the 1/players it would get if it were as good as everyone else.
"""

import random
import sys

from belief import Belief
from strategy import choose_action
from GameController import GameController, PLAYING

ME = 0


def play_round(rng, players):
	game = GameController(99, rng)
	for i in range(players):
		game.add_player("P%d" % i)
	game.start_round()
	belief = Belief(ME, particles=300, rng=rng)
	belief.start_round(game.players_map[ME].hand, game.public_snapshot())

	while game.state == PLAYING:
		pid = game.current_pid
		view = game.view_for(pid)
		if pid == ME:
			belief.on_turn(view.hand, view.public)
			action = choose_action(belief, view, rng)
		else:
			action = rng.choice(view.legal_actions)
		for event in game.play(pid, action):
			belief.on_event(event.redacted_for(ME), game.public_snapshot(), game.players_map[ME].hand)

	return ME in game.round_result.winners


def main():
	rounds = int(sys.argv[1]) if len(sys.argv) > 1 else 300
	rng = random.Random(7)
	for players in (2, 3, 4):
		wins = sum(play_round(rng, players) for _ in range(rounds))
		print("%d players: smart bot won %d/%d rounds (%.0f%%, fair share %.0f%%)" % (players, wins, rounds, 100 * wins / rounds, 100 / players))
		assert wins / rounds > 1.3 / players, "smart bot is not clearly better than random"
	print("ok")


if __name__ == '__main__':
	main()
