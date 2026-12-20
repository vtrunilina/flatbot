import re

from bs4 import BeautifulSoup

from models import Listing

PRICE_RE = re.compile(r"(\d[\d \u00a0\u202f]*)[ \u00a0]*₽\s*/\s*мес")
FLOOR_RE = re.compile(r"(\d+)\s*/\s*(\d+)\s*(?:этаж|эт\.?)")
AREA_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*м²")
ROOMS_RE = re.compile(r"(\d)\s*-?\s*(?:комн|к\.)")
WALK_RE = re.compile(r"(\d+)\s*(?:–|-)?\s*(?:\d+)?\s*мин(?:ут[ауы]?|\.)?\s*(?:пешком)?", re.I)

NO_PETS = re.compile(
    r"без\s+(?:домашних\s+)?(?:животных|питомцев|зверей)|"
    r"(?:животных|питомцев)\s+(?:не\s+(?:предлагать|беспокоить)|нельзя)|"
    r"нельзя\s+с\s+(?:животными|питомцами)|"
    r"не\s+(?:сдаём|сдаем|сдается|сдаётся)\s+(?:с\s+)?(?:животн|питомц)|"
    r"с\s+животными\s+не",
    re.I,
)
YES_PETS = re.compile(
    r"можно\s+с\s+(?:домашними\s+)?(?:животными|питомцами)|"
    r"(?:с\s+)?(?:животными|питомцами|кошк\w+|собак\w+)\s*(?:–|-|—)?\s*(?:можно|разрешено|рассмотрим|ок\b)|"
    r"(?:животные|питомцы)\s+(?:разрешены|можно)|"
    r"(?:животные|питомцы)\s*(?:–|-|—)\s*(?:можно|разрешены|ок\b)|"
    r"(?:рассмотрим|рассматриваем|возможно)\s+(?:проживание\s+)?с\s+(?:животн|питомц)",
    re.I,
)


def to_int(s: str) -> int:
    return int(re.sub(r"\D", "", s))


def detect_pets(text: str) -> str:
    """no имеет приоритет: «можно с детьми, без животных»."""
    if NO_PETS.search(text):
        return "no"
    if YES_PETS.search(text):
        return "yes"
    return "unknown"


def _parse_metro(lines: list[str]) -> list:
    """Ищет пары «Станция» + «N минут пешком» в построчном тексте карточки."""
    out = []
    for i, line in enumerate(lines):
        if "пешком" in line.lower() and i > 0:
            m = re.search(r"(\d+)", line)
            station = lines[i - 1].strip()
            if m and station and not station.startswith("Санкт-Петербург"):
                out.append((station, int(m.group(1))))
    return out


def parse_cian_card(card) -> Listing | None:
    a = card.select_one('a[href*="/rent/flat/"]')
    if not a:
        return None
    m = re.search(r"/rent/flat/(\d+)", a["href"])
    if not m:
        return None
    oid = m.group(1)
    text = card.get_text("\n", strip=True)
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    # первая строка бывает счётчиком фото «1/20» — заголовок ищем по смыслу
    title = next((l for l in lines if re.search(r"(?:комн|студия|к\.)", l) and AREA_RE.search(l)), lines[0] if lines else "")

    price = None
    pm = PRICE_RE.search(text)
    if pm:
        price = to_int(pm.group(1))

    fm = FLOOR_RE.search(title) or FLOOR_RE.search(text)
    am = AREA_RE.search(title)
    rm = ROOMS_RE.search(title)

    address = ""
    for i, l in enumerate(lines):
        if l.startswith("Санкт-Петербург"):
            parts = []
            for x in lines[i:]:
                if PRICE_RE.search(x):
                    break
                parts.append(x)
            address = re.sub(r"\s+,", ",", " ".join(parts))
            break
    # описание: самая длинная строка
    desc = max(lines, key=len) if lines else ""

    return Listing(
        source="cian",
        id=oid,
        url=f"https://spb.cian.ru/rent/flat/{oid}/",
        title=title,
        price=price,
        rooms=int(rm.group(1)) if rm else None,
        area=float(am.group(1).replace(",", ".")) if am else None,
        floor=int(fm.group(1)) if fm else None,
        floors_total=int(fm.group(2)) if fm else None,
        address=address,
        metro=_parse_metro(lines),
        description=desc,
        pets=detect_pets(text),
    )


def parse_cian(html: str) -> list[Listing]:
    soup = BeautifulSoup(html, "lxml")
    res, seen = [], set()
    for card in soup.select('[data-name="CardComponent"]'):
        item = parse_cian_card(card)
        if item and item.id not in seen:
            seen.add(item.id)
            res.append(item)
    return res


def parse_cian_details(html: str) -> str:
    """Возвращает pets: yes/no/unknown по странице объявления."""
    soup = BeautifulSoup(html, "lxml")
    text = soup.get_text("\n", strip=True)
    return detect_pets(text)


def parse_avito(html: str) -> list[Listing]:
    soup = BeautifulSoup(html, "lxml")
    res = []
    for it in soup.select('[data-marker="item"]'):
        a = it.select_one('[data-marker="item-title"]') or it.select_one("a[href*='_']")
        if not a or not a.get("href"):
            continue
        href = a["href"]
        m = re.search(r"_(\d{6,})", href)
        if not m:
            continue
        url = href if href.startswith("http") else "https://www.avito.ru" + href
        title = a.get_text(" ", strip=True)
        price_el = it.select_one('[data-marker="item-price"]')
        price = to_int(price_el.get_text()) if price_el and re.search(r"\d", price_el.get_text()) else None
        addr_el = it.select_one('[data-marker="item-address"]')
        text = it.get_text("\n", strip=True)
        lines = [l.strip() for l in text.split("\n") if l.strip()]
        fm = FLOOR_RE.search(title)
        am = AREA_RE.search(title)
        rm = ROOMS_RE.search(title)
        # «Проспект Просвещения, 10–15 мин.» / «Парнас 7 мин.»
        metro = []
        for l in lines:
            mm = re.match(r"^([А-Яа-яЁё][А-Яа-яЁё \-]+?),?\s+(\d+)(?:\s*[–-]\s*\d+)?\s*мин", l)
            if mm:
                metro.append((mm.group(1).strip(), int(mm.group(2))))
        res.append(
            Listing(
                source="avito",
                id=m.group(1),
                url=url.split("?")[0],
                title=title,
                price=price,
                rooms=int(rm.group(1)) if rm else None,
                area=float(am.group(1).replace(",", ".")) if am else None,
                floor=int(fm.group(1)) if fm else None,
                floors_total=int(fm.group(2)) if fm else None,
                address=addr_el.get_text(" ", strip=True) if addr_el else "",
                metro=metro,
                description=max(lines, key=len) if lines else "",
                pets=detect_pets(text),
            )
        )
    return res


def is_blocked(status: int, html: str) -> bool:
    return status in (403, 429) or "проблема с IP" in html or "Доступ ограничен" in html
