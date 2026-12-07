import asyncio
import json
import os
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

os.environ.setdefault("BOT_TOKEN", "123456:TEST")
os.environ.setdefault("LLM_API_KEY", "test-key")

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

import address
import posttowns

XLSX_PATH = Path(
    r"C:\Users\Blitz\AppData\Local\hermes\profiles\teamlead\attachments\Графства и почтовые города Великобритании.xlsx"
)


def _read_xlsx_sheets(path: Path) -> dict[str, list[dict[str, str]]]:
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(path) as z:
        ss: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall("m:si", ns):
                ss.append(
                    "".join(
                        t.text or ""
                        for t in si.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t")
                    )
                )
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        sheets = [
            (
                s.attrib["name"],
                s.attrib.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"),
            )
            for s in wb.findall(".//m:sheet", ns)
        ]
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        rmap = {r.attrib["Id"]: r.attrib["Target"] for r in rels}
        out: dict[str, list[dict[str, str]]] = {}
        for name, rid in sheets:
            target = rmap[rid]
            p = "xl/" + target.lstrip("/") if not target.startswith("xl/") else target
            root = ET.fromstring(z.read(p))
            rows: list[dict[str, str]] = []
            for row in root.findall(".//m:row", ns):
                vals: dict[str, str] = {}
                for c in row.findall("m:c", ns):
                    ref = c.attrib.get("r", "")
                    col = "".join(ch for ch in ref if ch.isalpha())
                    t = c.attrib.get("t")
                    v = c.find("m:v", ns)
                    if v is not None and v.text is not None:
                        val = ss[int(v.text)] if t == "s" else v.text
                    else:
                        is_el = c.find("m:is", ns)
                        val = (
                            "".join(
                                x.text or ""
                                for x in is_el.iter(
                                    "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t"
                                )
                            )
                            if is_el is not None
                            else ""
                        )
                    vals[col] = val.strip()
                if any(vals.values()):
                    rows.append(vals)
            out[name] = rows
        return out


# ---------------------------------------------------------------------------
# К1: Справочник графств, почтовых городов и postcode areas
# ---------------------------------------------------------------------------

def test_counties_and_outcodes_coverage_against_excel():
    counties = posttowns.get_all_counties()
    assert len(counties) == 94

    all_towns = posttowns.get_all_post_towns()
    all_areas = posttowns.get_all_postcode_areas()
    assert "Aberdovey" in all_towns
    assert "Caerleon" in all_towns
    for cd_area in ("GY", "JE", "IM"):
        assert cd_area in all_areas

    if XLSX_PATH.exists():
        sheets = _read_xlsx_sheets(XLSX_PATH)
        excel_counties = {r["B"] for r in sheets["Графства"][1:] if r.get("B")}
        assert len(excel_counties) == 94
        assert excel_counties == counties

        excel_towns = {r["B"] for r in sheets["Почтовые города"][1:] if r.get("B")}
        assert excel_towns.issubset(all_towns)

        excel_areas = set()
        for r in sheets["Почтовые города"][1:]:
            for part in r.get("C", "").split(","):
                p = part.strip()
                if p:
                    excel_areas.add(p)
        assert len(excel_areas) == 124
        assert excel_areas.issubset(all_areas)


