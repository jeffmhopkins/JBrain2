"""Turn a medical download into rows for COPY (docs/reference/MEDICAL_REFS.md).

Runs as its own process (`python -m jbrain.medical.refs_parse`), as the food tables' parser
does: RxNorm's relationship file is 200 MB of pipe-separated text, which inside the API process
would hold the GIL against every request for most of a minute. Output is COPY's text format on
stdout; progress is `P <done> <total>` on stderr.

- `rxnorm <zip>`: RxNorm Current Prescribable Content. One row per ingredient, precise
  ingredient, multi-ingredient, brand, clinical drug and branded drug, each with what it is
  made of, its brands, and (for an ingredient or brand) the products that carry it.
- `medlineplus <zip>`: MedlinePlus health topics. One row per English topic: its title, the
  other names it goes by, its summary as plain text, and its page.
"""

from __future__ import annotations

import io
import re
import sys
import time
import zipfile
from collections import defaultdict
from collections.abc import Callable, Iterator
from typing import IO
from xml.etree import ElementTree

from jbrain.food.refs_parse import TooLarge, _Counted, _lines, line
from jbrain.htmltext import html_to_markdown

# The term types a lookup answers with. Packs (GPCK, BPCK) and the component and form
# concepts in between (SCDC, SCDF, …) are how RxNorm links these, not what anyone asks for.
KEPT_TTY = frozenset({"IN", "PIN", "MIN", "BN", "SCD", "SBD"})
# The other names a concept goes by: the prescribable name, synonyms and tall-man spellings.
_ALIAS_TTY = frozenset({"PSN", "SY", "TMSY"})
# How many products an ingredient or brand row lists; metformin alone has dozens.
MAX_PRODUCTS = 12
MAX_SUMMARY = 4000
# The real files hold 248,000 name rows and 2.2 million relations (2026-12-07) and about
# 4,000 topics in 30 MB (2026-12-26); these leave years of room and stop a broken file.
MAX_ROWS = 20_000_000
MAX_XML_BYTES = 400_000_000
# RXNREL is 200 MB unpacked (2026-12-07). ZipExtFile never reads past a member's declared
# size, so refusing a large declared size is what stops a zip bomb.
MAX_RRF_BYTES = 2_000_000_000
_PROGRESS_EVERY_S = 1.0
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")


def _rrf(zf: zipfile.ZipFile, name: str, tick: Callable[[int], None]) -> Iterator[list[str]]:
    member = next((m for m in zf.infolist() if m.filename.endswith(f"/{name}")), None)
    if member is None:
        raise TooLarge(f"the download has no {name}")
    if member.file_size > MAX_RRF_BYTES:
        raise TooLarge(f"{name} unpacks past {MAX_RRF_BYTES:,} bytes")
    with zf.open(member) as raw:
        counted = _Counted(raw)
        text = io.TextIOWrapper(io.BufferedReader(counted, 1 << 20), encoding="utf-8")
        for n, row in enumerate(_lines(text)):
            if n > MAX_ROWS:
                raise TooLarge(f"{name} has more than {MAX_ROWS:,} rows")
            if n % 20000 == 0:
                tick(counted.count)
            yield row.rstrip("\n").split("|")


