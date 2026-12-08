import asyncio
import os
import sys
from pathlib import Path

import httpx
import pytest

os.environ.setdefault("BOT_TOKEN", "123456:TEST")
os.environ.setdefault("LLM_API_KEY", "test-key")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import address


def _mock_network(
    monkeypatch,
    *,
    pc_info_map=None,
    osm_map=None,
    lr_rows_map=None,
    ideal_key="",
    paf_rows_map=None,
):
    """Мокает все сетевые вызовы в address.py для офлайн-тестирования."""
    pc_info_map = pc_info_map or {}
    osm_map = osm_map or {}
    lr_rows_map = lr_rows_map or {}
    paf_rows_map = paf_rows_map or {}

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

    monkeypatch.setattr(address, "IDEAL_KEY", ideal_key)
    monkeypatch.setattr(address, "lookup_postcode", fake_lookup_postcode)
    monkeypatch.setattr(address, "_lr_by_postcode", fake_lr_by_postcode)
    monkeypatch.setattr(address, "_lr_by_street", fake_lr_by_street)
    monkeypatch.setattr(address, "_nominatim", fake_nominatim)
    monkeypatch.setattr(address, "_osm_check", fake_osm_check)
    monkeypatch.setattr(address, "_terminated", fake_terminated)

    if ideal_key:
        async def fake_get(client, url, **kw):
            if "api.ideal-postcodes.co.uk" in url:
                pc_clean = url.rstrip("/").split("/")[-1]
                pc_fmt = address.format_postcode(pc_clean)
                rows = paf_rows_map.get(pc_fmt)
                if rows is None:
                    return httpx.Response(404, json={"code": 4040, "message": "Postcode Not Found"})
                return httpx.Response(200, json={"result": rows})
            return httpx.Response(404, json={})

        monkeypatch.setattr(address, "_get", fake_get)


# ------------------------------------------------------------------
# 1. Матрица 11 эталонных адресов (бесплатный режим, офлайн с моками)
# ------------------------------------------------------------------

