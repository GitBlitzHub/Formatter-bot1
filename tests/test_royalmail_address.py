import asyncio
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("BOT_TOKEN", "123456:TEST")
os.environ.setdefault("LLM_API_KEY", "test-key")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import address  # noqa: E402
from normalizer import build_block_details  # noqa: E402
from posttowns import resolve_post_town  # noqa: E402
from schemas import Person  # noqa: E402


def _mock_network(monkeypatch, *, pc_info_map=None, osm_map=None, lr_rows_map=None):
    """Мокает все сетевые вызовы в address.py для полностью офлайн-тестирования."""
    pc_info_map = pc_info_map or {}
    osm_map = osm_map or {}
    lr_rows_map = lr_rows_map or {}

    async def fake_lookup_postcode(client, pc):
        return pc_info_map.get(address.format_postcode(pc))

    async def fake_lr_by_postcode(client, pc):
        return lr_rows_map.get(address.format_postcode(pc), [])

    async def fake_lr_by_street(client, street, town, number):
        return []

    async def fake_nominatim(client, params):
        return []

    async def fake_osm_check(client, lat, lon, number, street, pc, town):
        return osm_map.get(address.format_postcode(pc), (street, True, pc, ""))

    async def fake_terminated(client, pc):
        return False

    monkeypatch.setattr(address, "IDEAL_KEY", "")
    monkeypatch.setattr(address, "lookup_postcode", fake_lookup_postcode)
    monkeypatch.setattr(address, "_lr_by_postcode", fake_lr_by_postcode)
    monkeypatch.setattr(address, "_lr_by_street", fake_lr_by_street)
    monkeypatch.setattr(address, "_nominatim", fake_nominatim)
    monkeypatch.setattr(address, "_osm_check", fake_osm_check)
    monkeypatch.setattr(address, "_terminated", fake_terminated)


# 1. Три эталонных адреса Royal Mail
@pytest.mark.parametrize(
    "raw, flat, number, street, locality, town, postcode, pc_info, expected",
    [
        (
            "31 Lonsdale Drive, Toton, NG9 6LS",
            "", "31", "Lonsdale Drive", "", "Toton", "NG9 6LS",
            {"postcode": "NG9 6LS", "latitude": 52.912, "longitude": -1.246, "admin_district": "Broxtowe"},
            "31 Lonsdale Drive, Toton, Nottingham, NG9 6LS",
        ),
        (
            "4 West Avenue, Hullbridge, SS5 6JU",
            "", "4", "West Avenue", "", "Hullbridge", "SS5 6JU",
            {"postcode": "SS5 6JU", "latitude": 51.625, "longitude": 0.612, "admin_district": "Rochford", "parish": "Hullbridge"},
            "4 West Avenue, Hullbridge, Hockley, SS5 6JU",
        ),
        (
            "132 Ormskirk Road, Rainford, WA11 8HS",
            "", "132", "Ormskirk Road", "", "Rainford", "WA11 8HS",
            {"postcode": "WA11 8HS", "latitude": 53.504, "longitude": -2.785, "admin_district": "St. Helens", "parish": "Rainford"},
            "132 Ormskirk Road, Rainford, St. Helens, WA11 8HS",
        ),
    ],
)
def test_reference_addresses_royal_mail(
    monkeypatch, raw, flat, number, street, locality, town, postcode, pc_info, expected
):
    _mock_network(
        monkeypatch,
        pc_info_map={postcode: pc_info},
        osm_map={postcode: (street, True, postcode, "")},
    )
    res = asyncio.run(
        address.verify_address(
            raw, flat=flat, number=number, street=street,
            locality=locality, town=town, postcode=postcode,
        )
    )
    assert res.status == "CONFIRMED"
    assert res.formatted == expected


