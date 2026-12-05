"""
Wire format: one JSON object per line (newline-delimited JSON) over TCP.

client -> server (every command may carry an "id" which is echoed back in the reply):
	{"id":1, "cmd":"join", "name":"Ben"}                 # or with "token" to reclaim a seat
	{"id":2, "cmd":"play", "card_index":0, "target":1, "guess":3}
	{"id":3, "cmd":"sync"}                               # ask for a full state resync
	{"id":4, "cmd":"ping"}
	{"cmd":"done", "gate":n}                             # my screen has finished showing everything up to the server's "gate" n (no reply)
	{"id":5, "cmd":"chat", "text":"hi"}                  # "/start", "/exit", ... are host commands, "/watch", "/play", "/help" are for everyone; only the server sees them
	                                                     # (a join while a game runs, or into a full lobby of humans, seats you as a spectator: the join reply and "state" say "spectator":true, your pid is negative; spectators may chat)

server -> client:
	{"reply_to":1, "ok":true, ...}                       # answer to a command
	{"reply_to":2, "ok":false, "error":"..."}
	{"type":"lobby", "players":[...], "spectators":[names], "colors":{name:"#rrggbb"}, "kinds":{bot name:"easy"|"normal"|"hard"}, "host":name, "points_to_win":n, "seq":n}           # pushed messages carry a per-connection "seq"
	{"type":"state", "pack":{...}, "phase":..., "public":..., "hand":[...]}   # full sync (join / reconnect / sync)
	{"type":"round_start", "public":..., "hand":[...]}
	{"type":"turn", "hand":[...], "public":..., "legal_actions":[...], "timeout":s}
	{"type":"event", "event":{...redacted...}, "public":..., "hand":[...]}
	{"type":"round_over", "result":{...}, "public":..., "game_over":bool}
	{"type":"chat", "pid":n, "name":s, "color":"#rrggbb", "text":s}   # with "with_event":true it goes with the event that follows (a Guard's "I think ...")
	{"type":"pace", "pace":"fast"|"normal"|"slow"}       # animation speed everyone should use (also in "state"), set by the host's /pace
	{"type":"pack", "pack":{...}}                        # the host switched card pack (/pack <name>, between rounds only); same "pack" object as in "state"
	{"type":"notice", "text":s}                          # server message (host changed, game ended, ...)
	{"type":"clock", "pid":n, "seconds":s}              # sent to everybody at the start of a turn (and on a resync): pid has s seconds left to move
	{"type":"host", "host":name}                         # the host appointed someone else with /host <name>
	{"type":"gate", "id":n}                              # sent to seated humans after a move / the deal: answer {"cmd":"done","gate":n} once it has been shown (the game waits, at most a few seconds)
	{"type":"timeout"}                                   # you ran out of time, a move was played for you

Hands are lists of {value, name} cards; the server also sends the card_names table. Every message is built per recipient, so nothing
in it is hidden information for that recipient.
"""

import json
from dataclasses import asdict

from Deck import Card, pack_to_dict as deck_pack_to_dict
from GameController import Action, Event, PlayerView, PublicGameState, RoundResult

MAX_LINE = 1 << 16


class ProtocolError(ValueError):
	pass


def encode(msg):
	return (json.dumps(msg, separators=(",", ":")) + "\n").encode("utf-8")


def decode(line):
	try:
		msg = json.loads(line)
	except ValueError:  # includes bad JSON and bad utf-8
		raise ProtocolError("invalid JSON")
	if not isinstance(msg, dict):
		raise ProtocolError("message must be a JSON object")
	return msg


def _is_int(value):
	return isinstance(value, int) and not isinstance(value, bool)


# ---------------------------------------------------------------- actions

# validates an untrusted "play" command. legality is checked by the controller.
def parse_action(msg):
	card_index = msg.get("card_index")
	target = msg.get("target")
	guess = msg.get("guess")

	if not _is_int(card_index):
		raise ProtocolError("card_index must be an integer")
	if target is not None and not _is_int(target):
		raise ProtocolError("target must be an integer or null")
	if guess is not None and not _is_int(guess):
		raise ProtocolError("guess must be an integer or null")

	return Action(card_index, target, guess)


def action_to_dict(action):
	return {"card_index": action.card_index, "target": action.target, "guess": action.guess}


def action_from_dict(d):
	return Action(d["card_index"], d.get("target"), d.get("guess"))


# ---------------------------------------------------------------- cards / hands

# cards travel as {"value": n, "name": s}. Events, discards and results only
# carry values, so the full table is sent as "pack" on join / sync.
def hand_to_list(hand):
	return [{"value": card.value, "name": card.name} for card in hand]


def hand_from_list(cards):
	return tuple(Card(c["value"], c["name"]) for c in cards)


def pack_to_dict():
	return deck_pack_to_dict()


# ---------------------------------------------------------------- public state

def public_to_dict(ps):
	players = []
	for pid in ps.names:
		players.append({
			"pid": pid,
			"name": ps.names[pid],
			"color": ps.colors.get(pid),
			"alive": ps.alive[pid],
			"protected": ps.protected[pid],
			"points": ps.points[pid],
			"discards": list(ps.discards_by_player[pid]),
		})

	return {
		"cards_remaining": ps.cards_remaining,
		"turn_player_id": ps.turn_player_id,
		"players_remaining": ps.players_remaining,
		"points_to_win": ps.points_to_win,
		"players": players,
		"discard_pile": list(ps.discard_pile),
	}


def public_from_dict(d):
	ps = PublicGameState()
	ps.cards_remaining = d["cards_remaining"]
	ps.turn_player_id = d["turn_player_id"]
	ps.players_remaining = d["players_remaining"]
	ps.points_to_win = d.get("points_to_win")
	ps.discard_pile = list(d["discard_pile"])
	for p in d["players"]:
		pid = p["pid"]
		ps.names[pid] = p["name"]
		ps.colors[pid] = p.get("color")
		ps.alive[pid] = p["alive"]
		ps.protected[pid] = p["protected"]
		ps.points[pid] = p["points"]
		ps.discards_by_player[pid] = list(p["discards"])
	return ps


# ---------------------------------------------------------------- events / results

def event_to_dict(event):
	return asdict(event)


def event_from_dict(d):
	return Event(**d)


def result_to_dict(result):
	return {
		"winners": list(result.winners),
		"reason": result.reason,
		"showdown": {str(pid): value for pid, value in result.showdown.items()},
		"game_winner": result.game_winner,
	}


def result_from_dict(d):
	return RoundResult(
		winners=list(d["winners"]),
		reason=d["reason"],
		showdown={int(pid): value for pid, value in d["showdown"].items()},
		game_winner=d["game_winner"],
	)


# ---------------------------------------------------------------- turn

def turn_message(view, timeout):
	return {
		"type": "turn",
		"timeout": timeout,
		"hand": hand_to_list(view.hand),
		"public": public_to_dict(view.public),
		"legal_actions": [action_to_dict(a) for a in view.legal_actions],
	}


def view_from_turn_message(pid, msg):
	return PlayerView(
		pid=pid,
		hand=hand_from_list(msg["hand"]),
		public=public_from_dict(msg["public"]),
		legal_actions=tuple(action_from_dict(a) for a in msg["legal_actions"]),
	)
