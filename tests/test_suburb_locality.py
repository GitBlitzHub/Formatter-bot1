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


CH4_7PR_PC_INFO = {
    "postcode": "CH4 7PR",
    "latitude": 53.175,
    "longitude": -2.899,
    "admin_district": "Cheshire West and Chester",
    "parish": "Cheshire West and Chester, unparished area",
    "bua": "Chester",
    "admin_ward": "Handbridge Park",
}


# ------------------------------------------------------------------ К1 ---


@pytest.mark.parametrize("upper_flag, expected_town", [("0", "Chester"), ("1", "CHESTER")])
def test_k1_westminster_park_chester_raw(monkeypatch, upper_flag, expected_town):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", upper_flag)
    _mock_network(
        monkeypatch,
        pc_info_map={"CH4 7PR": CH4_7PR_PC_INFO},
        lr_rows_map={
            "CH4 7PR": [
                {
                    "paon": "9",
                    "street": "DENSTONE DRIVE",
                    "locality": "",
                    "town": "CHESTER",
                    "pc": "CH4 7PR",
                }
            ]
        },
    )

    res = asyncio.run(
        address.verify_address(
            "9 Denstone Drive, Westminster Park, Chester, CH4 7PR, United Kingdom"
        )
    )
    assert res.status == "CONFIRMED"
    assert res.formatted == f"9 Denstone Drive, {expected_town}, CH4 7PR"


def test_k1_westminster_park_explicit_and_no_town(monkeypatch):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "0")
    _mock_network(
        monkeypatch,
        pc_info_map={"CH4 7PR": CH4_7PR_PC_INFO},
        lr_rows_map={
            "CH4 7PR": [
                {
                    "paon": "9",
                    "street": "DENSTONE DRIVE",
                    "locality": "",
                    "town": "CHESTER",
                    "pc": "CH4 7PR",
                }
            ]
        },
    )

    res_explicit = asyncio.run(
        address.verify_address(
            "9 Denstone Drive, Westminster Park, Chester, CH4 7PR",
            number="9",
            street="Denstone Drive",
            locality="Westminster Park",
            town="Chester",
            postcode="CH4 7PR",
        )
    )
    assert res_explicit.status == "CONFIRMED"
    assert res_explicit.formatted == "9 Denstone Drive, Chester, CH4 7PR"

    res_no_town = asyncio.run(
        address.verify_address("9 Denstone Drive, Westminster Park, CH4 7PR")
    )
    assert res_no_town.status == "CONFIRMED"
    assert res_no_town.formatted == "9 Denstone Drive, Chester, CH4 7PR"


# ------------------------------------------------------------------ К2 ---


def test_k2_real_village_lr_nonempty_preserved(monkeypatch):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "0")
    _mock_network(
        monkeypatch,
        pc_info_map={
            "NN2 8SE": {
                "postcode": "NN2 8SE",
                "latitude": 52.275,
                "longitude": -0.901,
                "admin_district": "West Northamptonshire",
                "parish": "Boughton",
                "bua": "Northampton",
                "admin_ward": "Brixworth",
            }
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
            ]
        },
    )

    res = asyncio.run(
        address.verify_address(
            "Woodlands, Vyse Road, Boughton, Northampton, NN2 8SE",
            flat="Woodlands",
            number="",
            street="Vyse Road",
            locality="Boughton",
            town="Northampton",
            postcode="NN2 8SE",
        )
    )
    assert res.status == "CONFIRMED"
    assert res.formatted == "Woodlands, Vyse Road, Boughton, Northampton, NN2 8SE"


