"""Проверка и восстановление британского адреса, вывод в формате Royal Mail.

Источники (по убыванию надёжности; всё бесплатно, кроме п.1):
 1. Ideal Postcodes (если задан IDEAL_POSTCODES_API_KEY) — это данные PAF
    (официальная база Royal Mail): подтверждает КАЖДЫЙ дом и даёт точный
    формат (строки адреса + POST TOWN + посткод).
 2. Бесплатно: HM Land Registry (открытые данные: реальные адреса E&W),
    затем postcodes.io (посткод существует?) + OpenStreetMap
    (улица/номер дома рядом с посткодом). OSM неполон по номерам домов,
    поэтому «дом не найден в OSM» ≠ «дома нет» — такой результат помечается
    как «не удалось подтвердить», а не как «не существует».

Статусы:
  VERIFIED   — адрес подтверждён по PAF
  CONFIRMED  — посткод, улица и номер дома найдены в OSM
  STREET_OK  — посткод и улица реальны, номер дома подтвердить нечем
  NOT_FOUND  — такого адреса нет (посткод/улица не существуют и не восстановлены)
  NO_ADDRESS — адреса нет во вводе
"""
from __future__ import annotations

import asyncio
import difflib
import logging
import math
import os
import re
import time
from dataclasses import dataclass, field

import httpx

from posttowns import (
    extract_outcode,
    get_post_town_candidates,
    is_county,
    norm_place,
    resolve_post_town,
)

log = logging.getLogger("address")

IDEAL_KEY = os.getenv("IDEAL_POSTCODES_API_KEY", "").strip()
TOWN_UPPER = os.getenv("ADDRESS_TOWN_UPPERCASE", "0").strip() in {"1", "true", "yes"}
UA = "tg-formatter-bot/2.0 (address validation)"
_TIMEOUT = httpx.Timeout(15.0)

_POSTCODE_RE = re.compile(
    r"\b(GIR\s?0AA|[A-Z]{1,2}\d[A-Z\d]?\s?\d[A-Z]{2})\b", re.IGNORECASE
)
_POSTCODE_FUZZY_RE = re.compile(
    r"(?:^|[,\s])\b(GIR\s?[0OQ]AA|[A-Z]{1,2}\d[A-Z\d]?\s?[\dOIBSZLQ][A-Z]{2})\s*$",
    re.IGNORECASE,
)
_STRONG_STREET_WORDS = (
    "road|street|lane|avenue|drive|way|walk|close|crescent|grove|hill|row|mews|rise|parade|"
    "highway|alley|boulevard|rd|ave|av|ln|dr|cl|cres|gr|hwy|pde"
)
_WEAK_STREET_WORDS = "view|court|gardens|park|place|square|terrace|green|ct|gdns|pl|sq|ter|tce|pk"
_STREET_WORDS = f"{_STRONG_STREET_WORDS}|{_WEAK_STREET_WORDS}"
_BUILDING_WORDS = (
    "flat|apartment|apt|unit|suite|room|house|cottage|cottages|farm|lodge|manor|hall|"
    "villa|villas|grange|barn|mill|tower|mansions|apartments|chambers|building|buildings|"
    "bungalow|rectory|vicarage"
)
_HOUSE_NUM_RE = r"\d+[A-Za-z]?(?:\s*[-–/]\s*\d+[A-Za-z]?)?"
_STREET_MODIFIER_WORDS = {"north", "south", "east", "west", "central", "upper", "lower", "new", "old"}
_MODIFIERS_ALT = "|".join(sorted(_STREET_MODIFIER_WORDS))
_ST_SUFFIX_RE = re.compile(
    rf"(?<=\S)\s+\bst\.?(?=$|[\s,]+(?:{_MODIFIERS_ALT})\b)",
    re.IGNORECASE,
)
_FLAT_PREFIX_RE = re.compile(r"^(?:flat|apartment|apt|unit|suite|room)\b", re.IGNORECASE)
_ORDINAL_RE = re.compile(r"^\d+(?:st|nd|rd|th)\b", re.IGNORECASE)
_COUNTRY_TAIL = re.compile(
    r"[\s,]*\b(united kingdom|uk|u\.k\.|great britain|gb|england|scotland|wales|northern ireland)\b\.?[\s,]*$",
    re.IGNORECASE,
)
_UK_COUNTRIES = frozenset({
    "united kingdom", "uk", "u k", "great britain", "gb", "g b",
    "england", "scotland", "wales", "northern ireland",
})


@dataclass
class AddressResult:
    status: str                 # VERIFIED | CONFIRMED | STREET_OK | NOT_FOUND | NO_ADDRESS
    formatted: str = ""
    notes: list[str] = field(default_factory=list)


# ------------------------------------------------------------ утилиты ----

def format_postcode(pc: str) -> str:
    pc = re.sub(r"\s+", "", pc or "").upper()
    return f"{pc[:-3]} {pc[-3:]}" if len(pc) >= 5 else pc


def _title(s: str) -> str:
    out = []
    for w in (s or "").split():
        if re.fullmatch(r"[A-Za-z][A-Za-z'’\-\.]*", w) and (w.isupper() or w.islower()):
            w = re.sub(r"(^|['’\-])([a-z])", lambda m: m.group(1) + m.group(2).upper(), w.lower())
            w = re.sub(r"(['’])S(?=\.?$)", r"\1s", w)
            if w.lower().startswith("mc") and len(w) > 2:
                w = "Mc" + w[2:].capitalize()
        out.append(w)
    return " ".join(out)


def _sim(a: str, b: str) -> float:
    a = re.sub(r"[^a-z0-9 ]", "", a.lower()).strip()
    b = re.sub(r"[^a-z0-9 ]", "", b.lower()).strip()
    return difflib.SequenceMatcher(None, a, b).ratio()


_ABBR = {
    "rd": "road", "st": "street", "ave": "avenue", "av": "avenue", "ln": "lane",
    "dr": "drive", "ct": "court", "cl": "close", "gdns": "gardens", "pl": "place",
    "cres": "crescent", "sq": "square", "ter": "terrace", "tce": "terrace",
    "gr": "grove", "pk": "park", "hwy": "highway", "pde": "parade",
}


def _is_uk_country(s: str) -> bool:
    return norm_place(s) in _UK_COUNTRIES


def _is_county_or_country(s: str, pc: str = "") -> bool:
    return _is_uk_country(s) or (bool(pc) and is_county(s, pc))


def _canon_saint(s: str) -> str:
    return re.sub(r"\bSt\.?(?=\s+[A-Za-z])", "St.", s or "")


def _clean_locality(s: str) -> str:
    s = re.sub(r"\s*\([^)]*\)", "", s or "")
    s = _clean_part(s)
    return _canon_saint(s) if s else ""


