from Player import Player
from Deck import CARD_NAMES

def parse_input(options):
	for i, option in enumerate(options):
		print("(%d) - %s"%(i, option))
	selection = -1
	while not (selection >= 0 and selection < len(options)):
		try:
			selection = int(input("Select Option: "))
		except ValueError:
			continue

	return selection


# terminal prompts, narrowing down the legal actions one question at a time.
# `view` is a PlayerView, returns one of view.legal_actions
def prompt_action(view):
	names = view.public.names
	actions = list(view.legal_actions)

	card_indexes = sorted({a.card_index for a in actions})
	print("Pick a card to play")
	card_index = card_indexes[parse_input([str(view.hand[i]) for i in card_indexes])]
	actions = [a for a in actions if a.card_index == card_index]

	targets = sorted({a.target for a in actions if a.target is not None})
	if not targets:
		if view.hand[card_index].value in (1, 2, 3, 5, 6):
			print("Nobody to target, the card has no effect")
		return actions[0]

	print("Select a player to target with %s"%CARD_NAMES[view.hand[card_index].value])
	target = targets[parse_input([names[pid] for pid in targets])]
	actions = [a for a in actions if a.target == target]

	guesses = sorted({a.guess for a in actions if a.guess is not None})
	if not guesses:
		return actions[0]

	print("Guess %s's hand"%names[target])
	guess = guesses[parse_input(["%d %s"%(g, CARD_NAMES[g]) for g in guesses])]
	return next(a for a in actions if a.guess == guess)


# human readable text for an event. `names` is pid -> name
def describe_event(names, event):
	actor = names[event.pid]
	card = CARD_NAMES[event.card_value]
	target = names[event.target_pid] if event.target_pid is not None else None
	lines = []

	if event.card_value == 1:
		if target is None:
			lines.append("%s played %s on nobody"%(actor, card))
		else:
			lines.append("%s played %s on %s and guessed %s, they were %s"%(actor, card, target, CARD_NAMES[event.guessed_value], "RIGHT" if event.guess_correct else "WRONG"))

	elif event.card_value == 2:
		if target is None:
			lines.append("%s played %s on nobody"%(actor, card))
		elif event.revealed_value:
			lines.append("%s revealed that %s has %s"%(card, target, CARD_NAMES[event.revealed_value]))
		else:
			lines.append("%s played %s on %s"%(actor, card, target))

	elif event.card_value == 3:
		if target is None:
			lines.append("%s played %s on nobody"%(actor, card))
		elif event.discard_by is None:
			lines.append("%s played %s on %s, it was a tie"%(actor, card, target))
		else:
			lines.append("%s played %s on %s, %s lost and discarded %s"%(actor, card, target, names[event.discard_by], CARD_NAMES[event.discard]))

	elif event.card_value == 4:
		lines.append("%s played %s"%(actor, card))

	elif event.card_value == 5:
		if target is None:
			lines.append("%s played %s on nobody"%(actor, card))
		else:
			lines.append("%s played %s on %s, forcing %s to discard %s"%(actor, card, target, names[event.discard_by], CARD_NAMES[event.discard]))

	elif event.card_value == 6:
		if target is None:
			lines.append("%s played %s on nobody"%(actor, card))
		else:
			lines.append("%s played %s and swapped hands with %s"%(actor, card, target))

	elif event.card_value == 7:
		lines.append("%s played %s"%(actor, card))

	elif event.card_value == 8:
		lines.append("%s discarded %s and lost"%(actor, CARD_NAMES[event.discard]))

	if event.eliminated is not None and event.card_value != 8:
		lines.append("%s was eliminated"%names[event.eliminated])

	return "\n".join(lines)


class Human(Player):
	type = "Human"

	def decide(self, view):
		return prompt_action(view)

	def process_event(self, game_state, event):
		print(describe_event(game_state.names, event))
