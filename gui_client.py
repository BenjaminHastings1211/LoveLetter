"""
Tkinter client.   python3 gui_client.py [NAME] [--host 127.0.0.1] [--port 9000] [--token TOKEN]

Speaks the same protocol as client.py, so GUI clients, terminal clients and bots can all
sit in the same game. The network code is client.Client (run on a background thread with
its own asyncio loop); this file only replaces how events are shown and how moves are asked for.
"""

import argparse
import asyncio
from collections import namedtuple
import queue
import re
import sys
import threading
import time
import tkinter as tk
from tkinter import simpledialog, messagebox
from tkinter import font as tkfont

from PIL import Image, ImageDraw, ImageTk

import bubbles
import protocol as proto
from anim import Animator, Seq, Call
from client import Client, rejoin_command
from scenes import Scenes
from table import Table, Layout, TextSprite, CARD_ASPECT
from Deck import CARD_NAMES, CARD_DISTRIBUTION, card_name, set_pack, card_image_path
from HumanLogic import describe_event
from cardrules import TARGETED, PRIEST
from TerminalRender import describe_round_result

# what the screen needs to be back at an earlier step of picking a move (Esc / right click)
Step = namedtuple("Step", "pending selectable pending_card selected_card target_choices asked")

# animation speed per pace the host can pick (1.0 = the speed the animations are written at)
PACE_SPEED = {"fast": 2.2, "normal": 1.4, "slow": 1.0}   # "slow" is the speed the animations were written at, nobody plays slower than that

SHIELD_OPACITY = 0.88   # how solid the protection shield is drawn
SHIELD_SIZE = 1.25     # its size, in card heights
BADGE_SIZE = 0.3       # the ? / X laid on an accused card, as a share of the card height

FRAME_MS = 16      # ~60 fps, also how often queued server messages are looked at

BG = "#1e2a38"
PANEL = "#2b3b4e"
FG = "#e8edf2"
ACCENT = "#f2c14e"
MUTED = "#8b9bb0"
GOOD = "#6fcf97"
BAD = "#eb5757"
CARD_FG = "#5bc0eb"   # card names in the log
FLOW = "#9fb3c8"      # game flow lines in the log (chat stays plain white)
TABLE = "#16603f"
SEAT = "#124d33"
SEAT_OUT = "#0d2f20"
PLATE = "#0c2a1b"      # a seat's name plate
SEAT_HOVER = "#1a6a45"   # a mat under the pointer, a little lighter than SEAT

SIDEBAR_W = 340