def rxnorm_rows(zf: zipfile.ZipFile, tick: Callable[[int], None]) -> Iterator[tuple[object, ...]]:
    names: dict[str, tuple[str, str]] = {}
    aliases: dict[str, list[str]] = defaultdict(list)
    for f in _rrf(zf, "RXNCONSO.RRF", tick):
        # RXCUI, …, SAB (11), TTY (12), …, STR (14), …, SUPPRESS (16)
        if len(f) < 17 or f[11] != "RXNORM" or f[16] not in ("N", ""):
            continue
        cui, kind, label = f[0], f[12], f[14]
        if kind in KEPT_TTY:
            names[cui] = (kind, label)
        elif kind in _ALIAS_TTY:
            aliases[cui].append(label)

    # A row reads "RXCUI2 is RELA of RXCUI1": (6809, tradename_of, 151827) says Glucophage
    # (151827) is a trade name of metformin (6809).
    rel: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    wanted = {
        "tradename_of",
        "has_part",
        "form_of",
        "has_ingredient",
        "has_precise_ingredient",
        "consists_of",
        "has_ingredients",
    }
    for f in _rrf(zf, "RXNREL.RRF", tick):
        # RXCUI1 (0), …, RXCUI2 (4), …, RELA (7), …, SAB (10)
        if len(f) < 11 or f[10] != "RXNORM" or f[7] not in wanted:
            continue
        rel[f[7]][f[4]].add(f[0])

    def tty(cui: str) -> str:
        return names.get(cui, ("", ""))[0]

    def name(cui: str) -> str:
        return names.get(cui, ("", ""))[1]

    ingredients: dict[str, set[str]] = defaultdict(set)
    brands: dict[str, set[str]] = defaultdict(set)
    products: dict[str, set[str]] = defaultdict(set)
    for bn, ins in rel["tradename_of"].items():
        if tty(bn) == "BN":
            for i in ins:
                if tty(i) == "IN":
                    ingredients[bn].add(i)
                    brands[i].add(bn)
    for a, bs in rel["has_part"].items():
        if tty(a) == "MIN":
            ingredients[a] |= {b for b in bs if tty(b) == "IN"}
    # A combination's brands are the brands made of exactly its ingredients (Bactrim for
    # sulfamethoxazole / trimethoprim): RxNorm links a brand only to each ingredient.
    by_parts = {
        frozenset(ins): cui for cui, ins in ingredients.items() if tty(cui) == "MIN" and ins
    }
    for bn in [c for c in ingredients if tty(c) == "BN"]:
        combo = by_parts.get(frozenset(ingredients[bn]))
        if combo is not None and len(ingredients[bn]) > 1:
            brands[combo].add(bn)
    for a, bs in rel["form_of"].items():
        if tty(a) == "PIN":
            ingredients[a] |= {b for b in bs if tty(b) == "IN"}
    # A clinical drug is made of components (SCDC), each with an ingredient and maybe the
    # precise salt it is dosed as.
    component_in = rel["has_ingredient"]
    component_pin = rel["has_precise_ingredient"]
    for scd, comps in rel["consists_of"].items():
        if tty(scd) != "SCD":
            continue
        for c in comps:
            for i in component_in.get(c, ()):
                if tty(i) == "IN":
                    ingredients[scd].add(i)
                    products[i].add(scd)
            for p in component_pin.get(c, ()):
                if tty(p) == "PIN":
                    products[p].add(scd)
    for scd, mins in rel["has_ingredients"].items():
        if tty(scd) == "SCD":
            for m in mins:
                if tty(m) == "MIN":
                    products[m].add(scd)
    # A branded drug's brand is a has_ingredient of it, and it is the trade name of a clinical
    # drug, whose ingredients it shares.
    for sbd, bs in component_in.items():
        if tty(sbd) != "SBD":
            continue
        for b in bs:
            if tty(b) == "BN":
                brands[sbd].add(b)
                products[b].add(sbd)
    for sbd, scds in rel["tradename_of"].items():
        if tty(sbd) == "SBD":
            for scd in scds:
                ingredients[sbd] |= ingredients.get(scd, set())
                brands[scd] |= brands.get(sbd, set())

    def joined(cuis: set[str], limit: int | None = None, budget: int = 1000) -> str:
        # Single-ingredient products before combinations, so "metformin" lists metformin
        # tablets before the dozens of pills it shares with something else.
        order = sorted(
            (c for c in cuis if name(c)),
            key=lambda c: (len(ingredients.get(c, ())), name(c).lower()),
        )
        found = list(dict.fromkeys(name(c) for c in order))
        # Whole names within the column's budget, with room kept for the count of the rest,
        # so a long list never ends mid-name or loses how many it left out.
        shown: list[str] = []
        used = 0
        for n in found[:limit]:
            if used + len(n) + 2 > budget - 20:
                break
            shown.append(n)
            used += len(n) + 2
        rest = len(found) - len(shown)
        return "; ".join(shown) + (f"; and {rest} more" if rest and shown else "")

    for cui, (kind, title) in names.items():
        seen = {title.lower()}
        other: list[str] = []
        for a in aliases.get(cui, ()):
            if a.lower() not in seen:
                seen.add(a.lower())
                other.append(a)
        yield (
            cui,
            kind,
            title[:500],
            "; ".join(other)[:1000],
            joined(ingredients.get(cui, set())),
            joined(brands.get(cui, set()), MAX_PRODUCTS),
            joined(products.get(cui, set()), MAX_PRODUCTS, budget=2000),
        )