def _expand(street: str) -> str:
    words = street.split()
    out = []
    for i, w in enumerate(words):
        clean = w.rstrip(".").lower()
        if clean == "st":
            is_last = i == len(words) - 1
            next_mod = (
                i + 1 < len(words)
                and words[i + 1].rstrip(".,").lower() in _STREET_MODIFIER_WORDS
            )
            if i > 0 and (is_last or next_mod):
                out.append("street")
            else:
                out.append(w)
        elif clean in _ABBR:
            out.append(_ABBR[clean])
        else:
            out.append(w)
    return " ".join(out)


def _ssim(a: str, b: str) -> float:
    """Сходство названий улиц: общий тип (Road/Street) не должен завышать оценку."""
    wa, wb = _expand(a).lower().split(), _expand(b).lower().split()
    if len(wa) > 1 and len(wb) > 1 and wa[-1] == wb[-1]:
        wa, wb = wa[:-1], wb[:-1]
    return _sim(" ".join(wa), " ".join(wb))


def _haversine(lat1, lon1, lat2, lon2) -> float:
    r = 6371000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _clean_part(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip(" ,")).strip()


def _norm_house_num(s: str) -> str:
    return re.sub(r"\s+", "", (s or "").strip().upper()).replace("–", "-")


def _clean_house_num_display(s: str) -> str:
    return re.sub(r"\s+", "", (s or "").strip()).replace("–", "-")


def _append_flat(flat: str, prefix: str) -> str:
    p = _clean_part(prefix)
    if not p:
        return _clean_part(flat)
    f = _clean_part(flat)
    if not f:
        return p
    nf, np = norm_place(f), norm_place(p)
    if nf == np or np in [norm_place(x) for x in f.split(",")]:
        return f
    if nf in [norm_place(x) for x in p.split(",")]:
        return p
    return f"{f}, {p}"


def _extract_street_subphrase(street_in: str, candidates) -> tuple[str, str, str] | None:
    """Ищет реальную улицу-кандидат как смежную подстроку слов внутри street_in."""
    w_in = _expand(street_in).split()
    if not w_in:
        return None
    best_match: tuple[int, float, str, str, str] | None = None
    for cand in candidates:
        cand_clean = _clean_part(cand)
        if not cand_clean:
            continue
        w_cand = _expand(cand_clean).split()
        k = len(w_cand)
        if k == 0 or k > len(w_in):
            continue
        if k == 1 and len(w_in) > 1 and norm_place(street_in) != norm_place(cand_clean):
            continue
        for i in range(len(w_in) - k + 1):
            sub = " ".join(w_in[i : i + k])
            score = _ssim(sub, cand_clean)
            if score >= 0.88:
                prefix = " ".join(w_in[:i])
                suffix = " ".join(w_in[i + k :])
                key = (k, score)
                if best_match is None or key > (best_match[0], best_match[1]):
                    best_match = (k, score, prefix, cand, suffix)
    if best_match is None:
        return None
    return best_match[2], best_match[3], best_match[4]


def _join(flat: str, number: str, street: str, town: str, pc: str, locality: str = "") -> str:
    flat = _clean_part(flat)
    number = _clean_part(number)
    street = _clean_part(street)
    locality = _clean_part(locality)
    town = _clean_part(town)
    pc = _clean_part(pc)

    if locality and town and norm_place(locality) == norm_place(town):
        locality = ""
    if locality and _is_county_or_country(locality, pc):
        locality = ""
    if locality and street:
        ns, nl = norm_place(street), norm_place(locality)
        if ns == nl or ns.endswith(" " + nl):
            locality = ""

    town_upper = TOWN_UPPER or os.getenv("ADDRESS_TOWN_UPPERCASE", "0").strip().lower() in {"1", "true", "yes"}
    town_fmt = town.upper() if town_upper else town
    line1 = " ".join(x for x in (number, street) if x)
    parts = [p for p in (flat, line1, locality, town_fmt, pc) if p]
    return ", ".join(parts)


def _is_redundant_admin_district(name: str, pc_info: dict | None) -> bool:
    if not name or not pc_info:
        return False
    admin_dist = pc_info.get("admin_district") or ""
    if not admin_dist:
        return False
    np_name = norm_place(name)
    parish = pc_info.get("parish") or ""
    bua = pc_info.get("bua") or ""
    return (
        np_name == norm_place(admin_dist)
        and np_name not in {norm_place(parish), norm_place(bua)}
    )


def _is_unparished(pc_info: dict | None) -> bool:
    if not pc_info:
        return True
    parish = (pc_info.get("parish") or "").strip().lower()
    return not parish or "unparished area" in parish


def _resolve_locality_and_town(
    pc: str,
    town_in: str,
    locality_in: str,
    lr_town: str = "",
    lr_locality: str = "",
    pc_info: dict | None = None,
    osm_town: str = "",
    lr_matched: bool = False,
) -> tuple[str, str]:
    locality_in = _clean_locality(locality_in)
    lr_locality = _clean_locality(lr_locality)
    if town_in and _is_county_or_country(town_in, pc):
        town_in = ""
    if locality_in and _is_county_or_country(locality_in, pc):
        locality_in = ""
    if lr_locality and _is_county_or_country(lr_locality, pc):
        lr_locality = ""
    if osm_town and _is_county_or_country(osm_town, pc):
        osm_town = ""

    post_town = resolve_post_town(
        pc, town_in=town_in, lr_town=lr_town, pc_info=pc_info, osm_town=osm_town,
    )
    if post_town:
        post_town = _canon_saint(post_town)
    if lr_locality and post_town and norm_place(lr_locality) == norm_place(post_town):
        lr_locality = ""
    loc = _clean_locality(locality_in)
    if not loc and town_in and norm_place(town_in) != norm_place(post_town):
        np_town_in = norm_place(town_in)
        np_post_town = norm_place(post_town)
        w_in = _clean_part(town_in).split()
        w_pt = _clean_part(post_town).split()
        if (
            np_post_town
            and np_town_in.endswith(" " + np_post_town)
            and len(w_in) > len(w_pt)
            and norm_place(" ".join(w_in[-len(w_pt):])) == np_post_town
        ):
            prefix = _clean_locality(" ".join(w_in[:-len(w_pt)]))
            if prefix and not _is_county_or_country(prefix, pc):
                loc = prefix
        if not loc and not _is_redundant_admin_district(town_in, pc_info):
            loc = _clean_locality(town_in)
    if (lr_matched or not loc) and lr_locality and norm_place(lr_locality) != norm_place(post_town):
        loc = _clean_locality(_title(lr_locality))
    if (post_town and norm_place(post_town) == "london") or (
        loc and _is_redundant_admin_district(loc, pc_info)
    ):
        loc = ""
    if loc and post_town and norm_place(loc) == norm_place(post_town):
        loc = ""
    if loc and _is_county_or_country(loc, pc):
        loc = ""
    if lr_matched and not lr_locality and loc:
        parish = (pc_info or {}).get("parish") or ""
        if not (
            not _is_unparished(pc_info)
            and norm_place(parish) != norm_place(post_town)
            and norm_place(loc) == norm_place(parish)
        ):
            loc = ""
    elif (
        not lr_matched
        and pc_info
        and post_town
        and norm_place(post_town) != "london"
        and _is_unparished(pc_info)
    ):
        bua_clean = _clean_locality(pc_info.get("bua") or "")
        ward_clean = _clean_locality(pc_info.get("admin_ward") or "")
        if (
            loc
            and ward_clean
            and norm_place(loc) == norm_place(ward_clean)
            and bua_clean
            and norm_place(bua_clean) == norm_place(post_town)
        ):
            loc = ""
        elif (
            bua_clean
            and norm_place(bua_clean) != norm_place(post_town)
            and norm_place(bua_clean) != norm_place(pc_info.get("admin_district") or "")
            and not _is_county_or_country(bua_clean, pc)
        ):
            loc_words = set(norm_place(loc).split()) if loc else set()
            ward_words = set(norm_place(ward_clean).split()) if ward_clean else set()
            if not loc or (
                ward_words
                and loc_words
                and loc_words.issubset(ward_words)
                and norm_place(loc) != norm_place(bua_clean)
            ):
                loc = bua_clean
    return loc, post_town


