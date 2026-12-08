import asyncio
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

os.environ.setdefault("BOT_TOKEN", "123456:TEST")
os.environ.setdefault("LLM_API_KEY", "test-key")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import address
import bot
import normalizer
import prompts
from batch_store import BatchStore
from schemas import Person


def _mock_network(
    monkeypatch,
    *,
    pc_info_map=None,
    osm_map=None,
    lr_rows_map=None,
):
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


REFERENCE_11_FULL = [
    (
        1,
        "6 Whitegates Close, Great Notley, Braintree, CM77 7FX, United Kingdom",
        {"CM77 7FX": {"postcode": "CM77 7FX", "latitude": 51.863, "longitude": 0.525, "admin_district": "Braintree", "parish": "Great Notley"}},
        {"CM77 7FX": [{"paon": "6", "street": "WHITEGATES CLOSE", "locality": "GREAT NOTLEY", "town": "BRAINTREE", "pc": "CM77 7FX"}]},
        {},
        "6 Whitegates Close, Great Notley, Braintree, CM77 7FX",
        {"addr_flat": "", "addr_number": "6", "addr_street": "Whitegates Close", "addr_locality": "Great Notley", "addr_town": "Braintree", "addr_postcode": "CM77 7FX"},
    ),
    (
        2,
        "3 Wentworth Road, Chilwell, NG9 4FP, United Kingdom",
        {"NG9 4FP": {"postcode": "NG9 4FP", "latitude": 52.921, "longitude": -1.229, "admin_district": "Broxtowe", "parish": "Broxtowe, unparished area", "admin_ward": "Chilwell West", "bua": "Beeston (Broxtowe)"}},
        {"NG9 4FP": [{"paon": "3", "street": "WENTWORTH ROAD", "locality": "BEESTON", "town": "NOTTINGHAM", "pc": "NG9 4FP"}]},
        {},
        "3 Wentworth Road, Beeston, Nottingham, NG9 4FP",
        {"addr_flat": "", "addr_number": "3", "addr_street": "Wentworth Road", "addr_locality": "Chilwell", "addr_town": "", "addr_postcode": "NG9 4FP"},
    ),
    (
        3,
        "214 Jockey Road, Boldmere, Sutton Coldfield, England, B73 5XP",
        {"B73 5XP": {"postcode": "B73 5XP", "latitude": 52.556, "longitude": -1.835, "admin_district": "Birmingham", "parish": "Royal Sutton Coldfield"}},
        {"B73 5XP": [{"paon": "214", "street": "JOCKEY ROAD", "locality": "", "town": "SUTTON COLDFIELD", "pc": "B73 5XP"}]},
        {},
        "214 Jockey Road, Sutton Coldfield, B73 5XP",
        {"addr_flat": "", "addr_number": "214", "addr_street": "Jockey Road", "addr_locality": "Boldmere", "addr_town": "Sutton Coldfield", "addr_postcode": "B73 5XP"},
    ),
    (
        4,
        "63 Matthysens Way, St. Mellons (Trowbridge), Cardiff, Wales, CF3 0PL",
        {"CF3 0PL": {"postcode": "CF3 0PL", "latitude": 51.522, "longitude": -3.109, "admin_district": "Cardiff", "parish": "St. Mellons"}},
        {"CF3 0PL": [{"paon": "63", "street": "MATTHYSENS WAY", "locality": "ST MELLONS", "town": "CARDIFF", "pc": "CF3 0PL"}]},
        {},
        "63 Matthysens Way, St. Mellons, Cardiff, CF3 0PL",
        {"addr_flat": "", "addr_number": "63", "addr_street": "Matthysens Way", "addr_locality": "St. Mellons", "addr_town": "Cardiff", "addr_postcode": "CF3 0PL"},
    ),
    (
        5,
        "211 Ware Road, Hoddesdon, Hertfordshire, EN11 9AF",
        {"EN11 9AF": {"postcode": "EN11 9AF", "latitude": 51.771, "longitude": -0.014, "admin_district": "Broxbourne", "parish": "Broxbourne, unparished area"}},
        {"EN11 9AF": [{"paon": "211", "street": "WARE ROAD", "locality": "", "town": "HODDESDON", "pc": "EN11 9AF"}]},
        {},
        "211 Ware Road, Hoddesdon, EN11 9AF",
        {"addr_flat": "", "addr_number": "211", "addr_street": "Ware Road", "addr_locality": "", "addr_town": "Hoddesdon", "addr_postcode": "EN11 9AF"},
    ),
    (
        6,
        "Mill House, Hartest, Bury St Edmunds, Suffolk, IP29 4JN",
        {"IP29 4JN": {"postcode": "IP29 4JN", "latitude": 52.143, "longitude": 0.674, "admin_district": "Babergh", "parish": "Hartest"}},
        {"IP29 4JN": [{"paon": "MILL HOUSE", "locality": "HARTEST", "town": "BURY ST EDMUNDS", "pc": "IP29 4JN"}]},
        {},
        "Mill House, Hartest, Bury St. Edmunds, IP29 4JN",
        {"addr_flat": "Mill House", "addr_number": "", "addr_street": "", "addr_locality": "Hartest", "addr_town": "Bury St Edmunds", "addr_postcode": "IP29 4JN"},
    ),
    (
        7,
        "65 Woolmore Road, Birmingham, England, B23 7EB",
        {"B23 7EB": {"postcode": "B23 7EB", "latitude": 52.521, "longitude": -1.848, "admin_district": "Birmingham", "parish": "Birmingham, unparished area"}},
        {"B23 7EB": [{"paon": "65", "street": "WOOLMORE ROAD", "locality": "", "town": "BIRMINGHAM", "pc": "B23 7EB"}]},
        {},
        "65 Woolmore Road, Birmingham, B23 7EB",
        {"addr_flat": "", "addr_number": "65", "addr_street": "Woolmore Road", "addr_locality": "", "addr_town": "Birmingham", "addr_postcode": "B23 7EB"},
    ),
    (
        8,
        "Stockmans House, Wilkins Road, Emneth, Wisbech, Cambs, England, PE14 8DQ",
        {"PE14 8DQ": {"postcode": "PE14 8DQ", "latitude": 52.651, "longitude": 0.213, "admin_district": "King's Lynn and West Norfolk", "parish": "Emneth"}},
        {},
        {"PE14 8DQ": ("Wilkins Road", False, "", "Wisbech")},
        "Stockmans House, Wilkins Road, Emneth, Wisbech, PE14 8DQ",
        {"addr_flat": "Stockmans House", "addr_number": "", "addr_street": "Wilkins Road", "addr_locality": "Emneth", "addr_town": "Wisbech", "addr_postcode": "PE14 8DQ"},
    ),
    (
        9,
        "Flat 13, Centre Court, 3 High Street,Camberley,GU15 3QU",
        {"GU15 3QU": {"postcode": "GU15 3QU", "latitude": 51.337, "longitude": -0.742, "admin_district": "Surrey Heath", "parish": "Surrey Heath, unparished area"}},
        {"GU15 3QU": [{"paon": "3", "street": "HIGH STREET", "locality": "", "town": "CAMBERLEY", "pc": "GU15 3QU"}]},
        {},
        "Flat 13, Centre Court, 3 High Street, Camberley, GU15 3QU",
        {"addr_flat": "Flat 13, Centre Court", "addr_number": "3", "addr_street": "High Street", "addr_locality": "", "addr_town": "Camberley", "addr_postcode": "GU15 3QU"},
    ),
    (
        10,
        "Flat 5, Wentwood House, Upper Clapton Road, London, Greater London, E5 9BY",
        {"E5 9BY": {"postcode": "E5 9BY", "latitude": 51.564, "longitude": -0.057, "admin_district": "Hackney", "parish": "Hackney, unparished area"}},
        {"E5 9BY": [{"paon": "WENTWOOD HOUSE", "saon": "FLAT 5", "street": "UPPER CLAPTON ROAD", "locality": "", "town": "LONDON", "pc": "E5 9BY"}]},
        {},
        "Flat 5, Wentwood House, Upper Clapton Road, London, E5 9BY",
        {"addr_flat": "Flat 5, Wentwood House", "addr_number": "", "addr_street": "Upper Clapton Road", "addr_locality": "", "addr_town": "London", "addr_postcode": "E5 9BY"},
    ),
    (
        11,
        "FLAT 8, ELM HOUSE, ALLERTON PARK, LEEDS, LS7 4ND",
        {"LS7 4ND": {"postcode": "LS7 4ND", "latitude": 53.825, "longitude": -1.529, "admin_district": "Leeds", "parish": "Leeds, unparished area"}},
        {"LS7 4ND": [{"paon": "ELM HOUSE, 8", "saon": "FLAT 8", "street": "ALLERTON PARK", "locality": "", "town": "LEEDS", "pc": "LS7 4ND"}]},
        {},
        "Flat 8, Elm House, 8 Allerton Park, Leeds, LS7 4ND",
        {"addr_flat": "Flat 8, Elm House", "addr_number": "", "addr_street": "Allerton Park", "addr_locality": "", "addr_town": "Leeds", "addr_postcode": "LS7 4ND"},
    ),
]


