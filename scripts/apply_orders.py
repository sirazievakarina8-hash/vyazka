#!/usr/bin/env python3
"""
Забирает заказы из канала ntfy и уводит купленные вещи в архив.

Запускается по расписанию в GitHub Actions — даже когда админка закрыта,
а телефон выключен. Прячет вещи у ВСЕХ покупателей, а не только у того,
кто оформил заказ.
"""
import json, re, sys, os, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta

TOPIC      = "vyazka-47fqpjvfgndi0rurwdrq"
NTFY       = f"https://ntfy.sh/{TOPIC}/json"
SOLD_PATH  = "data/sold.json"
SEEN_PATH  = "data/orders_seen.json"
ARCHIVE_DAYS = 7

# Всё, что пришло в канал РАНЬШЕ этой даты — тестовые сообщения при настройке.
# Игнорируем навсегда, чтобы тесты не уводили реальные вещи в архив.
GO_LIVE = datetime(2026, 12, 4, 23, 15, 0, tzinfo=timezone.utc)

SKU_RE = re.compile(r"ВЯЗ[-\s]?(\d{1,4})", re.IGNORECASE)


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def fetch_orders(hours=26):
    """Сообщения канала за последние N часов (публичный топик — авторизация не нужна)."""
    url = f"{NTFY}?poll=1&since={hours}h"
    req = urllib.request.Request(url, headers={"User-Agent": "vyazka-orders/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read().decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError) as e:
        print(f"канал недоступен: {e}")
        return []

    out = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        if d.get("event") != "message":
            continue
        title = d.get("title") or ""
        msg = d.get("message") or ""
        if "Заказ" not in title and "Итого:" not in msg:
            continue
        out.append(d)
    return out


def parse_sku(title, msg=""):
    """Достаём артикул из текста заказа: ВЯЗ-003 → 3."""
    found = SKU_RE.findall(f"{title}\n{msg}")
    return sorted({int(n) for n in found})


def main():
    sold     = load_json(SOLD_PATH, {"sold": [], "returned": [], "deleted": []})
    seen     = load_json(SEEN_PATH, {"seen": {}})
    orders   = fetch_orders()

    sold.setdefault("sold", [])
    sold.setdefault("returned", [])
    seen.setdefault("seen", {})

    returned_ids = {r["id"] for r in sold["returned"]}
    have = {s["id"] for s in sold["sold"]}

    added = []
    for o in orders:
        oid = o.get("id")
        if not oid or oid in seen["seen"]:
            continue

        # время заказа: ntfy отдаёт unix-время
        ts = o.get("time")
        when = (datetime.fromtimestamp(ts, tz=timezone.utc) if ts
                else datetime.now(timezone.utc))

        # отсечка: тестовые сообщения до запуска не считаем продажами
        if when < GO_LIVE:
            seen["seen"][oid] = {"at": "pre-launch", "ids": [],
                                 "title": o.get("title"), "note": "до запуска"}
            continue

        at = when.isoformat().replace("+00:00", "Z")

        ids = parse_sku(o.get("title") or "", o.get("message") or "")
        seen["seen"][oid] = {"at": at, "ids": ids, "title": o.get("title")}

        for i in ids:
            # вещь уже в архиве — не дублируем
            if i in have:
                continue
            # админ вернул её в продажу — уважаем решение админа
            if i in returned_ids:
                continue
            sold["sold"].append({"id": i, "at": at})
            have.add(i)
            added.append(i)

    if not added:
        # всё равно сохраняем seen: чтобы не разбирать те же заказы снова
        if seen["seen"]:
            write(SEEN_PATH, seen)
        print("новых продаж нет")
        return 0

    # выбрасываем записи старше ARCHIVE_DAYS — они и так не показываются
    cutoff = datetime.now(timezone.utc) - timedelta(days=ARCHIVE_DAYS * 4)
    sold["sold"] = [s for s in sold["sold"]
                    if safe_dt(s.get("at")) > cutoff]
    sold["updated"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

    write(SOLD_PATH, sold)
    write(SEEN_PATH, seen)

    print(f"в архив ушло: {len(added)} поз. → {sorted(added)}")
    return 0


def safe_dt(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return datetime.min.replace(tzinfo=timezone.utc)


def write(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


if __name__ == "__main__":
    sys.exit(main())