def summary_text(html: str) -> str:
    """A topic's HTML summary as plain text: links keep their words, and the closing credit
    line ("NIH: National Institute of …") stays, since it names who wrote it."""
    text = _LINK.sub(r"\1", html_to_markdown(html)).replace("**", "").replace("*", "")
    return text.strip()[:MAX_SUMMARY]


def medlineplus_rows(stream: IO[bytes]) -> Iterator[tuple[object, ...]]:
    # ElementTree never fetches the file's DTD or any external entity, and the expat it
    # bundles refuses runaway entity expansion, so a hostile file cannot reach out or balloon.
    for _event, el in ElementTree.iterparse(stream, events=("end",)):
        if el.tag != "health-topic":
            continue
        if el.get("language") == "English" and el.get("id") and el.get("title"):
            also = [a.text.strip() for a in el.findall("also-called") if a.text]
            also += [s.text.strip() for s in el.findall("see-reference") if s.text]
            seen = {el.get("title", "").lower()}
            names: list[str] = []
            for a in also:
                if a.lower() not in seen:
                    seen.add(a.lower())
                    names.append(a)
            groups = [g.text.strip() for g in el.findall("group") if g.text]
            summary = el.findtext("full-summary") or el.get("meta-desc") or ""
            yield (
                el.get("id"),
                el.get("title", "")[:300],
                "; ".join(names)[:1000],
                summary_text(summary),
                "; ".join(groups)[:500],
                # Only MedlinePlus' own pages, should a link ever be shown as one.
                url if (url := el.get("url") or "").startswith("https://medlineplus.gov/") else "",
            )
        el.clear()


def run(kind: str, path: str, out: IO[str], progress: Callable[[int, int], None]) -> int:
    last = 0.0

    def tick(done: int, total: int) -> None:
        nonlocal last
        now = time.monotonic()
        if now - last >= _PROGRESS_EVERY_S:
            last = now
            progress(done, total)

    count = 0
    counted: _Counted | None = None
    with zipfile.ZipFile(path) as zf:
        if kind == "rxnorm":
            total = sum(
                m.file_size for m in zf.infolist() if m.filename.endswith(("CONSO.RRF", "REL.RRF"))
            )
            read = 0
            prior = 0

            def rrf_tick(done: int) -> None:
                nonlocal read, prior
                # Each file's count starts again from zero; the bar runs across both.
                if done < prior:
                    read += prior
                prior = done
                tick(read + done, total)

            rows: Iterator[tuple[object, ...]] = rxnorm_rows(zf, rrf_tick)
        elif kind == "medlineplus":
            member = next((m for m in zf.infolist() if m.filename.endswith(".xml")), None)
            if member is None:
                raise TooLarge("the download has no topics file")
            if member.file_size > MAX_XML_BYTES:
                raise TooLarge(f"the topics file unpacks past {MAX_XML_BYTES:,} bytes")
            total = member.file_size
            raw = zf.open(member)
            counted = _Counted(raw)
            rows = medlineplus_rows(io.BufferedReader(counted, 1 << 20))
        else:
            raise SystemExit(f"unknown kind {kind!r}")
        for row in rows:
            out.write(line(row))
            count += 1
            if count > MAX_ROWS:
                raise TooLarge(f"more than {MAX_ROWS:,} rows")
            if counted is not None and count % 200 == 0:
                tick(counted.count, total)
        progress(total, total)
    return count


def main(argv: list[str]) -> int:
    kind, path = argv[1], argv[2]
    out = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", newline="\n", write_through=False)

    def progress(done: int, total: int) -> None:
        sys.stderr.write(f"P {done} {total}\n")
        sys.stderr.flush()

    run(kind, path, out, progress)
    out.flush()
    out.detach()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
