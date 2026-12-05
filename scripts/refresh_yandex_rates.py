#!/usr/bin/env python3
"""
Пересчёт тарифов Яндекс Доставки через pricing-calculator.

Зачем: на сайте лежала одна цена на город (data/ship-yandex.json, поле p),
одинаковая для пункта и для двери. На деле Яндекс считает по-разному:
Казань 2 кг — 450 ₽ в пункт и 670 ₽ до двери. Разница ~50%, и мы либо
теряли деньги на курьере, либо завышали цену пункта.

Теперь для каждого города два числа: p — до пункта, c — до двери.

Запуск (ключи в секретах, в коде их нет):
  YANDEX_TOKEN=... YANDEX_PLATFORM_ID=... python3 scripts/refresh_yandex_rates.py
"""
import json
import os
import sys
import threading
import time
import queue
import urllib.error
import urllib.request

API = "https://b2b-authproxy.taxi.yandex.net/api/b2b/platform"
OUT = "data/ship-yandex.json"
BASE_KG = 2          # тариф плоский до 3 кг, берём 2 как базу для расчёта
WORKERS = 4          # 3 запроса/сек; больше — ловим 429
PAUSE = 0.25


def call(token, src, city, tariff):
    body = {
        "source": {"platform_station_id": src},
        "destination": {"address": city},
        "tariff": tariff,
        "total_weight": BASE_KG * 1000,
        "total_assessed_price": 3000,
        "client_price": 3000,
        "payment_method": "already_paid",
        "places": [{"physical_dims": {"weight_gross": BASE_KG * 1000, "dx": 35, "dy": 30, "dz": 15}}],
    }

    for attempt in range(6):
        req = urllib.request.Request(
            API + "/pricing-calculator", data=json.dumps(body).encode(), method="POST",
            headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})

        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                d = json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(1.5 * (attempt + 1))
                continue
            return None, None, f"HTTP {e.code}"
        except Exception:
            time.sleep(1.0)
            continue

        price = _rub(d.get("pricing_total"))
        days = d.get("delivery_days")
        return price, days, None

    return None, None, "лимит запросов"


def _rub(v):
    if not v:
        return None
    try:
        return int(round(float(str(v).split()[0])))
    except (ValueError, IndexError):
        return None


def main():
    token = os.environ.get("YANDEX_TOKEN", "").strip()
    src = os.environ.get("YANDEX_PLATFORM_ID", "").strip()
    if not token or not src:
        print("нужны YANDEX_TOKEN и YANDEX_PLATFORM_ID", file=sys.stderr)
        return 2

    old = json.load(open(OUT, encoding="utf-8"))
    cities = list(old)

    out, fails, lock = {}, [], threading.Lock()
    q = queue.Queue()
    for c in cities:
        q.put(c)

    done = [0]

    def worker():
        while True:
            try:
                city = q.get_nowait()
            except queue.Empty:
                return

            dp, dd, e1 = call(token, src, city, "self_pickup")
            time.sleep(PAUSE)
            cp, cd, e2 = call(token, src, city, "time_interval")

            with lock:
                done[0] += 1
                if dp or cp:
                    # дни берём максимум из двух тарифов: обещаем худший срок
                    days = max([x for x in (dd, cd) if x] or [0]) or None
                    out[city] = {"p": dp, "c": cp, "d": days}
                else:
                    fails.append(city)
                    out[city] = old.get(city, {})
                if done[0] % 50 == 0:
                    print(f"  {done[0]}/{len(cities)}", flush=True)
            time.sleep(PAUSE)

    t0 = time.time()
    ts = [threading.Thread(target=worker) for _ in range(WORKERS)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()

    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))

    ok = sum(1 for v in out.values() if v.get("c"))
    print(f"\nготово за {(time.time()-t0)/60:.1f} мин: {ok}/{len(cities)} городов с ценой")
    if fails:
        print(f"не посчитались ({len(fails)}): {', '.join(fails[:10])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
