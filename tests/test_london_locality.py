import asyncio
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("BOT_TOKEN", "123456:TEST")
os.environ.setdefault("LLM_API_KEY", "test-key")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import address


def _mock_network(monkeypatch, *, pc_info_map=None, osm_map=None, lr_rows_map=None):
    """Мокает все сетевые вызовы в address.py для офлайн-тестирования."""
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
        key = address.format_postcode(pc)
        if key in osm_map:
            return osm_map[key]
        return (None, False, "", "")

    async def fake_terminated(client, pc):
        return False

    monkeypatch.setattr(address, "IDEAL_KEY", "")
    monkeypatch.setattr(address, "lookup_postcode", fake_lookup_postcode)
    monkeypatch.setattr(address, "_lr_by_postcode", fake_lr_by_postcode)
    monkeypatch.setattr(address, "_lr_by_street", fake_lr_by_street)
    monkeypatch.setattr(address, "_nominatim", fake_nominatim)
    monkeypatch.setattr(address, "_osm_check", fake_osm_check)
    monkeypatch.setattr(address, "_terminated", fake_terminated)


# ------------------------------------------------------------------ К1 ---


@pytest.mark.parametrize("upper_flag, expected_town", [("0", "London"), ("1", "LONDON")])
def test_k1_ealing_london_raw_string(monkeypatch, upper_flag, expected_town):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", upper_flag)
    _mock_network(
        monkeypatch,
        pc_info_map={
            "W5 4EX": {
                "postcode": "W5 4EX",
                "latitude": 51.509,
                "longitude": -0.308,
                "admin_district": "Ealing",
            }
        },
        osm_map={
            "W5 4EX": ("Ealing Park Gardens", True, "W5 4EX", "London"),
        },
    )

    res = asyncio.run(
        address.verify_address("23 Ealing Park Gardens, Ealing, London, W5 4EX, United Kingdom")
    )
    assert res.status == "CONFIRMED"
    assert res.formatted == f"23 Ealing Park Gardens, {expected_town}, W5 4EX"


def test_k1_ealing_london_explicit_fields_and_lr_locality(monkeypatch):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "0")
    _mock_network(
        monkeypatch,
        pc_info_map={
            "W5 4EX": {
                "postcode": "W5 4EX",
                "latitude": 51.509,
                "longitude": -0.308,
                "admin_district": "Ealing",
            }
        },
        lr_rows_map={
            "W5 4EX": [
                {
                    "paon": "23",
                    "street": "EALING PARK GARDENS",
                    "locality": "EALING",
                    "town": "LONDON",
                    "pc": "W5 4EX",
                }
            ]
        },
    )

    res_explicit = asyncio.run(
        address.verify_address(
            "23 Ealing Park Gardens, Ealing, London, W5 4EX",
            number="23",
            street="Ealing Park Gardens",
            locality="Ealing",
            town="London",
            postcode="W5 4EX",
        )
    )
    assert res_explicit.status == "CONFIRMED"
    assert res_explicit.formatted == "23 Ealing Park Gardens, London, W5 4EX"

    # Случай, когда locality_in пустой, а lr_locality возвращает "EALING"
    res_lr = asyncio.run(
        address.verify_address(
            "23 Ealing Park Gardens, London, W5 4EX",
            number="23",
            street="Ealing Park Gardens",
            town="London",
            postcode="W5 4EX",
        )
    )
    assert res_lr.status == "CONFIRMED"
    assert res_lr.formatted == "23 Ealing Park Gardens, London, W5 4EX"


def test_k1_ealing_without_london_word(monkeypatch):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "0")
    _mock_network(
        monkeypatch,
        pc_info_map={
            "W5 4EX": {
                "postcode": "W5 4EX",
                "latitude": 51.509,
                "longitude": -0.308,
                "admin_district": "Ealing",
            }
        },
        osm_map={
            "W5 4EX": ("Ealing Park Gardens", True, "W5 4EX", "London"),
        },
    )

    res = asyncio.run(address.verify_address("23 Ealing Park Gardens, Ealing, W5 4EX"))
    assert res.status == "CONFIRMED"
    assert res.formatted == "23 Ealing Park Gardens, London, W5 4EX"


