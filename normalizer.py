import html
import re
from datetime import datetime
from typing import Literal

from address import verify_address
from dlgen import generate_dl
from names import _norm, parse_dl, resolve_name, tokenize_name
from schemas import Person

# ---------- титулы ----------

_TITLE_MAP = {
    "mr": "Mr", "mister": "Mr",
    "mrs": "Mrs",
    "ms": "Ms", "mz": "Ms",
    "miss": "Miss",
    "dr": "Dr", "doctor": "Dr",
    "prof": "Prof", "professor": "Prof",
    "sir": "Sir", "dame": "Dame",
    "lord": "Lord", "lady": "Lady",
    "mx": "Mx",
}

_GENDER_TITLE = {"M": "Mr", "F": "Ms"}
_TITLE_GENDER = {"Mr": "M", "Sir": "M", "Lord": "M",
                 "Mrs": "F", "Ms": "F", "Miss": "F", "Dame": "F", "Lady": "F"}


def _clean_title(raw: str) -> str:
    t = (raw or "").strip().strip(".").lower()
    return _TITLE_MAP.get(t, "")


# ---------- регистр ----------

_WORD_RE = re.compile(r"^[A-Za-z][A-Za-z'\-\.]*$")


def _smart_title(text: str) -> str:
    """Аккуратно приводит к Title Case, не ломая цифры и посткоды."""
    out = []
    for w in (text or "").split():
        if _WORD_RE.match(w) and (w.isupper() or w.islower()):
            out.append(w.title())
        else:
            out.append(w)
    return " ".join(out)


def _name_case(text: str) -> str:
    """Регистр для имён: Mc/Mac не трогаем, O'Brien, Smith-Jones, van der."""
    out = []
    for w in (text or "").split():
        if w.isupper() or w.islower():
            w = re.sub(r"(^|['’\-])([a-z])", lambda m: m.group(1) + m.group(2).upper(), w.lower())
            if w.lower().startswith("mc") and len(w) > 2:
                w = "Mc" + w[2:3].upper() + w[3:]
        out.append(w)
    return " ".join(out)


# ---------- дата ----------

_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
    "january": 1, "february": 2, "march": 3, "april": 4, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10,
    "november": 11, "december": 12,
}


def _fix_year(y: int) -> int:
    if y < 100:
        return 2000 + y if y <= 30 else 1900 + y
    return y


def _fmt(d: int, m: int, y: int) -> str | None:
    try:
        return datetime(y, m, d).strftime("%d.%m.%Y")
    except ValueError:
        return None


