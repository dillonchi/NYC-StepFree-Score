"""Three-word names for the H3 cells on this map, such as "maple-otter-lantern".

Our own scheme and word list. It is not what3words and the names do not work there.
Names are calculated from the cell id, so they never change and need no lookup table.
Covers every resolution-9 cell inside the H3 resolution-2 cell that contains NYC.

Do not reorder or edit WORDS or the constants below: shared names would move.
"""
import h3

REGION = "822a17fffffffff"
REGION_RESOLUTION = 2
CELL_RESOLUTION = 9
_SPACE = 128 ** 3
_MULTIPLIER = 1_327_217  # odd, so multiplication modulo a power of two is reversible
_OFFSET = 734_011
_INVERSE = pow(_MULTIPLIER, -1, _SPACE)

WORDS = """
acorn amber anchor apple aspen badger bagel banjo basil beacon beetle birch bison blossom bonnet breeze
brick bridge brook bucket butter button cabin cactus candle canoe canyon carrot cedar cello cherry cinder
clover cobalt comet compass copper coral cotton cricket crimson dahlia daisy dolphin donkey drum eagle ember
falcon fennel fern fiddle finch flint forest fossil fountain garden garnet ginger glacier granite guitar gull
harbor hazel heron hickory honey indigo island ivory jasmine jigsaw juniper kettle kitten koala ladder lagoon
lantern lemon lilac linen lizard lobster magnet mango maple marble meadow melon mitten monsoon mosaic muffin
nectar nickel nutmeg oasis ocean olive orchid otter paddle panda pebble pepper pickle pigeon planet plum
pocket poppy pretzel puffin quartz quilt rabbit radish raven ribbon river rocket saddle saffron salmon sparrow
""".split()
_POSITION = {word: i for i, word in enumerate(WORDS)}


def name_for(cell: str) -> str:
    if h3.get_resolution(cell) != CELL_RESOLUTION or h3.cell_to_parent(cell, REGION_RESOLUTION) != REGION:
        raise ValueError(f"No name for cell outside the NYC region: {cell}")
    n = (h3.cell_to_child_pos(cell, REGION_RESOLUTION) * _MULTIPLIER + _OFFSET) % _SPACE
    return "-".join(WORDS[(n >> shift) & 127] for shift in (14, 7, 0))


def cell_for(name: str) -> str | None:
    parts = name.strip().lower().split("-")
    if len(parts) != 3 or any(p not in _POSITION for p in parts):
        return None
    n = (_POSITION[parts[0]] << 14) | (_POSITION[parts[1]] << 7) | _POSITION[parts[2]]
    position = ((n - _OFFSET) * _INVERSE) % _SPACE
    if position >= h3.cell_to_children_size(REGION, CELL_RESOLUTION):
        return None
    return h3.child_pos_to_cell(REGION, CELL_RESOLUTION, position)