# ------------------------------------------------------------------ К2 ---


@pytest.mark.parametrize(
    "postcode, borough_or_area, admin_district",
    [
        ("NW1 8NH", "Camden", "Camden"),
        ("E8 1AA", "Hackney", "Hackney"),
        ("N1 2SA", "Islington", "Islington"),
        ("W6 7AA", "Hammersmith", "Hammersmith and Fulham"),
        ("SW1A 2AA", "Westminster", "Westminster"),
        ("W8 5SA", "Kensington", "Kensington and Chelsea"),
        ("SW18 2AA", "Wandsworth", "Wandsworth"),
        ("SW2 1AA", "Lambeth", "Lambeth"),
        ("SE1 2AA", "Southwark", "Southwark"),
        ("SE10 9HT", "Greenwich", "Greenwich"),
        ("SE13 6AA", "Lewisham", "Lewisham"),
        ("E14 5AB", "Tower Hamlets", "Tower Hamlets"),
        ("E6 1AA", "Newham", "Newham"),
        ("NW10 2AA", "Brent", "Brent"),
        ("NW11 7AA", "Barnet", "Barnet"),
        ("N15 4AA", "Haringey", "Haringey"),
        ("E17 4AA", "Waltham Forest", "Waltham Forest"),
        ("W4 1AA", "Chiswick", "Hounslow"),
        ("W4 1AA", "Hounslow", "Hounslow"),
        ("SW19 5DX", "Wimbledon", "Merton"),
    ],
)
def test_k2_london_boroughs_and_districts_dropped(
    monkeypatch, postcode, borough_or_area, admin_district
):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "0")
    _mock_network(
        monkeypatch,
        pc_info_map={
            postcode: {
                "postcode": postcode,
                "latitude": 51.5,
                "longitude": -0.1,
                "admin_district": admin_district,
            }
        },
        osm_map={
            postcode: ("High Street", True, postcode, "London"),
        },
    )

    res = asyncio.run(
        address.verify_address(f"10 High Street, {borough_or_area}, London, {postcode}")
    )
    assert res.status == "CONFIRMED"
    assert res.formatted == f"10 High Street, London, {postcode}"


def test_k2_london_locality_dropped_even_without_pc_info():
    loc, town = address._resolve_locality_and_town(
        "W5 4EX",
        town_in="London",
        locality_in="Ealing",
        pc_info=None,
    )
    assert loc == ""
    assert town == "London"


# ------------------------------------------------------------------ К3 ---


def test_k3_real_villages_and_dependent_localities_preserved(monkeypatch):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "1")
    _mock_network(
        monkeypatch,
        pc_info_map={
            "NN2 8SE": {
                "postcode": "NN2 8SE",
                "latitude": 52.275,
                "longitude": -0.903,
                "admin_district": "West Northamptonshire",
                "parish": "Boughton",
            },
            "NG9 6LS": {
                "postcode": "NG9 6LS",
                "latitude": 52.91,
                "longitude": -1.24,
                "admin_district": "Broxtowe",
            },
            "SS5 6JU": {
                "postcode": "SS5 6JU",
                "latitude": 51.62,
                "longitude": 0.62,
                "admin_district": "Rochford",
                "parish": "Hullbridge",
            },
            "WA11 8HS": {
                "postcode": "WA11 8HS",
                "latitude": 53.5,
                "longitude": -2.79,
                "admin_district": "St. Helens",
                "parish": "Rainford",
            },
            "BR5 1AA": {
                "postcode": "BR5 1AA",
                "latitude": 51.38,
                "longitude": 0.08,
                "admin_district": "Bromley",
            },
        },
        lr_rows_map={
            "NN2 8SE": [
                {
                    "paon": "WOODLANDS",
                    "street": "VYSE ROAD",
                    "locality": "BOUGHTON",
                    "town": "NORTHAMPTON",
                    "pc": "NN2 8SE",
                }
            ],
        },
        osm_map={
            "NG9 6LS": ("Lonsdale Drive", True, "NG9 6LS", "Nottingham"),
            "SS5 6JU": ("West Avenue", True, "SS5 6JU", "Hockley"),
            "WA11 8HS": ("Ormskirk Road", True, "WA11 8HS", "St. Helens"),
            "BR5 1AA": ("High Street", True, "BR5 1AA", "Orpington"),
        },
    )

    r1 = asyncio.run(address.verify_address("Woodlands vyse road boughton, Northampton, NN2 8SE"))
    assert r1.formatted == "Woodlands, Vyse Road, Boughton, NORTHAMPTON, NN2 8SE"

    r2 = asyncio.run(address.verify_address("31 Lonsdale Drive, Toton, Nottingham, NG9 6LS"))
    assert r2.formatted == "31 Lonsdale Drive, Toton, NOTTINGHAM, NG9 6LS"

    r3 = asyncio.run(address.verify_address("4 West Avenue, Hullbridge, Hockley, SS5 6JU"))
    assert r3.formatted == "4 West Avenue, Hullbridge, HOCKLEY, SS5 6JU"

    r4 = asyncio.run(address.verify_address("132 Ormskirk Road, Rainford, St. Helens, WA11 8HS"))
    assert r4.formatted == "132 Ormskirk Road, Rainford, ST. HELENS, WA11 8HS"

    r5 = asyncio.run(address.verify_address("10 High Street, Petts Wood, Orpington, BR5 1AA"))
    assert r5.formatted == "10 High Street, Petts Wood, ORPINGTON, BR5 1AA"


