"""Cut media/card_sheet.jpeg (4x2 grid) into media/cards/1.jpg .. 8.jpg,
and scale media/card_back.jpg to the same size as media/cards/back.jpg.

Edit the bounds below if the crops look off. Boundaries were measured from
the pixel brightness of the sheet; cards keep their grey padding.
"""
from pathlib import Path
from PIL import Image

SHEET = Path("media/card_sheet.jpeg")
BACK = Path("media/card_back.jpg")
BACK_CROP = 6  # px trimmed off each edge: removes the white rounded corners and zooms in slightly
OUT = Path("media/cards")

# x edges of the 4 columns, y edges of the 2 rows: (start, end) pairs
# Split at the middle of each gutter so every card keeps its grey padding.
# Outer x edges (66, 572) only trim the pure-black bars at the sides of the sheet.
COLS = [(66, 192), (192, 319), (319, 446), (446, 572)]
ROWS = [(0, 178), (178, 358)]

def main():
    OUT.mkdir(parents=True, exist_ok=True)
    sheet = Image.open(SHEET).convert("RGB")
    n = 1
    for y0, y1 in ROWS:
        for x0, x1 in COLS:
            sheet.crop((x0, y0, x1, y1)).save(OUT / f"{n}.jpg", quality=95)
            n += 1
    print(f"saved {n-1} cards to {OUT}/")

    # Scale the card back to match the card dimensions (from the first cell).
    size = (COLS[0][1] - COLS[0][0], ROWS[0][1] - ROWS[0][0])
    back = Image.open(BACK).convert("RGB")
    bw, bh = back.size
    back = back.crop((BACK_CROP, BACK_CROP, bw - BACK_CROP, bh - BACK_CROP))
    back = back.resize(size, Image.LANCZOS)
    back.save(OUT / "back.jpg", quality=95)
    print(f"saved card back {size[0]}x{size[1]} to {OUT}/back.jpg")

if __name__ == "__main__":
    main()
