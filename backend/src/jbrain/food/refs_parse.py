"""Turn one file of a food download into rows for COPY (FOOD_TRACKER_PLAN.md F7a).

Runs as its own process (`python -m jbrain.food.refs_parse`), one per file: reading Open Food
Facts' 10 GB of TSV is minutes of pure Python, which inside the API process would hold the GIL
against every request. The parent streams stdout into a temp table and reads progress lines
off stderr, so this module never touches the database and needs nothing but its arguments.

Output is COPY's text format, one row per line. Progress is `P <done> <total>` in bytes.
"""

from __future__ import annotations

import csv
import gzip
import io
import sys
import time
import zipfile
from collections.abc import Callable, Iterator
from typing import IO, cast

# Nutrients FoodData Central numbers: energy in kcal, then Atwater's specific and general
# energy (some Foundation foods carry only those), protein, fat, carbohydrate by difference.
USDA_NUTRIENTS = frozenset({1008, 2048, 2047, 1003, 1004, 1005})
# Foundation, SR Legacy and the survey's FNDDS are the generic foods; the rest of a
# Foundation zip's rows are lab samples that carry no usable nutrient set of their own.
USDA_TYPES = frozenset({"foundation_food", "sr_legacy_food", "survey_fndds_food", "branded_food"})
KJ_PER_KCAL = 4.184
MAX_KCAL_100G = 900.0
# Label rounding lets a product's macros add up past 100 g a little; past this it is an entry
# error (a per-serving figure typed into the per-100 g box), which would mislead the model.
MAX_MACROS_100G = 105.0

_PROGRESS_EVERY_S = 1.0
# Bounds on a download as it unpacks. Open Food Facts' longest real line is a few kB and the
# whole file about 10 GB with 5 million rows (2026-12-27); these leave it years of room and stop
# a broken or hostile file before it fills the box's memory or disk.
MAX_LINE = 1 << 20
MAX_TEXT = 40_000_000_000
MAX_ROWS = 20_000_000


def field(value: object) -> str:
    """One value in COPY's text format."""
    if value is None:
        return "\\N"
    # Postgres text cannot hold NUL, and a few Open Food Facts names carry one.
    s = str(value).replace("\x00", "")
    return s.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")


def line(values: tuple[object, ...]) -> str:
    return "\t".join(field(v) for v in values) + "\n"


def _float(raw: str) -> float | None:
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    if value != value or abs(value) > 1e9:  # NaN, or an infinity or a typo no food holds
        return None
    # Rounded, because a stored `real` refuses what it cannot hold ("6.8e-62" in one label),
    # and no label is read to better than a milligram.
    return round(value, 3)


def _int(raw: str) -> int | None:
    try:
        return int(raw)
    except ValueError:
        return None


class _Counted(io.RawIOBase):
    """A binary stream that counts what has been read through it, for progress."""

    def __init__(self, raw: IO[bytes]) -> None:
        self._raw = raw
        self.count = 0

    def readable(self) -> bool:
        return True

    def readinto(self, b: bytearray | memoryview) -> int:  # type: ignore[override]
        data = self._raw.read(len(b))
        n = len(data)
        b[:n] = data
        self.count += n
        return n


class TooLarge(Exception):
    """A download unpacked to more than any real release does: a broken or hostile file."""


def _lines(text: IO[str]) -> Iterator[str]:
    """The file's lines, none longer than MAX_LINE: a longer one (a runaway field, or a file with
    no newlines at all) is skipped in pieces rather than read whole into memory. Stops the file
    past MAX_TEXT characters in all."""
    total = 0
    while chunk := text.readline(MAX_LINE):
        total += len(chunk)
        if total > MAX_TEXT:
            raise TooLarge(f"unpacked past {MAX_TEXT:,} characters")
        if len(chunk) == MAX_LINE and not chunk.endswith("\n"):
            while (rest := text.readline(MAX_LINE)) and not rest.endswith("\n"):
                total += len(rest)
                if total > MAX_TEXT:
                    raise TooLarge(f"unpacked past {MAX_TEXT:,} characters")
            continue
        yield chunk