def normalize_dob(raw: str) -> str:
    if not raw:
        return ""

    s = str(raw).strip()
    s = re.sub(r"(\d{1,2})(st|nd|rd|th)\b", r"\1", s, flags=re.IGNORECASE)
    s = s.replace(",", " ")
    s = re.sub(r"\s+", " ", s).strip()

    # 1) день + месяц-словом + год
    m = re.fullmatch(r"(\d{1,2})\s+([A-Za-z]+)\.?\s+(\d{2,4})", s)
    if m:
        mon = _MONTHS.get(m.group(2).lower())
        if mon:
            r = _fmt(int(m.group(1)), mon, _fix_year(int(m.group(3))))
            if r:
                return r

    # 2) месяц-словом + день + год
    m = re.fullmatch(r"([A-Za-z]+)\.?\s+(\d{1,2})\s+(\d{2,4})", s)
    if m:
        mon = _MONTHS.get(m.group(1).lower())
        if mon:
            r = _fmt(int(m.group(2)), mon, _fix_year(int(m.group(3))))
            if r:
                return r

    # 3) полностью цифрами
    m = re.fullmatch(r"(\d{1,4})[./\-\s](\d{1,2})[./\-\s](\d{1,4})", s)
    if m:
        a, b, c = int(m.group(1)), int(m.group(2)), int(m.group(3))

        # ISO: yyyy-mm-dd
        if len(m.group(1)) == 4:
            r = _fmt(c, b, a)
            if r:
                return r

        day, mon, year = a, b, _fix_year(c)

        # если второе число не может быть месяцем -> это mm/dd
        if mon > 12 and day <= 12:
            day, mon = mon, day

        r = _fmt(day, mon, year)
        if r:
            return r

        # fallback: вдруг это mm/dd/yyyy
        r = _fmt(a, b, year) or _fmt(b, a, year)
        if r:
            return r

    # 4) слитно: ддммгггг
    m = re.fullmatch(r"(\d{2})(\d{2})(\d{4})", s)
    if m:
        r = _fmt(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if r:
            return r

    # не распознали — отдаём как есть, чтобы было видно
    return s


# ---------- сборка блока ----------

def _contains_tokens(tokens: list[str], target: list[str]) -> bool:
    norm_toks = [_norm(t) for t in tokens if _norm(t)]
    norm_target = [_norm(t) for t in target if _norm(t)]
    if not norm_target or len(norm_target) > len(norm_toks):
        return False
    n = len(norm_target)
    return any(norm_toks[i:i + n] == norm_target for i in range(len(norm_toks) - n + 1))


def _person_tokens(p: Person) -> list[str]:
    toks = [t for t in p.name_tokens if t and t.strip()]
    if not toks:   # запасной путь: LLM не дала токены
        toks = " ".join(x for x in (p.first_name, p.middle_names, p.last_name) if x).split()
    toks = tokenize_name(" ".join(toks))
    sur_src = (
        (p.last_name.strip() or p.surname_guess.strip())
        if p.surname_marker == "label"
        else (p.surname_guess.strip() or p.last_name.strip())
    )
    if sur_src:
        sur_toks = tokenize_name(sur_src)
        if sur_toks and not _contains_tokens(toks, sur_toks):
            toks.extend(sur_toks)
    return toks


def _restore_mc_prefix(text: str, raw_text: str) -> str:
    """Восстанавливает префикс Mc..., если в raw_text было Mc..., а LLM заменила на Mac..."""
    if not text or not raw_text:
        return text
    raw_words = re.findall(r"[A-Za-z][A-Za-z'\-’]*", raw_text)
    mc_tails = {_norm(w)[2:] for w in raw_words if _norm(w).startswith("mc") and len(_norm(w)) > 2}
    if not mc_tails:
        return text
    mac_tails = {_norm(w)[3:] for w in raw_words if _norm(w).startswith("mac") and len(_norm(w)) > 3}
    valid_tails = mc_tails - mac_tails
    if not valid_tails:
        return text

    def _repl(m: re.Match[str]) -> str:
        w = m.group(0)
        nw = _norm(w)
        if nw.startswith("mac") and len(nw) > 3 and nw[3:] in valid_tails and w[:3].lower() == "mac":
            tail = w[3:]
            if w.isupper() or w.islower() or tail.islower():
                tail = tail[:1].upper() + tail[1:].lower()
            return "Mc" + tail
        return w

    return re.sub(r"[A-Za-z][A-Za-z'\-’]*", _repl, text)


def _infer_explicit_marker(raw_text: str, llm_last: str) -> str:
    """Страховочное распознавание явных меток или формата «SURNAME, First...» по raw_text."""
    if not raw_text:
        return ""
    if re.search(
        r"(?im)^\s*(?:FIRST\s+NAME|MIDDLE\s+NAME|LAST\s+NAME|Surname|Forename|Family\s+name)\s*:",
        raw_text,
    ):
        return "label"
    if llm_last:
        llm_last_n = _norm(llm_last)
        if llm_last_n:
            for line in raw_text.splitlines():
                if "," in line:
                    head = line.split(",", 1)[0].strip()
                    if _norm(head) == llm_last_n:
                        return "comma"
    return ""


def _is_bare_address_person(p: Person) -> bool:
    has_person_data = any([
        bool(p.name_tokens),
        bool((p.title or "").strip()),
        bool((p.first_name or "").strip()),
        bool((p.middle_names or "").strip()),
        bool((p.last_name or "").strip()),
        bool((p.surname_guess or "").strip()),
        bool((p.dob or "").strip()),
        bool((p.dl_number or "").strip()),
    ])
    has_addr_data = any([
        bool((p.address or "").strip()),
        bool((p.addr_flat or "").strip()),
        bool((p.addr_number or "").strip()),
        bool((p.addr_street or "").strip()),
        bool((p.addr_locality or "").strip()),
        bool((p.addr_town or "").strip()),
        bool((p.addr_postcode or "").strip()),
    ])
    return (not has_person_data) and has_addr_data


async def build_block_details(
    p: Person, raw_text: str = ""
) -> tuple[str, Literal["M", "F", "U"], str, str]:
    """Собирает итоговый блок и возвращает (full_block, gender, dob, display_name)."""
    if _is_bare_address_person(p):
        ar = await verify_address(
            p.address, flat=p.addr_flat, number=p.addr_number, street=p.addr_street,
            town=p.addr_town, postcode=p.addr_postcode, locality=p.addr_locality,
        )
        if ar.status == "NO_ADDRESS":
            addr_line = ""
        elif ar.status == "NOT_FOUND":
            addr_line = "❌ АДРЕС НЕ НАЙДЕН"
        else:
            addr_line = ar.formatted

        lines = [html.escape(f"ADRESS: {addr_line}")]
        badge = {
            "VERIFIED": "✅ Адрес подтверждён по базе Royal Mail (PAF)",
            "CONFIRMED": "✅ Адрес найден (посткод, улица и дом подтверждены по OSM)",
            "STREET_OK": "🟡 Посткод и улица реальны, дом подтвердить не удалось",
            "NOT_FOUND": "❌ Такого адреса нет / не удалось восстановить",
        }.get(ar.status)
        extra = []
        if badge:
            extra.append(badge)
        extra += [f"• {n}" for n in ar.notes]
        if ar.status == "NOT_FOUND" and p.address:
            extra.append(f"• Введено: {p.address}")
        if extra:
            lines.append("")
            lines.append("<i>" + "\n".join(html.escape(x) for x in extra) + "</i>")
        return "\n".join(lines), "U", "", ""

    tokens = [_restore_mc_prefix(t, raw_text) for t in _person_tokens(p)]
    raw_last = (
        (p.last_name.strip() or p.surname_guess.strip())
        if p.surname_marker == "label"
        else (p.surname_guess.strip() or p.last_name.strip())
    )
    llm_last = _restore_mc_prefix(raw_last, raw_text)
    llm_first = _restore_mc_prefix(p.first_name, raw_text)
    llm_middle = _restore_mc_prefix(p.middle_names, raw_text)
    explicit = p.surname_marker or _infer_explicit_marker(raw_text, llm_last)
    dl = parse_dl(p.dl_number) or parse_dl(raw_text)

    nm = resolve_name(
        tokens,
        dl=dl,
        llm_last=llm_last,
        explicit=explicit,
        llm_first=llm_first,
        llm_middle=llm_middle,
        warn_dl_mismatch=False,
    )

    gender = p.gender if p.gender in ("M", "F") else nm.gender
    title = _clean_title(p.title)
    if gender not in ("M", "F"):          # LLM не определила пол — берём из титула
        gender = _TITLE_GENDER.get(title, gender)
    if not title and gender in _GENDER_TITLE:
        title = _GENDER_TITLE[gender]

    first_name = " ".join(x for x in (title, _name_case(nm.first), _name_case(nm.middle)) if x)
    last_name = _name_case(nm.last).upper()
    display_name = " ".join(x for x in (title, _name_case(nm.first), _name_case(nm.last)) if x)

    dob = normalize_dob(p.dob)
    warnings = list(nm.warnings)

    dl_str = generate_dl(nm.last, nm.first, nm.middle, dob, gender)
    if not dl_str:
        if gender not in ("M", "F"):
            warnings.append("DL не сгенерирован: не удалось определить пол (нужен титул Mr/Ms)")
        elif not dob:
            warnings.append("DL не сгенерирован: нет даты рождения")

    # адрес
    ar = await verify_address(
        p.address, flat=p.addr_flat, number=p.addr_number, street=p.addr_street,
        town=p.addr_town, postcode=p.addr_postcode, locality=p.addr_locality,
    )
    if ar.status == "NO_ADDRESS":
        addr_line = ""
    elif ar.status == "NOT_FOUND":
        addr_line = "❌ АДРЕС НЕ НАЙДЕН"
    else:
        addr_line = ar.formatted

    lines = [
        f"FIRST NAME: {first_name}",
        f"LAST NAME: {last_name}",
        f"DOB: {dob}",
        f"NUMBER DL: {dl_str}",
        f"ADRESS: {addr_line}",
    ]
    lines = [html.escape(x) for x in lines]

    badge = {
        "VERIFIED": "✅ Адрес подтверждён по базе Royal Mail (PAF)",
        "CONFIRMED": "✅ Адрес найден (посткод, улица и дом подтверждены по OSM)",
        "STREET_OK": "🟡 Посткод и улица реальны, дом подтвердить не удалось",
        "NOT_FOUND": "❌ Такого адреса нет / не удалось восстановить",
    }.get(ar.status)
    extra = []
    if badge:
        extra.append(badge)
    extra += [f"• {n}" for n in ar.notes]
    if ar.status == "NOT_FOUND" and p.address:
        extra.append(f"• Введено: {p.address}")
    extra += [f"⚠️ {w}" for w in warnings]
    if nm.confidence == "high" and nm.reasons:
        pass
    if extra:
        lines.append("")
        lines.append("<i>" + "\n".join(html.escape(x) for x in extra) + "</i>")
    final_gender: Literal["M", "F", "U"] = gender if gender in ("M", "F") else "U"
    return "\n".join(lines), final_gender, dob, display_name


async def build_block(p: Person, raw_text: str = "") -> str:
    """Собирает итоговый блок. Фамилию определяет names.resolve_name (не LLM)."""
    full_block, _, _, _ = await build_block_details(p, raw_text)
    return full_block


_FIELD_KEYS = ("FIRST NAME:", "LAST NAME:", "DOB:", "NUMBER DL:", "ADRESS:")


def strip_to_clean_blocks(text: str) -> str:
    """Извлекает из ответа бота только чистые блоки (FIRST NAME .. ADRESS или ADRESS)."""
    blocks: list[list[str]] = []
    current: list[str] = []
    for raw_line in (text or "").splitlines():
        s = raw_line.strip()
        for key in _FIELD_KEYS:
            if s.startswith(key):
                val = s[len(key):].strip()
                if current and (key == "FIRST NAME:" or any(line.startswith(key) for line in current)):
                    blocks.append(current)
                    current = []
                current.append(f"{key} {val}")
                break
    if current:
        blocks.append(current)
    return "\n\n".join("\n".join(b) for b in blocks)