def test_k2_real_parish_preserved_even_if_lr_locality_empty(monkeypatch):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "0")
    _mock_network(
        monkeypatch,
        pc_info_map={
            "SS5 6JU": {
                "postcode": "SS5 6JU",
                "latitude": 51.622,
                "longitude": 0.614,
                "admin_district": "Rochford",
                "parish": "Hullbridge",
                "bua": "Hullbridge",
                "admin_ward": "Hullbridge",
            },
            "WA11 8HS": {
                "postcode": "WA11 8HS",
                "latitude": 53.504,
                "longitude": -2.785,
                "admin_district": "St. Helens",
                "parish": "Rainford",
                "bua": "Rainford",
                "admin_ward": "Rainford",
            },
        },
        lr_rows_map={
            "SS5 6JU": [
                {
                    "paon": "15",
                    "street": "FERRY ROAD",
                    "locality": "",
                    "town": "HOCKLEY",
                    "pc": "SS5 6JU",
                }
            ],
            "WA11 8HS": [
                {
                    "paon": "4",
                    "street": "CHURCH ROAD",
                    "locality": "",
                    "town": "ST HELENS",
                    "pc": "WA11 8HS",
                }
            ],
        },
    )

    res_hullbridge = asyncio.run(
        address.verify_address("15 Ferry Road, Hullbridge, Hockley, SS5 6JU")
    )
    assert res_hullbridge.status == "CONFIRMED"
    assert res_hullbridge.formatted == "15 Ferry Road, Hullbridge, Hockley, SS5 6JU"

    res_rainford = asyncio.run(
        address.verify_address("4 Church Road, Rainford, St Helens, WA11 8HS")
    )
    assert res_rainford.status == "CONFIRMED"
    assert res_rainford.formatted == "4 Church Road, Rainford, St. Helens, WA11 8HS"


# ------------------------------------------------------------------ К3 ---


def test_k3_admin_ward_dropped_with_lr_and_fallback(monkeypatch):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "0")

    # 1) С LR (locality="")
    _mock_network(
        monkeypatch,
        pc_info_map={"CH4 7PR": CH4_7PR_PC_INFO},
        lr_rows_map={
            "CH4 7PR": [
                {
                    "paon": "9",
                    "street": "DENSTONE DRIVE",
                    "locality": "",
                    "town": "CHESTER",
                    "pc": "CH4 7PR",
                }
            ]
        },
    )
    res_lr = asyncio.run(
        address.verify_address("9 Denstone Drive, Handbridge Park, Chester, CH4 7PR")
    )
    assert res_lr.status == "CONFIRMED"
    assert res_lr.formatted == "9 Denstone Drive, Chester, CH4 7PR"

    # 2) Fallback (LR пустой, дом подтверждён через OSM)
    _mock_network(
        monkeypatch,
        pc_info_map={"CH4 7PR": CH4_7PR_PC_INFO},
        lr_rows_map={},
        osm_map={"CH4 7PR": ("Denstone Drive", True, "CH4 7PR", "Chester")},
    )
    res_fallback = asyncio.run(
        address.verify_address("9 Denstone Drive, Handbridge Park, Chester, CH4 7PR")
    )
    assert res_fallback.status == "CONFIRMED"
    assert res_fallback.formatted == "9 Denstone Drive, Chester, CH4 7PR"


# ------------------------------------------------------------------ К4 ---


