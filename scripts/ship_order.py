#!/usr/bin/env python3
"""
Создаёт заказ на доставку в СДЭК и возвращает трек-номер.

Запускается из админки кнопкой «Отправить в СДЭК» — админка кладёт файл
data/ship_queue.json с заданием, GitHub Actions его забирает, создаёт заказ
и пишет результат в data/ship_result.json.

Ключи СДЭК лежат в секретах репозитория (CDEK_CLIENT_ID / CDEK_CLIENT_SECRET),
в открытом коде их нет.

Тарифы:
  136 — Посылка, склад-склад: сдаёшь в ПВЗ, получатель забирает в ПВЗ (дешевле)
  138 — Посылка, дверь-склад: курьер забирает из магазина (дороже)
"""
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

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

def build_order(task, token):
    """Собирает тело запроса. Тариф 136 требует пункты, а не адреса."""
    d = task.get("delivery") or {}
    pvz = (d.get("point") or "").strip()
    if not pvz:
        raise RuntimeError("не выбран пункт выдачи СДЭК")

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

    return {
        "type": 1,
        "tariff_code": 136,
        "comment": f"{task.get('no') or 'заказ'} · {shop}",
        "shipment_point": from_point,
        "delivery_point": pvz,
        "recipient": {"name": name, "phones": [{"number": phone}]},
        "packages": [{
            "number": f"{task.get('no') or 'VYAZ'}-{ts}"[:30],
            "weight": max(p["weight_g"], 200),
            "length": L, "width": W, "height": H,
            "items": items or [{"name": "Вещь", "ware_key": "VYAZ-0",
                                "payment": {"value": 0}, "cost": 0,
                                "weight": 400, "amount": 1}],
        }],
    }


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

    token = get_token()
    results = load(RESULT_PATH, {"done": {}})
    results.setdefault("done", {})

    left = []
    for task in tasks:
        no = task.get("no") or task.get("id") or "?"

        # Яндекс — только расчёт и ПВЗ, заказы через СДЭК
        if (task.get("delivery") or {}).get("method") != "cdek":
            print(f"[{no}] пропуск: способ {(task.get('delivery') or {}).get('method')}")
            continue

        try:
            body = build_order(task, token)
            r = create_order(body, token)
            results["done"][no] = {
                "ok": True,
                "uuid": r["uuid"],
                "cdek_number": r["cdek_number"],
                "at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            }
            print(f"[{no}] СДЭК создан: {r['cdek_number'] or r['uuid']}")

        except Exception as e:
            results["done"][no] = {
                "ok": False,
                "error": str(e)[:400],
                "at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            }
            print(f"[{no}] ОШИБКА: {e}")

    save(RESULT_PATH, results)
    save(QUEUE_PATH, {"tasks": left})
    print(f"обработано: {len(tasks) - len(left)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
