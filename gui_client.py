"""
Tkinter client.   python3 gui_client.py [NAME] [--host 127.0.0.1] [--port 9000] [--token TOKEN]

Speaks the same protocol as client.py, so GUI clients, terminal clients and bots can all
sit in the same game. The network code is client.Client (run on a background thread with
its own asyncio loop); this file only replaces how events are shown and how moves are asked for.
"""

import argparse
import asyncio
import queue
import threading
import time
import tkinter as tk
from tkinter import simpledialog, messagebox

import protocol as proto
from client import Client
from Deck import CARD_NAMES
from HumanLogic import describe_event
from TerminalRender import describe_round_result, card_to_str

POLL_MS = 50

BG = "#1e2a38"
PANEL = "#2b3b4e"
FG = "#e8edf2"
ACCENT = "#f2c14e"
MUTED = "#8b9bb0"
GOOD = "#6fcf97"
BAD = "#eb5757"


# Client whose output goes to the UI instead of stdout.
# All UI work is queued with ui.post(), the Tk main thread drains the queue.
class GuiClient(Client):
	def __init__(self, name, token, ui):
		super().__init__(name, token)
		self.ui = ui
		self.hand = ()
		self.loop = None

	def _handle(self, msg):
		if "reply_to" in msg:
			return self._handle_reply(msg)

		kind = msg.get("type")
		if "hand" in msg:
			self.hand = proto.hand_from_list(msg["hand"])

		if kind == "lobby":
			self.ui.post(self.ui.show_lobby, list(msg["players"]), msg["max_players"])

		elif kind == "state":
			self._update(msg)
			if msg["phase"] == "lobby":
				self.ui.post(self.ui.show_lobby, list(msg["players"]), None)
			else:
				self.ui.post(self.ui.show_board, self.public, self.hand, self.pid)
				self.ui.post(self.ui.log, "Synced with server (%s)" % msg["phase"])

		elif kind == "round_start":
			self._update(msg)
			self.ui.post(self.ui.log, "=== New round ===", "head")
			self.ui.post(self.ui.show_board, self.public, self.hand, self.pid)

		elif kind == "event":
			self._update(msg)
			text = describe_event(self.public.names, proto.event_from_dict(msg["event"]))
			self.ui.post(self.ui.log, text)
			self.ui.post(self.ui.show_board, self.public, self.hand, self.pid)

		elif kind == "turn":
			view = proto.view_from_turn_message(self.pid, msg)
			self.hand = view.hand
			self.ui.post(self.ui.show_board, view.public, view.hand, self.pid)
			self.ui.post(self.ui.begin_turn, view, msg["timeout"])

		elif kind == "round_over":
			self._update(msg)
			text = describe_round_result(proto.result_from_dict(msg["result"]), self.public.names)
			self.ui.post(self.ui.show_board, self.public, self.hand, self.pid)
			self.ui.post(self.ui.end_round, text, msg["game_over"])
			if msg["game_over"]:
				return False

		elif kind == "timeout":
			self.ui.post(self.ui.log, "You ran out of time, a move was played for you", "bad")
			self.ui.post(self.ui.clear_turn)

	def _handle_reply(self, msg):
		if msg["reply_to"] == self._join_id:
			if not msg["ok"]:
				self.ui.post(self.ui.fatal, "Could not join: %s" % msg["error"])
				return False
			self.pid = msg["pid"]
			self.token = msg["token"]
			self.ui.post(self.ui.joined, msg["name"], self.token)
		elif not msg["ok"]:
			self.ui.post(self.ui.log, "! %s" % msg["error"], "bad")

	def play(self, action):
		# called from the Tk thread, the socket belongs to the asyncio thread
		def send():
			self._send({"cmd": "play", **proto.action_to_dict(action)})
		self.loop.call_soon_threadsafe(send)

	def run_forever(self, host, port):
		async def main():
			self.loop = asyncio.get_running_loop()
			try:
				await self.run(host, port)
			except OSError as e:
				self.ui.post(self.ui.fatal, "Connection failed: %s" % e)
				return
			self.ui.post(self.ui.disconnected)
		asyncio.run(main())


