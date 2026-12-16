"""Build a deterministic parser test PDF without copying exchange documents or live data."""
from pathlib import Path

import fitz

NAME = "Section64_Metals_Option_Products_2026-05-06.pdf"
BLOCKS = {
    ("JUN26", "CALL", 4700): 100,
    ("JUN26", "CALL", 4950): 200,
    ("JUL26", "CALL", 4700): 40,
    ("JUN26", "PUT", 4350): 15,
}


def new_page(doc):
    page = doc.new_page(width=620, height=820)
    page.insert_text((18, 25), "SYNTHETIC TEST DATA   /   NOT FOR RESEARCH", fontsize=13)
    page.insert_text((18, 50), f"Wed, May 6, 2026   PG64   BULLETIN #86   PRELIMINARY   Side {len(doc)}")
    return page


def put(page, y, cells):
    line = page.new_shape()
    for x, value in cells:
        line.insert_text((x, y), str(value), fontname="cour", fontsize=6)
    line.commit()


def counts(regular, pnt, oi):
    return [(442, 0), (475, 0), (496, regular), (523, pnt), (545, oi), (580, "UNCH")]


def build(path):
    if path.exists():
        raise FileExistsError(path)
    doc = fitz.open()
    page = new_page(doc)
    put(page, 82, [(18, "EXPIRATION:"), (120, "JUN26"), (168, "JUL26")])
    for y, side in [(96, "CALL"), (108, "PUT")]:
        put(page, y, [(18, f"OG {side}"), (120, "05/26"), (168, "06/25")])
    # Preserve the coverage and sentinel values asserted by the offline regression suite.
    for month in ("JUN26", "JUL26"):
        for side in ("CALL", "PUT"):
            n = 490 if (month, side) == ("JUL26", "PUT") else 491
            total_oi = total_pnt = 0
            for i in range(n):
                if i % 64 == 0:
                    page = new_page(doc)
                    put(page, 136, [(18, f"OG {side} COMEX GOLD")])
                    put(page, 146, [(18, month)])
                strike = 3450 + 5 * i
                settlement = max(4700 - strike if side == "CALL" else strike - 4700, 0) + 8.5
                if side == "CALL" and strike == 3700:
                    settlement = 994.9 if month == "JUN26" else 1032.4
                oi = 389 if strike == 3700 else 1 + i % 19
                pnt = BLOCKS.get((month, side, strike), 0)
                total_oi += oi
                total_pnt += pnt
                put(page, 160 + (i % 64) * 10, [(18, strike), (330, settlement), (400, "0.50"),
                                                  *counts(2, pnt, oi)])
            put(page, 800, [(18, "TOTAL"), *counts(n * 2, total_pnt, total_oi)])
    page = new_page(doc)
    page.insert_text((18, 100), "OPTIONS EOO'S AND BLOCKS")
    for i, ((month, side, strike), size) in enumerate(BLOCKS.items()):
        y = 140 + i * 50
        put(page, y, [(18, f"OG {side}")])
        put(page, y + 10, [(18, month)])
        put(page, y + 20, [(24, "OG"), (96, strike), (188, 0), (276, size)])
    doc.save(path, garbage=4, deflate=True, no_new_id=True)
    doc.close()


if __name__ == "__main__":
    build(Path(__file__).with_name(NAME))
