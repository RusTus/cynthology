"""Where a photo was taken, as a place name: the nearest town (15,000+ people) to its GPS position.

Offline - from a list that ships with Cynthology (data/cities.tsv.gz, from GeoNames, CC BY 4.0), so no
position ever leaves the NAS. Pure (unit tested).
"""
import gzip
import math
import os

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "cities.tsv.gz")
MAX_KM = 60              # farther than this from any town: no place
_grid: dict[tuple[int, int], list] | None = None


def _load() -> dict:
    global _grid
    if _grid is None:
        g: dict[tuple[int, int], list] = {}
        with gzip.open(DATA, "rt", encoding="utf-8") as f:
            for line in f:
                if line.startswith("#"):
                    continue
                name, country, region, lat, lon, pop = line.rstrip("\n").split("\t")
                la, lo = float(lat), float(lon)
                g.setdefault((math.floor(la), math.floor(lo)), []).append((la, lo, name, region, country, int(pop)))
        _grid = g
    return _grid


def _km(la1, lo1, la2, lo2) -> float:
    x = math.radians(lo2 - lo1) * math.cos(math.radians((la1 + la2) / 2))
    return 6371 * math.hypot(x, math.radians(la2 - la1))


def lookup(lat: float | None, lon: float | None) -> dict | None:
    """{"city", "region", "country"} of the nearest town, or None."""
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    g = _load()
    near = []
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            cell = (math.floor(lat) + dy, (math.floor(lon) + dx + 180) % 360 - 180)
            for la, lo, name, region, country, pop in g.get(cell, ()):
                d = _km(lat, lon, la, lo)
                if d < MAX_KM:
                    near.append((d, pop, name, region, country))
    if not near:
        return None
    # big towns win over their own districts nearby (Paris, not "Paris 04"; Tokyo, not one of its wards),
    # but not over a town of its own you're standing in (Versailles, not Paris 15 km away)
    best = max(near, key=lambda x: max(x[1], 1) / (1 + x[0] / 2) ** 2)
    return {"city": best[2], "region": best[3], "country": best[4]}