def _reader(stream: IO[bytes] | io.BufferedIOBase, delimiter: str) -> Iterator[dict[str, str]]:
    text = io.TextIOWrapper(cast(IO[bytes], stream), encoding="utf-8", errors="replace", newline="")
    csv.field_size_limit(MAX_LINE)
    if delimiter == "\t":
        # Open Food Facts writes no quoting at all: a stray quote in a name is a character.
        rows = csv.reader(_lines(text), delimiter="\t", quoting=csv.QUOTE_NONE)
    else:
        rows = csv.reader(_lines(text))
    header = next(rows, None)
    if header is None:
        return
    width = len(header)
    for row in rows:
        if len(row) != width:
            continue  # a torn line: skipped rather than read into the wrong columns
        yield dict(zip(header, row, strict=True))


def usda_food(rows: Iterator[dict[str, str]]) -> Iterator[tuple[object, ...]]:
    for r in rows:
        fdc_id = _int(r.get("fdc_id", ""))
        name = r.get("description", "").strip()
        if fdc_id is None or not name or r.get("data_type") not in USDA_TYPES:
            continue
        yield (fdc_id, r["data_type"], name[:300])


def usda_nutrient(rows: Iterator[dict[str, str]]) -> Iterator[tuple[object, ...]]:
    for r in rows:
        nutrient = _int(r.get("nutrient_id", ""))
        if nutrient not in USDA_NUTRIENTS:
            continue
        fdc_id = _int(r.get("fdc_id", ""))
        amount = _float(r.get("amount", ""))
        if fdc_id is None or amount is None or amount < 0:
            continue
        yield (fdc_id, nutrient, amount)


def usda_branded(rows: Iterator[dict[str, str]]) -> Iterator[tuple[object, ...]]:
    for r in rows:
        fdc_id = _int(r.get("fdc_id", ""))
        if fdc_id is None:
            continue
        brand = (r.get("brand_name") or r.get("brand_owner") or "").strip()[:120]
        gtin = r.get("gtin_upc", "").strip()
        size, unit = r.get("serving_size", "").strip(), r.get("serving_size_unit", "").strip()
        household = r.get("household_serving_fulltext", "").strip()
        serving = ""
        if size and unit:
            amount = _float(size)
            shown = f"{amount:g} {unit.lower()}" if amount is not None else f"{size} {unit}"
            serving = f"serving {household} ({shown})" if household else f"serving {shown}"
        yield (fdc_id, brand, gtin if gtin.isdigit() else None, serving[:200])


def usda_portion(
    rows: Iterator[dict[str, str]], units: dict[int, str]
) -> Iterator[tuple[object, ...]]:
    for r in rows:
        fdc_id = _int(r.get("fdc_id", ""))
        grams = _float(r.get("gram_weight", ""))
        if fdc_id is None or grams is None or grams <= 0:
            continue
        label = r.get("portion_description", "").strip()
        if not label or label.lower() == "quantity not specified":
            amount = _float(r.get("amount", ""))
            unit = units.get(_int(r.get("measure_unit_id", "")) or 0, "")
            modifier = r.get("modifier", "").strip()
            if unit == "undetermined":
                unit = ""
            # SR Legacy keeps the measure in `modifier` ("cup, chopped") with no unit.
            parts = [f"{amount:g}" if amount else "", unit, "" if modifier.isdigit() else modifier]
            label = " ".join(p for p in parts if p)
        if not label or label.lower() == "quantity not specified":
            continue
        yield (fdc_id, _int(r.get("seq_num", "")) or 0, label[:80], grams)


def off_row(r: dict[str, str]) -> tuple[object, ...] | None:
    code = r.get("code", "").strip()
    name = (r.get("product_name") or r.get("generic_name") or "").strip()
    if not code or not code.isdigit() or not name:
        return None
    kcal = _float(r.get("energy-kcal_100g", ""))
    if kcal is None:
        kj = _float(r.get("energy_100g", ""))
        kcal = None if kj is None else round(kj / KJ_PER_KCAL, 1)
    if kcal is None or not 0 <= kcal <= MAX_KCAL_100G:
        return None
    macros = [_float(r.get(k, "")) for k in ("proteins_100g", "carbohydrates_100g", "fat_100g")]
    if any(m is not None and m < 0 for m in macros):
        return None
    if sum(m or 0.0 for m in macros) > MAX_MACROS_100G:
        return None
    serving = r.get("serving_size", "").strip()
    brand = r.get("brands", "").split(",")[0].strip()
    return (
        code,
        name[:300],
        brand[:120],
        kcal,
        macros[0],
        macros[1],
        macros[2],
        f"serving {serving}"[:200] if serving else "",
    )


