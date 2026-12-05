"""Card facts the clients need that are not worth a wire field. The server stays the authority on outcomes
(Event.point_for, revealed_value, shown_to_target ...); this only says which cards take a target."""

GUARD, PRIEST, BARON, HANDMAID, PRINCE, KING, COUNTESS, PRINCESS = range(1, 9)

# cards that are played on another player. With nobody to target they are played with no effect.
TARGETED = (GUARD, PRIEST, BARON, PRINCE, KING)
