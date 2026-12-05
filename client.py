"""
Terminal client.   python3 client.py NAME [--host 127.0.0.1] [--port 9000] [--token TOKEN]

Prints server events as they arrive and prompts for a move when it is your turn.
If you get disconnected, rejoin your seat with the token printed when you joined.
"""

import argparse
import asyncio
import os
import shlex
import sys
import threading
import sys
import re

import protocol as proto
from Deck import set_pack
from HumanLogic import prompt_action, describe_event
from TerminalRender import print_board, describe_round_result


# run a blocking function (input prompts) in a daemon thread so it never keeps the process alive
def run_in_thread(fn, *args):
	loop = asyncio.get_running_loop()
	future = loop.create_future()

	def worker():
		try:
			result = fn(*args)
		except BaseException as e:
			loop.call_soon_threadsafe(lambda: future.done() or future.set_exception(e))
		else:
			loop.call_soon_threadsafe(lambda: future.done() or future.set_result(result))

	threading.Thread(target=worker, daemon=True).start()
	return future


class Client:
	def __init__(self, name, token=None):
		self.name = name
		self.token = token
		self.pid = None
		self.joined = False
		self.public = None
		self.colors = {}    # player name -> "#rrggbb"
		self.disconnected = []   # names of players whose connection dropped (their seat is kept for them)
		self.kinds = {}     # bot name -> "easy" | "normal" | "hard" (for the UI only)
		self.host = None    # name of the host
		self.writer = None
		self._next_id = 0
		self._join_id = None
		self._tasks = set()

	def _send(self, msg):
		self._next_id += 1
		self.writer.write(proto.encode({"id": self._next_id, **msg}))
		return self._next_id

	async def run(self, host, port):
		reader, self.writer = await asyncio.open_connection(host, port, limit=proto.MAX_LINE)

		join = {"cmd": "join", "name": self.name}
		if self.token:
			join["token"] = self.token
		self._join_id = self._send(join)

		while True:
			line = await reader.readline()
			if not line:
				print("Disconnected from server")
				return
			try:
				msg = proto.decode(line)
			except proto.ProtocolError:
				continue
			if self._handle(msg) is False:
				return

	# remember the colours / host the server tells us about
	def _learn(self, msg):
		if "colors" in msg:
			self.colors = dict(msg["colors"])
		if "disconnected" in msg:
			self.disconnected = list(msg["disconnected"])
		if "kinds" in msg:
			self.kinds = dict(msg["kinds"])
		if "host" in msg:
			self.host = msg["host"]
		if "public" in msg:
			for p in msg["public"]["players"]:
				if p.get("color"):
					self.colors[p["name"]] = p["color"]

	def _color(self, name):
		color = self.colors.get(name)
		if not color or not sys.stdout.isatty():
			return name
		r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
		return "\x1b[38;2;%d;%d;%dm%s\x1b[0m" % (r, g, b, name)

	def _paint(self, text):
		for name in sorted(self.colors, key=len, reverse=True):
			text = re.sub(r"(?<!\w)%s(?!\w)" % re.escape(name), lambda m: self._color(m.group()), text)
		return text

	def _handle(self, msg):
		if "pack" in msg:
			set_pack(msg["pack"])
		self._learn(msg)

		if "reply_to" in msg:
			return self._handle_reply(msg)

		kind = msg.get("type")

		if kind == "lobby":
			print(self._paint("Lobby (%d/%d): %s   host: %s   first to %s%s" % (len(msg["players"]), msg["max_players"], ", ".join(msg["players"]), msg["host"], msg.get("points_to_win", "?"),
				"   watching: " + ", ".join(msg["spectators"]) if msg.get("spectators") else "")))

		elif kind == "chat":
			print("%s: %s" % (self._color(msg["name"]), msg["text"]))

		elif kind == "notice":
			print("* %s" % self._paint(msg["text"]))

		elif kind == "state":
			self.pid = msg["pid"]  # changes when the host ends the game
			self._update(msg)
			print("Synced with server (%s)" % msg["phase"])
			if msg["phase"] == "lobby":
				print(self._paint("Lobby: %s" % ", ".join(msg["players"])))

		elif kind == "round_start":
			self._update(msg)
			print("\n=== New round ===")

		elif kind == "event":
			self._update(msg)
			print(self._paint(describe_event(self.public.names, proto.event_from_dict(msg["event"]))))

		elif kind == "turn":
			task = asyncio.create_task(self._take_turn(msg))
			self._tasks.add(task)
			task.add_done_callback(self._tasks.discard)

		elif kind == "round_over":
			self._update(msg)
			print(self._paint(describe_round_result(proto.result_from_dict(msg["result"]), self.public.names)))
			if msg["game_over"]:
				print("Game over. Waiting for the host to /exit back to the lobby...")
			else:
				print("Waiting for the host to start the next round...")

		elif kind == "gate":
			self._send({"cmd": "done", "gate": msg["id"]})     # nothing to animate here, the game need not wait for this client

		elif kind == "timeout":
			print("You ran out of time, a move was played for you")

	def _handle_reply(self, msg):
		if msg["reply_to"] == self._join_id:
			if not msg["ok"]:
				print("Could not join: %s" % msg["error"])
				return False
			self.pid = msg["pid"]
			self.token = msg["token"]
			self.joined = True
			print("Joined as %s%s. To reclaim your seat after a disconnect: --token %s" % (self._color(msg["name"]), " (host: /start, /exit)" if msg.get("host") else "", self.token))
		elif not msg["ok"]:
			print("! %s" % msg["error"])

	def _update(self, msg):
		if "public" in msg:
			self.public = proto.public_from_dict(msg["public"])

	async def _take_turn(self, msg):
		view = proto.view_from_turn_message(self.pid, msg)
		print_board(view.public, viewer_pid=self.pid, viewer_hand=view.hand)
		print("Your turn! (%ds)" % msg["timeout"])

		action = await run_in_thread(prompt_action, view)
		self._send({"cmd": "play", **proto.action_to_dict(action)})


def rejoin_command(name, host, port, token):
	"""The command line that gets this player back into their seat: the same interpreter family and script that
	started this client, the name, --host / --port only when they are not the defaults, and the token."""
	python = os.path.basename(sys.executable or "")
	python = "python3" if python.startswith("python3") or not python else "python"   # python3.13 -> python3
	parts = [python, os.path.basename(sys.argv[0]) or "gui_client.py", name]
	if host != "127.0.0.1":
		parts += ["--host", host]
	if port != 9000:
		parts += ["--port", str(port)]
	parts += ["--token", token]
	return " ".join(shlex.quote(p) for p in parts)


if __name__ == '__main__':
	parser = argparse.ArgumentParser()
	parser.add_argument("name")
	parser.add_argument("--host", default="127.0.0.1")
	parser.add_argument("--port", type=int, default=9000)
	parser.add_argument("--token")
	args = parser.parse_args()

	client = Client(args.name, args.token)
	try:
		asyncio.run(client.run(args.host, args.port))
	except (KeyboardInterrupt, ConnectionError):
		pass
	finally:
		if client.token and client.joined:
			print("\nTo rejoin your seat:\n  " + rejoin_command(args.name, args.host, args.port, client.token))