# 2. Стандартные адреса, где town == post_town (без дублей и лишнего suburb)
@pytest.mark.parametrize(
    "raw, number, street, town, postcode, pc_info, osm_town, expected",
    [
        (
            "35 Serpentine Road, Kendal, LA9 4PE",
            "35", "Serpentine Road", "Kendal", "LA9 4PE",
            {"postcode": "LA9 4PE", "latitude": 54.328, "longitude": -2.749, "admin_district": "Westmorland and Furness"},
            "Kendal",
            "35 Serpentine Road, Kendal, LA9 4PE",
        ),
        (
            "10 Downing Street, London, SW1A 2AA",
            "10", "Downing Street", "London", "SW1A 2AA",
            {"postcode": "SW1A 2AA", "latitude": 51.503, "longitude": -0.127, "admin_district": "Westminster"},
            "Westminster",
            "10 Downing Street, London, SW1A 2AA",
        ),
    ],
)
def test_standard_address_town_equals_post_town(
    monkeypatch, raw, number, street, town, postcode, pc_info, osm_town, expected
):
    _mock_network(
        monkeypatch,
        pc_info_map={postcode: pc_info},
        osm_map={postcode: (street, True, postcode, osm_town)},
    )
    res = asyncio.run(
        address.verify_address(raw, number=number, street=street, town=town, postcode=postcode)
    )
    assert res.status == "CONFIRMED"
    assert res.formatted == expected


# 3. Адрес с квартирой (Flat) и locality
def test_address_with_flat_and_locality(monkeypatch):
    pc = "NG9 6LS"
    _mock_network(
        monkeypatch,
        pc_info_map={pc: {"postcode": pc, "latitude": 52.912, "longitude": -1.246, "admin_district": "Broxtowe"}},
        osm_map={pc: ("Lonsdale Drive", True, pc, "")},
    )
    res = asyncio.run(
        address.verify_address(
            "Flat 2, 31 Lonsdale Drive, Toton, NG9 6LS",
            flat="Flat 2", number="31", street="Lonsdale Drive",
            locality="Toton", town="", postcode=pc,
        )
    )
    assert res.status == "CONFIRMED"
    assert res.formatted == "Flat 2, 31 Lonsdale Drive, Toton, Nottingham, NG9 6LS"


# 4. Дедупликация locality == post_town
def test_locality_deduplication_when_same_as_post_town(monkeypatch):
    pc = "NG9 6LS"
    _mock_network(
        monkeypatch,
        pc_info_map={pc: {"postcode": pc, "latitude": 52.912, "longitude": -1.246, "admin_district": "Broxtowe"}},
        osm_map={pc: ("Lonsdale Drive", True, pc, "")},
    )
    res = asyncio.run(
        address.verify_address(
            "31 Lonsdale Drive, Nottingham, NG9 6LS",
            number="31", street="Lonsdale Drive",
            locality="Nottingham", town="Nottingham", postcode=pc,
        )
    )
    assert res.status == "CONFIRMED"
    assert res.formatted == "31 Lonsdale Drive, Nottingham, NG9 6LS"


# 5. Флаг ADDRESS_TOWN_UPPERCASE=1
def test_town_uppercase_env_flag(monkeypatch):
    pc = "NG9 6LS"
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "1")
    _mock_network(
        monkeypatch,
        pc_info_map={pc: {"postcode": pc, "latitude": 52.912, "longitude": -1.246, "admin_district": "Broxtowe"}},
        osm_map={pc: ("Lonsdale Drive", True, pc, "")},
    )
    res = asyncio.run(
        address.verify_address(
            "31 Lonsdale Drive, Toton, NG9 6LS",
            number="31", street="Lonsdale Drive",
            locality="Toton", town="", postcode=pc,
        )
    )
    assert res.formatted == "31 Lonsdale Drive, Toton, NOTTINGHAM, NG9 6LS"


