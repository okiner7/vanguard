"""Анализ публичных витрин FunPay через команду /niche."""

from __future__ import annotations

import json
import logging
import math
import re
import sqlite3
import time
from collections import defaultdict
from contextlib import closing
from email.utils import parsedate_to_datetime
from hashlib import blake2b
from html import escape
from pathlib import Path
from statistics import median
from threading import Lock, Thread
from typing import TYPE_CHECKING, NamedTuple, TypedDict

import requests
from lxml import html

if TYPE_CHECKING:
    from telebot.types import Message
    from vanguard import Vanguard

NAME = "Niche Scout"
VERSION = "1.3"
DESCRIPTION = "Команда /niche анализирует цены, конкуренцию и прирост отзывов в каталоге FunPay."
CREDITS = "Vanguard"
SETTINGS_PAGE = False
UUID = "1954fc01-2ded-494c-b602-ef630c79d0d5"
BIND_TO_DELETE = None

DATABASE = Path("storage/plugins/niche_scout.sqlite3")
BASE_URL = "https://funpay.com"
SECTION_PATHS = {"lot": "lots", "chip": "chips"}
REQUEST_INTERVAL = 10
MAX_REQUEST_INTERVAL = 120
CACHE_SECONDS = 6 * 3600
DAY = 86400
REVIEW_WINDOW = 30 * DAY
LOW_PRICE_FACTOR = 0.8
MIN_SELLERS = 3
MIN_PREVIEW_SECTIONS = 50
logger = logging.getLogger("Vanguard.niche_scout")


class PriceGroup(TypedDict):
    offers: int
    sellers: int
    low: float
    median: float
    discounted: int
    reviews: dict[str, int]


class Offer(NamedTuple):
    seller: str
    group: str
    price: float
    reviews: int | None


class ScanPaused(Exception):
    def __init__(self, status: int, seconds: int):
        self.status = status
        self.seconds = seconds


def retry_delay(value: str) -> int:
    try:
        seconds = int(value)
    except ValueError:
        try:
            seconds = math.ceil(parsedate_to_datetime(value).timestamp() - time.time())
        except (ValueError, TypeError, OverflowError):
            seconds = 1800
    return max(60, seconds)


class Market:
    """Читает только публичный каталог и витрины, без входа в аккаунт."""

    def __init__(self, session: requests.Session):
        self.session = session
        self.last_request = None
        self.interval = REQUEST_INTERVAL

    def get(self, path: str) -> requests.Response:
        if self.last_request is not None:
            time.sleep(max(0, self.last_request + self.interval - time.monotonic()))
        self.last_request = time.monotonic()
        response = self.session.get(BASE_URL + path, timeout=(5, 25), allow_redirects=False)
        if response.status_code in (403, 429):
            raise ScanPaused(response.status_code, retry_delay(response.headers.get("Retry-After", "")))
        if response.status_code != 200:
            raise requests.HTTPError(f"HTTP {response.status_code}", response=response)
        return response

    def catalog(self) -> list[tuple[str, str]]:
        games = self.get("/api/catalog/get").json()["data"]["games"]
        sections = {}
        for game in games:
            for section in game["sections"]:
                path = SECTION_PATHS.get(section["type_id"])
                if path:
                    url_path = f"/en/{path}/{int(section['local_id'])}/"
                    sections[url_path] = f"{game['name']} / {section['name']}"
        if not sections:
            raise ValueError("FunPay вернул пустой каталог")
        return list(sections.items())


def class_text(node: html.HtmlElement, class_name: str) -> str:
    matches = node.find_class(class_name)
    return " ".join(matches[0].text_content().split()) if matches else ""


def parse_count(value: str) -> int | None:
    digits = "".join(value.split())
    return int(digits) if digits.isdecimal() else None


def positive_number(value: str) -> float | None:
    try:
        number = float(value.replace(" ", "").replace(",", "."))
    except ValueError:
        return None
    return number if math.isfinite(number) and number > 0 else None


