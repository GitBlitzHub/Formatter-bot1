"""Локальный справочник UK outcode -> Royal Mail Post Town."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

_DATA_PATH = Path(__file__).resolve().parent / "data" / "uk_outcodes_posttown.json"
_COUNTIES_PATH = Path(__file__).resolve().parent / "data" / "uk_counties.json"

_FULL_PC_RE = re.compile(r"^([A-Z]{1,2}\d[A-Z\d]?|GIR)\s*(\d[A-Z]{2})$")
_OUTCODE_RE = re.compile(r"^([A-Z]{1,2}\d[A-Z\d]?|GIR)$")
_AREA_RE = re.compile(r"^(GIR|[A-Z]{1,2})")


@lru_cache(maxsize=1)
def _load_outcodes() -> dict[str, str | list[str]]:
    if not _DATA_PATH.exists():
        return {}
    return json.loads(_DATA_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _load_counties() -> dict[str, object]:
    if not _COUNTIES_PATH.exists():
        return {"counties": [], "aliases": {}}
    return json.loads(_COUNTIES_PATH.read_text(encoding="utf-8"))


def norm_place(s: str) -> str:
    """Нормализация названия города/locality/графства для сравнения."""
    s = (
        (s or "")
        .lower()
        .replace("’", "'")
        .replace("-", " ")
        .replace(".", " ")
        .replace(",", " ")
        .replace("&", " and ")
    )
    return re.sub(r"\s+", " ", s).strip()


@lru_cache(maxsize=1)
def _county_norm_set() -> frozenset[str]:
    data = _load_counties()
    items: set[str] = set()
    for c in data.get("counties", []):
        nc = norm_place(str(c))
        if nc:
            items.add(nc)
    for a in data.get("aliases") or {}:
        na = norm_place(str(a))
        if na:
            items.add(na)
    return frozenset(items)


@lru_cache(maxsize=1)
def get_all_counties() -> frozenset[str]:
    """Возвращает множество всех канонических графств/округов Великобритании."""
    return frozenset(str(c) for c in _load_counties().get("counties", []))


@lru_cache(maxsize=1)
def get_all_post_towns() -> frozenset[str]:
    """Возвращает множество всех канонических Post Town из справочника outcodes."""
    towns: set[str] = set()
    for val in _load_outcodes().values():
        if isinstance(val, str):
            if val:
                towns.add(val)
        elif isinstance(val, list):
            for item in val:
                if item:
                    towns.add(str(item))
    return frozenset(towns)


@lru_cache(maxsize=1)
def get_all_postcode_areas() -> frozenset[str]:
    """Возвращает множество всех postcode areas (E, EC, SW, GY, JE, IM, ...)."""
    areas: set[str] = set()
    for outcode in _load_outcodes():
        m = _AREA_RE.match(outcode.upper())
        if m:
            areas.add(m.group(1))
    return frozenset(areas)


def is_county(name: str, postcode: str = "") -> bool:
    """Проверяет, является ли строка графством/округом (с защитой одноимённых Post Town)."""
    n = norm_place(name)
    if not n:
        return False
    is_explicit = n.startswith(("county ", "co ", "london borough of "))
    if not (n in _county_norm_set() or n.startswith("london borough of ")):
        return False
    if not is_explicit and postcode:
        candidates = get_post_town_candidates(postcode)
        if any(norm_place(c) == n for c in candidates):
            return False
    return True


def extract_outcode(postcode: str) -> str:
    """Извлекает outward code (например 'NG9', 'SW1A', 'GIR') из посткода."""
    clean = re.sub(r"\s+", "", (postcode or "").upper())
    if not clean:
        return ""
    m = _FULL_PC_RE.match(clean)
    if m:
        return m.group(1)
    m = _OUTCODE_RE.match(clean)
    if m:
        return m.group(1)
    return ""


def get_post_town_candidates(postcode: str) -> list[str]:
    """Возвращает список канонических Post Town для outcode (пустой, если неизвестен)."""
    outcode = extract_outcode(postcode)
    if not outcode:
        return []
    val = _load_outcodes().get(outcode)
    if not val:
        return []
    return [val] if isinstance(val, str) else list(val)


def _match_candidate(hint: str, candidates: list[str]) -> str:
    nh = norm_place(hint)
    if not nh:
        return ""
    for c in candidates:
        if norm_place(c) == nh:
            return c
    return ""


def _title_fallback(s: str) -> str:
    out = []
    for w in (s or "").split():
        if re.fullmatch(r"[A-Za-z][A-Za-z'’\-\.]*", w) and (w.isupper() or w.islower()):
            w = re.sub(r"(^|['’\-])([a-z])", lambda m: m.group(1) + m.group(2).upper(), w.lower())
            w = re.sub(r"(['’])S(?=\.?$)", r"\1s", w)
        out.append(w)
    return " ".join(out)


def resolve_post_town(
    postcode: str,
    town_in: str = "",
    lr_town: str = "",
    pc_info: dict | None = None,
    osm_town: str = "",
) -> str:
    """Определяет официальный Royal Mail Post Town по outcode и подсказкам."""
    candidates = get_post_town_candidates(postcode)
    if len(candidates) == 1:
        return candidates[0]

    if len(candidates) > 1:
        pc_hints: list[str] = []
        if pc_info:
            for k in ("parish", "admin_district", "bua"):
                v = pc_info.get(k)
                if v:
                    pc_hints.append(str(v))
        for hint in (lr_town, town_in, *pc_hints, osm_town):
            hit = _match_candidate(hint, candidates)
            if hit:
                return hit
        return candidates[0]

    # Неизвестный outcode — fallback (исключаем графства)
    for hint in (lr_town, osm_town, town_in, (pc_info or {}).get("admin_district") or ""):
        h = (hint or "").strip()
        if h and not is_county(h, postcode):
            return _title_fallback(h)
    return ""
