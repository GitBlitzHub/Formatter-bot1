import asyncio
import html
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("BOT_TOKEN", "123456:TEST")
os.environ.setdefault("LLM_API_KEY", "test-key")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import address
from normalizer import build_block_details
from schemas import Person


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


def _assert_royal_mail_segments(formatted: str):
    segments = [seg.strip() for seg in formatted.split(",")]
    assert all(segments), f"Пустой сегмент в адресе: {formatted!r}"
    for seg in segments:
        assert len(seg) <= 35, f"Сегмент длиннее 35 символов ({len(seg)}): {seg!r}"


# К1: Woodlands vyse road boughton, Northampton, NN2 8SE (через HM Land Registry)
@pytest.mark.parametrize(
    "paon, expected_status",
    [
        ("WOODLANDS", "CONFIRMED"),
        ("", "STREET_OK"),
    ],
)
def test_k1_woodlands_vyse_road_boughton_lr(monkeypatch, paon, expected_status):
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
            }
        },
        lr_rows_map={
            "NN2 8SE": [
                {
                    "paon": paon,
                    "street": "VYSE ROAD",
                    "locality": "BOUGHTON",
                    "town": "NORTHAMPTON",
                    "pc": "NN2 8SE",
                }
            ]
        },
    )
    res = asyncio.run(
        address.verify_address("Woodlands vyse road boughton, Northampton, NN2 8SE")
    )
    assert res.status == expected_status
    assert res.formatted == "Woodlands, Vyse Road, Boughton, NORTHAMPTON, NN2 8SE"
    _assert_royal_mail_segments(res.formatted)


# К1: Woodlands vyse road boughton, Northampton, NN2 8SE (через OSM fallback)
def test_k1_woodlands_vyse_road_boughton_osm(monkeypatch):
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
            }
        },
        osm_map={"NN2 8SE": ("Vyse Road", False, "", "Northampton")},
    )
    res = asyncio.run(
        address.verify_address("Woodlands vyse road boughton, Northampton, NN2 8SE")
    )
    assert res.status == "STREET_OK"
    assert res.formatted == "Woodlands, Vyse Road, Boughton, NORTHAMPTON, NN2 8SE"
    _assert_royal_mail_segments(res.formatted)


# К1: Tandridge D'Urton Lane, Broughton preston, PR3 5LD
def test_k1_tandridge_durton_lane_broughton_preston(monkeypatch):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "1")
    _mock_network(
        monkeypatch,
        pc_info_map={
            "PR3 5LD": {
                "postcode": "PR3 5LD",
                "latitude": 53.805,
                "longitude": -2.725,
                "admin_district": "Preston",
                "parish": "Broughton",
            }
        },
        osm_map={"PR3 5LD": ("D'Urton Lane", False, "", "Preston")},
    )
    res = asyncio.run(
        address.verify_address("Tandridge D'Urton Lane, Broughton preston, PR3 5LD")
    )
    assert res.status in {"CONFIRMED", "STREET_OK"}
    assert res.formatted == "Tandridge, D'Urton Lane, Broughton, PRESTON, PR3 5LD"
    _assert_royal_mail_segments(res.formatted)


# К2: Название дома/квартиры отдельным сегментом перед улицей
@pytest.mark.parametrize(
    "raw, pc, pc_info, street_osm, expected",
    [
        (
            "Hambleton View, Bedale Lane, Bedale, DL8 1AA",
            "DL8 1AA",
            {"postcode": "DL8 1AA", "latitude": 54.289, "longitude": -1.592, "admin_district": "North Yorkshire"},
            "Bedale Lane",
            "Hambleton View, Bedale Lane, BEDALE, DL8 1AA",
        ),
        (
            "Lincoln House, Clarence Drive, Harrogate, HG1 2AA",
            "HG1 2AA",
            {"postcode": "HG1 2AA", "latitude": 53.992, "longitude": -1.542, "admin_district": "North Yorkshire"},
            "Clarence Drive",
            "Lincoln House, Clarence Drive, HARROGATE, HG1 2AA",
        ),
        (
            "Flat 16, Stephenson House, Townmead Road, London, SW6 2AA",
            "SW6 2AA",
            {"postcode": "SW6 2AA", "latitude": 51.468, "longitude": -0.191, "admin_district": "Hammersmith and Fulham"},
            "Townmead Road",
            "Flat 16, Stephenson House, Townmead Road, LONDON, SW6 2AA",
        ),
        (
            "holly cottage, kings end road, Bicester, OX26 2AA",
            "OX26 2AA",
            {"postcode": "OX26 2AA", "latitude": 51.898, "longitude": -1.152, "admin_district": "Cherwell"},
            "Kings End Road",
            "Holly Cottage, Kings End Road, BICESTER, OX26 2AA",
        ),
    ],
)
def test_k2_house_name_separate_segment(monkeypatch, raw, pc, pc_info, street_osm, expected):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "1")
    _mock_network(
        monkeypatch,
        pc_info_map={pc: pc_info},
        osm_map={pc: (street_osm, False, "", "")},
    )
    res = asyncio.run(address.verify_address(raw))
    assert res.status in {"CONFIRMED", "STREET_OK"}
    assert res.formatted == expected
    _assert_royal_mail_segments(res.formatted)