def _make_message(text: str, user_id: int = 1001):
    return SimpleNamespace(
        text=text,
        from_user=SimpleNamespace(id=user_id),
        chat=SimpleNamespace(id=2001),
        bot=SimpleNamespace(send_chat_action=AsyncMock()),
        answer=AsyncMock(),
    )


def _setup_bot_mocks(monkeypatch, *, extract_people_fn=None, batch_store=None):
    monkeypatch.setattr(bot, "_allowed", lambda m: True)
    monkeypatch.setattr(bot, "batch_store", batch_store or BatchStore(today_fn=lambda: "2026-12-08"))
    if extract_people_fn is not None:
        monkeypatch.setattr(bot, "extract_people", extract_people_fn)


@pytest.mark.parametrize(
    "case_id, raw, pc_info_map, lr_rows_map, osm_map, expected_formatted, _fields",
    REFERENCE_11_FULL,
    ids=[f"case_{c[0]}" for c in REFERENCE_11_FULL],
)
def test_k1_on_text_single_bare_addresses_all_11(
    monkeypatch,
    case_id,
    raw,
    pc_info_map,
    lr_rows_map,
    osm_map,
    expected_formatted,
    _fields,
):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "0")
    _mock_network(
        monkeypatch,
        pc_info_map=pc_info_map,
        lr_rows_map=lr_rows_map,
        osm_map=osm_map,
    )
    _setup_bot_mocks(monkeypatch, extract_people_fn=AsyncMock(return_value=[]))

    msg = _make_message(raw)
    asyncio.run(bot.on_text(msg))

    msg.answer.assert_awaited_once()
    reply_text = msg.answer.call_args.args[0]
    reply_markup = msg.answer.call_args.kwargs.get("reply_markup")

    assert "Ничего не нашёл" not in reply_text
    assert f"ADRESS: {expected_formatted}" in reply_text
    assert "FIRST NAME:" not in reply_text
    assert "LAST NAME:" not in reply_text
    assert "DOB:" not in reply_text
    assert "NUMBER DL:" not in reply_text
    assert "DL не сгенерирован" not in reply_text
    assert reply_markup == bot._clean_kb()