def test_k3_redundant_admin_district_dropped_outside_london(monkeypatch):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "0")
    _mock_network(
        monkeypatch,
        pc_info_map={
            "NG9 1AA": {
                "postcode": "NG9 1AA",
                "latitude": 52.92,
                "longitude": -1.21,
                "admin_district": "Broxtowe",
                "parish": "",
            }
        },
        osm_map={
            "NG9 1AA": ("High Street", True, "NG9 1AA", "Nottingham"),
        },
    )

    res = asyncio.run(address.verify_address("10 High Street, Broxtowe, Nottingham, NG9 1AA"))
    assert res.status == "CONFIRMED"
    assert res.formatted == "10 High Street, Nottingham, NG9 1AA"


# ------------------------------------------------------------------ К4 ---


@pytest.mark.parametrize(
    "postcode, expected_town, admin_district",
    [
        ("CR0 1AA", "Croydon", "Croydon"),
        ("BR1 1AA", "Bromley", "Bromley"),
        ("HA1 1AA", "Harrow", "Harrow"),
        ("EN1 1AA", "Enfield", "Enfield"),
        ("IG1 1AA", "Ilford", "Redbridge"),
        ("KT1 1AA", "Kingston upon Thames", "Kingston upon Thames"),
        ("RM1 1AA", "Romford", "Havering"),
        ("SM1 1AA", "Sutton", "Sutton"),
        ("TW1 1AA", "Twickenham", "Richmond upon Thames"),
        ("TW9 1AA", "Richmond", "Richmond upon Thames"),
        ("UB8 1AA", "Uxbridge", "Hillingdon"),
    ],
)
def test_k4_greater_london_independent_post_towns_preserved(
    monkeypatch, postcode, expected_town, admin_district
):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "0")
    _mock_network(
        monkeypatch,
        pc_info_map={
            postcode: {
                "postcode": postcode,
                "latitude": 51.4,
                "longitude": -0.2,
                "admin_district": admin_district,
            }
        },
        osm_map={
            postcode: ("High Street", True, postcode, expected_town),
        },
    )

    # Без хвоста ", London"
    res1 = asyncio.run(address.verify_address(f"10 High Street, {expected_town}, {postcode}"))
    assert res1.status == "CONFIRMED"
    assert res1.formatted == f"10 High Street, {expected_town}, {postcode}"

    # С лишним хвостом ", London" во вводе (Post Town всё равно должен остаться самостоятельным)
    res2 = asyncio.run(
        address.verify_address(f"10 High Street, {expected_town}, London, {postcode}")
    )
    assert res2.status == "CONFIRMED"
    assert res2.formatted == f"10 High Street, {expected_town}, {postcode}"