# -------------------------------------------------------------- HTTP ----

_nom_lock = asyncio.Lock()
_nom_last = 0.0


async def _get(client: httpx.AsyncClient, url: str, **kw):
    for attempt in range(3):
        try:
            r = await client.get(url, **kw)
            if r.status_code in (429, 502, 503, 504):
                await asyncio.sleep(1.5 * (attempt + 1))
                continue
            return r
        except (httpx.TimeoutException, httpx.TransportError) as e:
            log.warning("HTTP %s: %s", url, e)
            await asyncio.sleep(1 + attempt)
    return None


async def _nominatim(client, params: dict) -> list[dict]:
    """Nominatim: не чаще 1 запроса/сек (правило сервиса)."""
    global _nom_last
    async with _nom_lock:
        wait = 1.1 - (time.monotonic() - _nom_last)
        if wait > 0:
            await asyncio.sleep(wait)
        r = await _get(
            client, "https://nominatim.openstreetmap.org/search",
            params={"countrycodes": "gb", **params, "format": "jsonv2",
                    "addressdetails": 1, "limit": 10},
        )
        _nom_last = time.monotonic()
    if r is not None and r.status_code == 200:
        return r.json()
    return []


async def _overpass(client, query: str) -> list[dict]:
    for url in ("https://overpass-api.de/api/interpreter",
                "https://overpass.kumi.systems/api/interpreter"):
        r = await _get(client, url, params={"data": query})
        if r is not None and r.status_code == 200:
            try:
                return r.json().get("elements", [])
            except ValueError:
                continue
    return []


async def lookup_postcode(client, pc: str) -> dict | None:
    r = await _get(client, f"https://api.postcodes.io/postcodes/{pc.replace(' ', '')}")
    if r is not None and r.status_code == 200:
        return r.json().get("result")
    return None


async def _terminated(client, pc: str) -> bool:
    r = await _get(client, f"https://api.postcodes.io/terminated_postcodes/{pc.replace(' ', '')}")
    return r is not None and r.status_code == 200


# ----------------------------------------------- 1. PAF (Ideal Postcodes) ----

def _extract_unit_nums(s: str) -> set[str]:
    return set(re.findall(r"\b\d+[A-Za-z]?\b", (s or "").upper()))


def _flat_component_score(flat: str, saon: str, building_name: str = "") -> float:
    flat_parts = [_clean_part(x) for x in (flat or "").split(",") if _clean_part(x)]
    if not flat_parts:
        return 0.0

    def _comp_score(comp: str) -> float:
        comp = _clean_part(comp)
        if not comp:
            return 0.0
        nums_c = _extract_unit_nums(comp)
        best = 0.0
        for p in flat_parts:
            sc = _sim(p, comp)
            nums_p = _extract_unit_nums(p)
            if nums_p and nums_c and nums_p != nums_c:
                sc = min(sc, 0.3)
            best = max(best, sc)
        return best

    s_saon = _comp_score(saon)
    s_bldg = _comp_score(building_name)
    if saon and building_name:
        return 0.7 * s_saon + 0.3 * s_bldg
    return s_saon if saon else s_bldg


def _split_compound_paon(paon: str) -> tuple[str, str]:
    p = _clean_part(paon)
    if not p:
        return "", ""
    if "," in p:
        parts = [_clean_part(x) for x in p.split(",") if _clean_part(x)]
        nums = [x for x in parts if _NUM_ONLY_RE.fullmatch(x)]
        names = [x for x in parts if not _NUM_ONLY_RE.fullmatch(x)]
        if nums:
            return ", ".join(names), nums[0]
        return p, ""
    if _NUM_ONLY_RE.fullmatch(p):
        return "", p
    return p, ""


async def _paf_lookup(client, pc: str, flat: str, number: str, street: str):
    """Возвращает (строка_адреса | None, [заметки]) или None если сервис недоступен."""
    r = await _get(client, f"https://api.ideal-postcodes.co.uk/v1/postcodes/{pc.replace(' ', '')}",
                   params={"api_key": IDEAL_KEY})
    if r is None or r.status_code not in (200, 404):
        return None
    if r.status_code == 404:
        return "", ["Посткод не найден в PAF"]
    rows = r.json().get("result", [])
    if not rows:
        return "", ["Посткод не найден в PAF"]

    num = _norm_house_num(number)
    best, best_s = None, 0.0
    for a in rows:
        s = 0.0
        a_num = _norm_house_num(a.get("building_number") or "")
        a_name = (a.get("building_name") or "")
        a_sub = (a.get("sub_building_name") or "")
        a_thor = a.get("thoroughfare") or a.get("dependant_thoroughfare") or ""
        if num:
            if a_num == num:
                s += 2
            elif num in (a_name or "").upper().split():
                s += 1.5
        if street:
            s += _sim(_expand(street), a_thor)
        if flat and (a_sub or a_name):
            s += 1.5 * _flat_component_score(flat, a_sub, a_name)
        if s > best_s:
            best, best_s = a, s
    if not best:
        return "", ["В PAF нет такого дома по этому посткоду"]

    ok_num = (not num) or (_norm_house_num(best.get("building_number", "")) == num
                           or num in (best.get("building_name") or "").upper().split())
    ok_street = (not street) or _ssim(street, best.get("thoroughfare") or "") >= 0.8
    if not (ok_num and ok_street):
        return "", [f"В PAF по посткоду {pc} нет дома «{number} {street}»".replace("  ", " ")]

    lines = [best.get(k) for k in ("line_1", "line_2", "line_3") if best.get(k)]
    town = best.get("post_town", "")
    town = town.upper() if TOWN_UPPER else _title(town)
    return ", ".join(lines + [town, best["postcode"]]), []


