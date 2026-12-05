"""
Bot client, spawned by server.py (`bot add n`). Joins over TCP like any other player and plays a random legal
action after BOT_DELAY seconds. Not meant to be started by hand.

    python3 bot.py NAME --port 9000 [--host 127.0.0.1]     # the server's bot key is read from $LOVELETTER_BOT_KEY
"""

import argparse
import asyncio
import os
import random

import protocol as proto

BOT_DELAY = 2.0   # seconds a bot "thinks" before playing


class Bot:
	def __init__(self, name, key):
		self.name = name
		self.key = key
		self.pid = None
		self.writer = None
		self._next_id = 0
		self._turn_task = None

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
		if kind == "state":
			self.pid = msg["pid"]   # changes when the host ends the game
		elif kind == "turn":
			# a newer turn message (resync) replaces a pending one
			if self._turn_task is not None:
				self._turn_task.cancel()
			self._turn_task = asyncio.create_task(self._take_turn(msg))

	async def _take_turn(self, msg):
		view = proto.view_from_turn_message(self.pid, msg)
		await asyncio.sleep(BOT_DELAY)
		if view.legal_actions:
			self._send({"cmd": "play", **proto.action_to_dict(random.choice(view.legal_actions))})


if __name__ == '__main__':
	parser = argparse.ArgumentParser()
	parser.add_argument("name")
	parser.add_argument("--host", default="127.0.0.1")
	parser.add_argument("--port", type=int, default=9000)
	args = parser.parse_args()

	try:
		asyncio.run(Bot(args.name, os.environ.get("LOVELETTER_BOT_KEY", "")).run(args.host, args.port))
	except (KeyboardInterrupt, ConnectionError):
		pass