REFERENCE_11_CASES = [
    (
        1,
        "6 Whitegates Close, Great Notley, Braintree, CM77 7FX, United Kingdom",
        {"CM77 7FX": {"postcode": "CM77 7FX", "latitude": 51.863, "longitude": 0.525, "admin_district": "Braintree", "parish": "Great Notley"}},
        {"CM77 7FX": [{"paon": "6", "street": "WHITEGATES CLOSE", "locality": "GREAT NOTLEY", "town": "BRAINTREE", "pc": "CM77 7FX"}]},
        {},
        "CONFIRMED",
        "6 Whitegates Close, Great Notley, Braintree, CM77 7FX",
    ),
    (
        2,
        "3 Wentworth Road, Chilwell, NG9 4FP, United Kingdom",
        {"NG9 4FP": {"postcode": "NG9 4FP", "latitude": 52.921, "longitude": -1.229, "admin_district": "Broxtowe", "parish": "Broxtowe, unparished area"}},
        {"NG9 4FP": [{"paon": "3", "street": "WENTWORTH ROAD", "locality": "BEESTON", "town": "NOTTINGHAM", "pc": "NG9 4FP"}]},
        {},
        "CONFIRMED",
        "3 Wentworth Road, Beeston, Nottingham, NG9 4FP",
    ),
    (
        3,
        "214 Jockey Road, Boldmere, Sutton Coldfield, England, B73 5XP",
        {"B73 5XP": {"postcode": "B73 5XP", "latitude": 52.556, "longitude": -1.835, "admin_district": "Birmingham", "parish": "Royal Sutton Coldfield"}},
        {"B73 5XP": [{"paon": "214", "street": "JOCKEY ROAD", "locality": "", "town": "SUTTON COLDFIELD", "pc": "B73 5XP"}]},
        {},
        "CONFIRMED",
        "214 Jockey Road, Sutton Coldfield, B73 5XP",
    ),
    (
        4,
        "63 Matthysens Way, St. Mellons (Trowbridge), Cardiff, Wales, CF3 0PL",
        {"CF3 0PL": {"postcode": "CF3 0PL", "latitude": 51.522, "longitude": -3.109, "admin_district": "Cardiff", "parish": "St. Mellons"}},
        {"CF3 0PL": [{"paon": "63", "street": "MATTHYSENS WAY", "locality": "ST MELLONS", "town": "CARDIFF", "pc": "CF3 0PL"}]},
        {},
        "CONFIRMED",
        "63 Matthysens Way, St. Mellons, Cardiff, CF3 0PL",
    ),
    (
        5,
        "211 Ware Road, Hoddesdon, Hertfordshire, EN11 9AF",
        {"EN11 9AF": {"postcode": "EN11 9AF", "latitude": 51.771, "longitude": -0.014, "admin_district": "Broxbourne", "parish": "Broxbourne, unparished area"}},
        {"EN11 9AF": [{"paon": "211", "street": "WARE ROAD", "locality": "", "town": "HODDESDON", "pc": "EN11 9AF"}]},
        {},
        "CONFIRMED",
        "211 Ware Road, Hoddesdon, EN11 9AF",
    ),
    (
        6,
        "Mill House, Hartest, Bury St Edmunds, Suffolk, IP29 4JN",
        {"IP29 4JN": {"postcode": "IP29 4JN", "latitude": 52.143, "longitude": 0.674, "admin_district": "Babergh", "parish": "Hartest"}},
        {"IP29 4JN": [{"paon": "MILL HOUSE", "locality": "HARTEST", "town": "BURY ST EDMUNDS", "pc": "IP29 4JN"}]},
        {},
        "CONFIRMED",
        "Mill House, Hartest, Bury St. Edmunds, IP29 4JN",
    ),
    (
        7,
        "65 Woolmore Road, Birmingham, England, B23 7EB",
        {"B23 7EB": {"postcode": "B23 7EB", "latitude": 52.521, "longitude": -1.848, "admin_district": "Birmingham", "parish": "Birmingham, unparished area"}},
        {"B23 7EB": [{"paon": "65", "street": "WOOLMORE ROAD", "locality": "", "town": "BIRMINGHAM", "pc": "B23 7EB"}]},
        {},
        "CONFIRMED",
        "65 Woolmore Road, Birmingham, B23 7EB",
    ),
    (
        8,
        "Stockmans House, Wilkins Road, Emneth, Wisbech, Cambs, England, PE14 8DQ",
        {"PE14 8DQ": {"postcode": "PE14 8DQ", "latitude": 52.651, "longitude": 0.213, "admin_district": "King's Lynn and West Norfolk", "parish": "Emneth"}},
        {},
        {"PE14 8DQ": ("Wilkins Road", False, "", "Wisbech")},
        "STREET_OK",
        "Stockmans House, Wilkins Road, Emneth, Wisbech, PE14 8DQ",
    ),
    (
        9,
        "Flat 13, Centre Court, 3 High Street,Camberley,GU15 3QU",
        {"GU15 3QU": {"postcode": "GU15 3QU", "latitude": 51.337, "longitude": -0.742, "admin_district": "Surrey Heath", "parish": "Surrey Heath, unparished area"}},
        {"GU15 3QU": [{"paon": "3", "street": "HIGH STREET", "locality": "", "town": "CAMBERLEY", "pc": "GU15 3QU"}]},
        {},
        "CONFIRMED",
        "Flat 13, Centre Court, 3 High Street, Camberley, GU15 3QU",
    ),
    (
        10,
        "Flat 5, Wentwood House, Upper Clapton Road, London, Greater London, E5 9BY",
        {"E5 9BY": {"postcode": "E5 9BY", "latitude": 51.564, "longitude": -0.057, "admin_district": "Hackney", "parish": "Hackney, unparished area"}},
        {"E5 9BY": [{"paon": "WENTWOOD HOUSE", "saon": "FLAT 5", "street": "UPPER CLAPTON ROAD", "locality": "", "town": "LONDON", "pc": "E5 9BY"}]},
        {},
        "CONFIRMED",
        "Flat 5, Wentwood House, Upper Clapton Road, London, E5 9BY",
    ),
    (
        11,
        "FLAT 8, ELM HOUSE, ALLERTON PARK, LEEDS, LS7 4ND",
        {"LS7 4ND": {"postcode": "LS7 4ND", "latitude": 53.825, "longitude": -1.529, "admin_district": "Leeds", "parish": "Leeds, unparished area"}},
        {"LS7 4ND": [{"paon": "ELM HOUSE, 8", "saon": "FLAT 8", "street": "ALLERTON PARK", "locality": "", "town": "LEEDS", "pc": "LS7 4ND"}]},
        {},
        "CONFIRMED",
        "Flat 8, Elm House, 8 Allerton Park, Leeds, LS7 4ND",
    ),
]