@pytest.mark.parametrize(
    "alias, expected_county",
    [
        ("Beds", "Bedfordshire"),
        ("Berks", "Berkshire"),
        ("Bucks", "Buckinghamshire"),
        ("Cambs", "Cambridgeshire"),
        ("Hants", "Hampshire"),
        ("Herts", "Hertfordshire"),
        ("Lancs", "Lancashire"),
        ("Lincs", "Lincolnshire"),
        ("Middx", "Greater London"),
        ("Northants", "Northamptonshire"),
        ("Notts", "Nottinghamshire"),
        ("Oxon", "Oxfordshire"),
        ("Salop", "Shropshire"),
        ("Staffs", "Staffordshire"),
        ("Wilts", "Wiltshire"),
        ("Worcs", "Worcestershire"),
        ("Yorks", "North Yorkshire"),
        ("Co. Durham", "Durham"),
        ("County Durham", "Durham"),
        ("Co. Antrim", "Antrim"),
        ("E. Sussex", "East Sussex"),
        ("W. Sussex", "West Sussex"),
        ("N. Yorkshire", "North Yorkshire"),
        ("S. Yorkshire", "South Yorkshire"),
        ("W. Yorkshire", "West Yorkshire"),
        ("E. Riding", "East Riding of Yorkshire"),
        ("Middlesex", "Greater London"),
        ("Avon", "Bristol"),
        ("Humberside", "East Riding of Yorkshire"),
        ("Hereford and Worcester", "Herefordshire"),
        ("Glamorgan", "Mid Glamorgan"),
    ],
)
def test_county_aliases_detected_by_is_county(alias, expected_county):
    assert posttowns.is_county(alias) is True
    assert posttowns.is_county(expected_county) is True


def test_norm_place_and_title_fallback_edge_cases():
    assert posttowns.norm_place("Walton-on-the-Naze") == posttowns.norm_place("Walton on the Naze")
    assert posttowns.norm_place("Bishop’s Stortford") == posttowns.norm_place("Bishop's Stortford")
    assert posttowns.norm_place("Newcastle-under-Lyme") == posttowns.norm_place("Newcastle under Lyme")

    assert posttowns._title_fallback("BISHOP'S STORTFORD") == "Bishop's Stortford"
    assert posttowns._title_fallback("KING'S LYNN") == "King's Lynn"
    assert posttowns._title_fallback("bishop’s stortford") == "Bishop’s Stortford"


def test_resolve_post_town_filters_county_in_unknown_outcode_fallback():
    # Неизвестный outcode "ZZ99 1AA": county hints должны отбрасываться
    assert (
        posttowns.resolve_post_town(
            "ZZ99 1AA",
            town_in="Surrey",
            pc_info={"admin_district": "Wiltshire"},
            osm_town="Herts",
        )
        == ""
    )
    assert (
        posttowns.resolve_post_town(
            "ZZ99 1AA",
            town_in="Surrey",
            pc_info={"admin_district": "Guildford"},
        )
        == "Guildford"
    )


def _mock_network(monkeypatch, *, pc_info_map=None, osm_map=None, lr_rows_map=None):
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


# ---------------------------------------------------------------------------
# К2: Графства никогда не попадают в отформатированный адрес
# ---------------------------------------------------------------------------

_ALL_94_COUNTIES = sorted(
    json.loads((ROOT_DIR / "data" / "uk_counties.json").read_text(encoding="utf-8"))["counties"]
)


@pytest.mark.parametrize("county", _ALL_94_COUNTIES)
def test_all_94_counties_filtered_from_formatted_address(monkeypatch, county):
    pc = "GU1 3AB"
    _mock_network(
        monkeypatch,
        pc_info_map={pc: {"postcode": pc, "latitude": 51.236, "longitude": -0.570, "admin_district": "Guildford"}},
        osm_map={pc: ("High Street", True, pc, county)},
        lr_rows_map={
            pc: [
                {
                    "paon": "10",
                    "street": "HIGH STREET",
                    "town": "GUILDFORD",
                    "locality": county.upper(),
                    "pc": pc,
                }
            ]
        },
    )
    # 1) Через town/locality
    res1 = asyncio.run(
        address.verify_address(
            f"10 High Street, Guildford, {county}, {pc}",
            number="10",
            street="High Street",
            locality=county,
            town=county,
            postcode=pc,
        )
    )
    assert res1.formatted == "10 High Street, Guildford, GU1 3AB"

    # 2) Через fallback-парсер (без street/town/locality)
    _mock_network(
        monkeypatch,
        pc_info_map={pc: {"postcode": pc, "latitude": 51.236, "longitude": -0.570, "admin_district": "Guildford"}},
        osm_map={pc: ("High Street", True, pc, county)},
    )
    res2 = asyncio.run(address.verify_address(f"10 High Street, Guildford, {county}, {pc}"))
    assert res2.formatted == "10 High Street, Guildford, GU1 3AB"