def test_k1_on_text_llm_error_falls_back_for_bare_address(monkeypatch):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "0")
    case = REFERENCE_11_FULL[3]  # #4 Cardiff
    _mock_network(
        monkeypatch,
        pc_info_map=case[2],
        lr_rows_map=case[3],
        osm_map=case[4],
    )
    _setup_bot_mocks(monkeypatch, extract_people_fn=AsyncMock(side_effect=RuntimeError("429 rate limit")))

    msg = _make_message(case[1])
    asyncio.run(bot.on_text(msg))

    msg.answer.assert_awaited_once()
    reply_text = msg.answer.call_args.args[0]
    assert f"ADRESS: {case[5]}" in reply_text
    assert "LLM сейчас недоступна" not in reply_text


@pytest.mark.parametrize("text", ["привет", "какой статус?", "12345", "NG9 4FP", "SW1A 2AA, United Kingdom"])
def test_k2_non_address_text_returns_nothing_found(monkeypatch, text):
    _setup_bot_mocks(monkeypatch, extract_people_fn=AsyncMock(return_value=[]))
    msg = _make_message(text)
    asyncio.run(bot.on_text(msg))

    msg.answer.assert_awaited_once()
    assert "Ничего не нашёл" in msg.answer.call_args.args[0]


def test_k2_llm_error_on_non_address_keeps_llm_error_message(monkeypatch):
    _setup_bot_mocks(monkeypatch, extract_people_fn=AsyncMock(side_effect=RuntimeError("timeout")))
    msg = _make_message("привет")
    asyncio.run(bot.on_text(msg))

    msg.answer.assert_awaited_once()
    assert "LLM сейчас недоступна" in msg.answer.call_args.args[0]