@pytest.mark.parametrize(
    "case_id, raw, pc_info_map, lr_rows_map, osm_map, expected_status, expected_formatted",
    REFERENCE_11_CASES,
    ids=[f"case_{c[0]}" for c in REFERENCE_11_CASES],
)
def test_reference_11_addresses_free_mode(
    monkeypatch,
    case_id,
    raw,
    pc_info_map,
    lr_rows_map,
    osm_map,
    expected_status,
    expected_formatted,
):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "0")
    _mock_network(
        monkeypatch,
        pc_info_map=pc_info_map,
        lr_rows_map=lr_rows_map,
        osm_map=osm_map,
    )
    res = asyncio.run(address.verify_address(raw))
    assert res.status == expected_status
    assert res.formatted == expected_formatted


# ------------------------------------------------------------------
# 2. QA-P3: Кейс [9] в режиме PAF (IDEAL_KEY) и в бесплатном режиме
# ------------------------------------------------------------------


def test_case_9_paf_mode_removes_centre_court(monkeypatch):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "0")
    _mock_network(
        monkeypatch,
        pc_info_map={
            "GU15 3QU": {
                "postcode": "GU15 3QU",
                "latitude": 51.337,
                "longitude": -0.742,
                "admin_district": "Surrey Heath",
            }
        },
        ideal_key="test-ideal-key",
        paf_rows_map={
            "GU15 3QU": [
                {
                    "building_number": "3",
                    "building_name": "",
                    "sub_building_name": "Flat 1",
                    "thoroughfare": "High Street",
                    "line_1": "Flat 1",
                    "line_2": "3 High Street",
                    "post_town": "CAMBERLEY",
                    "postcode": "GU15 3QU",
                },
                {
                    "building_number": "3",
                    "building_name": "",
                    "sub_building_name": "Flat 13",
                    "thoroughfare": "High Street",
                    "line_1": "Flat 13",
                    "line_2": "3 High Street",
                    "post_town": "CAMBERLEY",
                    "postcode": "GU15 3QU",
                },
            ]
        },
    )
    res = asyncio.run(
        address.verify_address("Flat 13, Centre Court, 3 High Street,Camberley,GU15 3QU")
    )
    assert res.status == "VERIFIED"
    assert res.formatted == "Flat 13, 3 High Street, Camberley, GU15 3QU"


def test_case_9_free_mode_without_saon_in_lr(monkeypatch):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "0")
    _mock_network(
        monkeypatch,
        pc_info_map={
            "GU15 3QU": {
                "postcode": "GU15 3QU",
                "latitude": 51.337,
                "longitude": -0.742,
                "admin_district": "Surrey Heath",
                "parish": "Surrey Heath, unparished area",
            }
        },
        lr_rows_map={
            "GU15 3QU": [
                {
                    "paon": "3",
                    "street": "HIGH STREET",
                    "locality": "",
                    "town": "CAMBERLEY",
                    "pc": "GU15 3QU",
                }
            ]
        },
        ideal_key="",
    )
    res = asyncio.run(
        address.verify_address("Flat 13, Centre Court, 3 High Street,Camberley,GU15 3QU")
    )
    assert res.status == "CONFIRMED"
    assert res.formatted == "Flat 13, Centre Court, 3 High Street, Camberley, GU15 3QU"


# ------------------------------------------------------------------
# 3. Узел 1: Страны UK до и после посткода
# ------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw, pc, expected_town, expected_locality",
    [
        ("63 Matthysens Way, St. Mellons, Cardiff, Wales, CF3 0PL", "CF3 0PL", "Cardiff", "St. Mellons"),
        ("65 Woolmore Road, Birmingham, England, B23 7EB", "B23 7EB", "Birmingham", ""),
        ("10 Princes Street, Edinburgh, Scotland, EH2 2AN", "EH2 2AN", "Edinburgh", ""),
        ("1 Donegall Square, Belfast, Northern Ireland, BT1 5GS", "BT1 5GS", "Belfast", ""),
        ("10 Downing Street, London, United Kingdom, SW1A 2AA", "SW1A 2AA", "London", ""),
        ("10 Downing Street, London, UK, SW1A 2AA", "SW1A 2AA", "London", ""),
        ("10 Downing Street, London, GB, SW1A 2AA", "SW1A 2AA", "London", ""),
    ],
)
def test_parse_uk_countries_before_postcode(raw, pc, expected_town, expected_locality):
    _, _, _, town, locality = address._parse_address_inputs(
        raw, "", "", "", "", "", pc
    )
    assert town == expected_town
    assert locality == expected_locality


