import logging
import os

from GameController import (
	GameController, HUMAN, AGENT, PLAYING, GAME_OVER, IllegalAction,
)
from TerminalRender import print_board

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 3


# Asks the player for a move. A player that raises or returns something illegal gets
# a few retries, then the first legal action is played for them so the game never stalls.
def choose_action(game, pid):
	player = game.players_map[pid]
	view = game.view_for(pid)

	for _ in range(MAX_ATTEMPTS):
		try:
			action = player.decide(view)
		except Exception:
			log.exception("player %s failed to decide", player.name)
			continue
		if action in view.legal_actions:
			return action
		log.warning("player %s returned illegal action %s", player.name, action)

	log.warning("player %s forfeits their choice, playing a default action", player.name)
	return view.legal_actions[0]


def broadcast(game, events):
	state = game.public_snapshot()
	for player in game.players_map.values():
		for event in events:
			try:
				player.process_event(state, event.redacted_for(player.id))
			except Exception:
				log.exception("player %s failed to process event", player.name)


def play_turn(game):
	pid = game.current_pid
	player = game.players_map[pid]

	if player.type == "Human":
		view = game.view_for(pid)
		print_board(view.public, viewer_pid=pid, viewer_hand=view.hand)

	events = game.play(pid, choose_action(game, pid))
	broadcast(game, events)


def announce_round(game):
	result = game.round_result
	names = game.public_state.names

	if result.reason == "high_card" or result.reason == "discard_sum" or result.reason == "shared":
		print("out of cards, tie breaker")
		for pid, value in result.showdown.items():
			print("%s held card %d"%(names[pid], value))
		if result.reason == "discard_sum":
			print("tied on cards in hand, won on discard sum")
		elif result.reason == "shared":
			print("tied on cards in hand and discard sum")

	for pid in result.winners:
		print("%s Won the round!"%names[pid])

	if result.game_winner is not None:
		print(names[result.game_winner], "Wins the game")


def run_game(game):
	while game.state != GAME_OVER:
		os.system('clear')
		game.start_round()
		while game.state == PLAYING:
			play_turn(game)
		announce_round(game)
		input()


if __name__ == '__main__':
	game = GameController(7)

	game.add_player("Ben", HUMAN)
	game.add_player("Holdcraft", HUMAN)
	# game.add_player("Ryan", AGENT)

	run_game(game)
