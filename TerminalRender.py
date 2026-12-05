from typing import Dict, List, Optional, Sequence
from Deck import CARD_NAMES


def card_to_str(card_type) -> str:
    # card_type can be int/enum/str; adapt as needed
    if isinstance(card_type, int):
        return CARD_NAMES.get(card_type, f"Card{card_type}")
    return str(card_type)

def fmt_discards(discards: Sequence) -> str:
    if not discards:
        return "(none)"
    return " | ".join(card_to_str(c) for c in discards)

def render_board(
    gs,
    *,
    viewer_pid: Optional[int] = None,
    viewer_hand: Optional[Sequence] = None,
    max_discard_width: int = 60,
) -> str:
    """
    gs: PublicGameState
    viewer_pid/viewer_hand: optionally show your hand (only for your client/UI)
    """

    # Choose a stable ordering: points desc, then name/pid
    pids = list(gs.names.keys() or gs.alive.keys() or gs.points.keys())
    if not pids:
        return "No players in state."
    # Header
    header = []
    header.append("=" * 80)
    header.append(
        f"Love Letter  |  Cards remaining: {gs.cards_remaining}  |  "
        f"Players in round: {gs.players_remaining}"
    )
    header.append("=" * 80)

    lines: List[str] = []
    lines.extend(header)

    # Per-player blocks (2 lines each)
    for pid in pids:
        name = gs.names.get(pid, str(pid))
        alive = bool(gs.alive.get(pid, True))
        prot = bool(gs.protected.get(pid, False))
        pts = gs.points.get(pid, 0)
        is_turn = (gs.turn_player_id == pid)

        status_tags = []
        if is_turn:
            status_tags.append("TURN")
        if not alive:
            status_tags.append("OUT")
        if prot and alive:
            status_tags.append("PROTECTED")
        status = " ".join(f"[{t}]" for t in status_tags) if status_tags else ""

        # Discards line (public)
        discards = gs.discards_by_player.get(pid, [])
        disc_str = fmt_discards(discards)
        if len(disc_str) > max_discard_width:
            disc_str = disc_str[: max_discard_width - 3] + "..."
        disc_line = f"  Discards: {disc_str}"

        # Player info line
        # Put an arrow on the current player
        arrow = "👉" if is_turn else "  "
        info_line = (
            f"{arrow} {name:<14} "
            f"Pts:{pts:<2}  "
            f"{status}"
        )

        lines.append(disc_line)
        lines.append(info_line)
        lines.append("")  # blank line between players

    # Optional: show viewer hand
    if viewer_pid is not None and viewer_hand is not None:
        hand_str = " | ".join(card_to_str(c) for c in viewer_hand) if viewer_hand else "(empty)"
        lines.append("-" * 80)
        lines.append(f"Your hand ({gs.names.get(viewer_pid, viewer_pid)}): {hand_str}")
        lines.append("-" * 80)

    return "\n".join(lines)

def print_board(gs, *, viewer_pid=None, viewer_hand=None):
    print(render_board(gs, viewer_pid=viewer_pid, viewer_hand=viewer_hand))


# ---------- OPTIONAL: small helper to display last N discards only ----------
def render_board_last_n_discards(gs, n=6, **kwargs) -> str:
    # copy the gs-like object lightly by reading discards and slicing
    class _GSView:
        pass
    v = _GSView()
    v.cards_remaining = gs.cards_remaining
    v.turn_player_id = gs.turn_player_id
    v.players_remaining = gs.players_remaining
    v.alive = gs.alive
    v.protected = gs.protected
    v.points = gs.points
    v.names = gs.names
    v.discard_pile = gs.discard_pile
    v.discards_by_player = {pid: (gs.discards_by_player.get(pid, [])[-n:]) for pid in (gs.names.keys() or gs.alive.keys())}
    return render_board(v, **kwargs)

# ---------- round result text (used by the local runner, the server console and the network client) ----------
def describe_round_result(result, names) -> str:
    lines = []
    if result.reason in ("high_card", "discard_sum", "shared"):
        lines.append("out of cards, tie breaker")
        for pid, value in result.showdown.items():
            lines.append("%s held %s" % (names[pid], card_to_str(value)))
        if result.reason == "discard_sum":
            lines.append("tied on cards in hand, won on discard sum")
        elif result.reason == "shared":
            lines.append("tied on cards in hand and discard sum")

    for pid in result.winners:
        lines.append("%s Won the round!" % names[pid])

    if result.game_winner is not None:
        lines.append("%s Wins the game" % names[result.game_winner])

    return "\n".join(lines)