# 6. Таймаут / None от HM Land Registry -> быстрый фолбэк с точным Post Town
def test_lr_timeout_falls_back_gracefully_with_post_town(monkeypatch):
    pc = "SS5 6JU"

    async def slow_or_failing_get(client, url, **kw):
        raise address.httpx.ReadTimeout("LR timeout")

    monkeypatch.setattr(address, "_LR_CACHE", {})
    monkeypatch.setattr(address, "_LR_DOWN_UNTIL", 0.0)
    monkeypatch.setattr(address, "IDEAL_KEY", "")

    async def fake_lookup_postcode(client, p):
        return {"postcode": pc, "latitude": 51.625, "longitude": 0.612, "admin_district": "Rochford"}

    async def fake_osm_check(client, lat, lon, number, street, p, town):
        return ("West Avenue", True, pc, "Rochford")

    monkeypatch.setattr(address, "lookup_postcode", fake_lookup_postcode)
    monkeypatch.setattr(address, "_osm_check", fake_osm_check)

    # Мокаем client.get в _lr_query через AsyncClient.get, чтобы проверить обработку таймаута в _lr_query
    monkeypatch.setattr(address.httpx.AsyncClient, "get", slow_or_failing_get)

    res = asyncio.run(
        address.verify_address(
            "4 West Avenue, Hullbridge, SS5 6JU",
            number="4", street="West Avenue", town="Hullbridge", postcode=pc,
        )
    )
    assert res.status == "CONFIRMED"
    assert res.formatted == "4 West Avenue, Hullbridge, Hockley, SS5 6JU"


# 7. Multi-town outcode (WA3: Warrington / Newton-le-Willows / Leigh)
def test_multi_town_outcode_resolution():
    assert resolve_post_town("WA3 4AA", town_in="Newton-le-Willows") == "Newton-le-Willows"
    assert resolve_post_town("WA3 4AA", lr_town="LEIGH") == "Leigh"
    assert resolve_post_town("WA3 4AA", pc_info={"parish": "Warrington"}) == "Warrington"
    assert resolve_post_town("WA3 4AA") == "Warrington"


# 8. Интеграция normalizer.build_block_details с addr_locality
def test_normalizer_build_block_with_addr_locality(monkeypatch):
    pc = "SS5 6JU"
    _mock_network(
        monkeypatch,
        pc_info_map={pc: {"postcode": pc, "latitude": 51.625, "longitude": 0.612, "admin_district": "Rochford", "parish": "Hullbridge"}},
        osm_map={pc: ("West Avenue", True, pc, "")},
    )
    p = Person(
        title="Mr",
        gender="M",
        name_tokens=["John", "Smith"],
        surname_guess="Smith",
        dob="01.02.1980",
        address="4 West Avenue, Hullbridge, SS5 6JU",
        addr_number="4",
        addr_street="West Avenue",
        addr_locality="Hullbridge",
        addr_town="Hockley",
        addr_postcode="SS5 6JU",
    )
    block, gender, dob, display_name = asyncio.run(build_block_details(p))
    assert "ADRESS: 4 West Avenue, Hullbridge, Hockley, SS5 6JU" in block
    assert gender == "M"
    assert dob == "01.02.1980"
    assert display_name == "Mr John Smith"


def test_edge_cases_and_outcode_coverage(monkeypatch):
    # Обязательные стандартные и эталонные outcode из задания
    assert resolve_post_town("NG9 6LS") == "Nottingham"
    assert resolve_post_town("SS5 6JU") == "Hockley"
    assert resolve_post_town("WA11 8HS") == "St. Helens"
    assert resolve_post_town("LA9 4PE") == "Kendal"
    assert resolve_post_town("SW1A 2AA") == "London"
    assert resolve_post_town("EC4Y 1AA") == "London"
    assert resolve_post_town("CF37 1LQ") == "Pontypridd"

    # Дедупликация: street уже заканчивается на locality
    assert address._join("", "31", "Lonsdale Drive Toton", "Nottingham", "NG9 6LS", locality="Toton") == (
        "31 Lonsdale Drive Toton, Nottingham, NG9 6LS"
    )
    # Название дома без номера (number пустой, flat задан)
    assert address._join("Rose Cottage", "", "High Street", "St. Helens", "WA11 8HS", locality="Rainford") == (
        "Rose Cottage, High Street, Rainford, St. Helens, WA11 8HS"
    )
    # Обратная совместимость Person(addr_locality=None)
    p = Person(addr_locality=None)
    assert p.addr_locality == ""