# Client whose output goes to the UI instead of stdout.
# All UI work is queued with ui.post(), the Tk main thread drains the queue.
class GuiClient(Client):
	def __init__(self, name, token, ui):
		super().__init__(name, token)
		self.ui = ui
		self.hand = ()
		self.loop = None
		self._chat_ids = set()
		self._pending_say = None   # a chat line waiting for the event it belongs to

	def _handle(self, msg):
		if "pack" in msg and msg.get("type") != "pack":
			set_pack(msg["pack"])      # a "pack" message is applied in order with the rest, see change_pack
		self._learn(msg)

		if "reply_to" in msg:
			return self._handle_reply(msg)

		kind = msg.get("type")
		if "hand" in msg:
			self.hand = proto.hand_from_list(msg["hand"])
		if "pace" in msg:      # the host's /pace, also sent when we join, takes effect at once
			self.ui.post_now(self.ui.set_pace, msg["pace"])

		if kind == "lobby":
			self.ui.post(self.ui.show_lobby, list(msg["players"]), msg["max_players"], msg["host"], dict(self.colors), msg.get("points_to_win"), list(msg.get("spectators", [])))

		elif kind == "chat" and msg.get("with_event"):
			self._pending_say = msg      # shown with the event that comes right after it, not before its animation

		elif kind == "chat":
			self.ui.post(self.ui.log_chat, msg["name"], msg["color"], msg["text"])
			self.ui.post_now(self.ui.chat_bubble, msg["pid"], msg["name"], msg["text"])   # not held back by animations

		elif kind == "gate":
			self.ui.post(self.ui.ack_gate, msg["id"])     # queued behind the animations: only runs when they are over

		elif kind == "clock":
			self.ui.post(self.ui.set_clock, msg["pid"], time.monotonic() + msg["seconds"])      # counted from now, not from when the animations in front of it are over

		elif kind == "host":
			self.ui.post(self.ui.redraw)       # the host changed (the deal button is theirs)

		elif kind == "presence":
			self.ui.post(self.ui.redraw)       # a player dropped or came back, their plate changes

		elif kind == "notice":
			self.ui.post(self.ui.log, msg["text"], "head")

		elif kind == "pack":
			self.ui.post(self.ui.change_pack, msg["pack"])

		elif kind == "state":
			self.pid = msg["pid"]  # changes when the host ends the game
			self._update(msg)
			self.ui.post(self.ui.set_deal_label, {"lobby": "Start game", "round_over": "Next hand"}.get(msg["phase"]))
			if msg["phase"] == "lobby":
				self.ui.post(self.ui.show_lobby, list(msg["players"]), None, msg["host"], dict(self.colors), msg.get("points_to_win"), list(msg.get("spectators", [])))
			else:
				self.ui.post(self.ui.show_board, self.public, self.hand, self.pid)
				self.ui.post(self.ui.log, "Synced with server (%s)" % msg["phase"])

		elif kind == "round_start":
			self._update(msg)
			self.ui.post(self.ui.log, "=== New round ===", "head")
			self.ui.post(self.ui.start_round, self.public, self.hand, self.pid)

		elif kind == "event":
			self._update(msg)
			event = proto.event_from_dict(msg["event"])
			text = describe_event(self.public.names, event)
			say, self._pending_say = self._pending_say, None
			self.ui.post(self.ui.play_event, self.public, self.hand, self.pid, event, text, say)

		elif kind == "turn":
			view = proto.view_from_turn_message(self.pid, msg)
			self.hand = view.hand
			self.ui.post(self.ui.show_board, view.public, view.hand, self.pid)
			self.ui.post(self.ui.begin_turn, view, msg["timeout"], time.monotonic())

		elif kind == "round_over":
			self._update(msg)
			result = proto.result_from_dict(msg["result"])
			text = describe_round_result(result, self.public.names)
			self.ui.post(self.ui.showdown, self.public, self.hand, self.pid, result)
			self.ui.post(self.ui.end_round, text, msg["game_over"])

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
			self.ui.post(self.ui.joined, msg["name"], self.token, msg.get("host"), msg.get("spectator"))
		elif msg["reply_to"] in self._chat_ids:
			self._chat_ids.discard(msg["reply_to"])
			if not msg["ok"]:
				self.ui.post(self.ui.log, "! %s" % msg["error"], "bad")
			self.ui.post(self.ui.deal_answered)      # a /start was accepted or refused, the label can be clicked again
		elif not msg["ok"]:
			self.ui.post(self.ui.play_rejected, msg["error"])

	def send_done(self, gate_id):
		if self.loop is not None:
			self.loop.call_soon_threadsafe(lambda: self._send({"cmd": "done", "gate": gate_id}))

	def chat(self, text):
		def send():
			self._chat_ids.add(self._send({"cmd": "chat", "text": text}))
		self.loop.call_soon_threadsafe(send)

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
		self.pace_speed = 1.0      # the host's /pace, drain() speeds the animations up from here when messages pile up
		self.view = None
		self.turn_deadline = None
		self.pending = None      # actions still compatible with the choices made so far
		self.closing = False
		self.clock = None          # (pid, deadline): whose turn is counting down, shown on their mat
		self._clock_shown = None
		self.fail = None           # why joining failed, printed to the terminal when the window never opened
		self.joined_ok = False     # the server took us in, so there is a token worth printing when the window closes

		self.table = Table()       # what is on the table right now, the canvas is drawn from it
		self.sprites = []          # cards in the air
		self.animator = Animator()
		self.scenes = Scenes(self.table, self.sprites, self.layout, self.show_board, self.log, self.say_chat)
		self.submitted = None      # (view, deadline) of a move sent to the server and not confirmed yet
		self._was_busy = False
		self._had_bubbles = False
		self.fast = queue.Queue()  # things shown at once, not held back by animations (chat bubbles)
		self.bubbles = {}          # seat key -> {"lines", "t0", "dur"}, one per player, the newest message wins
		self.plate_font = tkfont.Font(root=root, family="Helvetica", size=12, weight="bold")
		self.bubble_font = tkfont.Font(root=root, family="Helvetica", size=bubbles.FONT_SIZE)
		self.pending_card = None   # the card lifted but not played yet: click the dotted spot on your pile / top of your mat to play it
		self.selected_card = None  # a card has been played (to the pile, on this screen only) and its target / guess is being picked
		self._played_once = False  # has this player played a card yet (the "Play" hint on the spot is for the first time only)
		self.preview = None        # {"index", "value"} of that card, until the server confirms the move or it is taken back
		self.history = []          # snapshots of the choices before each step, so a step can be taken back
		self._asked = ("", [])
		self._deal_pending = False  # a /start is out and not answered yet
		self.deal_label = None     # "Start game" / "Next hand" on the deck, for the host, while no round is running
		self._deal_last = None     # the same, kept so a refused /start can put it back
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
		self.canvas.bind("<Motion>", self._hover_move)
		self.canvas.bind("<Button-1>", self._confirm_click, add="+")
		for ev in ("<Button-2>", "<Button-3>"):         # right click (Button-2 on a Mac)
			self.canvas.bind(ev, lambda e: self._back())
		root.bind("<Escape>", lambda e: self._back())
		self.canvas.bind("<Leave>", lambda e: (setattr(self, "_pointer", None), self._set_hover(None)))
		self.hover = None          # the pickable seat the pointer is over while choosing a target, drawn a little lighter
		self._pointer = None

		wrap = SIDEBAR_W - 24
		self.status = tk.Label(side, text="Connecting...", bg=BG, fg=ACCENT, font=("Helvetica", 15, "bold"), anchor="w", justify="left", wraplength=wrap)
		self.status.pack(fill="x", padx=12, pady=(10, 2))
		self.info = tk.Label(side, text="", bg=BG, fg=MUTED, anchor="w", justify="left", wraplength=wrap)
		self.info.pack(fill="x", padx=12)

		self.prompt = tk.Label(side, text="", bg=BG, fg=FG, anchor="w", justify="left", wraplength=wrap, font=("Helvetica", 12, "bold"))
		self.prompt.pack(fill="x", padx=12, pady=(10, 0))
		self.choices = tk.Frame(side, bg=BG)
		self.choices.pack(fill="x", padx=12, pady=(2, 6))

		self.logbox = tk.Text(side, bg=PANEL, fg=FG, bd=0, wrap="word", state="disabled", font=("Helvetica", 12))
		self.logbox.tag_configure("flow", foreground=FLOW)
		self.logbox.tag_configure("head", foreground=ACCENT, font=("Helvetica", 12, "bold"))
		self.logbox.tag_configure("bad", foreground=BAD)
		self.logbox.tag_configure("good", foreground=GOOD)
		self.logbox.tag_configure("card", foreground=CARD_FG, font=("Helvetica", 12, "bold"))
		# the log can be scrolled but not selected: swallow the clicks and drags that would start a selection
		# (the mouse wheel and trackpad scrolling are other events and still work)
		self.logbox.configure(cursor="arrow", takefocus=0, selectbackground=PANEL, inactiveselectbackground=PANEL, selectforeground=FG)
		for ev in ("<Button-1>", "<B1-Motion>", "<Double-Button-1>", "<Triple-Button-1>", "<Shift-Button-1>",
				"<Control-a>", "<Command-a>", "<<SelectAll>>", "<<Copy>>"):
			self.logbox.bind(ev, lambda e: "break")
		self.logbox.pack(fill="both", expand=True, padx=12, pady=(2, 6))
		self.chat_entry = tk.Entry(side, bg=PANEL, fg=FG, insertbackground=FG, bd=0, font=("Helvetica", 12))
		self.chat_entry.pack(fill="x", padx=12, pady=(0, 12), ipady=5)
		self.chat_entry.bind("<Return>", self.send_chat)

		self.client = GuiClient(name, token, self)
		threading.Thread(target=self.client.run_forever, args=(host, port), daemon=True).start()
		root.after(FRAME_MS, self.drain)

	# ------------------------------------------------------------ plumbing

	def post(self, fn, *args):
		self.queue.put((fn, args))

	def post_now(self, fn, *args):
		self.fast.put((fn, args))

	def drain(self):
		now = time.monotonic()
		try:
			while True:
				fn, args = self.fast.get_nowait()
				fn(*args)
		except queue.Empty:
			pass
		self.bubbles = {k: b for k, b in self.bubbles.items() if now - b["t0"] < b["dur"]}
		# bots move faster than a Guard accusation plays out: when messages pile up behind the animation, play it faster
		# so the table catches up with the game instead of showing moves long after they were made
		self.animator.speed = self.pace_speed * min(2.0, 1.0 + 0.2 * max(0, self.queue.qsize() - 2))
		self.animator.update(now)
		# server messages are shown in order, the next one waits until the animation playing now is over
		try:
			while not self.animator.busy:
				fn, args = self.queue.get_nowait()
				fn(*args)
		except queue.Empty:
			pass
		# one more redraw after the last bubble or animation ends, or its final frame stays on the canvas
		if self.animator.busy or self._was_busy or self.bubbles or self._had_bubbles:
			self.redraw()
		self._had_bubbles = bool(self.bubbles)
		self._was_busy = self.animator.busy
		self._tick()
		if not self.closing:
			self.root.after(FRAME_MS, self.drain)

	def close(self):
		self.closing = True
		self.root.destroy()

	# ------------------------------------------------------------ display

	def send_chat(self, event=None):
		text = self.chat_entry.get().strip()
		self.chat_entry.delete(0, "end")
		if text:
			self.client.chat(text)

	def _color_tag(self, color):
		tag = "color" + color
		self.logbox.tag_configure(tag, foreground=color, font=("Helvetica", 12, "bold"))
		return tag

	# player names inside game flow lines: their colour blended toward the flow colour, not bold
	def _muted_tag(self, color):
		tag = "muted" + color
		mixed = "#" + "".join("%02x" % round(int(color[i:i + 2], 16) * 0.55 + int(FLOW[i:i + 2], 16) * 0.45) for i in (1, 3, 5))
		self.logbox.tag_configure(tag, foreground=mixed)
		return tag

	def log(self, text, tag=None, prefix=None, chat=False):
		self.logbox.configure(state="normal")
		base = (tag or ("" if chat else "flow"),)
		base = tuple(t for t in base if t)
		if prefix:      # (text, tags) shown before the line, used for chat names
			self.logbox.insert("end", prefix[0], prefix[1])
		# card names from the server's pack and player names get their own colour and weight
		special = {}
		if not chat:   # what players type is shown as typed
			special = {n: "card" for n in CARD_NAMES.values()}
			for name, color in self.client.colors.items():
				if color:
					special[name] = self._muted_tag(color)
		if special:
			pattern = re.compile(r"(?<!\w)(?:%s)(?!\w)" % "|".join(re.escape(n) for n in sorted(special, key=len, reverse=True)))
			pos = 0
			for m in pattern.finditer(text):
				self.logbox.insert("end", text[pos:m.start()], base)
				self.logbox.insert("end", m.group(), base + (special[m.group()],))
				pos = m.end()
			text = text[pos:]
		self.logbox.insert("end", text + "\n", base)
		self.logbox.see("end")
		self.logbox.configure(state="disabled")

	def change_pack(self, pack):
		# the host switched card pack between rounds: new names, new art
		set_pack(pack)
		self.img_src.clear()
		self.img_cache.clear()
		self.redraw()

	def set_pace(self, pace):
		self.pace_speed = PACE_SPEED.get(pace, 1.0)

	def chat_bubble(self, pid, name, text):
		# the seat is the sender's pid, in the lobby (where seats are keyed by name) their name
		key = pid if pid in self.table.names else name if name in self.table.names else None
		text = bubbles.clip(text)
		if key is None or not text:
			return
		lines = bubbles.wrap(text, self.bubble_font.measure)
		# player names in their colour, card names in the card colour (same words the log highlights)
		colors = {n: CARD_FG for n in CARD_NAMES.values()}
		colors.update({n: c for n, c in self.client.colors.items() if c})
		runs = bubbles.line_runs(text, lines, bubbles.color_spans(text, colors))
		self.bubbles[key] = {"lines": lines, "runs": runs, "t0": time.monotonic(), "dur": bubbles.duration(text)}
		self.redraw()

	def log_chat(self, name, color, text):
		self.log(text, prefix=(name + ": ", (self._color_tag(color),) if color else ()), chat=True)

	def joined(self, name, token, host, spectator=False):
		self.my_name = name
		self.joined_ok = True
		self.root.deiconify()      # the window stays hidden until the server has taken us in
		self.status.configure(text="Joined as %s" % name)
		self.log("Joined as %s. To reclaim your seat after a disconnect: --token %s" % (name, token))
		if spectator:
			self.log("The game is already running, so you are watching. You can chat. /play takes a seat when the game is back in the lobby, /help lists commands.", "head")
		if host:
			self.log("You are the host. Type /start to start the game, /exit to go back to the lobby, /pace to speed up or slow down animations, /help for more.", "head")

	# ------------------------------------------------------------ deal button

	def set_deal_label(self, label):
		self.deal_label = self._deal_last = label
		self.redraw()

	def deal_answered(self):
		self._deal_pending = False

	def _is_host(self):
		host = self.client.host      # the join reply says True / False, the lobby after that gives the host's name
		return host is True or (bool(host) and host == getattr(self, "my_name", None))

	def _deal_click(self):
		if not self.deal_label or self._deal_pending:
			return
		self._deal_pending = True   # one click, one /start at a time. The label stays up: hiding it until the server
		self.client.chat("/start")  # answers made it flicker whenever the start was refused (too few players)

	def _deal_active(self):
		return bool(self.deal_label and self._is_host())

	def _draw_deal_button(self, L, t, dx_, dy_):
		"""For the host, between rounds: plain text above the deck. Clicking the text or the deck itself deals."""
		c = self.canvas
		# bound on the tag, the deck is redrawn from scratch every time, so these only act while the text is up
		c.tag_bind("deck", "<Button-1>", lambda e: self._deal_active() and self._deal_click())
		c.tag_bind("deck", "<Enter>", lambda e: c.configure(cursor="hand2" if self._deal_active() else ""))
		c.tag_bind("deck", "<Leave>", lambda e: c.configure(cursor=""))
		if not self._deal_active():
			return
		x, y = L.stack_top((dx_, dy_), max(1, t.deck))
		text = c.create_text(x, y - L.card_h / 2 - 16, text=self.deal_label, fill=ACCENT, font=("Helvetica", 15, "bold"))
		c.addtag_withtag("deck", text)

	def show_lobby(self, players, max_players, host=None, colors=None, points_to_win=None, spectators=()):
		if self.table.names and not self.table.in_lobby:   # coming back from a game the host ended
			self.clear_turn()
		# the table is up already: a seat for everyone who has joined and the deck where it will be dealt from,
		# so when the game starts the deal just plays on this table
		self.preview = None
		self.deal_label = self._deal_last = "Start game"
		me = getattr(self, "my_name", None) or self.client.name
		self.table.lobby(players, me if me in players else None, sum(CARD_DISTRIBUTION), colors or self.client.colors, points_to_win)
		self.sprites.clear()
		self.redraw()
		count = "%d/%d" % (len(players), max_players) if max_players else str(len(players))
		watching = "   Watching: %s" % ", ".join(spectators) if spectators else ""
		self.status.configure(text="Lobby (%s): %s%s" % (count, ", ".join(players), watching))
		self.info.configure(text="Waiting for %s to start the game" % (host or "the host"))
		self.log("Lobby: %s%s" % (", ".join(players), "  (first to %d)" % points_to_win if points_to_win else ""))

	def show_board(self, public, hand, pid):
		# snap the table to the real state
		self.info.configure(text="Cards remaining: %d   Players in round: %d" % (public.cards_remaining, public.players_remaining))
		if public.turn_player_id is not None and self.view is None:
			who = "your" if public.turn_player_id == pid else "%s's" % public.names[public.turn_player_id]
			self.status.configure(text="It's %s turn" % who)
		self.table.sync(public, hand, pid)
		self.redraw()

	def start_round(self, public, hand, pid):
		self.preview = None
		self.deal_label = self._deal_last = None
		self.animator.run(self.scenes.deal(public, hand, pid))

	def say_chat(self, msg):
		self.log_chat(msg["name"], msg["color"], msg["text"])
		self.chat_bubble(msg["pid"], msg["name"], msg["text"])

	def play_event(self, public, hand, pid, event, text, say=None):
		self.clock = None          # that turn is over, the next one's clock follows
		self.submitted = None      # the server accepted whatever we sent
		# my own play was already shown going to the pile (the preview), so its first flight is skipped. If the
		# server played something else for me (the turn timed out), put the previewed card back at once.
		skip_play = False
		pv = self.preview
		if pv and event.pid == pid:
			self.preview = None
			if pv["value"] == event.card_value:
				skip_play = True
			else:
				t = self.table
				if t.discards.get(pid) and t.discards[pid][-1] == pv["value"]:
					t.discards[pid].pop()
					t.hands[pid].insert(min(pv["index"], len(t.hands[pid])), pv["value"])
		# a Priest played on me: the server only tells the player who played it what the card was, but it is
		# my own card, so I can say what they saw (the table still has my hand from before this event)
		if event.card_value == PRIEST and event.target_pid == pid and event.revealed_value is None and self.table.hands.get(pid):
			seen = self.table.hands[pid][0]
			if seen != "back":
				text += " and saw %s" % card_name(seen)
		if event.pid not in self.table.hands:    # joined mid game, nothing on the table to animate from
			if say:
				self.say_chat(say)
			self.log(text)
			return self.show_board(public, hand, pid)
		# the log line comes after the animation, and the turn that follows is held until it is over
		self.animator.run(self.scenes.play(event, public, hand, pid, text, skip_play=skip_play, say=say))

	def showdown(self, public, hand, pid, result):
		# the round is over: every hand still held is turned over (a server that sends no cards, nothing to show)
		if not result.showdown or not set(result.showdown) <= set(self.table.hands):
			self.scenes.release_parked()
			return self.show_board(public, hand, pid)
		self.animator.run(self.scenes.showdown(result, public, hand, pid))

	def play_rejected(self, error):
		self.log("! %s" % error, "bad")
		if self.submitted:     # the server did not take the move, let the player choose again
			view, deadline = self.submitted
			self.submitted = None

			def again():
				if deadline - time.monotonic() > 0:
					self.begin_turn(view, deadline - time.monotonic())
			if self.preview:   # the card shown on the pile goes back to the hand first
				self.animator.run(Seq(self._return_preview(), Call(again)))
			else:
				again()

	# ------------------------------------------------------------ table drawing

	def card_img(self, key, height, ws=1.0):
		# key is a card value 1-8 or "back"; scaled copies are cached. ws narrows the card (mid flip).
		height = max(2, int(round(height / 2)) * 2)
		width = max(2, int(round(height / CARD_ASPECT * ws / 2)) * 2)
		k = (key, height, width)
		if k not in self.img_cache:
			if key not in self.img_src:
				self.img_src[key] = Image.open(card_image_path(key)).convert("RGB")
			self.img_cache[k] = ImageTk.PhotoImage(self.img_src[key].resize((width, height), Image.LANCZOS))
		return self.img_cache[k]

	def shield_img(self, size, fade=1.0):
		"""The shield shown over a protected player's mat, `size` px square. Keeps its transparency, and is a little
		see-through so the cards under it can still be made out. fade < 1: on its way in (steps of 1/16 are cached)."""
		img = self.art_img("shield", size, SHIELD_OPACITY)
		level = round(fade * 16)
		if level >= 16:
			return img
		size = max(2, int(round(size / 2)) * 2)
		k = ("shield-fade", size, level)
		if k not in self.img_cache:
			src = self.img_src["shield"]
			side = max(src.size)
			faded = src.copy()
			faded.putalpha(src.getchannel("A").point(lambda a: int(a * level / 16)))
			self.img_cache[k] = ImageTk.PhotoImage(faded.resize((max(1, round(src.width * size / side)), max(1, round(src.height * size / side))), Image.LANCZOS))
		return self.img_cache[k]

	def art_img(self, key, size, opacity=1.0):
		"""A pack's non-card picture (shield, accuse, wrong) fitted into a `size` px square, keeping its transparency."""
		size = max(2, int(round(size / 2)) * 2)
		k = (key, size)
		if k not in self.img_cache:
			if key not in self.img_src:
				raw = Image.open(card_image_path(key))
				src = raw.convert("RGBA")
				if "A" not in raw.getbands():
					# a JPG has no transparency: its background is solid, find it from the corners and make it clear
					# (a flood fill, so white inside the picture stays)
					for corner in ((0, 0), (src.width - 1, 0), (0, src.height - 1), (src.width - 1, src.height - 1)):
						ImageDraw.floodfill(src, corner, (0, 0, 0, 0), thresh=60)
				if opacity < 1.0:
					src.putalpha(src.getchannel("A").point(lambda a: int(a * opacity)))
				self.img_src[key] = src
			src = self.img_src[key]
			side = max(src.size)
			scale = size / side
			self.img_cache[k] = ImageTk.PhotoImage(src.resize((max(1, round(src.width * scale)), max(1, round(src.height * scale))), Image.LANCZOS))
		return self.img_cache[k]

	def _draw_plate(self, L, pid, alive):
		"""A seat's name plate: an accent bar in the player's colour, the name over a small second row (a bot's
		difficulty, "You" or "Human", OUT), and the points big on the right. Returns its canvas items."""
		c, t = self.canvas, self.table
		px, py = L.plate_xy(pid)
		half, hh = L.PLATE_HALF, L.PLATE_HH
		x0, x1, y0, y1 = px - half, px + half, py - hh, py + hh
		color = t.colors.get(pid) or FG
		items = [bubbles._round_rect(c, x0, y0, x1, y1, 8, fill=PLATE, outline=bubbles.mix(PLATE, color, 0.35)),
			bubbles._round_rect(c, x0 + 3, y0 + 4, x0 + 7, y1 - 4, 2, fill=color, outline="")]
		name = t.names[pid]
		show_points = not t.in_lobby
		room = (x1 - 10 - (54 if show_points else 0)) - (x0 + 16)
		if self.plate_font.measure(name) > room:
			while len(name) > 1 and self.plate_font.measure(name + "…") > room:
				name = name[:-1]
			name += "…"
		kind = self.client.kinds.get(t.names[pid])
		gone = t.names[pid] in self.client.disconnected
		second = ["Disconnected…"] if gone else [kind or ("You" if pid == t.me else "Human")]
		if not alive:
			second.append("OUT")
		items.append(c.create_text(x0 + 16, py - 9, text=name, anchor="w", fill=color, font=self.plate_font))
		items.append(c.create_text(x0 + 16, py + 11, text=" · ".join(second), anchor="w", fill=BAD if (gone or not alive) else MUTED, font=("Helvetica", 11)))
		if show_points:
			pts = t.shown_points.get(pid, 0)
			items.append(c.create_line(x1 - 52, y0 + 8, x1 - 52, y1 - 8, fill=bubbles.mix(PLATE, color, 0.35)))
			items.append(c.create_text(x1 - 28, py - 4, text=str(pts), fill=ACCENT, font=("Helvetica", 18, "bold")))
			items.append(c.create_text(x1 - 28, py + 13, text="pts", fill=MUTED, font=("Helvetica", 8)))
		return items

	def _draw_board(self, L):
		"""The scoreboard, bottom right: every player and their score. It shows shown_points, which only goes up
		when a "+1" has arrived, so the number changes the moment the point lands."""
		c, t = self.canvas, self.table
		x0, y0, x1, y1 = L.board_box()
		bubbles._round_rect(c, x0 + 2, y0 + 3, x1 + 2, y1 + 3, 12, fill="#06150d", outline="")
		bubbles._round_rect(c, x0, y0, x1, y1, 12, fill="#0d2f20", outline="#2f8a60")
		if t.points_to_win:      # "First to N" above the scoreboard, right edge on the board's: the number bold in the same yellow as the "+1"
			ty = y0 - 20
			num = c.create_text(x1, ty, text=str(t.points_to_win), anchor="e", fill=ACCENT, font=("Helvetica", 19, "bold"))
			c.create_text(c.bbox(num)[0], ty, text="First to ", anchor="e", fill=FG, font=("Helvetica", 16))
		c.create_text((x0 + x1) / 2, y0 + 16, text="Scores", fill=MUTED, font=("Helvetica", 11, "bold"))
		for pid in L.board_order():
			y = L.board_row_y(pid)
			name = t.names.get(pid, "?")
			if len(name) > 14:
				name = name[:13] + "…"
			color = (t.colors.get(pid) or FG)
			c.create_text(x0 + 14, y, text=name, anchor="w", fill=color, font=("Helvetica", 12, "bold" if pid == t.me else "normal"))
			f = t.flash[pid].v if pid in t.flash else 0.0
			sx, sy = L.board_score_xy(pid)
			c.create_text(sx, sy, text=str(t.shown_points.get(pid, 0)), anchor="center",
				fill=bubbles.mix(FG, ACCENT, f), font=("Helvetica", 14 + round(6 * f), "bold"))

	# A mat only lights up while a target is being picked, and only the ones that can be picked.
	def _hover_move(self, e):
		self._pointer = (e.x, e.y)
		self._refresh_hover()

	def _refresh_hover(self):
		pid = None
		if self.target_choices and self._pointer and self.table.names:
			L = self.layout()
			pad = 10      # the mats are drawn this much bigger than their box
			for p in self.target_choices:
				if p not in L.seat:
					continue
				x0, y0, x1, y1 = L.mat(p)
				if x0 - pad <= self._pointer[0] <= x1 + pad and y0 - pad <= self._pointer[1] <= y1 + pad:
					pid = p
					break
		self._set_hover(pid)

	def _set_hover(self, pid):
		if pid != self.hover:
			self.hover = pid
			self.redraw()

	def _draw_stack(self, L, x, y, count, h, tag=None):
		"""count face down cards piled up, the bottom one at (x, y), each one a little up and left of the last."""
		c = self.canvas
		w = h / CARD_ASPECT
		img = self.card_img("back", h)
		for i in range(count):
			cx, cy = L.stack_top((x, y), i + 1)
			c.create_rectangle(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2, outline="#07180f", fill="#07180f", tags=tag)   # edge, so the layers read as separate cards
			c.create_image(cx, cy, image=img, tags=tag)

	def layout(self):
		return Layout(self.canvas.winfo_width(), self.canvas.winfo_height(), self.table.order(), self.table.me, self.table.shown_points, self.table.board_rank)

	def redraw(self):
		c = self.canvas
		c.delete("all")
		t = self.table
		W, H = c.winfo_width(), c.winfo_height()
		if not t.names or W < 100 or H < 100:
			return
		L = self.layout()
		me = t.me

		for pid in L.ids:
			alive = t.alive.get(pid, True)
			items = []
			sx, sy = L.seat[pid]

			# hand
			h = L.hand_h(pid)
			w = h / CARD_ASPECT
			hand = t.hands.get(pid, [])
			dx = t.shift[pid].dx
			for j, key in enumerate(hand):
				x, y = L.hand_xy(pid, j, len(hand))
				x += dx
				playable = pid == me and bool(self.selectable) and j in self.selectable
				raised = pid == me and j == self.pending_card
				lift = 22 if raised else 0
				img = c.create_image(x, y - lift, image=self.card_img(key, h), tags="hand")
				items.append(img)
				if playable or raised:
					c.create_rectangle(x - w / 2 - 2, y - lift - h / 2 - 2, x + w / 2 + 2, y - lift + h / 2 + 2, outline=ACCENT, width=3, tags="hand")
					c.tag_bind(img, "<Button-1>", lambda e, j=j: self._card_click(j))
					c.tag_bind(img, "<Enter>", lambda e: c.configure(cursor="hand2"))
					c.tag_bind(img, "<Leave>", lambda e: c.configure(cursor=""))

			# name plate, on the outer side of the hand
			items += self._draw_plate(L, pid, alive)

			# discards: oldest at the back, each newer card offset on top
			disc = t.discards.get(pid, [])
			dh, dw = L.card_h, L.disc_w
			if disc:
				for j, v in enumerate(disc):
					bx, by = L.disc_xy(pid, j)
					items.append(c.create_image(bx, by, image=self.card_img(v, dh)))
			if pid == me and self.pending_card is not None and self.selected_card is None:
				# a card is picked up: this is where it is played
				bx, by = L.disc_xy(pid, len(disc))
				c.create_rectangle(bx - dw / 2, by - dh / 2, bx + dw / 2, by + dh / 2, outline=ACCENT, width=2, dash=(6, 4))
				if not self._played_once:       # the label only helps until the first card has been played
					c.create_text(bx, by, text="Play", fill=ACCENT, font=("Helvetica", 13, "bold"))
			elif not disc:
				bx, by = L.disc_xy(pid, 0)
				items.append(c.create_rectangle(bx - dw / 2, by - dh / 2, bx + dw / 2, by + dh / 2, outline="#2f8a60", dash=(4, 4)))

			# seat backdrop, behind everything; ring on the player whose turn it is
			target_cb = self.target_choices.get(pid) if self.target_choices else None
			outline, width = (ACCENT, 3) if t.turn == pid else (SEAT, 1)
			if target_cb:
				outline, width = GOOD, 4
			pad = 10
			mx0, my0, mx1, my1 = L.mat(pid)
			bg = c.create_rectangle(mx0 - pad, my0 - pad, mx1 + pad, my1 + pad, tags="mat", fill=(SEAT_HOVER if (target_cb and pid == self.hover) else SEAT) if alive else SEAT_OUT, outline=outline, width=width)
			c.tag_lower(bg)
			if target_cb:
				for it in items + [bg]:
					c.tag_bind(it, "<Button-1>", lambda e, cb=target_cb: cb())
					c.tag_bind(it, "<Enter>", lambda e: c.configure(cursor="hand2"))
					c.tag_bind(it, "<Leave>", lambda e: c.configure(cursor=""))

		# cards in hands are on top of everything on the mats, including the discard piles
		c.tag_raise("hand")

		# the draw deck and the set-aside pile are real stacks, one layer per card
		dx_, dy_ = L.deck_xy()
		if t.deck > 0:
			self._draw_stack(L, dx_, dy_, t.deck, L.card_h, "deck")
		else:
			c.create_rectangle(dx_ - L.card_w / 2, dy_ - L.card_h / 2, dx_ + L.card_w / 2, dy_ + L.card_h / 2, outline="#2f8a60", dash=(4, 4), fill=TABLE, tags="deck")   # filled, or only the dashed line could be clicked
		c.create_text(dx_, dy_ + L.card_h / 2 + 14, text="Deck: %d" % t.deck, fill=FG, font=("Helvetica", 12, "bold"))

		self._draw_deal_button(L, t, dx_, dy_)

		# corner: the face down pile set aside at the start of the round, only ever the top card is taken
		ax, ay = L.aside_xy()
		if t.aside:
			self._draw_stack(L, ax, ay, t.aside, L.card_h)
			c.create_text(ax, ay + L.card_h / 2 + 12, text="Set aside: %d" % t.aside, fill=FG, font=("Helvetica", 11))

		self._draw_board(L)

		# cards in the air (and "+1"s on their way to the scoreboard), on top of everything
		for sp in self.sprites:
			if isinstance(sp, TextSprite):
				size = max(8, int(sp.size))
				c.create_text(sp.x + 2, sp.y + 3, text=sp.text, fill="#06150d", font=("Helvetica", size, "bold"), tags="sprite")
				c.create_text(sp.x, sp.y, text=sp.text, fill=sp.color, font=("Helvetica", size, "bold"), tags="sprite")
			else:
				c.create_image(sp.x, sp.y, image=self.card_img(sp.key, sp.h, sp.ws), tags="sprite")
				if sp.badge:     # the ? or X laid on the card
					c.create_image(sp.x, sp.y, image=self.art_img(sp.badge, sp.h * BADGE_SIZE), tags="sprite")

		# a protected player's mat wears a shield, above everything else on the table
		for pid in L.ids:
			if t.protected.get(pid) and t.alive.get(pid, True) and not t.in_lobby and not t.showdown:
				x0, y0, x1, y1 = L.mat(pid)
				fade = t.shield_fade[pid].v if pid in t.shield_fade else 1.0
				c.create_image((x0 + x1) / 2, (y0 + y1) / 2, image=self.shield_img(L.card_h * SHIELD_SIZE, fade), tags="shield")

		# chat bubbles: above the mats but under every card, plate and shield (tagged and slid in under them afterwards)
		now = time.monotonic()
		first_bubble_item = len(c.find_all())
		for key, b in self.bubbles.items():
			ph = bubbles.phase(now - b["t0"], b["dur"])
			if ph is None or key not in L.seat:
				continue
			line_h = self.bubble_font.metrics("linespace")
			size = (max(self.bubble_font.measure(s) for s in b["lines"]) + 2 * bubbles.PAD, line_h * len(b["lines"]) + 2 * bubbles.PAD)
			box = bubbles.place(L.mat(key), size, (W, H), below=key not in L.plate_below)
			bubbles.draw(c, b["lines"], line_h, box, ph[0], ph[1], TABLE, runs=b.get("runs"), measure=self.bubble_font.measure)
		for item in c.find_all()[first_bubble_item:]:
			c.addtag_withtag("bubble", item)
		c.tag_raise("bubble")       # above the deck, the set-aside pile, plates and the scoreboard ...

		# the turn's seconds, last of all so nothing (a card in flight, the shield, a chat bubble) covers them: on the
		# edge of the mat opposite the name plate, left corner (the right one is for chat bubbles)
		if self.clock and self.clock[0] in L.seat and not t.in_lobby and not t.showdown:
			pid = self.clock[0]
			left = self._clock_left()
			self._clock_shown = left
			mx0, my0, mx1, my1 = L.mat(pid)
			cx, cy = mx0 + 30, (my0 - 10) if pid in L.plate_below else (my1 + 10)
			bubbles._round_rect(c, cx - 27, cy - 14, cx + 27, cy + 14, 11, fill=PLATE, outline=ACCENT, width=2, tags="clock")
			c.create_text(cx, cy, text="%ds" % left, fill=ACCENT, font=("Helvetica", 16, "bold"), tags="clock")
		# ... and under the cards in play, in this order from the bottom: hands, cards in flight, shields, the clock
		# (discarded cards count as table, like the deck, so the dashed "play here" box still shows over them)
		for layer in ("hand", "sprite", "shield", "clock"):
			c.tag_raise(layer)


	def end_round(self, text, game_over):
		self.clock = None
		self.clear_turn()
		for line in text.splitlines():
			self.log(line, "good")
		if game_over:
			self.status.configure(text="Game over")
			self.info.configure(text="Waiting for the host to /exit back to the lobby")
			self.log("Game over", "head")
		else:
			self.deal_label = self._deal_last = "Next hand"
			self.redraw()
			self.status.configure(text="Round over")
			self.info.configure(text="Waiting for the host to start the next round...")

	def _give_up(self, text):
		"""Never got in (refused, unreachable): no window, the reason goes to the terminal."""
		self.fail = self.fail or text
		self.closing = True
		self.root.destroy()

	def disconnected(self):
		if not self.joined_ok and not self.closing:
			return self._give_up("Disconnected from the server before joining")
		if not self.closing:
			self.clear_turn()
			self.status.configure(text="Disconnected from server")
			self.log("Disconnected from server", "bad")

	def fatal(self, text):
		if not self.joined_ok:
			return self._give_up(text)
		self.status.configure(text=text)
		self.log(text, "bad")
		messagebox.showerror("Love Letter", text)

	# ------------------------------------------------------------ taking a turn

	def begin_turn(self, view, timeout, received=None):
		self.view = view
		self.pending = list(view.legal_actions)
		# the server's clock started when it sent the turn, so count from then, not from when the animations
		# in front of it finished
		self.turn_deadline = (received if received is not None else time.monotonic()) + timeout
		self.selectable = {a.card_index for a in self.pending}
		self.target_choices = None
		self.pending_card = None
		self.selected_card = None
		self.history = []
		self.redraw()
		self._ask(self._pick_prompt(), [])

	def clear_turn(self):
		self.view = None
		self.pending = None
		self.turn_deadline = None
		self.selectable = None
		self.pending_card = None
		self.selected_card = None
		self.history = []
		self.target_choices = None
		self.hover = None
		self.prompt.configure(text="")
		self._clear_choices()
		self.redraw()

	def ack_gate(self, gate_id):
		# everything the server sent before this has been shown: tell it, so the next turn can start for everybody
		self.client.send_done(gate_id)

	def set_clock(self, pid, deadline):
		self.clock = (pid, deadline)
		self._clock_shown = None
		self.redraw()

	def _clock_left(self):
		return max(0, int(self.clock[1] - time.monotonic())) if self.clock else None

	def _tick(self):
		if self.turn_deadline is not None:
			self.status.configure(text="Your turn!")
		if self.clock and self._clock_left() != self._clock_shown:     # the seconds on the mat changed
			self.redraw()

	def _clear_choices(self):
		for w in self.choices.winfo_children():
			w.destroy()
		# Tk keeps a frame at its last size once its children are gone, which left the card-image
		# grid's height behind and squeezed the log; reset it so the frame collapses again
		self.choices.configure(width=1, height=1)

	def _ask(self, text, options):
		# options: list of (label, callback, card value or None), shown as a grid of buttons
		self._asked = (text, options)
		self.prompt.configure(text=text)
		self._clear_choices()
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
	def _pick_prompt(self):
		if self.selectable and len(self.selectable) == 1:
			return "Click your card to play it"       # only one card can be played, nothing to choose between
		return "Click a card to pick it up"

	def _push(self):
		# what the screen needs to show to be back at this step
		self.history.append(Step(self.pending, self.selectable, self.pending_card, self.selected_card, self.target_choices, self._asked))

	# Take back the last step (Esc or right click). Nothing has been sent to the server yet at this point, the
	# move is only sent once the last choice is made, so this is only a change on this screen: a card that
	# was played to the pile for show flies back to the hand.
	def _back(self):
		if not self.view or self.animator.busy:
			return
		if not self.history:
			if self.pending_card is not None:       # just a card lifted: put it back down
				self.pending_card = None
				self.redraw()
				self._ask(self._pick_prompt(), [])
			return
		state = self.history.pop()
		if state.selected_card is None and self.preview:        # back at choosing a card: the played card returns to the hand first
			self.selectable = None
			self.target_choices = None
			self._ask("", [])
			self._refresh_hover()
			self.redraw()
			self.animator.run(Seq(self._return_preview(), Call(lambda: self._restore(state))))
		else:
			self._restore(state)

	def _restore(self, state):
		self.pending, self.selectable, self.pending_card, self.selected_card, self.target_choices = state[:5]
		self._refresh_hover()
		self.redraw()
		self._ask(*state.asked)

	def _return_preview(self):
		pv, self.preview = self.preview, None
		return self.scenes.to_hand(self.table.me, pv["value"], pv["index"])

	def _card_click(self, index):
		if self.selected_card is not None or self.animator.busy:
			return                                  # already played, or in the middle of a move
		if not self.selectable or index not in self.selectable:
			return
		if len(self.selectable) == 1:               # the only playable card: nothing to pick between, one click plays it
			return self._choose_card(index)
		if index == self.pending_card:              # picked up already: clicking it again puts it back down
			self.pending_card = None
			self.redraw()
			return self._ask(self._pick_prompt(), [])
		self.pending_card = index                   # lift it. It is played from the pile spot / top of the mat
		self.redraw()
		self._ask("Click the dotted spot on your pile (or the top of your mat) to play %s, or pick the other card"
			% card_name(self.view.hand[index].value), [])

	def _confirm_click(self, e):
		# the lifted card is played by clicking the strip of your mat above the hand (where the next discard goes)
		if not self.view or self.pending_card is None or self.selected_card is not None or self.animator.busy:
			return
		me = self.table.me
		if me not in self.table.names:
			return
		x0, y0, x1, y1 = self.layout().play_zone(me)
		if x0 <= e.x <= x1 and y0 <= e.y <= y1:
			self._choose_card(self.pending_card)

	def _choose_card(self, index):
		value = self.view.hand[index].value
		self._played_once = True
		self.pending_card = index      # a step back from here leaves this card lifted, not played
		self._push()
		self.pending_card = None
		self.selected_card = index
		self.pending = [a for a in self.pending if a.card_index == index]
		self.selectable = None
		targets = sorted({a.target for a in self.pending if a.target is not None})

		def proceed():
			# the card is on the pile now, carry on with whatever it needs
			if not targets:
				if value in TARGETED:
					self.log("Nobody to target, the card has no effect")
				return self._submit(self.pending[0])
			self.target_choices = {t: (lambda t=t: self._choose_target(t)) for t in targets}
			self._refresh_hover()
			self.redraw()
			self._ask("Click a player to target with %s\n(Esc or right click to take the card back)" % card_name(value), [])

		# played to the pile on this screen only, the server hears about it with the last choice
		self.preview = {"index": index, "value": value}
		self._ask("", [])
		self.redraw()
		self.animator.run(Seq(self.scenes.to_discard(self.table.me, value, index), Call(proceed)))

	def _choose_target(self, target):
		self._push()
		self.pending = [a for a in self.pending if a.target == target]
		self.target_choices = None
		self._refresh_hover()
		self.redraw()
		guesses = sorted({a.guess for a in self.pending if a.guess is not None})
		if not guesses:
			return self._submit(self.pending[0])
		name = self.view.public.names[target]
		self._ask("Guess %s's hand\n(Esc or right click to go back)" % name,
			[("%d %s" % (g, card_name(g)), lambda g=g: self._choose_guess(g), g) for g in guesses])

	def _choose_guess(self, guess):
		self._submit(next(a for a in self.pending if a.guess == guess))

	def _submit(self, action):
		# the cards only move once the server confirms (play_event); if it refuses, play_rejected asks again
		self.submitted = (self.view, self.turn_deadline)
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
    root.title("Love Letter")
    root.geometry("380x390")
    root.resizable(False, False)

    # Window styling
    root.configure(bg="#f5eee6")

    name_var = tk.StringVar(value=args.name or "")
    host_var = tk.StringVar(value=args.host)
    port_var = tk.StringVar(value=str(args.port))
    token_var = tk.StringVar(value=args.token or "")

    result = {}

    def join():
        name = name_var.get().strip()
        host = host_var.get().strip()
        token = token_var.get().strip()

        if not name:
            messagebox.showerror("Love Letter", "Please enter your name.")
            return

        if not host:
            messagebox.showerror("Love Letter", "Please enter a server host.")
            return

        try:
            port = int(port_var.get())
            if not 1 <= port <= 65535:
                raise ValueError
        except ValueError:
            messagebox.showerror(
                "Love Letter",
                "Please enter a valid port (1-65535)."
            )
            return

        result["name"] = name
        result["host"] = host
        result["port"] = port
        result["token"] = token or None
        root.quit()

    def label(text):
        return tk.Label(
            root,
            text=text,
            bg="#f5eee6",
            fg="#49352d",
            font=("Arial", 10, "bold")
        )

    def entry(variable, show=None):
        return tk.Entry(
            root,
            textvariable=variable,
            font=("Arial", 11),
            relief="flat",
            bg="white",
            fg="#49352d",
            insertbackground="#49352d",
            show=show
        )

    # Header
    tk.Label(
        root,
        text="LOVE LETTER",
        bg="#f5eee6",
        fg="#9b3945",
        font=("Georgia", 24, "bold")
    ).pack(pady=(22, 3))

    tk.Label(
        root,
        text="Join a game",
        bg="#f5eee6",
        fg="#806e61",
        font=("Arial", 11)
    ).pack(pady=(0, 18))

    # Form
    form = tk.Frame(root, bg="#f5eee6")
    form.pack(fill="x", padx=40)

    label("YOUR NAME").pack(in_=form, anchor="w")
    entry(name_var).pack(in_=form, fill="x", ipady=7, pady=(5, 13))

    label("SERVER ADDRESS").pack(in_=form, anchor="w")
    entry(host_var).pack(in_=form, fill="x", ipady=7, pady=(5, 13))

    label("PORT").pack(in_=form, anchor="w")
    entry(port_var).pack(in_=form, fill="x", ipady=7, pady=(5, 13))

    label("REJOIN TOKEN (OPTIONAL)").pack(in_=form, anchor="w")
    entry(token_var, show="*").pack(
        in_=form, fill="x", ipady=7, pady=(5, 18)
    )

    # Join button
    tk.Button(
        root,
        text="JOIN GAME",
        command=join,
        bg="#9b3945",
        fg="white",
        activebackground="#7e2935",
        activeforeground="white",
        font=("Arial", 11, "bold"),
        relief="flat",
        cursor="hand2",
        pady=10
    ).pack(fill="x", padx=40)

    root.bind("<Return>", lambda event: join())

    root.mainloop()

    if not result:
        return

    name = result["name"]
    host = result["host"]
    port = result["port"]
    token = result["token"]

    app_root = tk.Tk()
    app_root.withdraw()

    app = App(app_root, name, host, port, token)

    try:
        app_root.mainloop()
        if not app.joined_ok:
            print(
                app.fail or "Could not join: closed before joining",
                file=sys.stderr
            )
            sys.exit(1)
    finally:
        if app.joined_ok and app.client.token:
            print(
                "\nTo rejoin your seat:\n  " +
                rejoin_command(
                    app.my_name, host, port, app.client.token
                )
            )


if __name__ == '__main__':
	main()