def off_rows(rows: Iterator[dict[str, str]]) -> Iterator[tuple[object, ...]]:
    for r in rows:
        row = off_row(r)
        if row is not None:
            yield row


def _units(zf: zipfile.ZipFile) -> dict[int, str]:
    member = _member(zf, "measure_unit.csv")
    if member is None:
        return {}
    with zf.open(member) as f:
        return {
            int(r["id"]): r.get("name", "") for r in _reader(f, ",") if r.get("id", "").isdigit()
        }


def _member(zf: zipfile.ZipFile, basename: str) -> zipfile.ZipInfo | None:
    return next((i for i in zf.infolist() if i.filename.rsplit("/", 1)[-1] == basename), None)


USDA_TABLES: dict[str, str] = {
    "food": "food.csv",
    "nutrient": "food_nutrient.csv",
    "branded": "branded_food.csv",
    "portion": "food_portion.csv",
}


def usda_members(path: str) -> dict[str, int]:
    """The tables this zip holds, with each one's unpacked size (the import's progress total)."""
    with zipfile.ZipFile(path) as zf:
        found = {t: _member(zf, name) for t, name in USDA_TABLES.items()}
    return {t: m.file_size for t, m in found.items() if m is not None}


def run(
    kind: str, path: str, table: str, out: IO[str], progress: Callable[[int, int], None]
) -> int:
    """Write one table's rows to `out`; returns how many. `kind` is `usda` or `off`."""
    count = 0
    last = 0.0

    def tick(done: int, total: int) -> None:
        nonlocal last
        now = time.monotonic()
        if now - last >= _PROGRESS_EVERY_S:
            last = now
            progress(done, total)

    if kind == "off":
        total = _file_size(path)
        with open(path, "rb") as raw:  # the blob path the parent got from BlobStore.path_for
            counted = _Counted(raw)
            with gzip.open(io.BufferedReader(counted, 1 << 20), "rb") as gz:
                for row in off_rows(_reader(gz, "\t")):
                    out.write(line(row))
                    count += 1
                    if count > MAX_ROWS:
                        raise TooLarge(f"more than {MAX_ROWS:,} rows")
                    if count % 5000 == 0:
                        tick(counted.count, total)
        progress(total, total)
        return count

    with zipfile.ZipFile(path) as zf:
        member = _member(zf, USDA_TABLES[table])
        if member is None:
            return 0
        units = _units(zf) if table == "portion" else {}
        with zf.open(member) as raw:
            counted = _Counted(raw)
            rows = _reader(io.BufferedReader(counted, 1 << 20), ",")
            parsed = {
                "food": lambda: usda_food(rows),
                "nutrient": lambda: usda_nutrient(rows),
                "branded": lambda: usda_branded(rows),
                "portion": lambda: usda_portion(rows, units),
            }[table]()
            for row in parsed:
                out.write(line(row))
                count += 1
                if count > MAX_ROWS * 3:  # food_nutrient keeps a few rows per food
                    raise TooLarge(f"more than {MAX_ROWS * 3:,} rows")
                if count % 5000 == 0:
                    tick(counted.count, member.file_size)
        progress(member.file_size, member.file_size)
    return count


def _file_size(path: str) -> int:
    with open(path, "rb") as f:
        return f.seek(0, io.SEEK_END)


def main(argv: list[str]) -> int:
    kind, path, table = argv[1], argv[2], argv[3] if len(argv) > 3 else ""
    out = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", newline="\n", write_through=False)

    def progress(done: int, total: int) -> None:
        sys.stderr.write(f"P {done} {total}\n")
        sys.stderr.flush()

    run(kind, path, table, out, progress)
    out.flush()
    # Hand stdout back rather than let the wrapper close it when it is collected.
    out.detach()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
