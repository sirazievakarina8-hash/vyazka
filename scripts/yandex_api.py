#!/usr/bin/env python3
"""
Яндекс Доставка (NDD API v2) — заказ на следующий день.

Три шага, каждый отдельным вызовом:
  1. POST /offers/create   — Яндекс считает варианты доставки, отдаёт offer_id
  2. POST /offers/confirm  — бронируем оффер, получаем request_id (это и есть заказ)
  3. GET  /request/info    — статус и трек-номер

Почему так, а не одним запросом: /request/create тоже есть, но он берёт ближайшее
доступное время и цену не показывает. Через оффер мы видим, сколько реально
стоит доставка, и можем отказаться, если она ушла выше, чем насчитал сайт.

Ключи лежат в секретах репозитория, в открытом коде их нет:
  YANDEX_TOKEN        — OAuth-токен из кабинета Яндекс Доставки
  YANDEX_PLATFORM_ID  — код точки, ОТКУДА везём (UUID склада или ПВЗ)
  YANDEX_MERCHANT_ID  — необязательно, если мерчанты зарегистрированы
  YANDEX_TEST=1       — переключить на тестовый контур
"""
import json
import os
import urllib.error
import urllib.request

PROD = "https://b2b-authproxy.taxi.yandex.net/api/b2b/platform"
TEST = "https://b2b.taxi.tst.yandex.net/api/b2b/platform"

# Точка, откуда сдаём посылки: СПб, 1-я Советская ул., 6 (пункт приёма Яндекса).
# Это не секрет — обычный идентификатор точки из кабинета. Секрет только токен.
PLATFORM_DEFAULT = "a543853a-04a7-40df-833e-b6e9bed96089"


def base_url():
    return TEST if os.environ.get("YANDEX_TEST", "").strip() in ("1", "true", "yes") else PROD


def config():
    """Читает настройки из окружения. Падает сразу и понятно, если чего-то нет."""
    token = (os.environ.get("YANDEX_TOKEN") or "").strip()
    if not token:
        raise RuntimeError("нет YANDEX_TOKEN — добавьте секрет YANDEX_TOKEN в настройки репозитория")

    # точку можно переопределить секретом, но по умолчанию берём нашу точку приёма
    platform = (os.environ.get("YANDEX_PLATFORM_ID") or "").strip() or PLATFORM_DEFAULT

    merchant = (os.environ.get("YANDEX_MERCHANT_ID") or "").strip() or None
    return token, platform, merchant


# ─══════════════════════ вызовы ══════════════════════─

