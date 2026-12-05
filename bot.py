"""
Bot client, spawned by server.py (`bot add n`). Joins over TCP like any other player, keeps a Belief about what the
others hold (belief.py), picks a move with strategy.py and plays it after BOT_DELAY seconds. Not meant to be started
by hand.

    python3 bot.py NAME --port 9000 [--host 127.0.0.1] [--kind random|smart|montecarlo]     # the server's bot key is read from $LOVELETTER_BOT_KEY
"""

import argparse
import asyncio
import os
import random
import traceback

import protocol as proto
from belief import Belief
from strategy import choose_action
from montecarlo import choose_action_mc

BOT_DELAY = 2.0   # seconds a bot "thinks" before playing


class Bot:
	def __init__(self, name, key, kind="smart"):
		self.name = name
		self.key = key
		self.kind = kind   # random | smart | montecarlo
		self.pid = None
		self.writer = None
		self._next_id = 0
		self._turn_task = None
		self.belief = None

	def _send(self, msg):
		self._next_id += 1
		self.writer.write(proto.encode({"id": self._next_id, **msg}))

	async def run(self, host, port):
		reader, self.writer = await asyncio.open_connection(host, port, limit=proto.MAX_LINE)
		self._send({"cmd": "join", "name": self.name, "bot_key": self.key})

		while True:
			line = await reader.readline()
			if not line:
				return
			try:
				msg = proto.decode(line)
			except proto.ProtocolError:
				continue
			if self._handle(msg) is False:
				return

	def _handle(self, msg):
		if "reply_to" in msg:
			if msg["ok"] and "pid" in msg:
				self.pid = msg["pid"]
			elif not msg["ok"] and self.pid is None:
				return False   # could not join
			return

		kind = msg.get("type")
		if self.kind == "random":
			if kind == "turn":
				self._start_turn(msg)
			return
		if kind == "state":
			self.pid = msg["pid"]   # changes when the host ends the game
			if msg.get("phase") == "playing":   # joined or resynced mid-round, start over from what is public now
				self._new_belief(msg)
		elif kind == "round_start":
			self._new_belief(msg)
		elif kind == "event" and self.belief is not None:
			self.belief.on_event(proto.event_from_dict(msg["event"]), proto.public_from_dict(msg["public"]), proto.hand_from_list(msg["hand"]))
		elif kind == "turn":
			self._start_turn(msg)

	def _start_turn(self, msg):
		# a newer turn message (resync) replaces a pending one
		if self._turn_task is not None:
			self._turn_task.cancel()
		self._turn_task = asyncio.create_task(self._take_turn(msg))

	def _new_belief(self, msg):
		self.belief = Belief(self.pid)
		self.belief.start_round(proto.hand_from_list(msg["hand"]), proto.public_from_dict(msg["public"]))

	async def _take_turn(self, msg):
		view = proto.view_from_turn_message(self.pid, msg)
		if not view.legal_actions:
			return
		action = None
		try:
			if self.kind == "montecarlo":
				if self.belief is None:
					self._new_belief(msg)
				self.belief.on_turn(view.hand, view.public)
				# the search runs in a thread while the bot "thinks" for BOT_DELAY, so it adds no waiting
				search = asyncio.get_running_loop().run_in_executor(None, choose_action_mc, self.belief, view)
				await asyncio.sleep(BOT_DELAY)
				action = await search
			elif self.kind == "smart":
				if self.belief is None:
					self._new_belief(msg)
				self.belief.on_turn(view.hand, view.public)
				action = choose_action(self.belief, view)
		except asyncio.CancelledError:
			raise
		except Exception:
			traceback.print_exc()
		if action is None:
			action = random.choice(view.legal_actions)
		if self.kind != "montecarlo":
			await asyncio.sleep(BOT_DELAY)
		self._send({"cmd": "play", **proto.action_to_dict(action)})


if __name__ == '__main__':
	parser = argparse.ArgumentParser()
	parser.add_argument("name")
	parser.add_argument("--host", default="127.0.0.1")
	parser.add_argument("--port", type=int, default=9000)
	parser.add_argument("--kind", choices=["random", "smart", "montecarlo"], default="smart")
	args = parser.parse_args()

	try:
		asyncio.run(Bot(args.name, os.environ.get("LOVELETTER_BOT_KEY", ""), args.kind).run(args.host, args.port))
	except (KeyboardInterrupt, ConnectionError):
		pass
