from dataclasses import dataclass, field


@dataclass
class Listing:
    source: str                 # "cian" | "avito"
    id: str
    url: str
    title: str = ""
    price: int | None = None
    rooms: int | None = None
    area: float | None = None
    floor: int | None = None
    floors_total: int | None = None
    address: str = ""
    # [(станция, минут пешком или None)]
    metro: list = field(default_factory=list)
    description: str = ""
    pets: str = "unknown"       # "yes" | "no" | "unknown"

    @property
    def key(self) -> str:
        return f"{self.source}:{self.id}"