def call(path, token, body=None, method="POST", query=""):
    url = base_url() + path + (("?" + query) if query else "")
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None

    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
        "Accept-Language": "ru",
    })

    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return json.load(r)

    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        raise RuntimeError(_readable(raw) or f"HTTP {e.code}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"Яндекс недоступен: {e.reason}")


def _readable(raw):
    """Достаём из ответа человеческую причину отказа, а не весь JSON."""
    try:
        d = json.loads(raw)
    except json.JSONDecodeError:
        return raw[:300].strip()

    parts = []

    # обычная ошибка: {"message": "...", "code": "..."}
    for key in ("message", "description", "details"):
        v = d.get(key)
        if isinstance(v, str) and v.strip():
            parts.append(v.strip())
        elif isinstance(v, dict) and v.get("message"):
            parts.append(str(v["message"]).strip())

    # ошибки по полям: {"errors": [{"field": "...", "message": "..."}]}
    for er in d.get("errors") or []:
        if isinstance(er, dict):
            f = er.get("field") or er.get("path") or ""
            m = er.get("message") or er.get("code") or ""
            parts.append((f + ": " if f else "") + str(m))
        elif er:
            parts.append(str(er))

    # валидация в формате {"validation_errors": {...}}
    for k, v in (d.get("validation_errors") or {}).items():
        parts.append(f"{k}: {v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)}")

    return "; ".join(dict.fromkeys(p for p in parts if p))[:400]


# ─══════════════════════ заявка ══════════════════════─

# Кириллица в служебных полях Яндекса не нужна: это идентификаторы, а не текст
TRANSLIT = {"А":"A","Б":"B","В":"V","Г":"G","Д":"D","Е":"E","Ё":"E","Ж":"ZH","З":"Z",
            "И":"I","Й":"Y","К":"K","Л":"L","М":"M","Н":"N","О":"O","П":"P","Р":"R",
            "С":"S","Т":"T","У":"U","Ф":"F","Х":"KH","Ц":"TS","Ч":"CH","Ш":"SH",
            "Щ":"SCH","Ъ":"","Ы":"Y","Ь":"","Э":"E","Ю":"YU","Я":"YA"}


def _code(raw, fallback="VYAZ"):
    """«ВЯЗ-2026-0019» → «VYAZ-2026-0019».

    Штрихкод и номер заказа -- служебные строки: их читает сканер и сверяет
    оператор в кабинете. Кириллице там делать нечего."""
    s = str(raw or "").strip()
    if not s:
        return fallback

    out = []
    for ch in s:
        up = ch.upper()
        if up in TRANSLIT:
            t = TRANSLIT[up]
            out.append(t.lower() if ch.islower() else t)
        else:
            out.append(ch)

    res = "".join(c for c in "".join(out) if c.isalnum() or c in "-_")
    return res or fallback


# сокращения районов и типов улиц — Яндекс ждёт название, тип есть в full_address
STREET_PREFIX = ("ул.", "ул ", "улица ", "пр-т ", "пр. ", "просп.", "просп ", "проспект ",
                 "пер.", "пер ", "переулок ", "б-р ", "бульвар ", "пл.", "пл ", "площадь ",
                 "ш.", "ш ", "шоссе ", "наб.", "наб ", "набережная ", "туп.", "туп ",
                 "тупик ", "мкр ", "микрорайон ", "дор.", "дор ", "дорога ")


def _street(raw):
    v = " ".join(str(raw or "").split()).strip(" ,")
    low = v.lower()
    for p in STREET_PREFIX:
        if low.startswith(p):
            return v[len(p):].strip(" ,")
    return v


def _house(raw):
    v = " ".join(str(raw or "").split()).strip(" ,")
    low = v.lower()
    for p in ("д.", "д ", "дом "):
        if low.startswith(p):
            return v[len(p):].strip(" ,")
    return v


def _phone(raw):
    digits = "".join(c for c in (raw or "") if c.isdigit())
    if len(digits) == 11 and digits[0] in "78":
        return "+7" + digits[1:]
    if len(digits) == 10:
        return "+7" + digits
    return "+" + digits if digits else ""


def _person(full):
    """«Анна Иванова» → имя и фамилия. Яндекс просит их раздельно."""
    bits = (full or "").strip().split()
    if not bits:
        return "", ""
    if len(bits) == 1:
        return bits[0], ""
    return bits[0], " ".join(bits[1:])


def build_request(task, pkg, platform_id, merchant_id=None):
    """Тело для /offers/create.

    pkg — {'weight_g': int, 'box': (длина, ширина, высота)} в сантиметрах.
    Доставка до двери — custom_location с адресом, до пункта — platform_station.
    """
    d = task.get("delivery") or {}
    courier = bool(d.get("courier"))
    no = task.get("no") or "VYAZ-0"

    first, last = _person(d.get("name"))
    phone = _phone(d.get("phone"))
    if not first or not phone:
        raise RuntimeError("нет имени или телефона получателя")

    L, W, H = pkg["box"]
    weight_g = int(pkg["weight_g"])
    place_barcode = _code(f"{no}-1")[:30]

    # ── куда везём ──
    if courier:
        city = (d.get("city") or "").strip()
        street = (d.get("street") or "").strip()
        house = (d.get("house") or "").strip()
        flat = (d.get("flat") or "").strip()

        if not city:
            raise RuntimeError("не указан город доставки")
        if not street or not house:
            raise RuntimeError("не указаны улица и дом — курьер не найдёт адрес")

        # «кв. 3» → «3»: Яндекс ждёт номер, а не подпись
        room = flat
        for prefix in ("кв.", "кв ", "оф.", "оф ", "пом.", "пом "):
            if room.lower().startswith(prefix):
                room = room[len(prefix):].strip()

        details = {
            "full_address": ", ".join(x for x in (city, street, house, flat) if x),
            "locality": city,
            "street": _street(street),
            "house": _house(house),
        }
        if room:
            details["room"] = room

        destination = {"type": "custom_location", "custom_location": {"details": details}}
    else:
        point = (d.get("point") or "").strip()
        if not point:
            raise RuntimeError("не выбран пункт выдачи Яндекса")

        # Яндекс принимает только полный id из pickup-points/list (32 символа).
        # Обрезанный код он не находит: «Not found station by station_id».
        if len(point) < 20:
            raise RuntimeError(f"код пункта «{point}» неполный — нужен id из API, а не первые символы")
        destination = {
            "type": "platform_station",
            "platform_station": {"platform_id": point},
        }

    # ── товары ──
    items = []
    for it in task.get("items") or []:
        price = int(it.get("price") or 0)
        items.append({
            "count": int(it.get("qty") or 1),
            "name": (it.get("title") or "Вещь")[:100],
            "article": _code(it.get("sku") or "VYAZ-0"),
            "billing_details": {"unit_price": price, "assessed_unit_price": price},
            "physical_dims": {"dx": L, "dy": W, "dz": H},
            "place_barcode": place_barcode,
        })

    if not items:
        raise RuntimeError("в заказе нет вещей")

    # оператору вернём привычный номер, но в ASCII: ВЯЗ-2026-0019 → VYAZ-2026-0019
    info = {"operator_request_id": _code(no), "comment": f"{no} · {d.get('shop') or 'mayak'}"}
    if merchant_id:
        info["merchant_id"] = merchant_id

    return {
        "info": info,
        "source": {"platform_station": {"platform_id": platform_id}},
        "destination": destination,
        "items": items,
        "places": [{
            "physical_dims": {"weight_gross": max(weight_g, 100), "dx": L, "dy": W, "dz": H},
            "barcode": place_barcode,
        }],
        "billing_info": {"payment_method": "already_paid", "delivery_cost": 0},
        "recipient_info": {
            "first_name": first,
            "last_name": last,
            "phone": phone,
        },
        "last_mile_policy": "time_interval",
    }


def create_order(task, pkg, token=None, platform_id=None, merchant_id=None):
    """Заявка целиком: посчитали оффер → забронировали → вернули номер.

    Возвращает {'request_id', 'offer_id', 'price', 'days'}.
    """
    if token is None or platform_id is None:
        token, platform_id, merchant_id = config()

    body = build_request(task, pkg, platform_id, merchant_id)

    # 1. варианты доставки — отдаём полный набор полей, включая цены
    offers = call("/offers/create", token, body).get("offers") or []
    if not offers:
        raise RuntimeError("Яндекс не предложил ни одного варианта доставки — проверьте адрес и точку отправки")

    offer = offers[0]
    offer_id = offer.get("offer_id")
    if not offer_id:
        raise RuntimeError("Яндекс вернул оффер без offer_id")

    det = offer.get("offer_details") or {}
    price = _rub(det.get("pricing"))

    # 2. бронируем — вот здесь заказ и появляется
    res = call("/offers/confirm", token, {"offer_id": offer_id})
    request_id = res.get("request_id")
    if not request_id:
        raise RuntimeError("оффер подтвердился, но номер заказа не вернулся")

    interval = det.get("delivery_interval") or {}
    days = _days(interval.get("min"), interval.get("max"))

    return {"request_id": request_id, "offer_id": offer_id, "price": price, "days": days}


def _rub(pricing):
    """«810.50 RUB» → 810."""
    if not pricing:
        return None
    try:
        return int(float(str(pricing).split()[0]))
    except (ValueError, IndexError):
        return None


def _days(start, end):
    """Срок в днях по интервалу доставки — для сверки с тем, что обещали на сайте."""
    if not start or not end:
        return None
    try:
        from datetime import datetime
        f = lambda s: datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return max(1, (f(end) - f(start)).days + 1)
    except (ValueError, TypeError):
        return None


def request_status(request_id, token=None):
    """Статус и трек-номер заказа: для админки и для сверки после отправки."""
    if token is None:
        token, _, _ = config()

    d = call("/request/info", token, method="GET",
             query="request_id=" + urllib.request.quote(str(request_id)))

    return {
        "status": d.get("status"),
        "tracking": d.get("tracking_number") or d.get("trackingNumber"),
        "raw": d,
    }
