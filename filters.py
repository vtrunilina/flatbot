from models import Listing


def matches(l: Listing, f: dict) -> tuple[bool, str]:
    """Возвращает (подходит, причина отказа)."""
    if l.price is not None and l.price > f["max_price"]:
        return False, "цена"
    if l.rooms is not None and l.rooms not in f["rooms"]:
        return False, "комнаты"

    if l.floor is not None:
        if l.floor < f.get("min_floor", 1):
            return False, "этаж"
        if f.get("skip_last_floor") and l.floors_total and l.floor == l.floors_total:
            return False, "последний этаж"
    elif f.get("min_floor", 1) > 1:
        return False, "этаж не указан"

    stations = [s.lower() for s in f["stations"]]
    near = [
        (name, mins)
        for name, mins in l.metro
        if any(s in name.lower() for s in stations)
        and (mins is None or mins <= f["max_walk_min"])
    ]
    if not near:
        return False, "метро"

    mode = f.get("pets", "prefer")
    if mode != "ignore" and l.pets == "no":
        return False, "животные"
    if mode == "require" and l.pets != "yes":
        return False, "животные не подтверждены"
    return True, ""
