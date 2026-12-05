#!/usr/bin/env python3
"""
Создаёт заказ на доставку в СДЭК или Яндекс Доставку и возвращает трек-номер.

Службу выбираем по delivery.method: cdek → тариф 136/137, yandex → NDD API (см. yandex_api.py).

Запускается из админки кнопкой «Отправить в СДЭК» — админка кладёт файл
data/ship_queue.json с заданием, GitHub Actions его забирает, создаёт заказ
и пишет результат в data/ship_result.json.

Ключи СДЭК лежат в секретах репозитория (CDEK_CLIENT_ID / CDEK_CLIENT_SECRET),
в открытом коде их нет.

Тарифы:
  136 — Посылка, склад-склад: сдаёшь в ПВЗ, получатель забирает в ПВЗ (дешевле)
  137 — Посылка, склад-дверь: сдаёшь в ПВЗ, курьер везёт получателю до двери
  138 — Посылка, дверь-склад: курьер забирает из магазина (дороже)

Тариф 137 требует адрес, а не код пункта: в теле заказа вместо delivery_point
уходит to_location с кодом города и строкой адреса. Поля несовместимы —
если передать оба, СДЭК отклонит заказ.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

QUEUE_PATH  = "data/ship_queue.json"
RESULT_PATH = "data/ship_result.json"

CDEK_API = "https://api.cdek.ru/v2"

# ── откуда отправляем ──
# Тариф 136 (склад-склад) требует, чтобы посылку сдали в конкретный ПВЗ.
# Это ближайший к магазину пункт, который принимает отправления.
SHIPMENT_POINTS = {
    "mayak":    "SPB289",   # Литейный пр., 15 — 8 минут от Маяковского 22-24
    "apraksin": "SPB289",   # от Апраксина тоже удобнее всего Литейный
}

# Вес и габариты вещей — те же, что на сайте, чтобы цена совпадала
GARMENT = {
    "Футболка": {"w": 200, "box": [28, 20, 3]},  "Лонгслив": {"w": 250, "box": [30, 22, 4]},
    "Свитер":   {"w": 450, "box": [32, 26, 7]},  "Свитшот":  {"w": 450, "box": [32, 26, 7]},
    "Худи":     {"w": 500, "box": [32, 26, 7]},  "Куртка":   {"w": 900, "box": [36, 28, 10]},
    "Ветровка": {"w": 600, "box": [34, 27, 8]},  "Жилет":    {"w": 400, "box": [31, 24, 6]},
    "Джинсы":   {"w": 600, "box": [32, 22, 6]},  "Штаны":    {"w": 500, "box": [32, 22, 6]},
    "Шорты":    {"w": 300, "box": [27, 20, 4]},
}
PACK_GR = 120
VOL_DIV = 5000

RATE_BOX = [
    (2,  [30, 25, 10]), (4,  [35, 30, 15]), (6,  [40, 30, 20]),
    (8,  [40, 35, 25]), (10, [45, 35, 30]), (15, [50, 40, 35]), (20, [55, 45, 40]),
]


# ═══════════════ токен ═══════════════

def get_token():
    cid = os.environ.get("CDEK_CLIENT_ID", "").strip()
    sec = os.environ.get("CDEK_CLIENT_SECRET", "").strip()
    if not cid or not sec:
        raise RuntimeError("нет CDEK_CLIENT_ID / CDEK_CLIENT_SECRET в переменных окружения")

    data = urllib.parse.urlencode({
        "grant_type": "client_credentials",
        "client_id": cid,
        "client_secret": sec,
    }).encode()

    req = urllib.request.Request(
        f"{CDEK_API}/oauth/token?parameters", data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"})

    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)["access_token"]


# ═══════════════ упаковка ═══════════════

def parcel(items):
    """Вес и коробка по составу заказа. Вещи лежат стопкой."""
    grams = PACK_GR
    vol = 0.0
    for it in items:
        g = GARMENT.get(it.get("type", ""), {"w": 400, "box": [30, 24, 6]})
        q = int(it.get("qty") or 1)
        grams += g["w"] * q
        vol += g["box"][0] * g["box"][1] * g["box"][2] * q

    vol *= 1.15
    billed = max(grams / 1000, vol / VOL_DIV)

    box = RATE_BOX[-1][1]
    for limit, b in RATE_BOX:
        if billed <= limit:
            box = b
            break

    return {"weight_g": int(grams), "billed_kg": round(billed, 2), "box": box}


# ═══════════════ заказ ═══════════════

CITIES_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "cities.json")


def city_code_for(name, hint=None):
    """Код населённого пункта СДЭК для to_location.

    Мини-приложение присылает код вместе с городом — так надёжнее: в справочнике
    205 городов с одинаковыми названиями (Иваново, Курган, Белый Яр…), и по имени
    легко попасть в чужой. Разбор по названию — только запасной путь."""
    if hint not in (None, ""):
        try:
            return int(hint)
        except (TypeError, ValueError):
            pass

    want = (name or "").strip().lower()
    if not want:
        return None
    try:
        with open(CITIES_PATH, encoding="utf-8") as f:
            cities = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return None

    exact = [c for c in cities if (c.get("name") or "").strip().lower() == want]
    if len(exact) == 1:
        return exact[0].get("code")
    # «Киров, городской округ Киров» → сравниваем часть до запятой
    short = [c for c in cities
             if (c.get("name") or "").strip().lower().split(",")[0].strip() == want]
    if len(short) == 1:
        return short[0].get("code")
    return None


def build_order(task, token):
    """Собирает тело запроса.

    Для ПВЗ — тариф 136 и delivery_point (код пункта).
    Для курьера — тариф 137 и to_location (код города + адрес одной строкой).
    """
    d = task.get("delivery") or {}
    courier = bool(d.get("courier"))

    p = parcel(task.get("items") or [])
    L, W, H = p["box"]

    shop = d.get("shop") or "mayak"
    from_point = SHIPMENT_POINTS.get(shop, SHIPMENT_POINTS["mayak"])

    name = (d.get("name") or "").strip()
    phone = (d.get("phone") or "").strip()
    if not name or not phone:
        raise RuntimeError("нет имени или телефона получателя")

    # СДЭК хочет телефон в виде +7XXXXXXXXXX
    digits = "".join(c for c in phone if c.isdigit())
    if len(digits) == 11 and digits[0] in "78":
        phone = "+7" + digits[1:]
    elif len(digits) == 10:
        phone = "+7" + digits
    else:
        phone = "+" + digits

    body = {
        "type": 1,
        "comment": f"{task.get('no') or 'заказ'} · {shop}" + (" · курьер" if courier else ""),
        "shipment_point": from_point,
        "recipient": {"name": name, "phones": [{"number": phone}]},
    }

    if courier:
        city = (d.get("city") or "").strip()
        street = (d.get("street") or "").strip()
        house = (d.get("house") or "").strip()
        flat = (d.get("flat") or "").strip()

        if not city:
            raise RuntimeError("не указан город доставки")
        if not street or not house:
            raise RuntimeError("не указаны улица и дом — курьер не найдёт адрес")
        if not re.search(r"\d", house):
            raise RuntimeError("в номере дома нет цифры")

        to_location = {"city": city, "address": ", ".join(x for x in (street, house, flat) if x)}
        code = city_code_for(city, d.get("cityCode"))
        if code:
            to_location["code"] = code

        body["tariff_code"] = 137          # посылка, склад-дверь
        body["to_location"] = to_location
    else:
        pvz = (d.get("point") or "").strip()
        if not pvz:
            raise RuntimeError("не выбран пункт выдачи СДЭК")
        body["tariff_code"] = 136          # посылка, склад-склад
        body["delivery_point"] = pvz

    items = []
    for it in task.get("items") or []:
        items.append({
            "name": (it.get("title") or "Вещь")[:100],
            "ware_key": (it.get("sku") or "").replace("ВЯЗ-", "VYAZ-") or "VYAZ-0",
            "payment": {"value": 0},
            "cost": int(it.get("price") or 0),
            "weight": GARMENT.get(it.get("type", ""), {"w": 400})["w"] * int(it.get("qty") or 1),
            "amount": int(it.get("qty") or 1),
        })

    ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")

    body["packages"] = [{
        "number": f"{task.get('no') or 'VYAZ'}-{ts}"[:30],
        "weight": max(p["weight_g"], 200),
        "length": L, "width": W, "height": H,
        "items": items or [{"name": "Вещь", "ware_key": "VYAZ-0",
                            "payment": {"value": 0}, "cost": 0,
                            "weight": 400, "amount": 1}],
    }]
    return body


def create_order(body, token):
    req = urllib.request.Request(
        f"{CDEK_API}/orders", data=json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + token,
                 "Content-Type": "application/json"}, method="POST")

    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            res = json.load(r)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        msgs = []
        try:
            d = json.loads(raw)
            for req_ in d.get("requests", []):
                for er in req_.get("errors", []):
                    msgs.append(f"{er.get('code')}: {er.get('message')}")
            ent = d.get("entity")
            if isinstance(ent, dict):
                for er in ent.get("errors", []):
                    msgs.append(str(er))
        except json.JSONDecodeError:
            msgs.append(raw[:300])
        raise RuntimeError("; ".join(msgs) or f"HTTP {e.code}")

    ent = res.get("entity") or {}
    uuid = ent.get("uuid")
    number = ent.get("cdek_number")

    # номер присваивается с задержкой — СДЭК сначала ставит «Создан»,
    # номер появляется через 10-40 секунд. Ждём до минуты.
    if uuid and not number:
        for _ in range(20):
            time.sleep(3)
            try:
                g = urllib.request.Request(f"{CDEK_API}/orders/{uuid}",
                                           headers={"Authorization": "Bearer " + token})
                with urllib.request.urlopen(g, timeout=20) as r:
                    d = json.load(r)
                ent2 = d.get("entity") or d
                number = ent2.get("cdek_number") or number
                if number:
                    break
            except (urllib.error.URLError, TimeoutError):
                pass

    return {"uuid": uuid, "cdek_number": number}


# ═══════════════ очередь ═══════════════

def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write("\n")


def main():
    queue = load(QUEUE_PATH, {"tasks": []})
    tasks = queue.get("tasks") or []
    if not tasks:
        print("очередь пуста")
        return 0

    results = load(RESULT_PATH, {"done": {}})
    results.setdefault("done", {})

    # токены берём лениво: если у магазина подключён только один сервис,
    # отсутствие ключей второго не должно ронять весь прогон
    cdek_token = None
    left = []
    done_cnt = 0

    for task in tasks:
        no = task.get("no") or task.get("id") or "?"
        method = (task.get("delivery") or {}).get("method")

        if method not in ("cdek", "yandex"):
            print(f"[{no}] пропуск: способ {method}")
            continue
        done_cnt += 1

        try:
            if method == "cdek":
                if cdek_token is None:
                    cdek_token = get_token()
                body = build_order(task, cdek_token)
                r = create_order(body, cdek_token)
                results["done"][no] = {
                    "ok": True,
                    "service": "cdek",
                    "uuid": r["uuid"],
                    "cdek_number": r["cdek_number"],
                    "tracking": r["cdek_number"],
                    "at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                }
                print(f"[{no}] СДЭК создан: {r['cdek_number'] or r['uuid']}")

            else:
                import yandex_api
                pkg = parcel(task.get("items") or [])
                r = yandex_api.create_order(task, pkg)
                results["done"][no] = {
                    "ok": True,
                    "service": "yandex",
                    "request_id": r["request_id"],
                    "tracking": r["request_id"],
                    "price": r["price"],
                    "days": r["days"],
                    "at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                }
                print(f"[{no}] Яндекс создан: {r['request_id']}"
                      + (f" · {r['price']} ₽" if r["price"] else ""))

        except Exception as e:
            results["done"][no] = {
                "ok": False,
                "service": method,
                "error": str(e)[:400],
                "at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            }
            print(f"[{no}] ОШИБКА ({method}): {e}")

    save(RESULT_PATH, results)
    save(QUEUE_PATH, {"tasks": left})
    print(f"в очереди было {len(tasks)}, отправлено {done_cnt}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
