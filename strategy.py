"""
Picks a move from a Belief. One step of look-ahead only: every legal action is scored in a few sampled worlds
(complete guesses of the opponents' hands, see belief.py) and the best average wins.

Scores are in "rounds won" ballpark: knocking a player out or winning a Baron is +1, being knocked out is -1, and
keeping a high card is worth up to KEEP_VALUE because the highest card wins when the deck runs out.
"""

import random

SAMPLES = 150
KEEP_VALUE = 0.5      # the kept card is worth this much * value / 8
HANDMAID_VALUE = 0.3
PRIEST_VALUE = 0.15   # looking at a card we don't know yet
PRINCE_VALUE = 0.15   # making someone throw away a high card (times value / 8)
SUICIDE = -2.0


def score_in_world(action, view, world, belief):
	hand = [c.value for c in view.hand]
	played = hand[action.card_index]
	kept = hand[1 - action.card_index] if len(hand) == 2 else 0
	target = action.target
	theirs = world.get(target) if target is not None else None
	keep = KEEP_VALUE * kept / 8

	if played == 8:
		return SUICIDE
	if played == 1:
		return keep + (1.0 if theirs is not None and theirs == action.guess else 0.0)
	if played == 2:
		return keep + (PRIEST_VALUE if target is not None and belief.known(target) is None else 0.0)
	if played == 3:
		if theirs is None:
			return keep
		return keep + 1.0 if kept > theirs else (-1.0 if kept < theirs else keep)
	if played == 4:
		return keep + HANDMAID_VALUE
	if played == 5:
		if target is None:
			return keep
		if target == view.pid:   # discard what I kept, and draw an unknown card
			if kept == 8:
				return SUICIDE
			unseen = list(belief.unseen.elements())
			return KEEP_VALUE * (sum(unseen) / len(unseen) if unseen else 0) / 8
		if theirs == 8:
			return keep + 1.0
		return keep + (PRINCE_VALUE * theirs / 8 if theirs else 0.0)
	if played == 6:
		return KEEP_VALUE * theirs / 8 if theirs is not None else keep
	return keep   # 7: nothing happens


def choose_action(belief, view, rng=None):
	rng = rng if rng is not None else random.Random()
	actions = list(view.legal_actions)
	worlds = [belief.sample_world() for _ in range(SAMPLES)] if belief is not None else []
	worlds = [w for w in worlds if w]
	if not worlds:
		return rng.choice(actions)

	scored = []
	for action in actions:
		total = sum(score_in_world(action, view, world, belief) for world in worlds)
		scored.append((total / len(worlds), rng.random(), action))
	return max(scored, key=lambda s: s[:2])[2]