# ------------------- 2a. бесплатно: HM Land Registry (открытые данные) ----
# Реальные адреса всех проданных с 1995 г. объектов Англии и Уэльса
# (paon = номер/название дома, saon = квартира, улица, город, посткод).
# Это НЕ PAF, но покрывает большинство жилых адресов. Шотландия/С.Ирландия
# и ни разу не продававшиеся объекты отсутствуют — отсутствие не доказывает «нет дома».

_LR_URL = "https://landregistry.data.gov.uk/landregistry/query"
_LR_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
_LR_CACHE: dict[str, list[dict]] = {}
_LR_DOWN_UNTIL = 0.0
_LR_COOLDOWN_SEC = 20.0
_LR_CONSECUTIVE_FAILS = 0
_LR_FAIL_THRESHOLD = 3


def _sq(v: str) -> str:
    return v.replace("\\", "").replace('"', "")


async def _lr_query(client, where: str, key: str) -> list[dict]:
    global _LR_DOWN_UNTIL, _LR_CONSECUTIVE_FAILS
    if key in _LR_CACHE:
        return _LR_CACHE[key]
    if time.monotonic() < _LR_DOWN_UNTIL:
        return []
    q = ("PREFIX lrcommon: <http://landregistry.data.gov.uk/def/common/>\n"
         "SELECT DISTINCT ?paon ?saon ?street ?town ?locality ?pc WHERE {\n" + where +
         "\n OPTIONAL{?a lrcommon:paon ?paon} OPTIONAL{?a lrcommon:saon ?saon}"
         "\n OPTIONAL{?a lrcommon:street ?street} OPTIONAL{?a lrcommon:town ?town}"
         "\n OPTIONAL{?a lrcommon:locality ?locality}"
         "\n ?a lrcommon:postcode ?pc } LIMIT 400")
    r = None
    for attempt in range(2):
        try:
            r = await client.get(
                _LR_URL,
                params={"query": q},
                headers={"Accept": "application/sparql-results+json"},
                timeout=_LR_TIMEOUT,
            )
            if r is not None and r.status_code == 200:
                _LR_CONSECUTIVE_FAILS = 0
                rows: list[dict] = []
                try:
                    for b in r.json()["results"]["bindings"]:
                        rows.append({k: b[k]["value"] for k in b})
                except (ValueError, KeyError):
                    rows = []
                _LR_CACHE[key] = rows
                return rows
            if r is not None and r.status_code not in (429, 502, 503, 504) and r.status_code < 500:
                return []
        except (httpx.TimeoutException, httpx.TransportError) as e:
            log.warning("HTTP %s: %s", _LR_URL, e)
        if attempt == 0:
            await asyncio.sleep(0.5)
    _LR_CONSECUTIVE_FAILS += 1
    if _LR_CONSECUTIVE_FAILS >= _LR_FAIL_THRESHOLD:
        _LR_DOWN_UNTIL = time.monotonic() + _LR_COOLDOWN_SEC
    return []


async def _lr_by_postcode(client, pc: str) -> list[dict]:
    return await _lr_query(client, f'?a lrcommon:postcode "{_sq(pc)}" .', "pc:" + pc)


async def _lr_by_street(client, street: str, town: str, number: str) -> list[dict]:
    w = f'?a lrcommon:street "{_sq(street.upper())}" . '
    if town:
        w += f'?a lrcommon:town "{_sq(town.upper())}" . '
    if number:
        w += f'?a lrcommon:paon "{_sq(number.upper())}" . '
    return await _lr_query(client, w, f"st:{street}|{town}|{number}")


def _lr_match(rows: list[dict], flat: str, number: str, street: str):
    """-> (street_name | None, row_with_house | None, other_numbers[])"""
    streets = {r["street"] for r in rows if "street" in r}
    best = max(streets, key=lambda x: _ssim(_expand(street), x), default=None) if street else None
    if street and (not best or _ssim(_expand(street), best) < 0.8):
        return None, None, []
    n = _norm_house_num(number)
    if street:
        same = [r for r in rows if r.get("street") == best]
    else:
        same = [r for r in rows if not r.get("street")] or list(rows)
    hit = None
    best_score = -1.0
    if n:
        for r in same:
            paon = r.get("paon", "")
            _, p_num = _split_compound_paon(paon)
            if _norm_house_num(paon) == n or (p_num and _norm_house_num(p_num) == n):
                saon = r.get("saon", "")
                if flat and saon:
                    sc = _flat_component_score(flat, saon)
                    if sc < 0.6:
                        continue
                else:
                    sc = 0.5 if not saon else 0.1
                if sc > best_score:
                    best_score = sc
                    hit = r
    elif flat:
        flat_parts = {norm_place(x) for x in flat.split(",") if x.strip()}
        for r in same:
            paon = r.get("paon", "")
            p_name, _ = _split_compound_paon(paon)
            if (paon and norm_place(paon) in flat_parts) or (
                p_name and norm_place(p_name) in flat_parts
            ):
                saon = r.get("saon", "")
                if saon:
                    sc = _flat_component_score(flat, saon)
                    if sc < 0.6:
                        continue
                else:
                    sc = 0.5
                if sc > best_score:
                    best_score = sc
                    hit = r
    others = sorted({r.get("paon", "") for r in same if r.get("paon")})[:12]
    return best, hit, others