def test_scotland_and_ni_countries_end_to_end(monkeypatch):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "0")
    _mock_network(
        monkeypatch,
        pc_info_map={
            "EH2 2AN": {"postcode": "EH2 2AN", "latitude": 55.953, "longitude": -3.196, "admin_district": "City of Edinburgh"},
            "BT1 5GS": {"postcode": "BT1 5GS", "latitude": 54.596, "longitude": -5.930, "admin_district": "Belfast"},
        },
        osm_map={
            "EH2 2AN": ("Princes Street", True, "EH2 2AN", "Edinburgh"),
            "BT1 5GS": ("Donegall Square North", True, "BT1 5GS", "Belfast"),
        },
    )
    res_sc = asyncio.run(address.verify_address("10 Princes Street, Edinburgh, Scotland, EH2 2AN"))
    assert res_sc.status == "CONFIRMED"
    assert res_sc.formatted == "10 Princes Street, Edinburgh, EH2 2AN"

    res_ni = asyncio.run(address.verify_address("1 Donegall Square North, Belfast, Northern Ireland, BT1 5GS"))
    assert res_ni.status == "CONFIRMED"
    assert res_ni.formatted == "1 Donegall Square North, Belfast, BT1 5GS"


# ------------------------------------------------------------------
# 4. Узел 2 + QA-P1 + QA-P2: Защита от St -> Street и сельские адреса
# ------------------------------------------------------------------


@pytest.mark.parametrize(
    "street_in, expected_expanded",
    [
        ("86, St. David's Road", "86, St. David's Road"),
        ("St. John's Road", "St. John's Road"),
        ("St. Helens", "St. Helens"),
        ("High St.", "High street"),
        ("High St", "High street"),
        ("5 St. James's St", "5 St. James's street"),
        ("High St. North", "High street North"),
    ],
)
def test_expand_preserves_prefix_saint_dot_and_expands_suffix_st(street_in, expected_expanded):
    assert address._expand(street_in) == expected_expanded


@pytest.mark.parametrize(
    "raw, pc, exp_flat, exp_num, exp_street, exp_town, exp_loc",
    [
        ("86, St. David's Road, Swansea, SA1 1AA", "SA1 1AA", "", "86", "St. David's Road", "Swansea", ""),
        ("12 St. John's Road, Watford, WD17 1PY", "WD17 1PY", "", "12", "St. John's Road", "Watford", ""),
        ("4 Church Road, Rainford, St. Helens, WA11 8HS", "WA11 8HS", "", "4", "Church Road", "St. Helens", "Rainford"),
        ("10 High St, London, SW1A 1AA", "SW1A 1AA", "", "10", "High St", "London", ""),
        ("5 St. James's St, London, SW1A 1EF", "SW1A 1EF", "", "5", "St. James's St", "London", ""),
        ("Mill House, Hartest, Bury St Edmunds, Suffolk, IP29 4JN", "IP29 4JN", "Mill House", "", "", "Bury St Edmunds", "Hartest"),
        ("The Cottage, St. Mellons, Cardiff, CF3 0PL", "CF3 0PL", "The Cottage", "", "", "Cardiff", "St. Mellons"),
        ("10 London Road, St Albans, AL1 1NG", "AL1 1NG", "", "10", "London Road", "St Albans", ""),
    ],
)
def test_parse_saint_streets_and_towns(raw, pc, exp_flat, exp_num, exp_street, exp_town, exp_loc):
    flat, number, street, town, locality = address._parse_address_inputs(
        raw, "", "", "", "", "", pc
    )
    assert flat == exp_flat
    assert number == exp_num
    assert street == exp_street
    assert town == exp_town
    assert locality == exp_loc


def test_lr_query_uses_optional_street(monkeypatch):
    captured = {}

    class DummyClient:
        async def get(self, url, params=None, headers=None, timeout=None):
            captured["query"] = params["query"]
            return httpx.Response(200, json={"results": {"bindings": []}})

    monkeypatch.setattr(address, "_LR_CACHE", {})
    monkeypatch.setattr(address, "_LR_DOWN_UNTIL", 0.0)
    monkeypatch.setattr(address, "_LR_CONSECUTIVE_FAILS", 0)
    asyncio.run(address._lr_by_postcode(DummyClient(), "IP29 4JN"))
    assert "OPTIONAL{?a lrcommon:street ?street}" in captured["query"]


# ------------------------------------------------------------------
# 5. Узел 3: Приоритет lr_locality, удаление скобок, канонизация St.
# ------------------------------------------------------------------