def test_k2_reply_buttons_and_person_flow_and_batch_mode(monkeypatch):
    extract_mock = AsyncMock(return_value=[])
    _setup_bot_mocks(monkeypatch, extract_people_fn=extract_mock)

    for btn in bot.REPLY_BUTTON_TEXTS:
        msg = _make_message(btn)
        asyncio.run(bot.on_text(msg))
        msg.answer.assert_not_awaited()
    extract_mock.assert_not_awaited()

    # Normal person with name + DOB + address
    case = REFERENCE_11_FULL[0]
    _mock_network(monkeypatch, pc_info_map=case[2], lr_rows_map=case[3], osm_map=case[4])
    person = Person(
        title="Mr",
        gender="M",
        name_tokens=["John", "Smith"],
        surname_guess="Smith",
        first_name="John",
        last_name="Smith",
        dob="01.02.1980",
        address=case[1],
    )
    _setup_bot_mocks(monkeypatch, extract_people_fn=AsyncMock(return_value=[person]))
    msg = _make_message("Mr John Smith 01/02/1980 " + case[1])
    asyncio.run(bot.on_text(msg))

    out = msg.answer.call_args.args[0]
    assert "FIRST NAME: Mr John" in out
    assert "LAST NAME: SMITH" in out
    assert "DOB: 01.02.1980" in out
    assert "NUMBER DL:" in out
    assert f"ADRESS: {case[5]}" in out

    # Batch /match mode with bare address
    bstore = BatchStore(today_fn=lambda: "2026-12-08")
    bstore.get_or_create(1001)
    _setup_bot_mocks(monkeypatch, extract_people_fn=AsyncMock(return_value=[]), batch_store=bstore)
    msg_batch = _make_message(case[1])
    asyncio.run(bot.on_text(msg_batch))
    session = bstore.get_active(1001)
    assert len(session.records) == 1
    assert session.records[0].clean_block == f"ADRESS: {case[5]}"