async def _lr_verify(client, pc, flat, number, street, town_in, notes, locality_in="", pc_info=None):
    rows = await _lr_by_postcode(client, pc)
    if not rows or (not street and not flat):
        return None
    best, hit, others = _lr_match(rows, flat, number, street)
    if street and best is None:
        streets = {r["street"] for r in rows if "street" in r}
        sub = _extract_street_subphrase(street, streets)
        if sub is None:
            return None
        prefix, matched_street, suffix = sub
        if prefix:
            flat = _append_flat(flat, _title(prefix))
        if suffix and not locality_in and not _is_county_or_country(suffix, pc) and not (
            town_in and norm_place(suffix) == norm_place(town_in)
        ):
            locality_in = _title(suffix)
        best, hit, others = _lr_match(rows, flat, number, matched_street)
        if best is None:
            best = matched_street
    if hit and not number:
        _, p_num = _split_compound_paon(hit.get("paon", ""))
        if p_num:
            number = _clean_house_num_display(p_num)
            notes.append(f"Номер дома {number} восстановлен из реестра HM Land Registry")
    lr_town = _title(
        next((r.get("town", "") for r in rows if (not best or r.get("street") == best) and r.get("town")), "")
    )
    lr_town_norm = norm_place(lr_town)
    if hit and hit.get("locality") and (not lr_town_norm or norm_place(hit["locality"]) != lr_town_norm):
        raw_lr_loc = hit["locality"]
    else:
        raw_lr_loc = next(
            (
                r.get("locality", "")
                for r in rows
                if (not best or r.get("street") == best)
                and r.get("locality")
                and (not lr_town_norm or norm_place(r.get("locality", "")) != lr_town_norm)
            ),
            "",
        )
    lr_locality = _title(raw_lr_loc)
    loc, town = _resolve_locality_and_town(
        pc,
        town_in,
        locality_in,
        lr_town=lr_town,
        lr_locality=lr_locality,
        pc_info=pc_info,
        lr_matched=True,
    )
    name = _title(best) if best else ""
    if name and _expand(street).lower() != name.lower():
        notes.append(f"Улица исправлена: «{street}» → «{name}»")
    if hit:
        notes.append("Дом найден в открытом реестре HM Land Registry")
        return AddressResult("CONFIRMED", _join(flat, number, name, town, pc, locality=loc), notes)
    if not name:
        return None
    if not number:
        return AddressResult("STREET_OK", _join(flat, "", name, town, pc, locality=loc), notes)
    # дом с таким номером на этой улице под ЭТИМ посткодом не найден:
    # 1) допроверка дома через OSM в точке pc (если есть координаты)
    lat = (pc_info or {}).get("latitude")
    lon = (pc_info or {}).get("longitude")
    if lat is not None and lon is not None:
        found_osm, house_osm, house_pc, _ = await _osm_check(client, lat, lon, number, name, pc, town)
        if found_osm and house_osm:
            if house_pc and format_postcode(house_pc) != pc:
                notes.append(f"В OSM этот дом числится под посткодом {format_postcode(house_pc)}")
            notes.append("Улица подтверждена в HM Land Registry, дом найден в OSM")
            return AddressResult("CONFIRMED", _join(flat, number, name, town, pc, locality=loc), notes)

    # 2) проверяем близкие альтернативные посткоды только для подсказки в notes (pc не меняем)
    alt = await _lr_by_street(client, best or "", town_in or town, number)
    unique_alt: list[str] = []
    for r in alt:
        raw_npc = r.get("pc")
        if not raw_npc:
            continue
        npc = format_postcode(raw_npc)
        if npc != pc and npc not in unique_alt:
            unique_alt.append(npc)

    pc_outcode = extract_outcode(pc)
    nearby_hint = ""
    foreign_checked = 0
    for npc in unique_alt:
        if pc_outcode and extract_outcode(npc) == pc_outcode:
            nearby_hint = npc
            break
        if lat is not None and lon is not None and foreign_checked < 3:
            foreign_checked += 1
            alt_info = await lookup_postcode(client, npc)
            if (
                alt_info
                and alt_info.get("latitude") is not None
                and alt_info.get("longitude") is not None
                and _haversine(lat, lon, alt_info["latitude"], alt_info["longitude"]) <= 500
            ):
                nearby_hint = npc
                break

    notes.append(f"Посткод и улица реальны, но дома {number} в реестре нет "
                 f"(на этой улице под {pc} есть: {', '.join(others)}). Возможна ошибка в номере "
                 "либо дом не продавался с 1995 г.")
    if nearby_hint:
        notes.append(f"В реестре дом {number} на {name} также найден под близким посткодом {nearby_hint}")
    return AddressResult("STREET_OK", _join(flat, number, name, town, pc, locality=loc), notes)


# ------------------------------------------ 2b. бесплатно: OSM + postcodes.io ----

def _near(r: dict, lat: float, lon: float, meters: float) -> bool:
    try:
        return _haversine(lat, lon, float(r["lat"]), float(r["lon"])) <= meters
    except (KeyError, ValueError):
        return False


_OVERPASS = (
    "https://overpass.openstreetmap.fr/api/interpreter",
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)


async def _nearby_roads(client, lat: float, lon: float) -> set[str]:
    """Названия улиц вокруг точки через Nominatim reverse (сетка 3x3, ~350 м)."""
    global _nom_last
    out: set[str] = set()
    dlat, dlon = 0.0032, 0.0055
    for i, j in [(0, 0), (1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, -1), (1, -1), (-1, 1)]:
        async with _nom_lock:
            wait = 1.1 - (time.monotonic() - _nom_last)
            if wait > 0:
                await asyncio.sleep(wait)
            r = await _get(client, "https://nominatim.openstreetmap.org/reverse",
                           params={"lat": lat + i * dlat, "lon": lon + j * dlon, "zoom": 17,
                                   "format": "jsonv2", "addressdetails": 1})
            _nom_last = time.monotonic()
        if r is not None and r.status_code == 200:
            road = r.json().get("address", {}).get("road")
            if road:
                out.add(road)
    return out