# К3: Запятая после номера дома
def test_k3_comma_after_house_number(monkeypatch):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "1")
    _mock_network(
        monkeypatch,
        pc_info_map={
            "SA1 1AA": {
                "postcode": "SA1 1AA",
                "latitude": 51.621,
                "longitude": -3.943,
                "admin_district": "Swansea",
            }
        },
        osm_map={"SA1 1AA": ("St. David's Road", True, "SA1 1AA", "Swansea")},
    )
    res = asyncio.run(address.verify_address("86, St. David's Road, Swansea, SA1 1AA"))
    assert res.status == "CONFIRMED"
    assert res.formatted == "86 St. David's Road, SWANSEA, SA1 1AA"
    _assert_royal_mail_segments(res.formatted)


# К3: Диапазон номеров дома
@pytest.mark.parametrize(
    "raw, expected",
    [
        ("30-32 high street, London, W1D 1AA", "30-32 High Street, LONDON, W1D 1AA"),
        ("30 - 32A High Street, London, W1D 1AA", "30-32A High Street, LONDON, W1D 1AA"),
    ],
)
def test_k3_house_number_range(monkeypatch, raw, expected):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "1")
    _mock_network(
        monkeypatch,
        pc_info_map={
            "W1D 1AA": {
                "postcode": "W1D 1AA",
                "latitude": 51.514,
                "longitude": -0.132,
                "admin_district": "Westminster",
            }
        },
        osm_map={"W1D 1AA": ("High Street", True, "W1D 1AA", "London")},
    )
    res = asyncio.run(address.verify_address(raw))
    assert res.status == "CONFIRMED"
    assert res.formatted == expected
    _assert_royal_mail_segments(res.formatted)


# К4 + QA-1: Склеенные поля от normalizer.py + дополнение flat без дублирования
@pytest.mark.parametrize(
    "person, pc_info, osm_entry, expected_addr",
    [
        (
            Person(
                first_name="John",
                last_name="Smith",
                gender="M",
                dob="01.02.1980",
                address="Woodlands vyse road boughton, Northampton, NN2 8SE",
                addr_flat="",
                addr_number="",
                addr_street="Woodlands vyse road boughton",
                addr_town="Northampton",
                addr_postcode="NN2 8SE",
            ),
            {"postcode": "NN2 8SE", "latitude": 52.275, "longitude": -0.903, "admin_district": "West Northamptonshire", "parish": "Boughton"},
            ("Vyse Road", False, "", "Northampton"),
            "Woodlands, Vyse Road, Boughton, NORTHAMPTON, NN2 8SE",
        ),
        (
            Person(
                first_name="John",
                last_name="Smith",
                gender="M",
                dob="01.02.1980",
                address="30-32 High Street, London, W1D 1AA",
                addr_flat="",
                addr_number="",
                addr_street="30-32 High Street",
                addr_town="London",
                addr_postcode="W1D 1AA",
            ),
            {"postcode": "W1D 1AA", "latitude": 51.514, "longitude": -0.132, "admin_district": "Westminster"},
            ("High Street", True, "W1D 1AA", "London"),
            "30-32 High Street, LONDON, W1D 1AA",
        ),
        (
            Person(
                first_name="John",
                last_name="Smith",
                gender="M",
                dob="01.02.1980",
                address="86, St. David's Road, Swansea, SA1 1AA",
                addr_flat="",
                addr_number="",
                addr_street="86, St. David's Road",
                addr_town="Swansea",
                addr_postcode="SA1 1AA",
            ),
            {"postcode": "SA1 1AA", "latitude": 51.621, "longitude": -3.943, "admin_district": "Swansea"},
            ("St. David's Road", True, "SA1 1AA", "Swansea"),
            "86 St. David's Road, SWANSEA, SA1 1AA",
        ),
        (
            Person(
                first_name="John",
                last_name="Smith",
                gender="M",
                dob="01.02.1980",
                address="Flat 16, Stephenson House, Townmead Road, London, SW6 2AA",
                addr_flat="Flat 16",
                addr_number="",
                addr_street="Stephenson House, Townmead Road",
                addr_town="London",
                addr_postcode="SW6 2AA",
            ),
            {"postcode": "SW6 2AA", "latitude": 51.468, "longitude": -0.191, "admin_district": "Hammersmith and Fulham"},
            ("Townmead Road", False, "", "London"),
            "Flat 16, Stephenson House, Townmead Road, LONDON, SW6 2AA",
        ),
        (
            Person(
                first_name="John",
                last_name="Smith",
                gender="M",
                dob="01.02.1980",
                address="Flat 16, Stephenson House, Townmead Road, London, SW6 2AA",
                addr_flat="Flat 16",
                addr_number="",
                addr_street="Flat 16, Stephenson House, Townmead Road",
                addr_town="London",
                addr_postcode="SW6 2AA",
            ),
            {"postcode": "SW6 2AA", "latitude": 51.468, "longitude": -0.191, "admin_district": "Hammersmith and Fulham"},
            ("Townmead Road", False, "", "London"),
            "Flat 16, Stephenson House, Townmead Road, LONDON, SW6 2AA",
        ),
    ],
)
def test_k4_normalizer_glued_street_fields(monkeypatch, person, pc_info, osm_entry, expected_addr):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "1")
    pc = person.addr_postcode
    _mock_network(
        monkeypatch,
        pc_info_map={pc: pc_info},
        osm_map={pc: osm_entry},
    )
    block, _, _, _ = asyncio.run(build_block_details(person))
    assert "❌ АДРЕС НЕ НАЙДЕН" not in block
    assert f"ADRESS: {html.escape(expected_addr)}" in block
    _assert_royal_mail_segments(expected_addr)