def test_k1_join_comma_before_locality():
    assert address._join("", "14", "High Road", "NOTTINGHAM", "NG9 2JP", locality="Beeston") == (
        "14 High Road, Beeston, NOTTINGHAM, NG9 2JP"
    )


def test_k2_lr_verify_does_not_overwrite_postcode_with_distant_alt(monkeypatch):
    pc = "BS1 5JG"
    _mock_network(
        monkeypatch,
        pc_info_map={
            pc: {"postcode": pc, "latitude": 51.452, "longitude": -2.601, "admin_district": "Bristol, City of"},
            "BS5 7QP": {"postcode": "BS5 7QP", "latitude": 51.465, "longitude": -2.555},
        },
        lr_rows_map={
            pc: [
                {"street": "PARK STREET", "paon": "1", "town": "BRISTOL", "pc": pc},
                {"street": "PARK STREET", "paon": "2", "town": "BRISTOL", "pc": pc},
            ]
        },
        osm_map={pc: (None, False, "", "")},
    )

    async def fake_lr_by_street(client, street, town, number):
        return [{"street": "PARK STREET", "paon": "10", "town": "BRISTOL", "pc": "BS5 7QP"}]

    monkeypatch.setattr(address, "_lr_by_street", fake_lr_by_street)

    res = asyncio.run(
        address.verify_address(
            "10 Park Street, Bristol, BS1 5JG",
            number="10", street="Park Street", town="Bristol", postcode=pc,
        )
    )
    assert res.status == "STREET_OK"
    assert pc in res.formatted
    assert "BS5 7QP" not in res.formatted
    assert "BS5 7QP" not in " ".join(res.notes)


def test_k2_lr_verify_confirms_house_via_osm_when_missing_in_lr(monkeypatch):
    pc = "BS1 5JG"
    _mock_network(
        monkeypatch,
        pc_info_map={
            pc: {"postcode": pc, "latitude": 51.452, "longitude": -2.601, "admin_district": "Bristol, City of"},
        },
        lr_rows_map={
            pc: [
                {"street": "PARK STREET", "paon": "1", "town": "BRISTOL", "pc": pc},
            ]
        },
        osm_map={pc: ("Park Street", True, pc, "Bristol")},
    )
    res = asyncio.run(
        address.verify_address(
            "10 Park Street, Bristol, BS1 5JG",
            number="10", street="Park Street", town="Bristol", postcode=pc,
        )
    )
    assert res.status == "CONFIRMED"
    assert res.formatted == "10 Park Street, Bristol, BS1 5JG"


def test_k2_lr_verify_nearby_same_outcode_alt_only_in_notes(monkeypatch):
    pc = "BS1 5JG"
    _mock_network(
        monkeypatch,
        pc_info_map={
            pc: {"postcode": pc, "latitude": 51.452, "longitude": -2.601, "admin_district": "Bristol, City of"},
        },
        lr_rows_map={
            pc: [
                {"street": "PARK STREET", "paon": "1", "town": "BRISTOL", "pc": pc},
            ]
        },
        osm_map={pc: (None, False, "", "")},
    )

    async def fake_lr_by_street(client, street, town, number):
        return [{"street": "PARK STREET", "paon": "10", "town": "BRISTOL", "pc": "BS1 5JH"}]

    monkeypatch.setattr(address, "_lr_by_street", fake_lr_by_street)

    res = asyncio.run(
        address.verify_address(
            "10 Park Street, Bristol, BS1 5JG",
            number="10", street="Park Street", town="Bristol", postcode=pc,
        )
    )
    assert res.status == "STREET_OK"
    assert pc in res.formatted
    assert "BS1 5JH" not in res.formatted
    assert "BS1 5JH" in " ".join(res.notes)