async def _osm_check(client, lat: float, lon: float, number: str, street: str, pc: str, town: str):
    """-> (имя_улицы | None, дом_найден, посткод_дома, город_дома)

    1) Nominatim по «номер улица, посткод» — подтверждает дом.
    2) Nominatim по улице в рамке вокруг посткода — подтверждает улицу.
    3) Overpass (если доступен, короткий таймаут) — список улиц рядом для
       исправления опечатки в названии.
    """
    want = _expand(street)
    n = _norm_house_num(number)

    # 1. дом
    if n:
        for r in await _nominatim(client, {"q": f"{number} {street}, {pc}"}):
            a = r.get("address", {})
            if (_norm_house_num(a.get("house_number", "")) == n
                    and _ssim(want, a.get("road", "")) >= 0.85
                    and _near(r, lat, lon, 2500)):
                return (a.get("road"), True, a.get("postcode", ""),
                        a.get("town") or a.get("city") or a.get("village") or "")

    # 2. улица в рамке ±~3 км
    dx = 0.045
    vb = f"{lon - dx},{lat + dx / 1.7},{lon + dx},{lat - dx / 1.7}"
    for q in (f"{street}", f"{street}, {town}" if town else ""):
        if not q:
            continue
        for r in await _nominatim(client, {"q": q, "viewbox": vb, "bounded": 1}):
            a = r.get("address", {})
            road = a.get("road") or r.get("name", "")
            if road and _ssim(want, road) >= 0.9 and _near(r, lat, lon, 3500):
                return road, False, "", a.get("town") or a.get("city") or a.get("village") or ""

    # 3. Overpass: улицы и дома рядом (опечатка в названии, неполный Nominatim)
    qy = (f'[out:json][timeout:12];(way["highway"]["name"](around:1000,{lat},{lon});'
          f'nwr["addr:housenumber"]["addr:street"](around:1000,{lat},{lon}););out tags 600;')
    tags = []
    for url in _OVERPASS:
        try:
            r = await asyncio.wait_for(_get(client, url, params={"data": qy}), 7)
        except TimeoutError:
            continue
        if r is not None and r.status_code == 200:
            try:
                tags = [e.get("tags", {}) for e in r.json().get("elements", [])]
                break
            except ValueError:
                continue
    names = {t["name"] for t in tags if "name" in t and "addr:housenumber" not in t}
    names |= {t["addr:street"] for t in tags if "addr:street" in t}
    if not names:                       # Overpass недоступен — нащупываем улицы через reverse
        names = await _nearby_roads(client, lat, lon)
    best = max(names, key=lambda x: _ssim(want, x), default=None)
    matched = best if (best and _ssim(want, best) >= 0.8) else None
    if matched is None:
        sub = _extract_street_subphrase(want, names)
        if sub is not None:
            matched = sub[1]
    if matched:
        house = pc_h = town_h = ""
        for t in tags:
            if (n and _norm_house_num(t.get("addr:housenumber", "")) == n
                    and t.get("addr:street") == matched):
                house = True
                pc_h = t.get("addr:postcode", "")
                town_h = t.get("addr:city", "")
                break
        return matched, bool(house), pc_h, town_h
    return None, False, "", ""


async def _osm_text_check(client, number: str, street: str, pc: str, town: str):
    """Текстовый поиск в Nominatim без координат (для Crown Dependencies: GY/JE/IM)."""
    pc_up = pc.upper()
    if pc_up.startswith("GY"):
        countrycodes = "gg,gb"
    elif pc_up.startswith("JE"):
        countrycodes = "je,gb"
    elif pc_up.startswith("IM"):
        countrycodes = "im,gb"
    else:
        countrycodes = "gb,gg,je,im"

    want = _expand(street)
    n = _norm_house_num(number)

    if n:
        queries = [f"{number} {street}, {pc}"]
        if town:
            queries.append(f"{number} {street}, {town}")
        for q in queries:
            res = await _nominatim(client, {"q": q, "countrycodes": countrycodes})
            for r in res:
                a = r.get("address", {})
                road = a.get("road") or r.get("name", "")
                if (
                    _norm_house_num(a.get("house_number", "")) == n
                    and road
                    and _ssim(want, road) >= 0.85
                ):
                    return (
                        road,
                        True,
                        a.get("postcode", ""),
                        a.get("town") or a.get("city") or a.get("village") or "",
                    )
            if res:
                break

    q_street = f"{street}, {town or pc}"
    for r in await _nominatim(client, {"q": q_street, "countrycodes": countrycodes}):
        a = r.get("address", {})
        road = a.get("road") or r.get("name", "")
        if road and _ssim(want, road) >= 0.85:
            return (
                road,
                False,
                "",
                a.get("town") or a.get("city") or a.get("village") or "",
            )
    return None, False, "", ""


async def _free_lookup(client, pc: str, pc_info: dict | None, flat, number, street, town_in, notes, locality_in=""):
    """Свободная проверка. Возвращает AddressResult."""
    lat = lon = None
    if pc_info:
        lat, lon = pc_info.get("latitude"), pc_info.get("longitude")

    # город: сначала проверяем локальный справочник outcode -> Post Town
    nom_town = ""
    if not resolve_post_town(pc, town_in=town_in, pc_info=pc_info) and lat is not None:
        res = await _nominatim(client, {"q": pc})
        for r in res:
            a = r.get("address", {})
            if a.get("postcode", "").replace(" ", "").upper().startswith(pc.replace(" ", "")[:-1].upper()):
                nom_town = a.get("town") or a.get("city") or a.get("village") or a.get("hamlet") or ""
                if nom_town:
                    break

    if not street:
        # улицы нет — подтвердить нечего, кроме посткода
        notes.append("Улица не указана — проверен только посткод")
        loc, town = _resolve_locality_and_town(pc, town_in, locality_in, pc_info=pc_info, osm_town=nom_town)
        out = _join(flat, number, "", town, pc, locality=loc)
        return AddressResult("STREET_OK", out, notes)

    if lat is None or lon is None:
        if pc_info is None:
            return AddressResult("NOT_FOUND", "", notes + ["Нет координат посткода для проверки улицы"])
        loc, town = _resolve_locality_and_town(pc, town_in, locality_in, pc_info=pc_info)
        found, house, house_pc, house_town = await _osm_text_check(client, number, street, pc, town)
        if not found:
            notes.append(
                "Координаты посткода недоступны (Crown Dependencies) — "
                "посткод и Post Town подтверждены, улицу не удалось проверить по карте"
            )
            return AddressResult("STREET_OK", _join(flat, number, street, town, pc, locality=loc), notes)
    else:
        found, house, house_pc, house_town = await _osm_check(client, lat, lon, number, street, pc, town_in)
        if not found:
            return AddressResult(
                "NOT_FOUND", "",
                notes + [(f"Улица «{street}» не найдена рядом с посткодом {pc}. "
                          "Либо ошибка в улице/посткоде, либо такого адреса нет.")])

    if _ssim(street, found) < 0.8:
        sub = _extract_street_subphrase(street, [found])
        if sub is not None:
            prefix, _, suffix = sub
            if prefix:
                flat = _append_flat(flat, _title(prefix))
            if suffix and not locality_in and not _is_county_or_country(suffix, pc) and not (
                town_in and norm_place(suffix) == norm_place(town_in)
            ):
                locality_in = _title(suffix)

    if _ssim(street, found) < 0.97 or _expand(street).lower() != found.lower():
        notes.append(f"Улица исправлена: «{street}» → «{found}»")
    loc, town = _resolve_locality_and_town(
        pc, town_in, locality_in, pc_info=pc_info, osm_town=house_town or nom_town,
    )
    if house:
        if house_pc and format_postcode(house_pc) != pc:
            notes.append(f"В OSM этот дом числится под посткодом {format_postcode(house_pc)}")
        out = _join(flat, number, found, town, pc, locality=loc)
        return AddressResult("CONFIRMED", out, notes)

    if number:
        notes.append("Номер дома не удалось подтвердить (в бесплатных данных OSM есть не все дома)")
    out = _join(flat, number, found, town, pc, locality=loc)
    return AddressResult("STREET_OK", out, notes)


