"""
Love Letter server. One game room, one TCP connection per player (see protocol.py).

Run:      python3 server.py [--host 127.0.0.1] [--port 9000] [--points 7]
Console:  type commands in this terminal:  start | end | bot add n [kind] | bot remove n [kind] | players | help | quit
Host:     the first human to join; sends /start, /exit, /host, /pace, /pack, /points, /bot as chat; everyone has /watch, /play, /help (commands are never shown to other players)
Bots:     `bot add n [easy|normal|hard]` spawns n bot.py processes that connect to this server like any client (2s delay)

The server is authoritative: clients only ever send a requested action, the
GameController validates it against the legal actions. Everything runs on one
asyncio loop and all game mutation happens in synchronous code (no awaits in the
middle of a state change), so no locking is needed.
"""

import argparse
import asyncio
import logging
import os
import random
import re
import secrets
import subprocess
import sys

import protocol as proto
from Deck import load_pack, list_packs, DEFAULT_PACK, PACK, card_name
from GameController import (
	GameController, GameError, HUMAN, AGENT, LOBBY, PLAYING, ROUND_OVER, GAME_OVER, MAX_PLAYERS,
)
from TerminalRender import describe_round_result
from HumanLogic import describe_event

log = logging.getLogger("server")

TURN_TIMEOUT = 60              # seconds a connected player has to move
DISCONNECTED_TURN_TIMEOUT = 3  # a player already gone when their turn starts gets only this long (a drop in the middle of a turn keeps the rest of it)
# kinds of bot: difficulty for the command line -> how bot.py is told
BOT_KINDS = {"easy": "random", "normal": "smart", "hard": "montecarlo"}
BOT_KIND_ALIASES = {"random": "easy", "smart": "normal", "heuristic": "normal", "monte": "hard", "montecarlo": "hard", "montycarlo": "hard", "mc": "hard"}
DEFAULT_BOT_KIND = "normal"
# bots are named from this list, in random order
BOT_NAMES = ["Gus", "Mabel", "Otis", "Pearl", "Rex", "Ziggy", "Nova", "Biscuit", "Waffles", "Pixel", "Maple", "Bruno", "Clover",
	"Fig", "Hazel", "Juno", "Kiwi", "Luna", "Milo", "Nugget", "Olive", "Pepper", "Quill", "Roxy", "Sprout", "Tango", "Wilbur",
	"Yara", "Basil", "Cosmo", "Dexter", "Ember", "Finn", "Ginger", "Harlow", "Iggy", "Jasper", "Koda", "Mochi", "Pickle"]
BOT_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bot.py")   # bots are separate processes that join over TCP
JOIN_TIMEOUT = 30              # a connection must send "join" within this long
MAX_BAD_MESSAGES = 5
SEAT_GRACE = 45                # seconds a human who left the lobby (or a spectator) keeps their place, so their token still works
DEAL_GATE_TIMEOUT = 20          # ... for the start of a round, whose reshuffle and deal take longer
GATE_TIMEOUT = 10               # most seconds the game waits for every player's screen to finish showing a move before it carries on
RESET_GRACE = 90               # seconds a room with no human connected waits for someone to come back (a rejoin with a token) before it resets
MAX_WRITE_BUFFER = 1 << 20     # drop clients that stop reading
MAX_NAME_LENGTH = 20
MAX_CHAT_LENGTH = 200
MIN_POINTS, MAX_POINTS = 4, 50   # what the host may set the winning score to with /points
PACES = ("fast", "normal", "slow")   # how quickly the clients play their animations, the host picks with /pace


# one per player, handed out in this order, so the first players always look the same
PALETTE = ["#ff6b6b", "#4dabf7", "#51cf66", "#fcc419", "#cc5de8", "#ff922b", "#22b8cf", "#f783ac"]

PHASE = {LOBBY: "lobby", PLAYING: "playing", ROUND_OVER: "round_over", GAME_OVER: "game_over"}


class Connection:
	def __init__(self, writer):
		self.writer = writer
		self.seq = 0
		self.closed = False

	def _write(self, msg):
		if self.closed:
			return
		if self.writer.transport.get_write_buffer_size() > MAX_WRITE_BUFFER:
			log.warning("client not reading, dropping connection")
			self.close()
			return
		self.writer.write(proto.encode(msg))

	def reply(self, req_id, ok=True, **fields):
		self._write({"reply_to": req_id, "ok": ok, **fields})

	def push(self, msg):
		self.seq += 1
		self._write({**msg, "seq": self.seq})

	def close(self):
		if not self.closed:
			self.closed = True
			self.writer.close()


class Session:
	def __init__(self, pid, name, token, is_bot=False, color=None, spectator=False):
		self.expiry = None           # timer that releases the place of a lobby player / spectator who disconnected
		self.kind = None             # a bot's difficulty (easy|normal|hard), shown by the UI next to its name, never in logs or chat
		self.spectator = spectator   # watching: no seat, no pid in the game (pids are negative), may chat
		self.want_play = False       # a spectator who asked for a seat during a game, gets one when the game goes back to the lobby
		self.pid = pid
		self.name = name
		self.color = color
		self.token = token
		self.is_bot = is_bot
		self.conn = None  # None while disconnected (and always for bots)

	def push(self, msg):
		if self.conn is not None:
			self.conn.push(msg)


def default_action(view):
	# used on timeout / failure: first legal move, but don't suicide with the Joker if avoidable
	safe = [a for a in view.legal_actions if view.hand[a.card_index].value != 8]
	return (safe or list(view.legal_actions))[0]


