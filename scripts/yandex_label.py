#!/usr/bin/env python3
"""
Печать ярлыков Яндекс Доставки — настоящих, из API.

Зачем: в админке ярлык рисуется в браузере, и для СДЭК этого достаточно.
Для Яндекса нужен их собственный PDF: на нём их штрихкод и сортировочные
метки, по которым посылку принимают в пункте. Свой ярлык там не отсканируют.

Запуск:
  YANDEX_TOKEN=... python3 scripts/yandex_label.py            # все заказы из ship_result.json
  YANDEX_TOKEN=... python3 scripts/yandex_label.py --id <request_id>

Ярлыки складываются в data/labels/<request_id>.pdf.
"""
import json
import os
import sys
import urllib.error
import urllib.request

API = "https://b2b-authproxy.taxi.yandex.net/api/b2b/platform"
RESULT = "data/ship_result.json"
OUTDIR = "data/labels"


def generate(token, request_ids, size="75x120", one_per_page=True):
    """Возвращает PDF байтами.

    size: 75x120 — этикетка на термопринтер, 210x297 — лист А4.
    """
    body = {
        "request_ids": request_ids,
        "generate_type": "one" if one_per_page else "many",
        "label_size_mm": size,
        "language": "ru",
    }

    req = urllib.request.Request(
        API + "/request/generate-labels", data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": "Bearer " + token,
                 "Content-Type": "application/json",
                 "Accept": "application/pdf"})

    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        raise RuntimeError(_reason(raw) or f"HTTP {e.code}")


def _reason(raw):
    try:
        d = json.loads(raw)
    except json.JSONDecodeError:
        return raw[:200].strip()
    parts = [d.get("message"), d.get("description")]
    for er in d.get("errors") or []:
        if isinstance(er, dict):
            parts.append(er.get("message"))
    return "; ".join(str(p) for p in parts if p)[:300]


def main():
    token = os.environ.get("YANDEX_TOKEN", "").strip()
    if not token:
        print("нет YANDEX_TOKEN", file=sys.stderr)
        return 2

    args = sys.argv[1:]
    if "--id" in args:
        ids = [args[args.index("--id") + 1]]
    else:
        done = (json.load(open(RESULT, encoding="utf-8")).get("done") or {})
        ids = [v["request_id"] for v in done.values()
               if v.get("ok") and v.get("service") == "yandex" and v.get("request_id")]

    if not ids:
        print("нет отправленных яндекс-заказов")
        return 0

    os.makedirs(OUTDIR, exist_ok=True)

    for rid in ids:
        try:
            pdf = generate(token, [rid])
        except RuntimeError as e:
            print(f"[{rid}] ошибка: {e}")
            continue

        path = os.path.join(OUTDIR, f"{rid}.pdf")
        with open(path, "wb") as f:
            f.write(pdf)
        print(f"[{rid}] ярлык: {path} ({len(pdf) // 1024} КБ)")

    return 0


if __name__ == "__main__":
    sys.exit(main())