def parse_offer(row: html.HtmlElement, options: list[str], is_currency: bool) -> Offer | None:
    seller = row.get("data-user", "")
    if not seller.isdecimal():
        profiles = row.xpath(".//*[@data-href and contains(@data-href, '/users/')]/@data-href")
        match = re.search(r"/users/(\d+)/", profiles[0]) if profiles else None
        if not match:
            return None
        seller = match.group(1)

    prices = row.find_class("tc-price")
    if not prices:
        return None
    price = prices[0]
    currency = class_text(price, "unit")
    if not currency:
        return None
    value = None if is_currency else positive_number(price.get("data-s", ""))
    if value is None:
        shown = price[0].text_content().strip() if len(price) else ""
        value = positive_number(shown.removesuffix(currency).strip())
    if value is None:
        return None

    parts = []
    for field in ("server", "side"):
        label = class_text(row, f"tc-{field}") or row.get(f"data-{field}")
        if label:
            parts.append((field, label))
    parts.extend((option, row.get(f"data-{option}")) for option in options if row.get(f"data-{option}"))
    quantities = row.find_class("tc-amount")
    if quantities and (unit := class_text(quantities[0], "unit")):
        parts.append(("unit", unit))

    key = json.dumps([currency, parts], ensure_ascii=False)
    reviews = parse_count(class_text(row, "rating-mini-count"))
    return Offer(seller, key, value, reviews)


def parse_market(content: bytes) -> tuple[dict[str, PriceGroup], bool]:
    document = html.fromstring(content.decode("utf-8"))
    tables = document.find_class("showcase-table")
    counters = document.find_class("counter-item")
    if not (tables or counters or document.find_class("promo-game")):
        raise ValueError("В ответе нет разметки витрины FunPay")
    options = sorted({
        name for field in document.find_class("lot-field-input")
        if (name := field.get("name", "")).startswith("f-")
        and name not in {"f-server", "f-side"} and "range-value" not in field.classes
    })
    prices = defaultdict(lambda: defaultdict(list))
    reviews = defaultdict(dict)
    seen = set()
    parsed = 0
    for table in tables:
        is_currency = table.get("data-section-type") == "chip"
        for row in table.find_class("tc-item"):
            href = row.get("href")
            if row.tag != "a" or not href or href in seen:
                continue
            seen.add(href)
            offer = parse_offer(row, options, is_currency)
            if offer is None:
                continue
            parsed += 1
            prices[offer.group][offer.seller].append(offer.price)
            if offer.reviews is not None:
                counts = reviews[offer.group]
                counts[offer.seller] = max(offer.reviews, counts.get(offer.seller, 0))

    if seen and not parsed:
        raise ValueError("Показанные лоты не удалось разобрать")
    groups = {}
    for key, seller_prices in prices.items():
        typical = [median(values) for values in seller_prices.values()]
        midpoint = median(typical)
        groups[key] = PriceGroup(
            offers=sum(len(values) for values in seller_prices.values()),
            sellers=len(typical),
            low=min(min(values) for values in seller_prices.values()),
            median=midpoint,
            discounted=sum(value <= LOW_PRICE_FACTOR * midpoint for value in typical),
            reviews=reviews[key],
        )

    active = next((item for item in counters if "active" in item.classes), None)
    total = parse_count(class_text(active, "counter-value")) if active is not None else None
    sampled = parsed < len(seen) or bool(document.find_class("lazyload-more"))
    return groups, sampled or (total is not None and total > parsed)