# colours player names in the server log (terminals only)
class ColorFormatter(logging.Formatter):
	def __init__(self, fmt, colorize):
		super().__init__(fmt)
		self.colorize = colorize

	def format(self, record):
		return self.colorize(super().format(record))


def ansi(text, color):
	r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
	return "\x1b[38;2;%d;%d;%dm%s\x1b[0m" % (r, g, b, text)


class Server:
	def __init__(self, point_threshold=7, pack=None):
		if pack is not None:
			load_pack(pack)
		self.point_threshold = point_threshold
		self._gate_id = 0
		self._gate_state = None     # the step the game is holding until every screen has caught up, see _gate
		self._deadline = None       # loop time the current turn's player must have moved by
		self._reset_timer = None    # pending reset of an abandoned room, see _reset_when_abandoned
		self._spectators_seen = 0   # spectators get negative pids, -1, -2, ... never reused
		self.host_pid = None  # first human in the room, may use /start and /exit
		self.pace = "normal"  # animation speed for everyone, see PACES
		self.game = GameController(point_threshold)
		self.sessions = {}    # pid -> Session
		self.by_token = {}    # token -> Session
		self._timer = None
		self._turn_serial = 0
		self._stop = asyncio.Event()
		self._stdin_buffer = b""
		self.bot_key = secrets.token_hex(16)   # only the bot processes we spawn know it, it marks a join as a bot
		self.bots = {}        # bot name -> subprocess.Popen
		self.address = ("127.0.0.1", 9000)   # where bots connect, set in run()

	def colorize(self, text):
		names = sorted((s.name for s in self.sessions.values() if s.color), key=len, reverse=True)
		if not names:
			return text
		colors = self._colors()
		pattern = re.compile(r"(?<!\w)(?:%s)(?!\w)" % "|".join(re.escape(n) for n in names))
		return pattern.sub(lambda m: ansi(m.group(), colors[m.group()]), text)

	def _pick_color(self):
		used = {s.color for s in self.sessions.values()}
		free = [c for c in PALETTE if c not in used]
		return free[0] if free else PALETTE[len(self.sessions) % len(PALETTE)]

	def _colors(self):
		return {s.name: s.color for s in self.sessions.values()}

	# everybody sees whose turn it is running out: the GUI shows the seconds on that player's mat
	def _push_clock(self, pid, remaining, only=None):
		message = {"type": "clock", "pid": pid, "seconds": int(remaining)}
		for s in ([only] if only else list(self.sessions.values())):
			s.push(message)

	def _disconnected(self):
		return [s.name for s in self.sessions.values() if s.conn is None and not s.is_bot and not s.spectator]

	def _presence(self):
		for s in self.sessions.values():
			s.push({"type": "presence", "disconnected": self._disconnected()})

	def _kinds(self):
		return {s.name: s.kind for s in self.sessions.values() if s.kind}

	def _host_name(self):
		host = self.sessions.get(self.host_pid)
		return host.name if host else None

	# the host is always a connected human (seated players first, then spectators); called whenever that may have stopped being true
	def _ensure_host(self):
		host = self.sessions.get(self.host_pid)
		if host is not None and host.conn is not None:
			return
		had_host = self.host_pid is not None
		self.host_pid = None
		for s in sorted(self.sessions.values(), key=lambda s: s.spectator):
			if not s.is_bot and s.conn is not None:
				self.host_pid = s.pid
				break
		if self.host_pid is not None and had_host:
			name = self.sessions[self.host_pid].name
			self._notice("%s is now the host" % name)
			log.info("%s is now the host", name)

	# nobody human is connected any more: the room would stay locked (a game nobody can finish, bots with nobody to play)
	def _abandoned(self):
		return not any(s.conn is not None and not s.is_bot for s in self.sessions.values())

	def _drop(self, session):
		self._remove_session(session)
		self._ensure_host()
		self._roster_changed()
		self._reset_when_abandoned()

	# the time to come back is over
	def _expire(self, session):
		session.expiry = None
		if self.sessions.get(session.pid) is session and session.conn is None:
			log.info("%s did not come back, their place is released", session.name)
			self._drop(session)

	# nobody human is left: give them RESET_GRACE seconds to come back with their token, then start over
	def _reset_when_abandoned(self):
		if self._abandoned() and self._reset_timer is None:
			self._reset_timer = asyncio.get_running_loop().call_later(RESET_GRACE, self._reset_if_abandoned)

	def _reset_if_abandoned(self):
		self._reset_timer = None
		if self._abandoned():
			self._reset()

	def _reset(self):
		log.info("Everyone left, back to an empty lobby")
		self._cancel_gate()
		if self._reset_timer is not None:
			self._reset_timer.cancel()
			self._reset_timer = None
		self._cancel_timer()
		self._turn_serial += 1
		for s in list(self.sessions.values()):
			if s.conn is not None:
				conn, s.conn = s.conn, None    # the handler then sees a stale connection and leaves the session alone
				conn.close()
		for name in list(self.bots):
			self._reap_bot(name)
		self.game = GameController(self.point_threshold)
		self.sessions = {}
		self.by_token = {}
		self.host_pid = None

	def _new_spectator_pid(self):
		self._spectators_seen += 1
		return -self._spectators_seen

	# a session gets another pid (its seat changed): keep the sessions table and the host pointing at it
	def _set_pid(self, session, pid):
		self.sessions.pop(session.pid, None)
		if self.host_pid == session.pid:
			self.host_pid = pid
		session.pid = pid
		self.sessions[pid] = session

	# takes a session out of the room. A seated player only in the lobby (the game forgets them)
	def _remove_session(self, session):
		if session.conn is not None:
			conn, session.conn = session.conn, None
			conn.close()
		if not session.spectator and session.pid in self.game.players_map:
			self.game.remove_player(session.pid)
		self.sessions.pop(session.pid, None)
		self.by_token.pop(session.token, None)
		self._reap_bot(session.name)

	# a full lobby makes room for a human by dropping the newest bot
	def _replace_bot(self, for_name):
		bots = [s for s in self.sessions.values() if s.is_bot and not s.spectator]
		if not bots:
			return False
		bot = bots[-1]
		self._remove_session(bot)
		self._notice("%s took the seat of %s" % (for_name, bot.name))
		return True

	def _roster_changed(self):
		if self.game.state == LOBBY:    # a lobby screen in the middle of a game would wipe the table
			self._broadcast_lobby()

	def _notice(self, text):
		for s in self.sessions.values():
			s.push({"type": "notice", "text": text})

	# ------------------------------------------------------------ connections

	async def handle_client(self, reader, writer):
		conn = Connection(writer)
		session = None
		bad_messages = 0

		try:
			while True:
				try:
					line = await asyncio.wait_for(reader.readline(), None if session else JOIN_TIMEOUT)
				except asyncio.TimeoutError:
					break
				except ValueError:  # line longer than MAX_LINE
					conn.reply(None, False, error="message too long")
					break
				if not line:
					break

				try:
					msg = proto.decode(line)
				except proto.ProtocolError as e:
					bad_messages += 1
					conn.reply(None, False, error=str(e))
					if bad_messages >= MAX_BAD_MESSAGES:
						break
					continue

				session = self._dispatch(conn, session, msg)
		except ConnectionError:
			pass
		finally:
			self._disconnect(conn, session)
			conn.close()

	def _dispatch(self, conn, session, msg):
		req_id = msg.get("id")
		cmd = msg.get("cmd")

		if cmd == "join":
			return self._cmd_join(conn, session, req_id, msg)

		if session is None:
			conn.reply(req_id, False, error="join first")
			return None

		if cmd == "play":
			self._cmd_play(conn, session, req_id, msg)
		elif cmd == "chat":
			self._cmd_chat(conn, session, req_id, msg)
		elif cmd == "sync":
			conn.reply(req_id)
			self._send_state(session)
		elif cmd == "ping":
			conn.reply(req_id)
		elif cmd == "done":       # this client has finished showing everything up to gate `gate` (no reply)
			self._gate_done(session, msg.get("gate"))
		else:
			conn.reply(req_id, False, error="unknown command")

		return session

	def _disconnect(self, conn, session):
		# a stale connection (replaced by a reconnect) must not touch the session
		if session is None or session.conn is not conn:
			return
		session.conn = None
		log.info("%s disconnected", session.name)
		self._gate_check()          # the game does not wait for somebody who is gone
		if self.sessions.get(session.pid) is not session:   # already removed (bot replaced, room reset)
			return
		if not session.is_bot and not session.spectator:
			self._presence()       # their plate says "Disconnected..." until they are back
			self._notice("%s lost their connection" % session.name)

		if session.spectator or self.game.state == LOBBY:
			if session.is_bot:
				self._drop(session)
			else:      # keep the place for a while: the token they were given reclaims it
				self._ensure_host()
				self._reset_when_abandoned()
				session.expiry = asyncio.get_running_loop().call_later(SEAT_GRACE, self._expire, session)
				log.info("%s keeps their place for %ds, their token reclaims it", session.name, SEAT_GRACE)
			return

		self._ensure_host()
		self._reset_when_abandoned()
		if self.game.state == PLAYING and self.game.current_pid == session.pid and self._gate_state is None:
			self._start_turn_io(fresh=False)  # their seat stays and the rest of the turn is theirs, then a default action is played

	# ------------------------------------------------------------ commands

	def _cmd_join(self, conn, session, req_id, msg):
		if session is not None:
			conn.reply(req_id, False, error="already joined")
			return session
		if self._reset_timer is not None:      # somebody is back, the room is not abandoned any more
			self._reset_timer.cancel()
			self._reset_timer = None

		token = msg.get("token")
		session = self.by_token.get(token) if isinstance(token, str) else None
		if token is not None:       # only the start of a token is logged, it is a password for the seat
			who = msg.get("name") if isinstance(msg.get("name"), str) else "?"
			log.info("%s is trying to rejoin with token %s...", who, str(token)[:6])
			if session is None:
				log.info("token %s... is not known (the seat was released when they left, or the room was reset): %s joins as a new player instead",
					str(token)[:6], who)
		# a token the server no longer knows (a spectator's seat is gone the moment they disconnect, a reset room or
		# a restarted server forgot it) is not an error: the player just joins again by name
		if session is not None:
			if session.expiry is not None:
				session.expiry.cancel()
				session.expiry = None
			if session.conn is not None:
				session.conn.close()
			session.conn = conn
			if self.host_pid is None:
				self.host_pid = session.pid
			conn.reply(req_id, pid=session.pid, token=session.token, name=session.name, color=session.color,
				host=self.host_pid == session.pid, rejoined=True, spectator=session.spectator, pack=proto.pack_to_dict())
			self._presence()
			self._notice("%s is back" % session.name)
			log.info("token accepted: %s has returned (%s)", session.name, "watching" if session.spectator else "seat %d" % (self.game.players.index(session.pid) + 1))
			self._send_state(session)
			return session

		name = msg.get("name")
		if not isinstance(name, str) or not name.strip() or len(name.strip()) > MAX_NAME_LENGTH or not name.isprintable():
			conn.reply(req_id, False, error="name must be 1-%d printable characters" % MAX_NAME_LENGTH)
			return None
		name = name.strip()
		if name in self._session_names():
			conn.reply(req_id, False, error="the name %s is already taken" % name)
			return None
		bot_key = msg.get("bot_key")
		is_bot = isinstance(bot_key, str) and secrets.compare_digest(bot_key, self.bot_key)

		# a game is running, or the lobby is full of humans: watch. A full lobby with bots in it gives a bot's seat to a human
		spectator = False
		if not is_bot:
			if self.game.state != LOBBY:
				spectator = True
			elif self.game.player_count >= MAX_PLAYERS and not self._replace_bot(name):
				spectator = True

		try:
			pid = self._new_spectator_pid() if spectator else self.game.add_player(name, AGENT if is_bot else HUMAN).id
		except GameError as e:
			conn.reply(req_id, False, error=str(e))
			return None

		session = Session(pid, name, secrets.token_hex(16), is_bot=is_bot, color=self._pick_color(), spectator=spectator)
		session.conn = conn
		if is_bot:
			session.kind = getattr(self.bots.get(name), "kind", None)
		self.sessions[pid] = session
		self.by_token[session.token] = session
		if not spectator:
			self.game.public_state.colors[pid] = session.color
		if self.host_pid is None and not is_bot:
			self.host_pid = session.pid

		conn.reply(req_id, pid=session.pid, token=session.token, name=name, color=session.color,
			host=self.host_pid == session.pid, rejoined=False, spectator=spectator, pack=proto.pack_to_dict())
		log.info("%s joined%s", name, " as host" if self.host_pid == session.pid else (" (bot)" if is_bot else (" as a spectator" if spectator else "")))
		if self.game.state == LOBBY:
			self._broadcast_lobby()
		else:
			self._notice("%s is watching" % name)
			self._send_state(session)
		return session

	def _cmd_chat(self, conn, session, req_id, msg):
		text = msg.get("text")
		if not isinstance(text, str) or not text.strip():
			conn.reply(req_id, False, error="empty message")
			return
		text = text.strip()
		if len(text) > MAX_CHAT_LENGTH or not text.isprintable():
			conn.reply(req_id, False, error="message must be at most %d printable characters" % MAX_CHAT_LENGTH)
			return

		if text.startswith("/"):
			self._host_command(conn, session, req_id, text)
			return

		conn.reply(req_id)
		log.info("%s: %s", session.name, text)
		for s in self.sessions.values():
			s.push({"type": "chat", "pid": session.pid, "name": session.name, "color": session.color, "text": text})

	# "/command" typed into chat: only ever goes to the server, other players never see it
	def _host_command(self, conn, session, req_id, text):
		command = text.split()[0].lower()
		args = text.split()[1:]
		everyone = {"/help": lambda: self._cmd_help(session), "/watch": lambda: self._cmd_watch(session), "/play": lambda: self._cmd_sit(session)}
		host_only = {"/start": lambda: self.cmd_start(), "/exit": lambda: self.cmd_end(),
			"/pace": lambda: self._cmd_pace(args), "/pack": lambda: self._cmd_pack(args),
			"/points": lambda: self._cmd_points(args), "/bot": lambda: self.cmd_bot(args), "/host": lambda: self._cmd_host(session, args)}
		handler = everyone.get(command) or host_only.get(command)
		if handler is None:
			conn.reply(req_id, False, error="unknown command %s (try /help)" % command)
		elif command in host_only and session.pid != self.host_pid:
			conn.reply(req_id, False, error="only the host can use %s" % command)
		else:
			error = handler()
			if error:
				conn.reply(req_id, False, error=error)
			else:
				conn.reply(req_id)
				log.info("%s used %s", session.name, command)

	# /host <name>: hand the host role to another human (a spectator is fine, a bot is not)
	def _cmd_host(self, session, args):
		if not args:
			return "usage: /host <name>"
		name = " ".join(args)
		wanted = next((s for s in self.sessions.values() if s.name.lower() == name.lower()), None)
		if wanted is None:
			return "nobody called %r is here" % name
		if wanted.is_bot:
			return "%s is a bot, the host has to be a human" % wanted.name
		if wanted is session:
			return "you are already the host"
		if wanted.conn is None:
			return "%s is not connected right now" % wanted.name
		self.host_pid = wanted.pid
		self._notice("%s made %s the host" % (session.name, wanted.name))
		log.info("%s is now the host (appointed by %s)", wanted.name, session.name)
		for s in self.sessions.values():
			s.push({"type": "host", "host": wanted.name})
		self._roster_changed()

	# /watch: give up the seat and watch, in the lobby only (leaving a game would break the round)
	def _cmd_watch(self, session):
		if session.spectator:
			return "you are already watching"
		if self.game.state != LOBBY:
			return "you can only sit out in the lobby, wait for the game to end"
		self.game.remove_player(session.pid)
		self._set_pid(session, self._new_spectator_pid())
		session.spectator = True
		self._notice("%s is now watching" % session.name)
		self._send_state(session)       # it carries the new pid
		self._broadcast_lobby()

	# /play: take a seat. In the lobby at once (a bot gives up its seat if the table is full), during a game
	# the spectator is seated when the game goes back to the lobby
	def _cmd_sit(self, session):
		if not session.spectator:
			return "you are already playing"
		if self.game.state != LOBBY:
			session.want_play = True
			session.push({"type": "notice", "text": "You will get a seat when the game goes back to the lobby"})
			return
		error = self._seat(session)
		if error:
			return error
		self._send_state(session)
		self._broadcast_lobby()

	def _seat(self, session):
		if self.game.player_count >= MAX_PLAYERS and not self._replace_bot(session.name):
			return "the table is full"
		player = self.game.add_player(session.name, HUMAN)
		self._set_pid(session, player.id)
		session.spectator = session.want_play = False
		self.game.public_state.colors[player.id] = session.color
		self._notice("%s is now playing" % session.name)

	def _cmd_pace(self, args):
		if len(args) != 1 or args[0].lower() not in PACES:
			return "usage: /pace %s (now: %s)" % ("|".join(PACES), self.pace)
		self.pace = args[0].lower()
		for s in self.sessions.values():
			s.push({"type": "pace", "pace": self.pace})
		self._notice("Pace of play: %s" % self.pace)

	# /pack lists the packs, /pack <name> switches to one. Only between rounds: the clients keep card art in
	# flight and names in their log, a switch in the middle of a round would change faces under them.
	def _cmd_pack(self, args):
		packs = list_packs()
		options = "available packs: %s (now: %s)" % (", ".join(packs), PACK["id"])
		if not args:
			self.sessions[self.host_pid].push({"type": "notice", "text": "usage: /pack <name>, " + options})
			return
		name = " ".join(args)
		match = next((p for p in packs if p.lower() == name.lower()), None)   # only names found on disk, never a path
		if match is None:
			return "no pack called %r, %s" % (name, options)
		if self.game.state == PLAYING:
			return "can't change the card pack during a round, wait until it is over"
		try:
			load_pack(match)
		except Exception as e:
			log.exception("could not load pack %s", match)
			return "could not load pack %s: %s" % (match, e)
		message = {"type": "pack", "pack": proto.pack_to_dict()}
		for s in self.sessions.values():
			s.push(message)
		self._notice("Card pack: %s" % match)

	# /points <n>: the score that wins the game. Only in the lobby, a game in progress (also between rounds)
	# has scores that were played towards the old target.
	def _cmd_points(self, args):
		usage = "usage: /points <%d-%d> (now: %d)" % (MIN_POINTS, MAX_POINTS, self.point_threshold)
		if len(args) != 1:
			return usage
		try:
			n = int(args[0])
		except ValueError:
			return usage
		if not MIN_POINTS <= n <= MAX_POINTS:
			return "points to win must be between %d and %d (now: %d)" % (MIN_POINTS, MAX_POINTS, self.point_threshold)
		if self.game.state != LOBBY:
			return "can't change the points to win during a game, /exit goes back to the lobby first"
		self.point_threshold = self.game.point_threshold = self.game.public_state.points_to_win = n
		self._notice("Points to win: %d" % n)
		self._broadcast_lobby()      # the lobby screen shows it

	def _cmd_help(self, session):
		lines = ["Commands:", "/watch - sit out and watch the game (in the lobby)", "/play - take a seat (during a game: when it is back in the lobby)", "/help - show this list"]
		if session.pid == self.host_pid:
			lines += ["Host commands:", "/start - start the game, or the next round", "/exit - end the game and go back to the lobby",
				"/host <name> - make another human (a spectator is fine) the host",
				"/pace fast|normal|slow - how fast everyone's animations play (now: %s)" % self.pace,
				"/pack [name] - list the card packs, or switch to one between rounds (now: %s)" % PACK["id"],
				"/points <n> - points needed to win, %d-%d, in the lobby only (now: %d)" % (MIN_POINTS, MAX_POINTS, self.point_threshold),
				"/bot add <n> [%s] | /bot remove <n> [kind] - add or remove bots, in the lobby only" % "|".join(BOT_KINDS)]
		for line in lines:
			session.push({"type": "notice", "text": line})

	def _cmd_play(self, conn, session, req_id, msg):
		try:
			action = proto.parse_action(msg)
			events = self.game.play(session.pid, action)
		except GameError as e:
			conn.reply(req_id, False, error=str(e))
			return
		except proto.ProtocolError as e:
			conn.reply(req_id, False, error=str(e))
			return

		conn.reply(req_id)
		self._publish(events)

	# ------------------------------------------------------------ broadcasting

	def _hand(self, pid):
		player = self.game.players_map.get(pid)     # a spectator has no hand
		return proto.hand_to_list(player.hand) if player else []

	def _broadcast_lobby(self):
		players = [self.game.players_map[pid].name for pid in self.game.players]
		for s in self.sessions.values():
			s.push({"type": "lobby", "players": players, "max_players": MAX_PLAYERS, "colors": self._colors(), "kinds": self._kinds(), "disconnected": self._disconnected(), "host": self._host_name(),
				"points_to_win": self.point_threshold, "spectators": self._spectator_names()})

	def _spectator_names(self):
		return [s.name for s in self.sessions.values() if s.spectator]

	def _send_state(self, session):
		game = self.game
		msg = {
			"type": "state",
			"pack": proto.pack_to_dict(),
			"phase": PHASE[game.state],
			"pid": session.pid,
			"players": [game.players_map[pid].name for pid in game.players],
			"spectators": self._spectator_names(),
			"spectator": session.spectator,
			"colors": self._colors(),
			"kinds": self._kinds(),
			"disconnected": self._disconnected(),
			"host": self._host_name(),
			"pace": self.pace,
			"points_to_win": self.point_threshold,
		}
		if game.state != LOBBY:
			msg["public"] = proto.public_to_dict(game.public_state)
			msg["hand"] = self._hand(session.pid)
		if game.round_result is not None:
			msg["result"] = proto.result_to_dict(game.round_result)
		session.push(msg)

		if self._gate_state is not None:
			pass      # the turn has not started yet, it is sent (to everybody) when the screens have caught up
		elif game.state == PLAYING and game.current_pid == session.pid:
			self._start_turn_io(fresh=False)  # resend the turn, with the time that is left
		elif game.state == PLAYING and self._deadline is not None:
			self._push_clock(game.current_pid, max(1.0, self._deadline - asyncio.get_running_loop().time()), only=session)

	def _log_events(self, events):
		names = self.game.public_state.names
		for event in events:
			for line in describe_event(names, event).splitlines():
				log.info("%s", line)

	def _log_round_start(self):
		game = self.game
		names = game.public_state.names
		log.info("Round started with %s (deck: %d cards)", ", ".join(names[pid] for pid in game.players), len(game.deck))
		for pid in game.players:
			log.info("%s was dealt %s", names[pid], game.players_map[pid].hand[0].name)

	def _log_turn(self):
		game = self.game
		pid = game.current_pid
		player = game.players_map[pid]
		hand = [c.name for c in player.hand]
		log.info("%s's turn: drew %s (hand: %s, deck: %d cards left)", player.name, hand[-1], ", ".join(hand), len(game.deck))

	# called after every successful game.play()
	def _publish(self, events):
		self._cancel_timer()
		self._log_events(events)
		public = proto.public_to_dict(self.game.public_state)

		for event in events:    # a Guard accusation is said out loud, in chat, as the player who made it
			if event.card_value == 1 and event.target_pid is not None and event.guessed_value is not None:
				self._say(event.pid, "I think %s has %s" % (self.game.public_state.names[event.target_pid], card_name(event.guessed_value)))

		for s in self.sessions.values():
			for event in events:
				s.push({
					"type": "event",
					"event": proto.event_to_dict(event.redacted_for(s.pid)),
					"public": public,
					"hand": self._hand(s.pid),
				})

		if self.game.state in (ROUND_OVER, GAME_OVER):
			self._announce_round_over(public)
		else:
			self._gate(self._next_turn)     # the next turn waits until every screen has finished showing this move

	def _next_turn(self):
		if self.game.state == PLAYING:
			self._log_turn()
			self._start_turn_io()

	# ------------------------------------------------------------ the gate
	# Every client plays what it is sent as an animation. So that the screens stay in step, whatever starts the next
	# step (the turn and its clock, a bot's thinking time) waits until each seated human's client has said it is done
	# ("done" with the gate's id, sent when its animation queue has run dry up to the "gate" message), or GATE_TIMEOUT.

	def _gate(self, then, timeout=None):
		timeout = timeout or GATE_TIMEOUT
		self._cancel_gate()
		waiting = {s for s in self.sessions.values() if s.conn is not None and not s.is_bot and not s.spectator}
		if not waiting:
			then()
			return
		self._gate_id += 1
		self._gate_state = {"id": self._gate_id, "waiting": waiting, "then": then,
			"timer": asyncio.get_running_loop().call_later(timeout, self._gate_release, self._gate_id, True), "timeout": timeout}
		for s in waiting:
			s.push({"type": "gate", "id": self._gate_id})

	def _cancel_gate(self):
		if self._gate_state is not None:
			self._gate_state["timer"].cancel()
			self._gate_state = None

	def _gate_done(self, session, gate_id):
		g = self._gate_state
		if g is not None and g["id"] == gate_id:
			g["waiting"].discard(session)
			self._gate_check()

	# nobody left to wait for (they have all answered, or dropped)
	def _gate_check(self):
		g = self._gate_state
		if g is not None and not any(s.conn is not None for s in g["waiting"]):
			self._gate_release(g["id"])

	def _gate_release(self, gate_id, timed_out=False):
		g = self._gate_state
		if g is None or g["id"] != gate_id:
			return
		if timed_out:
			log.info("%s did not finish showing the move in %ds, carrying on without them", ", ".join(s.name for s in g["waiting"]), g["timeout"])
		self._cancel_gate()
		g["then"]()

	# a chat line from a player that the server writes for them
	def _say(self, pid, text):
		speaker = self.sessions[pid]
		log.info("%s: %s", speaker.name, text)
		for s in self.sessions.values():
			# with_event: it belongs to the event pushed right after it, a GUI shows it as part of that event's animation
			s.push({"type": "chat", "pid": pid, "name": speaker.name, "color": speaker.color, "text": text, "with_event": True})

	def _announce_round_over(self, public):
		game = self.game
		for s in self.sessions.values():
			s.push({
				"type": "round_over",
				"result": proto.result_to_dict(game.round_result),
				"public": public,
				"game_over": game.state == GAME_OVER,
			})

		for line in describe_round_result(game.round_result, game.public_state.names).splitlines():
			log.info("%s", line)
		if game.state == GAME_OVER:
			print("Game over. Type 'end' to go back to the lobby.")
		else:
			print("Round over. Type 'start' for the next round.")

	# ------------------------------------------------------------ turns

	def _cancel_timer(self):
		if self._timer is not None:
			self._timer.cancel()
			self._timer = None

	# tell whoever's turn it is to move, and arm the timer that moves for them if they don't
	# fresh: a new turn (a full turn, or the short timeout if they are gone already). Not fresh (a disconnect or a
	# resync in the middle of the turn): the same deadline carries on, nobody gets extra time by reconnecting.
	def _start_turn_io(self, fresh=True):
		self._cancel_timer()
		self._turn_serial += 1
		pid = self.game.current_pid
		session = self.sessions[pid]
		serial = self._turn_serial
		loop = asyncio.get_running_loop()

		now = loop.time()
		if fresh or self._deadline is None:
			self._deadline = now + (TURN_TIMEOUT if session.conn is not None else DISCONNECTED_TURN_TIMEOUT)
		remaining = max(1.0, self._deadline - now)
		if session.conn is not None:
			session.push(proto.turn_message(self.game.view_for(pid), int(remaining)))
		self._push_clock(pid, remaining)
		self._timer = loop.call_later(remaining, self._on_timeout, pid, serial)

	def _turn_is_current(self, pid, serial):
		return serial == self._turn_serial and self.game.state == PLAYING and self.game.current_pid == pid

	def _on_timeout(self, pid, serial):
		if not self._turn_is_current(pid, serial):
			return
		view = self.game.view_for(pid)
		session = self.sessions[pid]
		if session.conn is None:
			log.info("%s is disconnected, playing a default action for them", session.name)
		else:
			log.info("%s ran out of time (%ds), playing a default action", session.name, TURN_TIMEOUT)
		session.push({"type": "timeout"})
		self._publish(self.game.play(pid, default_action(view)))

	# ------------------------------------------------------------ server console

	# start / end return an error message, or None on success
	def cmd_start(self):
		game = self.game
		for s in [s for s in self.sessions.values() if s.conn is None and not s.is_bot and game.state == LOBBY]:
			self._remove_session(s)      # somebody who left the lobby and has not come back does not get a seat in the game
		if game.state == GAME_OVER:
			return "Game is over. /exit goes back to the lobby."
		try:
			game.start_round()
		except GameError as e:
			return str(e)

		public = proto.public_to_dict(game.public_state)
		for s in self.sessions.values():
			s.push({"type": "round_start", "public": public, "hand": self._hand(s.pid)})
		self._log_round_start()
		self._gate(self._next_turn, DEAL_GATE_TIMEOUT)       # the reshuffle and the deal have to be shown on every screen first

	# back to the lobby, keeping everyone still connected (and the bots) so more players can join
	def cmd_end(self):
		if self.game.state == LOBBY:
			return "Already in the lobby"
		self._cancel_timer()
		self._cancel_gate()
		self._turn_serial += 1

		old = list(self.sessions.values())
		host = self.sessions.get(self.host_pid)
		keep = [s for s in old if s.conn is not None]   # bots are connections too, a dead one is dropped
		for s in old:
			if s not in keep:
				del self.by_token[s.token]
				self._reap_bot(s.name)

		self.game = GameController(self.point_threshold)
		self.sessions = {}
		for s in keep:
			if s.spectator:
				self.sessions[s.pid] = s
				continue
			player = self.game.add_player(s.name, AGENT if s.is_bot else HUMAN)
			s.pid = player.id  # pids are not reused, so clients learn the new one from the "state" below
			self.sessions[s.pid] = s
			self.game.public_state.colors[s.pid] = s.color
		self.host_pid = host.pid if host in keep else None

		for s in keep:      # spectators who asked for a seat during the game
			if s.spectator and s.want_play:
				error = self._seat(s)
				if error:
					s.want_play = False
					s.push({"type": "notice", "text": "No seat for you: %s" % error})

		self._ensure_host()
		log.info("Game ended, back in the lobby with %s", ", ".join(s.name for s in keep) or "nobody")
		for s in list(self.sessions.values()):
			self._send_state(s)
		self._notice("The host ended the game, back in the lobby")
		self._broadcast_lobby()

	# bot add <n> / bot remove <n>, returns an error message or None. Bots are separate bot.py processes that
	# join over TCP like any client, so they show up in the lobby once they have connected.
	def cmd_bot(self, args):
		usage = "usage: bot add <n> [%s] | bot remove <n> [kind]   (default kind: %s)" % ("|".join(BOT_KINDS), DEFAULT_BOT_KIND)
		if not args or args[0].lower() not in ("add", "remove") or len(args) > 3:
			return usage
		try:
			n = int(args[1]) if len(args) >= 2 else 1
		except ValueError:
			return usage
		if n < 1:
			return usage
		kind = None
		if len(args) == 3:
			kind = BOT_KIND_ALIASES.get(args[2].lower(), args[2].lower())
			if kind not in BOT_KINDS:
				return "unknown bot kind %r, choose from: %s" % (args[2], ", ".join(BOT_KINDS))
		if self.game.state != LOBBY:
			return "bots can only be added or removed in the lobby, end the game first"

		if args[0].lower() == "add":
			pending = sum(1 for name in self.bots if name not in self._session_names())   # spawned, not connected yet
			free = MAX_PLAYERS - len(self.game.players) - pending
			if n > free:
				return "no room for %d more bot%s (%d free seat%s)" % (n, "" if n == 1 else "s", free, "" if free == 1 else "s")
			kind = kind or DEFAULT_BOT_KIND
			for _ in range(n):
				self._spawn_bot(kind)
			log.info("Added %d %s bot%s", n, kind, "" if n == 1 else "s")
			return

		names = [name for name, proc in self.bots.items() if kind is None or proc.kind == kind]
		if not names:
			return "there are no %sbots" % (kind + " " if kind else "")
		for name in names[::-1][:n]:   # newest first
			proc = self.bots.pop(name)
			proc.terminate()
			proc.wait()   # the signal is instant, this only reaps the process
			for s in self.sessions.values():
				if s.name == name and s.conn is not None:
					s.conn.close()   # the lobby clean-up runs when the connection handler sees it
		log.info("Removed up to %d bot%s", n, "" if n == 1 else "s")

	def _session_names(self):
		return {s.name for s in self.sessions.values()}

	def _spawn_bot(self, kind):
		wire_kind = BOT_KINDS[kind]
		taken = self._session_names() | set(self.bots)
		free = [n for n in BOT_NAMES if n not in taken]
		if free:
			name = random.choice(free)
		else:
			number = 1
			while "Bot%d" % number in taken:
				number += 1
			name = "Bot%d" % number
		host, port = self.address
		proc = subprocess.Popen(
			[sys.executable, BOT_SCRIPT, name, "--kind", wire_kind, "--host", host, "--port", str(port)],
			env={**os.environ, "LOVELETTER_BOT_KEY": self.bot_key}, stdin=subprocess.DEVNULL)
		proc.kind = kind
		self.bots[name] = proc

	# the bot's connection is gone for good, make sure its process is too
	def _reap_bot(self, name):
		proc = self.bots.pop(name, None)
		if proc is not None:
			proc.terminate()
			proc.wait()

	def cmd_players(self):
		if not self.sessions:
			print("(no players)")
		for s in self.sessions.values():
			status = "bot" if s.is_bot else ("connected" if s.conn else "disconnected")
			if s.spectator:
				print("%d  %-20s %s  watching" % (s.pid, s.name, status))
			else:
				print("%d  %-20s %s  points=%d" % (s.pid, s.name, status, self.game.players_map[s.pid].points))

	# raw reads + our own line splitting: sys.stdin.readline() buffers internally, so with several
	# lines arriving at once (paste, pipes) the loop would not be woken up for the later ones
	def on_console_data(self):
		fd = sys.stdin.fileno()
		data = os.read(fd, 4096)
		if not data:  # stdin closed, keep serving
			asyncio.get_running_loop().remove_reader(fd)
			return

		self._stdin_buffer += data
		while b"\n" in self._stdin_buffer:
			line, self._stdin_buffer = self._stdin_buffer.split(b"\n", 1)
			self.on_console_line(line.decode("utf-8", errors="replace"))

	def on_console_line(self, line):
		parts = line.split()
		if not parts:
			return
		cmd, args = parts[0].lower(), parts[1:]

		if cmd == "start":
			error = self.cmd_start()
			if error:
				print(error)
		elif cmd == "end":
			error = self.cmd_end()
			if error:
				print(error)
		elif cmd == "bot":
			error = self.cmd_bot(args)
			if error:
				print(error)
		elif cmd == "players":
			self.cmd_players()
		elif cmd in ("quit", "exit", "stop"):
			self._stop.set()
		else:
			print("commands: start | end | bot add n [kind] | bot remove n [kind] | players | quit")

	# ------------------------------------------------------------ lifecycle

	async def run(self, host, port):
		server = await asyncio.start_server(self.handle_client, host, port, limit=proto.MAX_LINE)
		self.address = ("127.0.0.1" if host in ("0.0.0.0", "", "::") else host, port)
		loop = asyncio.get_running_loop()
		try:
			loop.add_reader(sys.stdin.fileno(), self.on_console_data)
		except (OSError, NotImplementedError, ValueError):
			log.warning("console input not available")

		print("Listening on %s:%d" % (host, port))
		print("commands: start | end | bot add n [kind] | bot remove n [kind] | players | quit")

		try:
			await self._stop.wait()
		finally:
			try:
				loop.remove_reader(sys.stdin.fileno())
			except (OSError, NotImplementedError, ValueError):
				pass
			self._cancel_timer()
			self._cancel_gate()
			if self._reset_timer is not None:
				self._reset_timer.cancel()
			for name in list(self.bots):
				self._reap_bot(name)
			server.close()
			for s in self.sessions.values():
				if s.conn is not None:
					s.conn.close()
			await server.wait_closed()


if __name__ == '__main__':
	parser = argparse.ArgumentParser()
	parser.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 to accept connections from other machines")
	parser.add_argument("--port", type=int, default=9000)
	parser.add_argument("--points", type=int, default=7)
	parser.add_argument("--pack", default=DEFAULT_PACK, help="card pack folder under media/packs")
	args = parser.parse_args()

	logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
	try:
		server = Server(args.points, args.pack)
		if sys.stderr.isatty():
			logging.getLogger().handlers[0].setFormatter(ColorFormatter("%(asctime)s %(levelname)s %(message)s", server.colorize))
		asyncio.run(server.run(args.host, args.port))
	except KeyboardInterrupt:
		pass
