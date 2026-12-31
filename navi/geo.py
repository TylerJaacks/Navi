"""Coordinate maths used by the game (ARM9 0x020BD5F4..0x020BD660).

Locations on the wire are (latitude, longitude) in 1/256 arc-second.
The map has one fixed scale; "world pixels" are roughly 2 m each, y grows south.
"""
UNITS_PER_DEGREE = 3600 * 256
Y_ORIGIN = 0x4000000
PREPARED_HALF = 512          # a prepared map is centre +-512 px (1024 x 1024)
METRES_PER_PIXEL = 2000 / 1024   # what the game counts a map pixel as


def deg(v: float) -> int:
    return round(v * UNITS_PER_DEGREE)


def to_pixel(lat: int, lon: int) -> tuple[int, int]:
    return lon // 20, Y_ORIGIN - (2 * lat + 16) // 33


def to_location(x: int, y: int) -> tuple[int, int]:
    """World pixel -> (lat, lon), same rounding as the DS."""
    return (33 * (Y_ORIGIN - y)) >> 1, 20 * x