def test_k3_bare_address_list_11_and_multiline_and_clean_blocks(monkeypatch):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "0")
    pc_info_map = {}
    lr_rows_map = {}
    osm_map = {}
    for c in REFERENCE_11_FULL:
        pc_info_map.update(c[2])
        lr_rows_map.update(c[3])
        osm_map.update(c[4])
    _mock_network(monkeypatch, pc_info_map=pc_info_map, lr_rows_map=lr_rows_map, osm_map=osm_map)
    _setup_bot_mocks(monkeypatch, extract_people_fn=AsyncMock(return_value=[]))

    # 1) All 11 addresses as a numbered/prefixed list
    lines = []
    for idx, c in enumerate(REFERENCE_11_FULL, 1):
        if idx % 3 == 1:
            lines.append(f"{idx}. {c[1]}")
        elif idx % 3 == 2:
            lines.append(f"- Address: {c[1]}")
        else:
            lines.append(f"• Adress: {c[1]}")
    msg = _make_message("\n".join(lines))
    asyncio.run(bot.on_text(msg))

    all_text = "\n".join(call.args[0] for call in msg.answer.call_args_list)
    for c in REFERENCE_11_FULL:
        assert f"ADRESS: {c[5]}" in all_text

    # 2) Multiline single bare address
    single_ml = "63 Matthysens Way\nSt. Mellons (Trowbridge)\nCardiff\nCF3 0PL\nWales"
    assert address.extract_bare_address_strings(single_ml) == [
        "63 Matthysens Way, St. Mellons (Trowbridge), Cardiff, CF3 0PL, Wales"
    ]

    # 3) Multiline multiple bare addresses with list markers and Address: prefix
    multi_ml = (
        "1. Address: 6 Whitegates Close\nGreat Notley, Braintree\nCM77 7FX\nUnited Kingdom\n\n"
        "- Adress: 211 Ware Road\nHoddesdon\nEN11 9AF"
    )
    extracted = address.extract_bare_address_strings(multi_ml)
    assert extracted == [
        "6 Whitegates Close, Great Notley, Braintree, CM77 7FX, United Kingdom",
        "211 Ware Road, Hoddesdon, EN11 9AF",
    ]

    # 4) strip_to_clean_blocks separates repeated ADRESS: and mixed ADRESS: -> FIRST NAME:
    raw_bot_out = (
        "ADRESS: 6 Whitegates Close, Great Notley, Braintree, CM77 7FX\n\n"
        "<i>✅ Адрес найден</i>\n\n"
        "———————————\n\n"
        "ADRESS: 211 Ware Road, Hoddesdon, EN11 9AF\n\n"
        "<i>✅ Адрес найден</i>\n\n"
        "———————————\n\n"
        "FIRST NAME: Mr John\nLAST NAME: SMITH\nDOB: 01.02.1980\nNUMBER DL: SMITH802010J9AA 01\nADRESS: 211 Ware Road, Hoddesdon, EN11 9AF"
    )
    cleaned = normalizer.strip_to_clean_blocks(raw_bot_out)
    assert cleaned == (
        "ADRESS: 6 Whitegates Close, Great Notley, Braintree, CM77 7FX\n\n"
        "ADRESS: 211 Ware Road, Hoddesdon, EN11 9AF\n\n"
        "FIRST NAME: Mr John\nLAST NAME: SMITH\nDOB: 01.02.1980\nNUMBER DL: SMITH802010J9AA 01\nADRESS: 211 Ware Road, Hoddesdon, EN11 9AF"
    )

    # 5) prompts.py mentions bare addresses without name/DOB
    assert "адрес" in prompts.SYSTEM_PROMPT.lower()
    assert "name_tokens" in prompts.SYSTEM_PROMPT


