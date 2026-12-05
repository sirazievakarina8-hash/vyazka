#!/usr/bin/env python3
"""
Сборка справочника пунктов выдачи Яндекса из полного списка API.

Что было сломано: в data/pvz_y лежали id, обрезанные до 12 символов
(«0193aa801c95» вместо «0193aa801c957146907652042d5ce7f2»). Яндекс такие
не находит и отвечает «Not found station by station_id» — то есть заказ
в пункт не создался бы ни разу. Плюс была только часть операторов.

Здесь id берём целиком, из поля id (именно его принимает platform_station).

Запуск:
  YANDEX_TOKEN=... python3 scripts/refresh_yandex_pvz.py
Файл со списком всех пунктов кэшируется в /tmp/yandex_points.json (58 МБ).
"""
import json
import os
import sys
import urllib.request

API = "https://b2b-authproxy.taxi.yandex.net/api/b2b/platform/pickup-points/list"
CACHE = "/tmp/yandex_points.json"
OUTDIR = "data/pvz_y"

# как Яндекс подписывает тип населённого пункта в конце названия
KINDS = {"г", "г.", "гор", "город", "п", "п.", "пос", "пос.", "посёлок", "поселок",
         "рп", "рп.", "р.п.", "дп", "дп.", "пгт", "пгт.", "с", "с.", "село",
         "д", "д.", "дер", "дер.", "деревня", "ст", "ст.", "станица", "х", "х.",
         "хутор", "аул", "аул.", "мкр", "мкр.", "р-н", "р-н."}


def load_points():
    if os.path.exists(CACHE):
        with open(CACHE, encoding="utf-8") as f:
            return json.load(f)["points"]

    token = os.environ.get("YANDEX_TOKEN", "").strip()
    if not token:
        raise RuntimeError("нужен YANDEX_TOKEN")

    req = urllib.request.Request(
        API, data=b"{}", method="POST",
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})

    with urllib.request.urlopen(req, timeout=180) as r:
        pts = json.load(r)["points"]

    with open(CACHE, "w", encoding="utf-8") as f:
        json.dump({"points": pts}, f, ensure_ascii=False)
    return pts


def norm(name):
    """«Казань г» → «казань», «Ростов-на-Дону» → «ростов-на-дону»."""
    s = (name or "").strip().lower().replace("ё", "е")
    bits = s.replace(",", " ").split()
    while bits and bits[-1] in KINDS:
        bits.pop()
    return " ".join(bits)


def street_house(a):
    """На сайте показываем «улица Баумана 15» — без города, он и так выбран."""
    street = (a.get("street") or "").strip()
    house = " ".join(x for x in ((a.get("house") or "").strip(),
                                 (a.get("housing") or "").strip()) if x)
    if street:
        return " ".join(x for x in (street, house) if x)
    full = (a.get("full_address") or "").strip()
    city = (a.get("locality") or "").strip()
    if city and full.lower().startswith(city.lower()):
        return full[len(city):].strip(" ,")
    return full


def main():
    pts = load_points()
    print(f"пунктов от Яндекса: {len(pts)}")

    by_city = {}
    for p in pts:
        a = p.get("address") or {}
        key = norm(a.get("locality"))
        if not key:
            continue
        # берём только те, где платим мы: иначе курьер потребует деньги с получателя
        if "already_paid" not in (p.get("payment_methods") or ["already_paid"]):
            continue
        by_city.setdefault(key, []).append(p)

    cities = json.load(open("data/cities.json", encoding="utf-8"))
    seen, written, points_total = {}, 0, 0

    for c in cities:
        key = norm(c["name"])
        group = by_city.get(key)
        if not group:
            continue
        code = str(c["code"])
        if code in seen:          # в cities.json бывают повторы кодов
            continue
        seen[code] = True

        # сначала ПВЗ Яндекс Маркета: они надёжнее и их показывает кабинет
        group.sort(key=lambda p: (p.get("operator_id") != "market_l4g",
                                  street_house(p.get("address") or {})))

        rows, used = [], set()
        for p in group:
            addr = street_house(p.get("address") or {})
            if not addr or addr in used:
                continue
            used.add(addr)
            rows.append([p["id"], addr])

        if not rows:
            continue

        with open(os.path.join(OUTDIR, code + ".json"), "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False, separators=(",", ":"))
        written += 1
        points_total += len(rows)

    print(f"записано городов: {written} | пунктов: {points_total}")

    # контроль: id должен быть длинным, иначе Яндекс снова его не найдёт
    sample = json.load(open(os.path.join(OUTDIR, "424.json"), encoding="utf-8"))
    bad = [r for r in sample if len(r[0]) < 20]
    print(f"Казань: {len(sample)} пунктов | обрезанных id: {len(bad)}")
    print("пример:", sample[0])
    return 0


if __name__ == "__main__":
    sys.exit(main())
