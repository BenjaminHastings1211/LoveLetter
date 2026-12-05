"""
Monte Carlo bot against the one-step heuristic bot and against random players.   python3 test_montecarlo.py [rounds] [budget]
Every bot keeps its own Belief fed with what the server would send it. Seats rotate so nobody gets a fixed position.
"""

import random
import sys

from belief import Belief
from strategy import choose_action
from montecarlo import choose_action_mc
from GameController import GameController, PLAYING


def play_round(rng, kinds, budget):
	"""kinds: one of "random" | "heuristic" | "mc" per seat. Returns the list of seat indexes that won the round."""
	game = GameController(10 ** 6, rng)
	for i in range(len(kinds)):
		game.add_player("P%d" % i)
	game.start_round()
	beliefs = {}
	for pid, kind in enumerate(kinds):
		if kind != "random":
			beliefs[pid] = Belief(pid, particles=300, rng=rng)
			beliefs[pid].start_round(game.players_map[pid].hand, game.public_snapshot())

	while game.state == PLAYING:
		pid = game.current_pid
		view = game.view_for(pid)
		kind = kinds[pid]
		if kind == "random":
			action = rng.choice(view.legal_actions)
		else:
			beliefs[pid].on_turn(view.hand, view.public)
			if kind == "mc":
				action = choose_action_mc(beliefs[pid], view, budget=budget, rng=rng)
			else:
				action = choose_action(beliefs[pid], view, rng)
		for event in game.play(pid, action):
			for other, belief in beliefs.items():
				belief.on_event(event.redacted_for(other), game.public_snapshot(), game.players_map[other].hand)
	return game.round_result.winners


def match(rng, label, rounds, seats, budget):
	"""seats: kinds in seat order, the first is the one we are measuring; rotated each round."""
	wins = 0.0
	for r in range(rounds):
		k = r % len(seats)
		kinds = seats[k:] + seats[:k]
		winners = play_round(rng, kinds, budget)
		wins += sum(1 / len(winners) for w in winners if kinds[w] == seats[0] and w == (0 - k) % len(seats))
	print("%-34s %.0f%% of rounds (fair share %.0f%%)" % (label, 100 * wins / rounds, 100 / len(seats)))
	return wins / rounds


def main():
	rounds = int(sys.argv[1]) if len(sys.argv) > 1 else 100
	budget = float(sys.argv[2]) if len(sys.argv) > 2 else 0.1
	rng = random.Random(11)
	match(rng, "2p  mc vs heuristic", rounds, ["mc", "heuristic"], budget)
	match(rng, "2p  heuristic vs mc", rounds, ["heuristic", "mc"], budget)
	match(rng, "4p  mc vs 3 random", rounds, ["mc", "random", "random", "random"], budget)
	match(rng, "4p  mc vs 3 heuristic", rounds, ["mc", "heuristic", "heuristic", "heuristic"], budget)


if __name__ == '__main__':
	main()