def test_k4_wentworth_offline_lr_uses_bua_beeston_no_regressions(monkeypatch):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "0")
    pc_info_map = {
        "NG9 4FP": {
            "postcode": "NG9 4FP",
            "latitude": 52.921,
            "longitude": -1.229,
            "admin_district": "Broxtowe",
            "parish": "Broxtowe, unparished area",
            "admin_ward": "Chilwell West",
            "bua": "Beeston (Broxtowe)",
        },
        "NG9 6LS": {
            "postcode": "NG9 6LS",
            "latitude": 52.91,
            "longitude": -1.24,
            "admin_district": "Broxtowe",
            "parish": "Broxtowe, unparished area",
            "admin_ward": "Toton and Chilwell Meadows",
            "bua": "Nottingham",
        },
        "BR5 1AA": {
            "postcode": "BR5 1AA",
            "latitude": 51.38,
            "longitude": 0.07,
            "admin_district": "Bromley",
            "parish": "Bromley, unparished area",
            "admin_ward": "Petts Wood and Knoll",
            "bua": "Orpington",
        },
        "CH4 7PR": {
            "postcode": "CH4 7PR",
            "latitude": 53.18,
            "longitude": -2.89,
            "admin_district": "Cheshire West and Chester",
            "parish": "Cheshire West and Chester, unparished area",
            "admin_ward": "Handbridge Park",
            "bua": "Chester",
        },
        "E5 9BY": {
            "postcode": "E5 9BY",
            "latitude": 51.564,
            "longitude": -0.057,
            "admin_district": "Hackney",
            "parish": "Hackney, unparished area",
            "admin_ward": "Springfield",
            "bua": "Hackney",
        },
        "PE14 8DQ": REFERENCE_11_FULL[7][2]["PE14 8DQ"],
        "CF3 0PL": REFERENCE_11_FULL[3][2]["CF3 0PL"],
    }
    osm_map = {
        "NG9 4FP": ("Wentworth Road", False, "", "Nottingham"),
        "NG9 6LS": ("High Road", False, "", "Nottingham"),
        "BR5 1AA": ("Station Square", False, "", "Orpington"),
        "CH4 7PR": ("Eaton Road", False, "", "Chester"),
        "E5 9BY": ("Upper Clapton Road", False, "", "London"),
        "PE14 8DQ": ("Wilkins Road", False, "", "Wisbech"),
        "CF3 0PL": ("Matthysens Way", False, "", "Cardiff"),
    }
    _mock_network(monkeypatch, pc_info_map=pc_info_map, lr_rows_map={}, osm_map=osm_map)

    # Wentworth with bua="Beeston (Broxtowe)"
    res = asyncio.run(address.verify_address("3 Wentworth Road, Chilwell, NG9 4FP, United Kingdom"))
    assert res.formatted == "3 Wentworth Road, Beeston, Nottingham, NG9 4FP"

    # Wentworth with bua="Beeston"
    pc_info_map["NG9 4FP"]["bua"] = "Beeston"
    res2 = asyncio.run(address.verify_address("3 Wentworth Road, Chilwell, NG9 4FP, United Kingdom"))
    assert res2.formatted == "3 Wentworth Road, Beeston, Nottingham, NG9 4FP"

    # London must keep loc == "" even when bua != post_town and LR=[]
    res_lon = asyncio.run(address.verify_address("Flat 5, Wentwood House, Upper Clapton Road, London, Greater London, E5 9BY"))
    assert res_lon.formatted == "Flat 5, Wentwood House, Upper Clapton Road, London, E5 9BY"

    # Toton, Petts Wood, Handbridge Park, Emneth, St. Mellons regressions
    assert asyncio.run(address.verify_address("10 High Road, Toton, NG9 6LS")).formatted == "10 High Road, Toton, Nottingham, NG9 6LS"
    assert asyncio.run(address.verify_address("5 Station Square, Petts Wood, BR5 1AA")).formatted == "5 Station Square, Petts Wood, Orpington, BR5 1AA"
    assert asyncio.run(address.verify_address("1 Eaton Road, Handbridge Park, CH4 7PR")).formatted == "1 Eaton Road, Chester, CH4 7PR"
    assert asyncio.run(address.verify_address("Stockmans House, Wilkins Road, Emneth, Wisbech, Cambs, England, PE14 8DQ")).formatted == "Stockmans House, Wilkins Road, Emneth, Wisbech, PE14 8DQ"
    assert asyncio.run(address.verify_address("63 Matthysens Way, St. Mellons (Trowbridge), Cardiff, Wales, CF3 0PL")).formatted == "63 Matthysens Way, St. Mellons, Cardiff, CF3 0PL"


@pytest.mark.parametrize(
    "case_id, raw, pc_info_map, lr_rows_map, osm_map, expected_formatted, fields",
    REFERENCE_11_FULL,
    ids=[f"case_{c[0]}" for c in REFERENCE_11_FULL],
)
def test_k5_llm_addr_fields_through_build_block_details_all_11(
    monkeypatch,
    case_id,
    raw,
    pc_info_map,
    lr_rows_map,
    osm_map,
    expected_formatted,
    fields,
):
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "0")
    _mock_network(monkeypatch, pc_info_map=pc_info_map, lr_rows_map=lr_rows_map, osm_map=osm_map)

    p = Person(address=raw, **fields)
    full_block, gender, dob, display_name = asyncio.run(normalizer.build_block_details(p, raw))

    assert gender == "U"
    assert dob == ""
    assert display_name == ""
    assert f"ADRESS: {expected_formatted}" in full_block
    assert "FIRST NAME:" not in full_block
    assert "DL не сгенерирован" not in full_block


def test_k5_title_only_is_not_bare_address_person():
    p = Person(title="Mr", address="6 Whitegates Close, Great Notley, Braintree, CM77 7FX")
    assert normalizer._is_bare_address_person(p) is False
