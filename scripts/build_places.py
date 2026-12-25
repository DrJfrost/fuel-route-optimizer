"""Build ``data/places.csv.gz`` - the offline gazetteer - from GeoNames dumps.

Not needed at runtime (the generated file is committed). Re-run it when the fuel price file
references new towns or to refresh GeoNames:

    uv run python scripts/build_places.py --download

What is kept (~40k rows instead of GeoNames' 2.5M):
  * populated places (feature class P) in the US and Canada with population > 0,
  * administrative seats (PPLA*, PPLC) even if population is unknown,
  * any populated place whose name matches a city in the fuel price file,
  * curated aliases from ``data/place_aliases.csv`` (e.g. "New York" -> New York City).

GeoNames data is licensed CC BY 4.0 (https://www.geonames.org/).
"""

from __future__ import annotations

import argparse
import csv
import gzip
import io
import sys
import urllib.request
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.text import compact_key, place_key  # noqa: E402

GEONAMES_URL = "https://download.geonames.org/export/dump/{country}.zip"
CA_ADMIN1 = {
    "01": "AB", "02": "BC", "03": "MB", "04": "NB", "05": "NL", "07": "NS", "08": "ON",
    "09": "PE", "10": "QC", "11": "SK", "12": "YT", "13": "NT", "14": "NU",
}  # fmt: skip
SEAT_CODES = {"PPLA", "PPLA2", "PPLA3", "PPLA4", "PPLC"}
FIELDS = ["geoname_id", "name", "region", "country", "latitude", "longitude", "population", "feature_code", "alias_of"]


@dataclass(frozen=True, slots=True)
class Feature:
    geoname_id: int
    name: str
    feature_class: str
    feature_code: str
    country: str
    region: str
    latitude: float
    longitude: float
    population: int

    def row(self, *, name: str | None = None, alias_of: str = "") -> dict[str, object]:
        return {
            "geoname_id": "" if alias_of else self.geoname_id,
            "name": name or self.name,
            "region": self.region,
            "country": self.country,
            "latitude": f"{self.latitude:.5f}",
            "longitude": f"{self.longitude:.5f}",
            "population": self.population,
            "feature_code": self.feature_code,
            "alias_of": alias_of,
        }


def read_geonames(source: Path, country: str) -> list[Feature]:
    """Parse ``US.txt``/``CA.txt`` (or the zipped download) into features with a region code."""
    if source.suffix == ".zip":
        with zipfile.ZipFile(source) as archive:
            text = io.TextIOWrapper(archive.open(f"{country}.txt"), encoding="utf-8")
            lines = list(text)
    else:
        lines = source.read_text(encoding="utf-8").splitlines()
    features = []
    for line in lines:
        cols = line.rstrip("\n").split("\t")
        if len(cols) < 15:
            continue
        region = cols[10] if country == "US" else CA_ADMIN1.get(cols[10], "")
        if len(region) != 2:
            continue
        features.append(
            Feature(
                geoname_id=int(cols[0]),
                name=cols[1],
                feature_class=cols[6],
                feature_code=cols[7],
                country=country,
                region=region,
                latitude=float(cols[4]),
                longitude=float(cols[5]),
                population=int(cols[14] or 0),
            )
        )
    return features


def station_city_keys(fuel_csv: Path) -> set[tuple[str, str]]:
    keys: set[tuple[str, str]] = set()
    with fuel_csv.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            region = row["State"].strip().upper()
            keys.add((place_key(row["City"]), region))
            keys.add((compact_key(row["City"]), region))
    return keys


def resolve_alias_target(index: dict[tuple[str, str], list[Feature]], name: str, region: str) -> Feature | None:
    """Best feature for an alias target: populated places first, then admin areas, then others."""
    rank = {"P": 0, "A": 1}
    matches = index.get((place_key(name), region), [])
    return min(matches, key=lambda f: (rank.get(f.feature_class, 2), -f.population), default=None)


def build(geonames: dict[str, Path], fuel_csv: Path, aliases_csv: Path) -> tuple[list[dict[str, object]], list[str]]:
    features = [feature for country, path in geonames.items() for feature in read_geonames(path, country)]
    referenced = station_city_keys(fuel_csv)

    by_key: dict[tuple[str, str], list[Feature]] = defaultdict(list)
    for feature in features:
        by_key[(place_key(feature.name), feature.region)].append(feature)

    rows: dict[int, dict[str, object]] = {}
    for feature in features:
        if feature.feature_class != "P":
            continue
        keys = {(place_key(feature.name), feature.region), (compact_key(feature.name), feature.region)}
        if feature.population > 0 or feature.feature_code in SEAT_CODES or keys & referenced:
            rows[feature.geoname_id] = feature.row()

    problems: list[str] = []
    alias_rows: list[dict[str, object]] = []
    with aliases_csv.open(newline="", encoding="utf-8") as handle:
        for alias in csv.DictReader(handle):
            region = alias["region"].strip().upper()
            if alias.get("latitude"):
                alias_rows.append(
                    {
                        "geoname_id": "",
                        "name": alias["name"],
                        "region": region,
                        "country": alias["country"] or "US",
                        "latitude": f"{float(alias['latitude']):.5f}",
                        "longitude": f"{float(alias['longitude']):.5f}",
                        "population": 0,
                        "feature_code": "ALIAS",
                        "alias_of": alias["target_name"] or alias["name"],
                    }
                )
                continue
            target = resolve_alias_target(by_key, alias["target_name"], region)
            if target is None:
                problems.append(f"alias target not found: {alias['target_name']}, {region}")
                continue
            alias_rows.append(target.row(name=alias["name"], alias_of=target.name))

    ordered = sorted(rows.values(), key=lambda r: (r["country"], r["region"], str(r["name"])))
    return ordered + alias_rows, problems


def download(country: str, dest_dir: Path) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / f"{country}.zip"
    if not target.exists():
        print(f"Downloading GeoNames {country} dump ...", file=sys.stderr)
        urllib.request.urlretrieve(GEONAMES_URL.format(country=country), target)  # noqa: S310
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--geonames-dir", type=Path, default=ROOT / ".cache" / "geonames")
    parser.add_argument("--download", action="store_true", help="download US.zip/CA.zip if missing")
    parser.add_argument("--fuel-csv", type=Path, default=ROOT / "data" / "fuel-prices-for-be-assessment.csv")
    parser.add_argument("--aliases", type=Path, default=ROOT / "data" / "place_aliases.csv")
    parser.add_argument("--output", type=Path, default=ROOT / "data" / "places.csv.gz")
    args = parser.parse_args()

    sources: dict[str, Path] = {}
    for country in ("US", "CA"):
        candidates = [args.geonames_dir / f"{country}.txt", args.geonames_dir / f"{country}.zip"]
        found = next((path for path in candidates if path.exists()), None)
        if found is None and args.download:
            found = download(country, args.geonames_dir)
        if found is None:
            parser.error(f"GeoNames {country} dump not found in {args.geonames_dir} (use --download)")
        sources[country] = found

    rows, problems = build(sources, args.fuel_csv, args.aliases)
    # mtime=0 makes the archive byte-for-byte reproducible, so its SHA-256 only changes with data.
    with (
        gzip.GzipFile(args.output, "wb", compresslevel=9, mtime=0) as raw,
        io.TextIOWrapper(raw, encoding="utf-8", newline="") as handle,
    ):
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {len(rows)} places to {args.output}", file=sys.stderr)
    for problem in problems:
        print(f"WARNING: {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