def test_k4_lr_empty_or_timeout_preserves_suburbs_and_villages(monkeypatch):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "0")
    _mock_network(
        monkeypatch,
        pc_info_map={
            "NG9 6LS": {
                "postcode": "NG9 6LS",
                "latitude": 52.905,
                "longitude": -1.233,
                "admin_district": "Broxtowe",
                "parish": "Broxtowe, unparished area",
                "bua": "Nottingham",
                "admin_ward": "Toton and Chilwell Meadows",
            },
            "BR5 1AA": {
                "postcode": "BR5 1AA",
                "latitude": 51.389,
                "longitude": 0.074,
                "admin_district": "Bromley",
                "parish": "Bromley, unparished area",
                "bua": "Orpington",
                "admin_ward": "Petts Wood and Knoll",
            },
            "SS5 6JU": {
                "postcode": "SS5 6JU",
                "latitude": 51.622,
                "longitude": 0.614,
                "admin_district": "Rochford",
                "parish": "Hullbridge",
                "bua": "Hullbridge",
                "admin_ward": "Hullbridge",
            },
        },
        lr_rows_map={},
        osm_map={
            "NG9 6LS": ("Woodstock Road", True, "NG9 6LS", "Nottingham"),
            "BR5 1AA": ("Queensway", True, "BR5 1AA", "Orpington"),
            "SS5 6JU": ("Ferry Road", True, "SS5 6JU", "Hockley"),
        },
    )

    res_toton = asyncio.run(
        address.verify_address("10 Woodstock Road, Toton, Nottingham, NG9 6LS")
    )
    assert res_toton.status == "CONFIRMED"
    assert res_toton.formatted == "10 Woodstock Road, Toton, Nottingham, NG9 6LS"

    res_petts_wood = asyncio.run(
        address.verify_address("12 Queensway, Petts Wood, Orpington, BR5 1AA")
    )
    assert res_petts_wood.status == "CONFIRMED"
    assert res_petts_wood.formatted == "12 Queensway, Petts Wood, Orpington, BR5 1AA"

    res_hullbridge = asyncio.run(
        address.verify_address("15 Ferry Road, Hullbridge, Hockley, SS5 6JU")
    )
    assert res_hullbridge.status == "CONFIRMED"
    assert res_hullbridge.formatted == "15 Ferry Road, Hullbridge, Hockley, SS5 6JU"


# ------------------------------------ lr_locality == post_town (К1–К4) ---


def test_lr_locality_same_as_post_town_drops_suburb(monkeypatch):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "0")
    _mock_network(
        monkeypatch,
        pc_info_map={"CH4 7PR": CH4_7PR_PC_INFO},
        lr_rows_map={
            "CH4 7PR": [
                {
                    "paon": "9",
                    "street": "DENSTONE DRIVE",
                    "locality": "CHESTER",
                    "town": "CHESTER",
                    "pc": "CH4 7PR",
                }
            ]
        },
    )

    res = asyncio.run(
        address.verify_address(
            "9 Denstone Drive, Westminster Park, Chester, CH4 7PR, United Kingdom"
        )
    )
    assert res.status == "CONFIRMED"
    assert res.formatted == "9 Denstone Drive, Chester, CH4 7PR"


def test_resolve_locality_and_town_lr_locality_same_as_post_town():
    loc, town = address._resolve_locality_and_town(
        "CH4 7PR",
        "Chester",
        "Westminster Park",
        lr_town="Chester",
        lr_locality="Chester",
        pc_info=CH4_7PR_PC_INFO,
        lr_matched=True,
    )
    assert (loc, town) == ("", "Chester")


