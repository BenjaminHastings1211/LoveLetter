import json
import random
from pathlib import Path
from dataclasses import dataclass, field


# Cards are plain immutable data. All card behaviour lives in GameController,
# so cards can be copied, compared, hashed and serialized freely.
@dataclass(frozen=True, order=True)
class Card:
	value: int
	name: str = field(compare=False)

	def __str__(self):
		return "(%d) %s" % (self.value, self.name)

	def __repr__(self):
		return self.__str__()


class Deck:
	def __init__(self, cards, rng=None):
		self._all_cards = tuple(cards)
		self._cards = []
		self.rng = rng if rng is not None else random.Random()
		self.shuffle()

	def shuffle(self):
		self._cards = list(self._all_cards)
		self.rng.shuffle(self._cards)

	# returns None when the deck is empty
	def draw(self):
		if not self._cards:
			return None
		return self._cards.pop()

	def __len__(self):
		return len(self._cards)


# A card pack is a folder media/packs/<id>/ holding pack.json (names, front art,
# back art; paths relative to the folder) and the images.
# The server loads one with load_pack(); clients start empty and fill the same
# tables from what the server sends (set_pack), so the server decides the look.
PACKS_DIR = Path(__file__).parent / "media" / "packs"
DEFAULT_PACK = "batman"

CARD_NAMES = {}   # value -> display name
CARD_FRONTS = {}  # value -> front image, relative to the pack folder
PACK = {"id": None, "back": None, "shield": None}   # shield: optional, a pack without one uses media/shield.png
DEFAULT_SHIELD = Path(__file__).parent / "media" / "shield.png"


def list_packs():
	"""ids of the packs that can be loaded: folders under media/packs/ holding a pack.json"""
	return sorted(p.parent.name for p in PACKS_DIR.glob("*/pack.json"))


def load_pack(pack_id=DEFAULT_PACK):
	path = PACKS_DIR / pack_id / "pack.json"
	if not path.is_file():
		raise ValueError("unknown card pack %r (looked for %s)" % (pack_id, path))
	with open(path, encoding="utf-8") as f:
		data = json.load(f)
	set_pack({"id": pack_id, "back": data["back"], "cards": data["cards"]})


# pack: {"id": str, "back": str, "cards": {"1": {"name": str, "front": str}, ...}}
def set_pack(pack):
	CARD_NAMES.clear()
	CARD_FRONTS.clear()
	for k, card in pack["cards"].items():
		CARD_NAMES[int(k)] = str(card["name"])
		CARD_FRONTS[int(k)] = str(card["front"])
	PACK["id"] = str(pack["id"])
	PACK["back"] = str(pack["back"])
	PACK["shield"] = str(pack["shield"]) if pack.get("shield") else None


def pack_to_dict():
	pack = {
		"id": PACK["id"],
		"back": PACK["back"],
		"cards": {str(v): {"name": CARD_NAMES[v], "front": CARD_FRONTS[v]} for v in CARD_NAMES},
	}
	if PACK["shield"]:
		pack["shield"] = PACK["shield"]
	return pack


def card_name(value):
	return CARD_NAMES.get(value, "Card%s" % value)


# image file for a card value or "back". Pack data may come from a server,
# so anything that would resolve outside the pack folder is refused.
def card_image_path(key):
	if key == "shield" and not PACK["shield"]:
		return DEFAULT_SHIELD
	rel = PACK["back"] if key == "back" else PACK["shield"] if key == "shield" else CARD_FRONTS.get(key)
	if PACK["id"] is None or rel is None:
		raise KeyError("no art for card %r" % (key,))
	root = (PACKS_DIR / PACK["id"]).resolve()
	path = (root / rel).resolve()
	if PACKS_DIR.resolve() not in root.parents or root not in path.parents:
		raise ValueError("card art path escapes the pack folder: %r" % rel)
	return path


CARD_DISTRIBUTION = [ 5, 2, 2, 2, 2, 1, 1, 1 ]

def init_deck(rng=None):
	if not CARD_NAMES:
		load_pack()
	cards = []
	for i, count in enumerate(CARD_DISTRIBUTION):
		for _ in range(count):
			cards.append(Card(i + 1, CARD_NAMES[i + 1]))

	return Deck(cards, rng)