def test_lr_locality_overrides_wrong_user_locality():
    loc, town = address._resolve_locality_and_town(
        "NG9 4FP",
        town_in="Chilwell",
        locality_in="Chilwell",
        lr_town="NOTTINGHAM",
        lr_locality="BEESTON",
        pc_info={"admin_district": "Broxtowe", "parish": "Broxtowe, unparished area"},
        lr_matched=True,
    )
    assert loc == "Beeston"
    assert town == "Nottingham"


def test_clean_locality_brackets_and_saint_dot():
    loc, town = address._resolve_locality_and_town(
        "CF3 0PL",
        town_in="Cardiff",
        locality_in="St. Mellons (Trowbridge)",
        lr_town="CARDIFF",
        lr_locality="ST MELLONS",
        pc_info={"admin_district": "Cardiff", "parish": "St. Mellons"},
        lr_matched=True,
    )
    assert loc == "St. Mellons"
    assert town == "Cardiff"


# ------------------------------------------------------------------
# 6. Узел 4 + QA-P2: Составной paon (без saon и с несколькими saon)
# ------------------------------------------------------------------


@pytest.mark.parametrize(
    "paon, expected",
    [
        ("ELM HOUSE, 8", ("ELM HOUSE", "8")),
        ("BIRCH HOUSE, 4A", ("BIRCH HOUSE", "4A")),
        ("8, ELM HOUSE", ("ELM HOUSE", "8")),
        ("MILL HOUSE", ("MILL HOUSE", "")),
        ("8", ("", "8")),
    ],
)
def test_split_compound_paon(paon, expected):
    assert address._split_compound_paon(paon) == expected


def test_lr_match_compound_paon_multiple_saon_and_no_saon():
    rows_multi = [
        {"paon": "ELM HOUSE, 8", "saon": "FLAT 1", "street": "ALLERTON PARK"},
        {"paon": "ELM HOUSE, 8", "saon": "FLAT 8", "street": "ALLERTON PARK"},
    ]
    best, hit, _ = address._lr_match(rows_multi, "FLAT 8, ELM HOUSE", "", "Allerton Park")
    assert best == "ALLERTON PARK"
    assert hit is not None
    assert hit["saon"] == "FLAT 8"

    rows_no_saon = [
        {"paon": "ELM HOUSE, 8", "street": "ALLERTON PARK"},
    ]
    best2, hit2, _ = address._lr_match(rows_no_saon, "ELM HOUSE", "", "Allerton Park")
    assert best2 == "ALLERTON PARK"
    assert hit2 is not None
    assert hit2["paon"] == "ELM HOUSE, 8"


# ------------------------------------------------------------------
# 7. Узел 5: Устойчивость _lr_query (повторы и cooldown после 3 сбоев)
# ------------------------------------------------------------------


def test_lr_query_retries_on_single_timeout_without_ban(monkeypatch):
    calls = {"n": 0}

    class FlakyClient:
        async def get(self, url, params=None, headers=None, timeout=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise httpx.ReadTimeout("timed out")
            return httpx.Response(
                200,
                json={
                    "results": {
                        "bindings": [
                            {
                                "paon": {"value": "65"},
                                "street": {"value": "WOOLMORE ROAD"},
                                "town": {"value": "BIRMINGHAM"},
                                "pc": {"value": "B23 7EB"},
                            }
                        ]
                    }
                },
            )

    monkeypatch.setattr(address, "_LR_CACHE", {})
    monkeypatch.setattr(address, "_LR_DOWN_UNTIL", 0.0)
    monkeypatch.setattr(address, "_LR_CONSECUTIVE_FAILS", 0)
    rows = asyncio.run(address._lr_by_postcode(FlakyClient(), "B23 7EB"))
    assert calls["n"] == 2
    assert len(rows) == 1
    assert address._LR_CONSECUTIVE_FAILS == 0
    assert address._LR_DOWN_UNTIL == 0.0


def test_lr_query_cooldown_after_three_consecutive_failures(monkeypatch):
    class DeadClient:
        async def get(self, url, params=None, headers=None, timeout=None):
            raise httpx.ReadTimeout("timed out")

    monkeypatch.setattr(address, "_LR_CACHE", {})
    monkeypatch.setattr(address, "_LR_DOWN_UNTIL", 0.0)
    monkeypatch.setattr(address, "_LR_CONSECUTIVE_FAILS", 0)

    for i in range(3):
        rows = asyncio.run(address._lr_query(DeadClient(), '?a lrcommon:postcode "X1" .', f"k:{i}"))
        assert rows == []

    assert address._LR_CONSECUTIVE_FAILS >= 3
    assert address._LR_DOWN_UNTIL > 0.0
