"""
Tkinter client.   python3 gui_client.py [NAME] [--host 127.0.0.1] [--port 9000] [--token TOKEN]

Speaks the same protocol as client.py, so GUI clients, terminal clients and bots can all
sit in the same game. The network code is client.Client (run on a background thread with
its own asyncio loop); this file only replaces how events are shown and how moves are asked for.
"""

import argparse
import asyncio
import math
import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import simpledialog, messagebox

from PIL import Image, ImageTk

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
TABLE = "#16603f"
SEAT = "#124d33"
SEAT_OUT = "#0d2f20"

MEDIA = Path(__file__).parent / "media" / "cards"
CARD_ASPECT = 178 / 126      # sprite height / width
SIDEBAR_W = 340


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

		self.board = None          # (public, hand, pid) of the last state, the table is redrawn from it
		self.selectable = None     # hand indexes that can be clicked right now
		self.target_choices = None # pid -> callback while a target is being picked
		self.img_src = {}
		self.img_cache = {}
		self.thumbs = []

		root.title("Love Letter - %s" % name)
		root.configure(bg=BG)
		root.geometry("1280x800")
		root.minsize(1000, 600)
		root.protocol("WM_DELETE_WINDOW", self.close)

		# right: status, prompt and log.   left: the table
		side = tk.Frame(root, bg=BG, width=SIDEBAR_W)
		side.pack(side="right", fill="y")
		side.pack_propagate(False)
		self.canvas = tk.Canvas(root, bg=TABLE, highlightthickness=0)
		self.canvas.pack(side="left", fill="both", expand=True)
		self.canvas.bind("<Configure>", lambda e: self.redraw())

		wrap = SIDEBAR_W - 24
		self.status = tk.Label(side, text="Connecting...", bg=BG, fg=ACCENT, font=("Helvetica", 15, "bold"), anchor="w", justify="left", wraplength=wrap)
		self.status.pack(fill="x", padx=12, pady=(10, 2))
		self.info = tk.Label(side, text="", bg=BG, fg=MUTED, anchor="w", justify="left", wraplength=wrap)
		self.info.pack(fill="x", padx=12)

		self.prompt = tk.Label(side, text="", bg=BG, fg=FG, anchor="w", justify="left", wraplength=wrap, font=("Helvetica", 12, "bold"))
		self.prompt.pack(fill="x", padx=12, pady=(10, 0))
		self.choices = tk.Frame(side, bg=BG)
		self.choices.pack(fill="x", padx=12, pady=(2, 6))

		tk.Label(side, text="Log", bg=BG, fg=MUTED, anchor="w").pack(fill="x", padx=12)
		self.logbox = tk.Text(side, bg=PANEL, fg=FG, bd=0, wrap="word", state="disabled", font=("Helvetica", 12))
		self.logbox.tag_configure("head", foreground=ACCENT, font=("Helvetica", 12, "bold"))
		self.logbox.tag_configure("bad", foreground=BAD)
		self.logbox.tag_configure("good", foreground=GOOD)
		self.logbox.pack(fill="both", expand=True, padx=12, pady=(2, 12))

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
		self.board = (public, hand, pid)
		self.redraw()

	# ------------------------------------------------------------ table drawing

	def card_img(self, key, height):
		# key is a card value 1-8 or "back"; scaled copies are cached per height
		height = int(height)
		k = (key, height)
		if k not in self.img_cache:
			if key not in self.img_src:
				self.img_src[key] = Image.open(MEDIA / ("%s.jpg" % key)).convert("RGB")
			self.img_cache[k] = ImageTk.PhotoImage(self.img_src[key].resize((round(height / CARD_ASPECT), height), Image.LANCZOS))
		return self.img_cache[k]

	def redraw(self):
		c = self.canvas
		c.delete("all")
		W, H = c.winfo_width(), c.winfo_height()
		if not self.board or W < 100 or H < 100:
			return
		public, hand, me = self.board
		ids = list(public.names)
		if me in ids:
			i = ids.index(me)
			ids = ids[i:] + ids[:i]      # me first, then turn order clockwise
		n = len(ids)

		hand_h = max(80, min(260, H * 0.21))     # my cards
		disc_h = hand_h * 0.72                   # discard stacks
		back_h = hand_h * 0.62                   # opponents' hands

		# top and bottom seats keep room for their name plates, the rest of the table is spread between them
		top = back_h / 2 + 46
		bottom = H - (hand_h / 2 + 46)
		cx, cy = W / 2, (top + bottom) / 2
		rx, ry = W * 0.36, (bottom - top) / 2
		disc_w = disc_h / CARD_ASPECT

		for k, pid in enumerate(ids):
			ang = math.pi / 2 + 2 * math.pi * k / n
			sx, sy = cx + rx * math.cos(ang), cy + ry * math.sin(ang)
			is_me = pid == me
			alive = public.alive.get(pid, True)
			items = []
			x0, y0, x1, y1 = sx, sy, sx, sy

			def grow(bx0, by0, bx1, by1):
				nonlocal x0, y0, x1, y1
				x0, y0, x1, y1 = min(x0, bx0), min(y0, by0), max(x1, bx1), max(y1, by1)

			# hand
			if is_me:
				cards = [card.value for card in hand] if alive else []
				h = hand_h
			else:
				count = 0 if not alive else (2 if public.turn_player_id == pid else 1)
				cards = ["back"] * count
				h = back_h
			w = h / CARD_ASPECT
			gap = w * 1.08
			left = sx - gap * (len(cards) - 1) / 2
			for j, key in enumerate(cards):
				x = left + j * gap
				lift = 0
				if is_me and self.selectable and j in self.selectable:
					lift = 12
				img = c.create_image(x, sy - lift, image=self.card_img(key, h))
				items.append(img)
				grow(x - w / 2, sy - lift - h / 2, x + w / 2, sy - lift + h / 2)
				if lift:
					c.create_rectangle(x - w / 2 - 2, sy - lift - h / 2 - 2, x + w / 2 + 2, sy - lift + h / 2 + 2, outline=ACCENT, width=3)
					c.tag_bind(img, "<Button-1>", lambda e, j=j: self._choose_card(j))
					c.tag_bind(img, "<Enter>", lambda e: c.configure(cursor="hand2"))
					c.tag_bind(img, "<Leave>", lambda e: c.configure(cursor=""))

			# name plate, on the outer side of the hand
			tags = []
			if not alive:
				tags.append("OUT")
			elif public.protected.get(pid):
				tags.append("PROTECTED")
			label = "%s%s  (%d pts)" % (public.names[pid], " (you)" if is_me else "", public.points.get(pid, 0))
			if tags:
				label += "\n" + ", ".join(tags)
			py = sy + h / 2 + 22 if is_me else sy - h / 2 - 22
			t = c.create_text(sx, py, text=label, fill=FG if alive else MUTED, font=("Helvetica", 12, "bold"), justify="center")
			items.append(t)
			bb = c.bbox(t)
			grow(*bb)

			# discards, between the seat and the middle: oldest at the back, each newer card offset on top
			disc = public.discards_by_player.get(pid, [])
			dxc, dyc = sx + (cx - sx) * 0.55, sy + (cy - sy) * 0.55
			if disc:
				step = min(disc_w * 0.4, disc_w * 3.2 / max(1, len(disc) - 1)) if len(disc) > 1 else 0
				total = disc_w + step * (len(disc) - 1)
				dleft = dxc - total / 2 + disc_w / 2
				for j, v in enumerate(disc):
					x = dleft + j * step
					items.append(c.create_image(x, dyc, image=self.card_img(v, disc_h)))
				grow(dxc - total / 2, dyc - disc_h / 2, dxc + total / 2, dyc + disc_h / 2)
			else:
				items.append(c.create_rectangle(dxc - disc_w / 2, dyc - disc_h / 2, dxc + disc_w / 2, dyc + disc_h / 2, outline="#2f8a60", dash=(4, 4)))
				grow(dxc - disc_w / 2, dyc - disc_h / 2, dxc + disc_w / 2, dyc + disc_h / 2)

			# seat backdrop, behind everything; ring on the player whose turn it is
			is_turn = public.turn_player_id == pid
			target_cb = self.target_choices.get(pid) if self.target_choices else None
			outline, width = (ACCENT, 3) if is_turn else (SEAT, 1)
			if target_cb:
				outline, width = GOOD, 4
			pad = 10
			bg = c.create_rectangle(x0 - pad, y0 - pad, x1 + pad, y1 + pad, fill=SEAT if alive else SEAT_OUT, outline=outline, width=width)
			c.tag_lower(bg)
			if target_cb:
				for it in items + [bg]:
					c.tag_bind(it, "<Button-1>", lambda e, cb=target_cb: cb())
					c.tag_bind(it, "<Enter>", lambda e: c.configure(cursor="hand2"))
					c.tag_bind(it, "<Leave>", lambda e: c.configure(cursor=""))

		# middle: draw pile
		pile_h = disc_h * 0.75
		c.create_image(cx, cy, image=self.card_img("back", pile_h))
		c.create_text(cx, cy + pile_h / 2 + 14, text="Deck: %d" % public.cards_remaining, fill=FG, font=("Helvetica", 12, "bold"))

		# corner: the card set aside at the start of the round (face down)
		c.create_image(16 + disc_w / 2, 16 + disc_h / 2, image=self.card_img("back", disc_h))
		c.create_text(16 + disc_w / 2, 16 + disc_h + 12, text="Burned", fill=FG, font=("Helvetica", 11))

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
		self.selectable = {a.card_index for a in self.pending}
		self.target_choices = None
		self.redraw()
		self._ask("Click a card to play", [])

	def clear_turn(self):
		self.view = None
		self.pending = None
		self.turn_deadline = None
		self.selectable = None
		self.target_choices = None
		self.prompt.configure(text="")
		for w in self.choices.winfo_children():
			w.destroy()
		self.redraw()

	def _tick(self):
		if self.turn_deadline is not None:
			self.status.configure(text="Your turn!  (%ds)" % max(0, int(self.turn_deadline - time.monotonic())))

	def _ask(self, text, options):
		# options: list of (label, callback, card value or None), shown as a grid of buttons
		self.prompt.configure(text=text)
		for w in self.choices.winfo_children():
			w.destroy()
		self.thumbs = []
		for i, (label, cb, card) in enumerate(options):
			kw = {}
			if card is not None:
				img = self.card_img(card, 110)
				self.thumbs.append(img)
				kw = {"image": img, "text": label, "compound": "top", "fg": FG}
			else:
				kw = {"text": label, "fg": "black", "bg": ACCENT, "padx": 10, "pady": 4}
			# a Label, not a Button: Tk buttons draw their own (white on macOS) box around the image
			b = tk.Label(self.choices, cursor="hand2", **{"bg": BG, "bd": 0, "highlightthickness": 0, **kw})
			b.bind("<Button-1>", lambda e, cb=cb: cb())
			b.grid(row=i // 3, column=i % 3, padx=3, pady=3)

	# Same narrowing as HumanLogic.prompt_action: card, then target, then guess.
	def _choose_card(self, index):
		self.pending = [a for a in self.pending if a.card_index == index]
		self.selectable = None
		names = self.view.public.names
		targets = sorted({a.target for a in self.pending if a.target is not None})
		if not targets:
			self.redraw()
			if self.view.hand[index].value in (1, 2, 3, 5, 6):
				self.log("Nobody to target, the card has no effect")
			return self._submit(self.pending[0])
		card = CARD_NAMES[self.view.hand[index].value]
		self.target_choices = {t: (lambda t=t: self._choose_target(t)) for t in targets}
		self.redraw()
		self._ask("Click a player to target with %s" % card, [])

	def _choose_target(self, target):
		self.pending = [a for a in self.pending if a.target == target]
		self.target_choices = None
		self.redraw()
		guesses = sorted({a.guess for a in self.pending if a.guess is not None})
		if not guesses:
			return self._submit(self.pending[0])
		name = self.view.public.names[target]
		self._ask("Guess %s's hand" % name,
			[("%d %s" % (g, CARD_NAMES[g]), lambda g=g: self._choose_guess(g), g) for g in guesses])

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