@pytest.mark.parametrize(
    "raw_county",
    ["Herts", "Surrey", "Beds", "Co. Durham", "County Durham", "London Borough of Camden"],
)
def test_county_aliases_filtered_in_fallback_and_fields(monkeypatch, raw_county):
    pc = "GU1 3AB"
    _mock_network(
        monkeypatch,
        pc_info_map={pc: {"postcode": pc, "latitude": 51.236, "longitude": -0.570, "admin_district": "Guildford"}},
        osm_map={pc: ("High Street", True, pc, raw_county)},
    )
    res = asyncio.run(address.verify_address(f"10 High Street, Guildford, {raw_county}, {pc}"))
    assert res.formatted == "10 High Street, Guildford, GU1 3AB"


@pytest.mark.parametrize(
    "raw, street, pc, expected",
    [
        ("10 Surrey Street, London, WC2R 2ND", "Surrey Street", "WC2R 2ND", "10 Surrey Street, London, WC2R 2ND"),
        ("25 Essex Road, London, N1 2SA", "Essex Road", "N1 2SA", "25 Essex Road, London, N1 2SA"),
        ("5 Kentish Town Road, London, NW1 8NH", "Kentish Town Road", "NW1 8NH", "5 Kentish Town Road, London, NW1 8NH"),
    ],
)
def test_street_names_containing_county_words_not_corrupted(monkeypatch, raw, street, pc, expected):
    _mock_network(
        monkeypatch,
        pc_info_map={pc: {"postcode": pc, "latitude": 51.51, "longitude": -0.11, "admin_district": "London"}},
        osm_map={pc: (street, True, pc, "London")},
    )
    res = asyncio.run(address.verify_address(raw))
    assert res.formatted == expected


# ---------------------------------------------------------------------------
# К3: Защита одноимённых городов-графств
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "city, pc",
    [
        ("Bristol", "BS1 5JG"),
        ("Durham", "DH1 3NJ"),
        ("Stirling", "FK8 1AA"),
        ("Falkirk", "FK1 1AA"),
        ("Antrim", "BT41 1AA"),
        ("Armagh", "BT61 7AA"),
        ("Londonderry", "BT48 6AA"),
    ],
)
def test_eponymous_post_towns_preserved(monkeypatch, city, pc):
    _mock_network(
        monkeypatch,
        pc_info_map={pc: {"postcode": pc, "latitude": 51.45, "longitude": -2.58, "admin_district": city}},
        osm_map={pc: ("High Street", True, pc, city)},
    )
    res = asyncio.run(
        address.verify_address(f"10 High Street, {city}, {pc}", number="10", street="High Street", town=city, postcode=pc)
    )
    assert res.formatted == f"10 High Street, {city}, {pc}"


def test_durham_city_kept_while_county_durham_removed(monkeypatch):
    pc = "DH1 3NJ"
    _mock_network(
        monkeypatch,
        pc_info_map={pc: {"postcode": pc, "latitude": 54.776, "longitude": -1.575, "admin_district": "County Durham"}},
        osm_map={pc: ("North Road", True, pc, "County Durham")},
    )
    res = asyncio.run(address.verify_address("10 North Road, Durham, County Durham, DH1 3NJ"))
    assert res.formatted == "10 North Road, Durham, DH1 3NJ"