def test_k3_typo_o_instead_of_zero_in_raw_string(monkeypatch):
    pc_fixed = "SW1A 0AA"
    _mock_network(
        monkeypatch,
        pc_info_map={
            pc_fixed: {"postcode": pc_fixed, "latitude": 51.503, "longitude": -0.127, "admin_district": "Westminster"},
        },
        osm_map={pc_fixed: ("Downing Street", True, pc_fixed, "London")},
    )
    res = asyncio.run(address.verify_address("10 Downing Street, London, SW1A OAA"))
    assert res.status in ("CONFIRMED", "STREET_OK")
    assert "London" in res.formatted
    assert "Sw1a Oaa" not in res.formatted
    assert pc_fixed in res.formatted


def test_k3_no_false_positive_on_street_words(monkeypatch):
    pc = "W1D 1AA"
    _mock_network(
        monkeypatch,
        pc_info_map={
            pc: {"postcode": pc, "latitude": 51.514, "longitude": -0.132, "admin_district": "Westminster"},
        },
        osm_map={pc: ("W1 Old Street", True, pc, "London")},
    )
    res = asyncio.run(address.verify_address("10 W1 Old Street, London, W1D 1AA"))
    assert res.status == "CONFIRMED"
    assert pc in res.formatted
    assert "Old" in res.formatted


def test_k3_pc_variants_deterministic_and_valid_only():
    variants = address._pc_variants("SW1A OAA")
    assert variants
    assert variants[0] == "SW1A 0AA"
    assert all(address._POSTCODE_RE.fullmatch(v) for v in variants)


def test_k4_crown_dependencies_no_coords_empty_nominatim_degrades_to_street_ok(monkeypatch):
    pc = "GY1 1AA"
    _mock_network(
        monkeypatch,
        pc_info_map={pc: {"postcode": pc, "latitude": None, "longitude": None}},
    )
    res = asyncio.run(address.verify_address("10 High Street, St Peter Port, GY1 1AA"))
    assert res.status == "STREET_OK"
    assert "Guernsey" in res.formatted
    assert pc in res.formatted
    assert "Нет координат посткода" not in " ".join(res.notes)


def test_k4_crown_dependencies_jersey_confirmed_via_nominatim(monkeypatch):
    pc = "JE2 3AA"
    _mock_network(
        monkeypatch,
        pc_info_map={pc: {"postcode": pc, "latitude": None, "longitude": None}},
    )
    seen_countrycodes = []

    async def fake_nominatim(client, params):
        seen_countrycodes.append(params.get("countrycodes"))
        return [
            {
                "address": {
                    "road": "Victoria Street",
                    "house_number": "5",
                    "postcode": pc,
                    "town": "St Helier",
                }
            }
        ]

    monkeypatch.setattr(address, "_nominatim", fake_nominatim)
    res = asyncio.run(address.verify_address("5 Victoria Street, JE2 3AA"))
    assert res.status == "CONFIRMED"
    assert "Jersey" in res.formatted
    assert pc in res.formatted
    assert seen_countrycodes and seen_countrycodes[0] == "je,gb"


def test_k4_nominatim_allows_countrycodes_override(monkeypatch):
    captured = {}

    class DummyResp:
        status_code = 200

        def json(self):
            return []

    async def fake_get(client, url, **kw):
        captured.update(kw.get("params", {}))
        return DummyResp()

    monkeypatch.setattr(address, "_get", fake_get)
    monkeypatch.setattr(address, "_nom_last", 0.0)
    asyncio.run(address._nominatim(None, {"q": "5 Victoria Street, JE2 3AA", "countrycodes": "je,gb"}))
    assert captured.get("countrycodes") == "je,gb"

