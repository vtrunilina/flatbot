#!/usr/bin/env python3
"""Мониторинг квартир (Циан, Авито) -> уведомления в Telegram.

Запуск:  python bot.py            # бесконечный цикл
         python bot.py --once     # одна проверка (для cron)
         python bot.py --test     # отправить тестовое сообщение в Telegram
"""
import argparse
import logging
import os
import random
import re
import sqlite3
import sys
import time
from html import escape
from pathlib import Path

import requests
import yaml

from filters import matches
from models import Listing
from parsers import is_blocked, parse_avito, parse_cian, parse_cian_details

BASE = Path(__file__).parent
log = logging.getLogger("flatbot")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "ru-RU,ru;q=0.9",
}


class Blocked(Exception):
    pass


def db_connect() -> sqlite3.Connection:
    db = sqlite3.connect(BASE / "seen.db")
    db.execute("CREATE TABLE IF NOT EXISTS seen (key TEXT PRIMARY KEY, ts REAL)")
    db.execute("CREATE TABLE IF NOT EXISTS state (k TEXT PRIMARY KEY, v TEXT)")
    return db


def tg_send(text: str) -> None:
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        log.warning("Нет TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID, печатаю в консоль:\n%s", text)
        return
    r = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data={"chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": "false"},
        timeout=20,
    )
    if not r.ok:
        log.error("Telegram: %s %s", r.status_code, r.text[:200])


def fmt(l: Listing) -> str:
    pets = {"yes": "🐾 можно с животными", "no": "🚫 без животных", "unknown": "🐾 про животных не указано — уточните"}[l.pets]
    metro = "; ".join(f"{n} — {m} мин пешком" for n, m in l.metro) or "метро не указано"
    floor = f"{l.floor}/{l.floors_total} эт." if l.floor else "этаж ?"
    price = f"{l.price:,}".replace(",", " ") + " ₽/мес" if l.price else "цена ?"
    src = "Циан" if l.source == "cian" else "Авито"
    return (
        f"🏠 <b>Новая квартира ({src})</b>\n"
        f"<b>{escape(price)}</b> · {escape(l.title)}\n"
        f"{escape(floor)}\n"
        f"🚇 {escape(metro)}\n"
        f"📍 {escape(l.address)}\n"
        f"{pets}\n"
        f'<a href="{l.url}">Открыть объявление</a>'
    )


def fetch(url: str, page: int) -> str:
    if page > 1:
        url += ("&" if "?" in url else "?") + f"p={page}"
    r = requests.get(url, headers=HEADERS, timeout=30)
    if is_blocked(r.status_code, r.text):
        raise Blocked(f"HTTP {r.status_code}")
    r.raise_for_status()
    return r.text


def collect(name: str, cfg: dict) -> list[Listing]:
    parse = parse_cian if name == "cian" else parse_avito
    out = []
    for p in range(1, cfg.get("pages", 1) + 1):
        html = fetch(cfg["url"], p)
        page_items = parse(html)
        if not page_items and p == 1:
            # статус 200, но объявлений нет: почти наверняка страница проверки на бота
            m = re.search(r"<title>(.*?)</title>", html, re.S | re.I)
            title = (m.group(1).strip() if m else "без заголовка")[:80]
            raise Blocked(f"страница без объявлений: «{title}», {len(html)} байт")
        out += page_items
        time.sleep(random.uniform(2, 5))
    return out


def check_pets_on_page(l: Listing) -> None:
    try:
        l.pets = parse_cian_details(fetch(l.url, 1)) if l.source == "cian" else l.pets
    except Exception as e:  # деталка не критична
        log.info("Не удалось проверить животных %s: %s", l.url, e)


def run_once(cfg: dict, db: sqlite3.Connection) -> None:
    first_run = db.execute("SELECT 1 FROM seen LIMIT 1").fetchone() is None
    new_total = sent = 0
    any_ok = False
    for name, scfg in cfg["sources"].items():
        if not scfg.get("enabled") or not scfg.get("url"):
            continue
        # пауза после блокировки
        paused = db.execute("SELECT v FROM state WHERE k=?", (f"pause_{name}",)).fetchone()
        if paused and float(paused[0]) > time.time():
            continue
        try:
            items = collect(name, scfg)
            any_ok = True
            db.execute("DELETE FROM state WHERE k=?", (f"blocked_{name}",))
        except Blocked as e:
            log.warning("%s заблокировал запрос (%s)", name, e)
            already = db.execute("SELECT 1 FROM state WHERE k=?", (f"blocked_{name}",)).fetchone()
            if not already:
                tg_send(f"⚠️ {name} блокирует запросы бота ({e}). Делаю паузу на 1 час. "
                        f"Попробуйте запускать бота с домашнего интернета.")
                db.execute("INSERT OR REPLACE INTO state VALUES (?, '1')", (f"blocked_{name}",))
            db.execute("INSERT OR REPLACE INTO state VALUES (?, ?)", (f"pause_{name}", str(time.time() + 3600)))
            db.commit()
            continue
        except Exception as e:
            log.error("%s: ошибка %s", name, e)
            continue

        if not items:
            log.warning("%s: ни одного объявления не распознано (возможно, изменилась вёрстка)", name)
        for l in items:
            if db.execute("SELECT 1 FROM seen WHERE key=?", (l.key,)).fetchone():
                continue
            new_total += 1
            db.execute("INSERT INTO seen VALUES (?, ?)", (l.key, time.time()))
            if first_run:
                continue  # первый запуск: запоминаем текущую выдачу, не спамим
            ok, why = matches(l, cfg["filters"])
            if ok and cfg["filters"].get("fetch_details_for_pets") and l.pets == "unknown":
                check_pets_on_page(l)
                ok, why = matches(l, cfg["filters"])
            if ok:
                tg_send(fmt(l))
                sent += 1
            else:
                log.debug("отсев %s: %s", l.key, why)
        db.commit()
    if first_run and any_ok:
        tg_send("✅ Бот запущен и следит за новыми квартирами. Текущая выдача запомнена, "
                "дальше буду присылать только новые подходящие.")
    log.info("новых: %d, отправлено: %d", new_total, sent)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--test", action="store_true")
    ap.add_argument("--config", default=str(BASE / "config.yaml"))
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = yaml.safe_load(open(args.config, encoding="utf-8"))
    cfg["sources"]["cian"]["url"] = re.sub(r"\s+", "", cfg["sources"]["cian"]["url"])

    if args.test:
        tg_send("🔔 Тест: бот на связи.")
        return
    db = db_connect()
    while True:
        try:
            run_once(cfg, db)
        except Exception:
            log.exception("сбой цикла")
        if args.once:
            break
        time.sleep(cfg["check_interval_sec"] + random.uniform(0, cfg.get("jitter_sec", 0)))


if __name__ == "__main__":
    sys.exit(main())