# ---------------------------------------------------------------------------
# К4: Точность Post Town (составные/дефисные/апострофные) и Crown Dependencies
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "pc, town_in, expected_town",
    [
        ("WA10 1AA", "St Helens", "St. Helens"),
        ("KT1 1AA", "Kingston upon Thames", "Kingston upon Thames"),
        ("ST5 1AA", "Newcastle", "Newcastle"),
        ("RG9 1AA", "Henley on Thames", "Henley-on-Thames"),
        ("CM23 1AA", "BISHOP'S STORTFORD", "Bishop's Stortford"),
        ("BS23 1AA", "Weston-super-Mare", "Weston-super-Mare"),
        ("LL24 0AA", "Betws-Y-Coed", "Betws-y-Coed"),
        ("IP33 1AA", "Bury St Edmunds", "Bury St. Edmunds"),
        ("CO14 8AA", "Walton-on-the-Naze", "Walton on the Naze"),
        ("LL35 0AA", "Aberdovey", "Aberdovey"),
        ("NP18 1AA", "Caerleon", "Caerleon"),
        ("GY1 1AA", "", "Guernsey"),
        ("JE2 3AA", "", "Jersey"),
        ("IM1 1AA", "", "Isle of Man"),
    ],
)
def test_compound_post_towns_and_crown_dependencies(pc, town_in, expected_town):
    assert posttowns.resolve_post_town(pc, town_in=town_in) == expected_town


def test_address_title_possessive_apostrophe():
    assert address._title("BISHOP'S STORTFORD") == "Bishop's Stortford"
    assert address._title("KING'S LYNN") == "King's Lynn"
    assert address._title("ST. JOHN'S ROAD") == "St. John's Road"


# ---------------------------------------------------------------------------
# К5: ADDRESS_TOWN_UPPERCASE совместим с фильтрацией графств
# ---------------------------------------------------------------------------

def test_town_uppercase_with_county_filtering(monkeypatch):
    pc = "GU1 3AB"
    monkeypatch.setenv("ADDRESS_TOWN_UPPERCASE", "1")
    _mock_network(
        monkeypatch,
        pc_info_map={pc: {"postcode": pc, "latitude": 51.236, "longitude": -0.570, "admin_district": "Guildford"}},
        osm_map={pc: ("High Street", True, pc, "Surrey")},
    )
    res = asyncio.run(
        address.verify_address(
            "10 High Street, Guildford, Surrey, GU1 3AB",
            number="10", street="High Street", town="Surrey", postcode=pc,
        )
    )
    assert res.formatted == "10 High Street, GUILDFORD, GU1 3AB"


def test_prompts_forbids_county_in_town_and_locality():
    import prompts

    text = prompts.SYSTEM_PROMPT.lower()
    assert "графств" in text or "county" in text
    assert "addr_town" in prompts.SYSTEM_PROMPT
    assert "addr_locality" in prompts.SYSTEM_PROMPT


def test_normalizer_build_block_details_filters_county(monkeypatch):
    import normalizer
    from schemas import Person

    pc = "GU1 3AB"
    _mock_network(
        monkeypatch,
        pc_info_map={pc: {"postcode": pc, "latitude": 51.236, "longitude": -0.570, "admin_district": "Guildford"}},
        osm_map={pc: ("High Street", True, pc, "Surrey")},
    )
    person = Person(
        title="Mr",
        gender="M",
        name_tokens=["John", "Smith"],
        surname_guess="Smith",
        first_name="John",
        last_name="Smith",
        dob="01.02.1980",
        address="10 High Street, Guildford, Surrey, GU1 3AB",
        addr_number="10",
        addr_street="High Street",
        addr_locality="Surrey",
        addr_town="Guildford",
        addr_postcode="GU1 3AB",
    )
    full_block, gender, dob, display_name = asyncio.run(normalizer.build_block_details(person))
    assert gender == "M"
    assert dob == "01.02.1980"
    assert display_name == "Mr John Smith"
    assert "ADRESS: 10 High Street, Guildford, GU1 3AB" in full_block
    assert "Surrey" not in full_block