def test_lr_mixed_rows_locality_town_and_none_or_real(monkeypatch):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "0")

    # 1) Смешанные rows: первая строка locality="CHESTER", строка hit с locality=None
    _mock_network(
        monkeypatch,
        pc_info_map={"CH4 7PR": CH4_7PR_PC_INFO},
        lr_rows_map={
            "CH4 7PR": [
                {
                    "paon": "7",
                    "street": "DENSTONE DRIVE",
                    "locality": "CHESTER",
                    "town": "CHESTER",
                    "pc": "CH4 7PR",
                },
                {
                    "paon": "9",
                    "street": "DENSTONE DRIVE",
                    "locality": None,
                    "town": "CHESTER",
                    "pc": "CH4 7PR",
                },
            ]
        },
    )
    res_none = asyncio.run(
        address.verify_address(
            "9 Denstone Drive, Westminster Park, Chester, CH4 7PR, United Kingdom"
        )
    )
    assert res_none.status == "CONFIRMED"
    assert res_none.formatted == "9 Denstone Drive, Chester, CH4 7PR"

    # 2) Смешанные rows: первая строка с locality==town, а строка hit — с реальной locality
    _mock_network(
        monkeypatch,
        pc_info_map={
            "NN2 8SE": {
                "postcode": "NN2 8SE",
                "latitude": 52.275,
                "longitude": -0.901,
                "admin_district": "West Northamptonshire",
                "parish": "Boughton",
                "bua": "Northampton",
                "admin_ward": "Brixworth",
            }
        },
        lr_rows_map={
            "NN2 8SE": [
                {
                    "paon": "1",
                    "street": "VYSE ROAD",
                    "locality": "NORTHAMPTON",
                    "town": "NORTHAMPTON",
                    "pc": "NN2 8SE",
                },
                {
                    "paon": "WOODLANDS",
                    "street": "VYSE ROAD",
                    "locality": "BOUGHTON",
                    "town": "NORTHAMPTON",
                    "pc": "NN2 8SE",
                },
            ]
        },
    )
    res_real_hit = asyncio.run(
        address.verify_address(
            "Woodlands, Vyse Road, Boughton, Northampton, NN2 8SE",
            flat="Woodlands",
            number="",
            street="Vyse Road",
            locality="Boughton",
            town="Northampton",
            postcode="NN2 8SE",
        )
    )
    assert res_real_hit.status == "CONFIRMED"
    assert res_real_hit.formatted == "Woodlands, Vyse Road, Boughton, Northampton, NN2 8SE"

    # 3) Смешанные rows: у hit locality="", у другой строки (после строки с locality==town) — реальная locality
    _mock_network(
        monkeypatch,
        pc_info_map={
            "NN2 8SE": {
                "postcode": "NN2 8SE",
                "latitude": 52.275,
                "longitude": -0.901,
                "admin_district": "West Northamptonshire",
                "parish": "West Northamptonshire, unparished area",
                "bua": "Northampton",
                "admin_ward": "Brixworth",
            }
        },
        lr_rows_map={
            "NN2 8SE": [
                {
                    "paon": "1",
                    "street": "VYSE ROAD",
                    "locality": "NORTHAMPTON",
                    "town": "NORTHAMPTON",
                    "pc": "NN2 8SE",
                },
                {
                    "paon": "WOODLANDS",
                    "street": "VYSE ROAD",
                    "locality": "",
                    "town": "NORTHAMPTON",
                    "pc": "NN2 8SE",
                },
                {
                    "paon": "3",
                    "street": "VYSE ROAD",
                    "locality": "BOUGHTON",
                    "town": "NORTHAMPTON",
                    "pc": "NN2 8SE",
                },
            ]
        },
    )
    res_real_other = asyncio.run(
        address.verify_address(
            "Woodlands, Vyse Road, Boughton, Northampton, NN2 8SE",
            flat="Woodlands",
            number="",
            street="Vyse Road",
            locality="Boughton",
            town="Northampton",
            postcode="NN2 8SE",
        )
    )
    assert res_real_other.status == "CONFIRMED"
    assert res_real_other.formatted == "Woodlands, Vyse Road, Boughton, Northampton, NN2 8SE"


def test_real_parish_preserved_when_lr_locality_equals_town(monkeypatch):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "0")
    _mock_network(
        monkeypatch,
        pc_info_map={
            "SS5 6JU": {
                "postcode": "SS5 6JU",
                "latitude": 51.622,
                "longitude": 0.614,
                "admin_district": "Rochford",
                "parish": "Hullbridge",
                "bua": "Hullbridge",
                "admin_ward": "Hullbridge",
            }
        },
        lr_rows_map={
            "SS5 6JU": [
                {
                    "paon": "15",
                    "street": "FERRY ROAD",
                    "locality": "HOCKLEY",
                    "town": "HOCKLEY",
                    "pc": "SS5 6JU",
                }
            ]
        },
    )

    res = asyncio.run(
        address.verify_address("15 Ferry Road, Hullbridge, Hockley, SS5 6JU")
    )
    assert res.status == "CONFIRMED"
    assert res.formatted == "15 Ferry Road, Hullbridge, Hockley, SS5 6JU"