class App:
	def __init__(self, root, name, host, port, token):
		self.root = root
		self.queue = queue.Queue()
		self.view = None
		self.turn_deadline = None
		self.pending = None      # actions still compatible with the choices made so far
		self.closing = False

		root.title("Love Letter - %s" % name)
		root.configure(bg=BG)
		root.geometry("900x700")
		root.minsize(760, 560)
		root.protocol("WM_DELETE_WINDOW", self.close)

		self.status = tk.Label(root, text="Connecting...", bg=BG, fg=ACCENT, font=("Helvetica", 15, "bold"), anchor="w")
		self.status.pack(fill="x", padx=12, pady=(10, 2))
		self.info = tk.Label(root, text="", bg=BG, fg=MUTED, anchor="w")
		self.info.pack(fill="x", padx=12)

		self.players = tk.Frame(root, bg=BG)
		self.players.pack(fill="x", padx=12, pady=8)

		self.logbox = tk.Text(root, height=10, bg=PANEL, fg=FG, bd=0, wrap="word", state="disabled", font=("Helvetica", 12))
		self.logbox.tag_configure("head", foreground=ACCENT, font=("Helvetica", 12, "bold"))
		self.logbox.tag_configure("bad", foreground=BAD)
		self.logbox.tag_configure("good", foreground=GOOD)
		self.logbox.pack(fill="both", expand=True, padx=12, pady=4)

		tk.Label(root, text="Your hand", bg=BG, fg=MUTED, anchor="w").pack(fill="x", padx=12, pady=(8, 0))
		self.hand_frame = tk.Frame(root, bg=BG)
		self.hand_frame.pack(fill="x", padx=12, pady=4)

		self.prompt = tk.Label(root, text="", bg=BG, fg=FG, anchor="w", font=("Helvetica", 12, "bold"))
		self.prompt.pack(fill="x", padx=12)
		self.choices = tk.Frame(root, bg=BG)
		self.choices.pack(fill="x", padx=12, pady=(2, 12))

		self.client = GuiClient(name, token, self)
		threading.Thread(target=self.client.run_forever, args=(host, port), daemon=True).start()
		root.after(POLL_MS, self.drain)

	# ------------------------------------------------------------ plumbing

	def post(self, fn, *args):
		self.queue.put((fn, args))

	def drain(self):
		try:
			while True:
				fn, args = self.queue.get_nowait()
				fn(*args)
		except queue.Empty:
			pass
		self._tick()
		if not self.closing:
			self.root.after(POLL_MS, self.drain)

	def close(self):
		self.closing = True
		self.root.destroy()

	# ------------------------------------------------------------ display

	def log(self, text, tag=None):
		self.logbox.configure(state="normal")
		self.logbox.insert("end", text + "\n", tag or ())
		self.logbox.see("end")
		self.logbox.configure(state="disabled")

	def joined(self, name, token):
		self.status.configure(text="Joined as %s" % name)
		self.log("Joined as %s. To reclaim your seat after a disconnect: --token %s" % (name, token))

	def show_lobby(self, players, max_players):
		count = "%d/%d" % (len(players), max_players) if max_players else str(len(players))
		self.status.configure(text="Lobby (%s): %s" % (count, ", ".join(players)))
		self.info.configure(text="Waiting for the host to start the game")
		self.log("Lobby: %s" % ", ".join(players))

	def show_board(self, public, hand, pid):
		self.info.configure(text="Cards remaining: %d   Players in round: %d" % (public.cards_remaining, public.players_remaining))
		if public.turn_player_id is not None and self.view is None:
			who = "your" if public.turn_player_id == pid else "%s's" % public.names[public.turn_player_id]
			self.status.configure(text="It's %s turn" % who)

		for w in self.players.winfo_children():
			w.destroy()
		for p in public.names:
			is_turn = public.turn_player_id == p
			alive = public.alive.get(p, True)
			box = tk.Frame(self.players, bg=PANEL, highlightthickness=2, highlightbackground=ACCENT if is_turn else PANEL)
			box.pack(side="left", fill="both", expand=True, padx=4)
			tags = []
			if p == pid:
				tags.append("you")
			if not alive:
				tags.append("OUT")
			elif public.protected.get(p):
				tags.append("protected")
			title = "%s  (%d pts)" % (public.names[p], public.points.get(p, 0))
			if tags:
				title += "  [%s]" % ", ".join(tags)
			tk.Label(box, text=title, bg=PANEL, fg=FG if alive else MUTED, font=("Helvetica", 12, "bold")).pack(anchor="w", padx=8, pady=(6, 0))
			discards = public.discards_by_player.get(p, [])
			text = ", ".join(card_to_str(c) for c in discards) or "no discards"
			tk.Label(box, text=text, bg=PANEL, fg=MUTED, wraplength=200, justify="left").pack(anchor="w", padx=8, pady=(0, 6))

		# keep the clickable cards while a turn is being answered
		if self.view is None:
			self._draw_hand(hand, selectable=None)

	def _draw_hand(self, hand, selectable):
		# selectable: set of hand indexes that can be clicked, or None for display only
		for w in self.hand_frame.winfo_children():
			w.destroy()
		for i, card in enumerate(hand):
			text = "(%d) %s" % (card.value, CARD_NAMES[card.value])
			if selectable and i in selectable:
				b = tk.Button(self.hand_frame, text=text, width=16, height=3, bg=ACCENT, fg="black", command=lambda i=i: self._choose_card(i))
			else:
				b = tk.Label(self.hand_frame, text=text, width=16, height=3, bg=PANEL, fg=FG)
			b.pack(side="left", padx=4)

	def end_round(self, text, game_over):
		self.clear_turn()
		for line in text.splitlines():
			self.log(line, "good")
		if game_over:
			self.status.configure(text="Game over")
			self.log("Game over", "head")
		else:
			self.status.configure(text="Round over")
			self.info.configure(text="Waiting for the host to start the next round...")

	def disconnected(self):
		if not self.closing:
			self.clear_turn()
			self.status.configure(text="Disconnected from server")
			self.log("Disconnected from server", "bad")

	def fatal(self, text):
		self.status.configure(text=text)
		self.log(text, "bad")
		messagebox.showerror("Love Letter", text)

	# ------------------------------------------------------------ taking a turn

	def begin_turn(self, view, timeout):
		self.view = view
		self.pending = list(view.legal_actions)
		self.turn_deadline = time.monotonic() + timeout
		card_indexes = {a.card_index for a in self.pending}
		self._draw_hand(view.hand, selectable=card_indexes)
		self._ask("Click a card to play", [])

	def clear_turn(self):
		self.view = None
		self.pending = None
		self.turn_deadline = None
		self.prompt.configure(text="")
		for w in self.choices.winfo_children():
			w.destroy()

	def _tick(self):
		if self.turn_deadline is not None:
			self.status.configure(text="Your turn!  (%ds)" % max(0, int(self.turn_deadline - time.monotonic())))

	def _ask(self, text, options):
		# options: list of (label, callback)
		self.prompt.configure(text=text)
		for w in self.choices.winfo_children():
			w.destroy()
		for label, cb in options:
			tk.Button(self.choices, text=label, command=cb, padx=10, pady=4).pack(side="left", padx=4)

	# Same narrowing as HumanLogic.prompt_action: card, then target, then guess.
	def _choose_card(self, index):
		self.pending = [a for a in self.pending if a.card_index == index]
		self._draw_hand(self.view.hand, selectable=None)
		names = self.view.public.names
		targets = sorted({a.target for a in self.pending if a.target is not None})
		if not targets:
			if self.view.hand[index].value in (1, 2, 3, 5, 6):
				self.log("Nobody to target, the card has no effect")
			return self._submit(self.pending[0])
		card = CARD_NAMES[self.view.hand[index].value]
		self._ask("Select a player to target with %s" % card,
			[(names[t], lambda t=t: self._choose_target(t)) for t in targets])

	def _choose_target(self, target):
		self.pending = [a for a in self.pending if a.target == target]
		guesses = sorted({a.guess for a in self.pending if a.guess is not None})
		if not guesses:
			return self._submit(self.pending[0])
		name = self.view.public.names[target]
		self._ask("Guess %s's hand" % name,
			[("%d %s" % (g, CARD_NAMES[g]), lambda g=g: self._choose_guess(g)) for g in guesses])

	def _choose_guess(self, guess):
		self._submit(next(a for a in self.pending if a.guess == guess))

	def _submit(self, action):
		self.clear_turn()
		self.status.configure(text="Waiting for the other players...")
		self.client.play(action)


def main():
	parser = argparse.ArgumentParser()
	parser.add_argument("name", nargs="?")
	parser.add_argument("--host", default="127.0.0.1")
	parser.add_argument("--port", type=int, default=9000)
	parser.add_argument("--token")
	args = parser.parse_args()

	root = tk.Tk()
	name = args.name
	if not name:
		name = simpledialog.askstring("Love Letter", "Your name:", parent=root)
		if not name:
			return
	App(root, name, args.host, args.port, args.token)
	root.mainloop()


if __name__ == '__main__':
	main()