def connect() -> sqlite3.Connection:
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DATABASE)
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS scans (
            id INTEGER PRIMARY KEY,
            sections TEXT NOT NULL,
            finished INTEGER,
            resume_after INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS observations (
            scan_id INTEGER NOT NULL,
            path TEXT NOT NULL,
            observed INTEGER NOT NULL,
            metrics TEXT,
            limited INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (scan_id, path)
        );
        CREATE INDEX IF NOT EXISTS observations_history ON observations(path, scan_id DESC);
        CREATE TABLE IF NOT EXISTS catalog_pause (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            resume_after INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS request_pacing (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            status INTEGER NOT NULL,
            resume_after INTEGER NOT NULL,
            interval INTEGER NOT NULL
        );
    """)
    return db


def show_top(db, scan_id: int, total: int, send, *, preview: bool = False) -> None:
    candidates = []
    successful = failed = sampled = 0
    names = dict(json.loads(db.execute("SELECT sections FROM scans WHERE id = ?", (scan_id,)).fetchone()[0]))
    rows = db.execute(
        "SELECT path, observed, metrics, limited FROM observations WHERE scan_id = ?", (scan_id,)
    )
    for path, observed, payload, limited in rows:
        if payload is None:
            failed += 1
            continue
        successful += 1
        sampled += limited
        previous = db.execute("""
            SELECT observed, metrics FROM observations
            WHERE path = ? AND scan_id < ? AND observed >= ? AND metrics IS NOT NULL
            ORDER BY scan_id DESC LIMIT 1
        """, (path, scan_id, observed - REVIEW_WINDOW)).fetchone()
        history = json.loads(previous[1]) if previous else {}
        best = None
        for key, group in json.loads(payload).items():
            sellers = group["sellers"]
            if sellers < MIN_SELLERS:
                continue
            base = history.get(key)
            change = None
            recent = compared = days = None
            if base:
                change = group["median"] / base["median"] - 1
                days = max((observed - previous[0]) / DAY, 1 / 24)
                overlap = group["reviews"].keys() & base["reviews"].keys()
                if overlap:
                    compared = len(overlap)
                    recent = sum(max(0, group["reviews"][seller] - base["reviews"][seller]) for seller in overlap)

            pressure = group["discounted"] / sellers + max(0., -(change or 0.))
            # Свежие отзывы относительно конкуренции, с поправкой на неполную выборку продавцов.
            review_signal = math.log1p(recent * 7 / max(days, 1)) * compared / sellers if recent else 0
            score = (0.2 + review_signal) / math.sqrt(sellers) - pressure / 2
            candidate = (score, group["offers"], path, key, group, limited, recent, compared, days, change)
            if best is None or candidate[:4] > best[:4]:
                best = candidate
        if best is not None:
            candidates.append(best)

    if preview:
        heading = "Предварительный топ по проверенным разделам"
    else:
        heading = "Топ ниш FunPay" if not failed else "Топ по доступным витринам FunPay"
    send(
        f"<b>Niche Scout · {heading}</b>\n"
        f"Витрины: {successful} из {total}. Ошибки: {failed}. Витрины с выборкой: {sampled}.\n"
        "Рейтинг учитывает конкуренцию и ценовое давление. При наличии истории учитывает "
        "прирост общих отзывов продавцов как косвенный сигнал спроса. "
        "Медиана считается по продавцам в сопоставимой группе. Себестоимость не учитывается."
    )
    if not candidates:
        send("Недостаточно данных для рейтинга. В группе нужно минимум 3 продавца.")
        return

    lines = []
    for position, candidate in enumerate(sorted(candidates, reverse=True)[:10], 1):
        _, _, path, key, group, limited, recent, compared, days, change = candidate
        currency, parts = json.loads(key)
        qualifiers = ", ".join(value for _, value in parts)
        name = escape(" ".join(names[path].split())[:110])
        name += f" · {escape(qualifiers[:110])}" if qualifiers else ""
        comparison = f" · к прошлому: {change:+.1%}" if change is not None else ""
        demand = (
            f"+{recent} отзывов за {days:.1f} дн. у {compared} продавцов"
            if recent is not None else "спрос: пока нет данных для сравнения"
        )
        lines.append(
            f'<b>{position}.</b> <a href="{BASE_URL}{path}">{name}</a>\n'
            f'Цена от {group["low"]:.6g}, медиана {group["median"]:.6g} {escape(currency[:12])}{comparison}\n'
            f'{group["sellers"]} продавцов · {group["offers"]} лотов'
            f'{" в выборке" if limited else ""} · продавцов дешевле медианы на ≥20%: {group["discounted"]}\n'
            f'{demand}'
        )
    for index in range(0, len(lines), 4):
        send("\n\n".join(lines[index:index + 4]))


def preview_report() -> list[str]:
    if not DATABASE.is_file():
        return []

    messages = []
    with closing(sqlite3.connect(DATABASE)) as db:
        db.execute("BEGIN")
        scan = db.execute("SELECT id, sections, finished FROM scans ORDER BY id DESC LIMIT 1").fetchone()
        if scan is None or scan[2] is not None:
            return messages
        scan_id, sections, _ = scan
        successful = db.execute(
            "SELECT count(*) FROM observations WHERE scan_id = ? AND metrics IS NOT NULL", (scan_id,)
        ).fetchone()[0]
        if successful >= MIN_PREVIEW_SECTIONS:
            show_top(db, scan_id, len(json.loads(sections)), messages.append, preview=True)
    return messages


def pending_sections(sections: list[tuple[str, str]], done: set[str]) -> list[str]:
    """Чередует игры, чтобы первые результаты охватывали разные части каталога."""
    by_game = defaultdict(list)
    for path, name in sections:
        game = name.rsplit(" / ", 1)[0]
        by_game[game].append(path)

    pending = []
    for game, paths in by_game.items():
        position = sum(path in done for path in paths)
        game_order = blake2b(game.encode("utf-8"), digest_size=8).digest()
        for path in paths:
            if path not in done:
                pending.append((position, game_order, path))
                position += 1
    return [path for _, _, path in sorted(pending)]


def pacing(db) -> tuple[int, int, int]:
    row = db.execute("SELECT status, resume_after, interval FROM request_pacing WHERE id = 1").fetchone()
    if row:
        return row

    # Паузы из версии 1.0: код ответа тогда не сохранялся.
    old_catalog = db.execute("SELECT resume_after FROM catalog_pause WHERE id = 1").fetchone()
    old_scan = db.execute("SELECT resume_after FROM scans WHERE finished IS NULL ORDER BY id DESC LIMIT 1").fetchone()
    return 0, max(old_catalog[0] if old_catalog else 0, old_scan[0] if old_scan else 0), REQUEST_INTERVAL


def save_pause(db, market: Market, pause: ScanPaused) -> int:
    resume_after = math.ceil(time.time() + pause.seconds)
    interval = market.interval
    if pause.status == 429:
        interval = min(MAX_REQUEST_INTERVAL, interval * 2)
    with db:
        db.execute(
            "INSERT OR REPLACE INTO request_pacing VALUES (1, ?, ?, ?)",
            (pause.status, resume_after, interval),
        )
    return resume_after


def pause_message(status: int, resume_after: int) -> str:
    minutes = max(1, math.ceil((resume_after - time.time()) / 60))
    if status == 429:
        return f"FunPay ограничил частоту запросов (429). Продолжу автоматически примерно через {minutes} мин. с меньшей частотой."
    if status == 403:
        return f"FunPay отказал в доступе к витрине (403). Обход остановлен. Повтори /niche не раньше чем через {minutes} мин."
    return f"Действует пауза из предыдущей версии плагина. Повтори /niche примерно через {minutes} мин."


def scan(db, market: Market, send, set_progress, enabled) -> int | None:
    row = db.execute("SELECT id, sections, finished FROM scans ORDER BY id DESC LIMIT 1").fetchone()
    now = int(time.time())
    if row and row[2] is not None and now - row[2] < CACHE_SECONDS:
        send("Показываю последнее сканирование. Новый обход доступен через 6 часов после предыдущего.")
        show_top(db, row[0], len(json.loads(row[1])), send)
        return None

    sections = json.loads(row[1]) if row and row[2] is None else None
    scan_id = row[0] if sections is not None else None
    done = {
        path for (path,) in db.execute("SELECT path FROM observations WHERE scan_id = ?", (scan_id,))
    } if scan_id is not None else set()
    status, resume_after, market.interval = pacing(db)
    if resume_after > now:
        set_progress(len(done), len(sections or ()), status, resume_after)
        send(pause_message(status, resume_after))
        return resume_after if status == 429 else None

    if sections is None:
        try:
            sections = market.catalog()
        except ScanPaused as pause:
            resume_after = save_pause(db, market, pause)
            set_progress(0, 0, pause.status, resume_after)
            send(pause_message(pause.status, resume_after))
            return resume_after if pause.status == 429 else None
        with db:
            scan_id = db.execute("INSERT INTO scans (sections) VALUES (?)", (json.dumps(sections),)).lastrowid

    total = len(sections)
    set_progress(len(done), total)
    send(f"Сканирую каталог FunPay. Готово {len(done)} из {total} разделов. Повтори /niche для промежуточного отчёта.")
    failures_in_a_row = 0
    for path in pending_sections(sections, done):
        if not enabled():
            return None
        try:
            metrics, limited = parse_market(market.get(path).content)
            payload = json.dumps(metrics, ensure_ascii=False)
            failures_in_a_row = 0
        except ScanPaused as pause:
            resume_after = save_pause(db, market, pause)
            set_progress(len(done), total, pause.status, resume_after)
            send(f"{pause_message(pause.status, resume_after)} Прогресс: {len(done)} из {total}.")
            return resume_after if pause.status == 429 else None
        except (requests.RequestException, ValueError, html.etree.LxmlError) as error:
            logger.warning("Не удалось прочитать витрину %s (%s)", path, type(error).__name__)
            failures_in_a_row += 1
            if failures_in_a_row >= 5:
                send("Пять витрин подряд недоступны. Прогресс сохранён. Позже повтори /niche.")
                return None
            payload, limited = None, False

        with db:
            db.execute(
                "INSERT INTO observations VALUES (?, ?, ?, ?, ?)",
                (scan_id, path, int(time.time()), payload, int(limited)),
            )
        done.add(path)
        set_progress(len(done), total)

    with db:
        db.execute("UPDATE scans SET finished = ? WHERE id = ?", (int(time.time()), scan_id))
    show_top(db, scan_id, total, send)
    return None


def register(vanguard: Vanguard) -> None:
    telegram = vanguard.telegram
    if telegram is None:
        return

    lock = Lock()
    progress = None

    def set_progress(done: int, total: int, status: int = 0, until: int = 0) -> None:
        nonlocal progress
        progress = done, total, status, until

    def niche(message: Message) -> None:
        nonlocal progress
        user = message.from_user
        if (
            message.chat.type != "private" or user is None
            or user.id not in telegram.authorized_users
        ):
            return

        def enabled() -> bool:
            plugin = vanguard.plugins.get(UUID)
            return plugin is not None and plugin.enabled and user.id in telegram.authorized_users

        def send(body: str) -> None:
            if enabled():
                telegram.bot.send_message(message.chat.id, body, parse_mode="HTML", disable_web_page_preview=True)

        if not enabled():
            return

        if not lock.acquire(blocking=False):
            current = progress
            if current is None:
                send("Готовлю каталог FunPay.")
            else:
                done, total, status, until = current
                body = f"Готово {done} из {total} разделов." if total else "Готовлю каталог FunPay."
                if until > time.time():
                    body += f" {pause_message(status, until)}"
                send(body)
                if done >= MIN_PREVIEW_SECTIONS:
                    for body in preview_report():
                        send(body)
            return

        progress = None

        def run() -> None:
            try:
                with closing(connect()) as db, requests.Session() as session:
                    for body in preview_report():
                        send(body)
                    market = Market(session)
                    while enabled():
                        resume_after = scan(db, market, send, set_progress, enabled)
                        if resume_after is None:
                            break
                        while enabled() and (remaining := resume_after - time.time()) > 0:
                            time.sleep(min(remaining, 30))
            except Exception:
                logger.exception("Ошибка сбора данных FunPay")
                send("Не удалось завершить анализ FunPay. Попробуй позже и проверь лог Vanguard.")
            finally:
                lock.release()

        Thread(target=run, name="niche-scout", daemon=True).start()

    telegram.msg_handler(niche, commands=["niche"])
    vanguard.add_telegram_commands(UUID, [("niche", "Найти топ ниш FunPay", True)])


BIND_TO_PRE_INIT = [register]