# ------------------------------------- восстановление неверного посткода ----

def _pc_variants(pc: str) -> list[str]:
    """Типичные опечатки: O↔0, I↔1, S↔5, B↔8, Z↔2 (в инкоде — цифра первая)."""
    raw = re.sub(r"\s+", "", pc).upper()
    if len(raw) < 5:
        return []
    swap = {"O": "0", "0": "O", "I": "1", "1": "I", "S": "5", "5": "S",
            "B": "8", "8": "B", "Z": "2", "2": "Z", "L": "1", "Q": "0"}
    inward_idx = len(raw) - 3
    indices = [inward_idx] + [i for i in range(len(raw)) if i != inward_idx]
    out: list[str] = []
    seen: set[str] = set()
    for i in indices:
        ch = raw[i]
        if ch in swap:
            v = format_postcode(raw[:i] + swap[ch] + raw[i + 1:])
            if _POSTCODE_RE.fullmatch(v) and v not in seen:
                seen.add(v)
                out.append(v)
    return out


async def _restore_postcode(client, pc, number, street, town):
    """Ищем настоящий посткод, если введённый не существует."""
    for v in _pc_variants(pc):
        info = await lookup_postcode(client, v)
        if info:
            return format_postcode(info["postcode"]), info, f"Посткод исправлен (опечатка): {pc} → {format_postcode(info['postcode'])}"
    if street and number:
        rows = await _lr_by_street(client, street, town, number) or \
            (await _lr_by_street(client, street, "", number) if town else [])
        pcs = {r["pc"] for r in rows if r.get("pc")}
        if len(pcs) == 1:
            p = pcs.pop()
            info = await lookup_postcode(client, p)
            if info:
                return p, info, f"Посткод {pc or '(не указан)'} неверен/отсутствует; дом {number} на {_title(street)} найден в реестре под {p}"
    if street:
        q = ", ".join(x for x in (f"{number} {street}".strip(), town) if x)
        for r in await _nominatim(client, {"q": q}):
            a = r.get("address", {})
            p = a.get("postcode")
            if p and _ssim(street, a.get("road", "")) >= 0.85:
                p = format_postcode(p)
                info = await lookup_postcode(client, p)
                if info:
                    return p, info, f"Посткод {pc or '(не указан)'} не найден/неверен; по улице и городу найден {p}"
    return "", None, ""


# ------------------------------------------------------------ главное ----

_NUM_PREFIX_RE = re.compile(rf"^({_HOUSE_NUM_RE})\s+(.+)$")
_NUM_ONLY_RE = re.compile(rf"^{_HOUSE_NUM_RE}$")
_STRONG_STREET_RE = re.compile(rf"\b(?:{_STRONG_STREET_WORDS})\b", re.IGNORECASE)
_ANY_STREET_RE = re.compile(rf"\b(?:{_STREET_WORDS})\b", re.IGNORECASE)
_BUILDING_RE = re.compile(rf"\b(?:{_BUILDING_WORDS})\b", re.IGNORECASE)


def _split_house_num_prefix(s: str) -> tuple[str, str]:
    txt = s.strip()
    if _ORDINAL_RE.match(txt):
        return "", txt
    m = _NUM_PREFIX_RE.match(txt)
    if m:
        return _clean_house_num_display(m.group(1)), m.group(2).strip()
    return "", txt


def _is_strong_street(s: str) -> bool:
    return bool(_STRONG_STREET_RE.search(s) or _ST_SUFFIX_RE.search(s))


def _any_street_matches(s: str) -> list[re.Match]:
    matches = list(_ANY_STREET_RE.finditer(s)) + list(_ST_SUFFIX_RE.finditer(s))
    matches.sort(key=lambda m: m.end())
    return matches


def _is_any_street(s: str) -> bool:
    return bool(_ANY_STREET_RE.search(s) or _ST_SUFFIX_RE.search(s))


def _select_street_idx(parts: list[str], pc: str = "") -> int:
    town_cands = {norm_place(c) for c in get_post_town_candidates(pc)} if pc else set()
    for i, p in enumerate(parts):
        if not _FLAT_PREFIX_RE.match(p) and not _ORDINAL_RE.match(p) and _NUM_PREFIX_RE.match(p):
            return i
    for i, p in enumerate(parts):
        if not _FLAT_PREFIX_RE.match(p) and _is_strong_street(p) and norm_place(p) not in town_cands:
            return i
    for i in range(len(parts) - 1, -1, -1):
        p = parts[i]
        if (
            _is_any_street(p)
            and not (_BUILDING_RE.search(p) and not _is_strong_street(p))
            and norm_place(p) not in town_cands
        ):
            return i
    return -1


def _split_street_tail(street: str, town: str, locality: str, pc: str) -> tuple[str, str, str]:
    matches = _any_street_matches(street)
    if not matches:
        return street, town, locality
    last_m = matches[-1]
    tail_after = street[last_m.end():].strip(" ,")
    if not tail_after:
        return street, town, locality
    first_tail_word = tail_after.split()[0].lower().strip(".,")
    if first_tail_word in _STREET_MODIFIER_WORDS:
        return street, town, locality
    new_street = street[:last_m.end()].strip(" ,")
    if not _is_county_or_country(tail_after, pc):
        if not town:
            town = tail_after
        elif not locality and norm_place(tail_after) != norm_place(town):
            locality = tail_after
    return new_street, town, locality