# QA-2: _osm_check шаг 3 сохраняет CONFIRMED при совпадении addr:housenumber + addr:street == matched
def test_qa2_osm_overpass_subphrase_preserves_confirmed(monkeypatch):
    class _FakeResp:
        status_code = 200

        def __init__(self, payload):
            self._payload = payload

        def json(self):
            return self._payload

    async def fake_nominatim(client, params):
        return []

    async def fake_get(client, url, **kw):
        return _FakeResp(
            {
                "elements": [
                    {"tags": {"highway": "residential", "name": "High Street"}},
                    {
                        "tags": {
                            "addr:housenumber": "30 - 32",
                            "addr:street": "High Street",
                            "addr:postcode": "W1D 1AA",
                            "addr:city": "London",
                        }
                    },
                ]
            }
        )

    monkeypatch.setattr(address, "_nominatim", fake_nominatim)
    monkeypatch.setattr(address, "_get", fake_get)

    found, house, house_pc, house_town = asyncio.run(
        address._osm_check(None, 51.514, -0.132, "30-32", "Somehouse High Street", "W1D 1AA", "London")
    )
    assert found == "High Street"
    assert house is True
    assert house_pc == "W1D 1AA"
    assert house_town == "London"


# К6: Существующие форматы без регрессий
@pytest.mark.parametrize(
    "raw, pc, pc_info, street_osm, house_found, expected",
    [
        (
            "10 Downing Street, London, SW1A 2AA",
            "SW1A 2AA",
            {"postcode": "SW1A 2AA", "latitude": 51.503, "longitude": -0.127, "admin_district": "Westminster"},
            "Downing Street",
            True,
            "10 Downing Street, LONDON, SW1A 2AA",
        ),
        (
            "Flat 2, 14 High Street, London, W1D 1AA",
            "W1D 1AA",
            {"postcode": "W1D 1AA", "latitude": 51.514, "longitude": -0.132, "admin_district": "Westminster"},
            "High Street",
            True,
            "Flat 2, 14 High Street, LONDON, W1D 1AA",
        ),
        (
            "12A Fleet Street London EC4Y 1AA",
            "EC4Y 1AA",
            {"postcode": "EC4Y 1AA", "latitude": 51.514, "longitude": -0.109, "admin_district": "City of London"},
            "Fleet Street",
            True,
            "12A Fleet Street, LONDON, EC4Y 1AA",
        ),
        (
            "10 Park Lane, London, W1K 1AA",
            "W1K 1AA",
            {"postcode": "W1K 1AA", "latitude": 51.507, "longitude": -0.151, "admin_district": "Westminster"},
            "Park Lane",
            True,
            "10 Park Lane, LONDON, W1K 1AA",
        ),
        (
            "15 High Street North, London, E6 1AA",
            "E6 1AA",
            {"postcode": "E6 1AA", "latitude": 51.539, "longitude": 0.051, "admin_district": "Newham"},
            "High Street North",
            True,
            "15 High Street North, LONDON, E6 1AA",
        ),
    ],
)
def test_k6_existing_formats_no_regression(monkeypatch, raw, pc, pc_info, street_osm, house_found, expected):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "1")
    _mock_network(
        monkeypatch,
        pc_info_map={pc: pc_info},
        osm_map={pc: (street_osm, house_found, pc, "London")},
    )
    res = asyncio.run(address.verify_address(raw))
    assert res.status == "CONFIRMED"
    assert res.formatted == expected
    _assert_royal_mail_segments(res.formatted)