def _parse_address_inputs(
    raw: str,
    flat: str,
    number: str,
    street: str,
    town: str,
    locality: str,
    pc: str,
    m_fuzzy=None,
) -> tuple[str, str, str, str, str]:
    if not street and raw:
        rest = _POSTCODE_RE.sub("", raw)
        if m_fuzzy:
            rest = rest[:m_fuzzy.start(1)] + rest[m_fuzzy.end(1):]
        rest = _COUNTRY_TAIL.sub("", rest)
        parts = [p.strip() for p in re.split(r"[,\n]+", rest) if p.strip()]
        if parts:
            if _NUM_ONLY_RE.fullmatch(parts[0]) and len(parts) > 1:
                if not number:
                    number = _clean_house_num_display(parts[0])
                parts = parts[1:]
            s_idx = _select_street_idx(parts, pc)
            if s_idx == -1 and len(parts) >= 2 and _BUILDING_RE.search(parts[0]):
                b_end = 1
                while b_end < len(parts) - 1 and (
                    _BUILDING_RE.search(parts[b_end]) or _FLAT_PREFIX_RE.match(parts[b_end])
                ):
                    b_end += 1
                flat = _append_flat(flat, ", ".join(parts[:b_end]))
                street = ""
                tail = [p for p in parts[b_end:] if not _is_county_or_country(p, pc)]
                if tail and not town:
                    town = tail[-1]
                if len(tail) > 1 and not locality:
                    locality = tail[-2]
            else:
                if s_idx == -1:
                    s_idx = 0
                if s_idx > 0:
                    flat = _append_flat(flat, ", ".join(parts[:s_idx]))
                cand_street = parts[s_idx]
                if not number:
                    num_p, cand_street = _split_house_num_prefix(cand_street)
                    if num_p:
                        number = num_p
                street = cand_street
                tail = [p for p in parts[s_idx + 1:] if not _is_county_or_country(p, pc)]
                if tail and not town:
                    town = tail[-1]
                if len(tail) > 1 and not locality:
                    locality = tail[-2]
    elif street:
        if "," in street:
            subparts = [p.strip() for p in street.split(",") if p.strip()]
            if subparts:
                if _NUM_ONLY_RE.fullmatch(subparts[0]) and len(subparts) > 1:
                    if not number:
                        number = _clean_house_num_display(subparts[0])
                    subparts = subparts[1:]
                s_idx = _select_street_idx(subparts, pc)
                if s_idx == -1:
                    s_idx = 0
                if s_idx > 0:
                    flat = _append_flat(flat, ", ".join(subparts[:s_idx]))
                street = subparts[s_idx]
                sub_tail = [p for p in subparts[s_idx + 1:] if not _is_county_or_country(p, pc)]
                if sub_tail and not town:
                    town = sub_tail[-1]
                if len(sub_tail) > 1 and not locality:
                    locality = sub_tail[-2]
        if not number and street:
            num_p, street = _split_house_num_prefix(street)
            if num_p:
                number = num_p

    if street:
        street, town, locality = _split_street_tail(street, town, locality, pc)
    return flat, number, street, town, locality


async def verify_address(
    raw: str, *, flat: str = "", number: str = "", street: str = "",
    town: str = "", postcode: str = "", locality: str = "",
) -> AddressResult:
    raw = re.sub(r"\s+", " ", (raw or "").strip())
    if not raw and not (street or postcode):
        return AddressResult("NO_ADDRESS")

    raw = _COUNTRY_TAIL.sub("", raw)
    # посткод из явного поля или из сырой строки
    m_pc = _POSTCODE_RE.search(raw)
    m_fuzzy = None if (postcode or m_pc) else _POSTCODE_FUZZY_RE.search(raw)
    pc_text = postcode or (m_pc.group(0) if m_pc else (m_fuzzy.group(1) if m_fuzzy else ""))
    pc = format_postcode(pc_text) if pc_text else ""

    flat, number, street, town, locality = _parse_address_inputs(
        raw, flat, number, street, town, locality, pc, m_fuzzy=m_fuzzy,
    )

    number, street = number.strip(), _title(_expand(street.strip())) if street else ""
    flat, town = _title(flat.strip()), _title(town.strip())
    locality = _title(locality.strip())
    if town and _is_county_or_country(town, pc):
        town = ""
    if locality and _is_county_or_country(locality, pc):
        locality = ""
    notes: list[str] = []

    async with httpx.AsyncClient(timeout=_TIMEOUT, headers={"User-Agent": UA}) as client:
        info = await lookup_postcode(client, pc) if pc else None

        if pc and not info:
            if await _terminated(client, pc):
                notes.append(f"Посткод {pc} закрыт (больше не используется)")
            new_pc, new_info, why = await _restore_postcode(client, pc, number, street, town)
            if not new_pc:
                return AddressResult(
                    "NOT_FOUND", "",
                    notes + [f"Посткода {pc} не существует, и восстановить адрес по остальным данным не удалось"])
            pc, info = new_pc, new_info
            notes.append(why)
        elif not pc:
            new_pc, new_info, why = await _restore_postcode(client, "", number, street, town)
            if not new_pc:
                return AddressResult(
                    "NOT_FOUND", "",
                    ["Посткод не указан и по улице/городу его определить не удалось"])
            pc, info = new_pc, new_info
            notes.append(why)

        if town and _is_county_or_country(town, pc):
            town = ""
        if locality and _is_county_or_country(locality, pc):
            locality = ""

        # PAF — приоритет
        if IDEAL_KEY:
            r = await _paf_lookup(client, pc, flat, number, street)
            if r is not None:
                addr, n = r
                if addr:
                    return AddressResult("VERIFIED", addr, notes)
                # PAF ответил «нет» → пробуем соседние посткоды из восстановления
                return AddressResult("NOT_FOUND", "", notes + n)
            notes.append("PAF-сервис недоступен — использована бесплатная проверка")

        res = await _lr_verify(client, pc, flat, number, street, town, list(notes), locality_in=locality, pc_info=info)
        if res is not None:
            return res
        return await _free_lookup(client, pc, info, flat, number, street, town, notes, locality_in=locality)


def _clean_bare_line(line: str) -> str:
    s = (line or "").strip()
    s = re.sub(r"^\s*(?:\d+[.)]\s*|[-•*]\s+)", "", s)
    s = re.sub(r"^(?:Address|Adress)\s*:\s*", "", s, flags=re.IGNORECASE)
    return s.strip().strip(",")


def _is_valid_bare_candidate(candidate: str) -> bool:
    if not candidate or not _POSTCODE_RE.search(candidate):
        return False
    rest = _POSTCODE_RE.sub("", candidate)
    rest = _COUNTRY_TAIL.sub("", rest)
    rest = re.sub(r"[\s,;:.()\-/]+", " ", rest).strip()
    return bool(re.search(r"[A-Za-z]{2,}", rest))


def extract_bare_address_strings(text: str) -> list[str]:
    """Извлекает одиночный или списочный UK-адрес без ФИО по наличию UK-посткода."""
    if not text or not text.strip():
        return []
    matches = _POSTCODE_RE.findall(text)
    if not matches:
        return []

    non_empty = [ln for ln in (_clean_bare_line(raw) for raw in text.splitlines()) if ln]
    if not non_empty:
        return []

    if len(matches) == 1:
        joined = ", ".join(non_empty)
        return [joined] if _is_valid_bare_candidate(joined) else []

    out: list[str] = []
    buf: list[str] = []
    i = 0
    while i < len(non_empty):
        line = non_empty[i]
        buf.append(line)
        if _POSTCODE_RE.search(line):
            if i + 1 < len(non_empty) and _is_uk_country(non_empty[i + 1]):
                buf.append(non_empty[i + 1])
                i += 1
            cand = ", ".join(buf)
            buf = []
            if _is_valid_bare_candidate(cand):
                out.append(cand)
        i += 1
    return out
