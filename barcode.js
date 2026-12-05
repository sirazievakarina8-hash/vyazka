/* ═══════════════════════════════════════════════════════════
   Штрихкоды Code128 и термоэтикетки для ВЯЗКА
   Работает без библиотек — рисует чистый SVG, печатается
   на термопринтере без потери качества.
   ═══════════════════════════════════════════════════════════ */

/* Паттерны Code128: 107 символов, каждый — 6 цифр.
   Цифра = ширина полосы в модулях, чередование штрих/пробел. */
const C128 = [
  '212222','222122','222221','121223','121322','131222','122213','122312','132212','221213',
  '221312','231212','112232','122132','122231','113222','123122','123221','223211','221132',
  '221231','213212','223112','312131','311222','321122','321221','312212','322112','322211',
  '212123','212321','232121','111323','131123','131321','112313','132113','132311','211313',
  '231113','231311','112133','112331','132131','113123','113321','133121','313121','211331',
  '231131','213113','213311','213131','311123','311321','331121','312113','312311','332111',
  '314111','221411','431111','111224','111422','121124','121421','141122','141221','112214',
  '112412','122114','122411','142112','142211','241211','221114','413111','241112','134111',
  '111242','121142','121241','114212','124112','124211','411212','421112','421211','212141',
  '214121','412121','111143','111341','131141','114113','114311','411113','411311','113141',
  '114131','311141','411131','211412','211214','211232','2331112'
];

const START_B = 104, STOP = 106;

/* Code128B: символы с кодом 32..126. Кириллицу не поддерживает —
   поэтому артикул переводим в латиницу (ВЯЗ-005 → VYAZ-005). */
function code128Values(text){
  const out = [START_B];
  for (const ch of String(text)){
    const c = ch.charCodeAt(0);
    if (c < 32 || c > 126) throw new Error('Символ не для Code128B: ' + ch);
    out.push(c - 32);
  }
  // контрольная сумма: старт + каждый символ × его позиция
  let sum = START_B;
  for (let i = 1; i < out.length; i++) sum += out[i] * i;
  out.push(sum % 103);
  out.push(STOP);
  return out;
}

/* SVG-штрихкод. height — в тех же единицах, что и модуль, масштабируется CSS. */
function code128SVG(text, opts){
  opts = opts || {};
  const moduleW = opts.module || 2;      // ширина одного модуля
  const height   = opts.height || 60;    // высота полос
  const quiet    = 10;                   // белое поле по краям

  let values;
  try { values = code128Values(text); }
  catch(e){ return `<div style="font:11px system-ui;color:#c00">${e.message}</div>`; }

  let x = quiet, bars = '';
  for (const v of values){
    const pat = C128[v];
    for (let i = 0; i < pat.length; i++){
      const w = +pat[i] * moduleW;
      if (i % 2 === 0) bars += `<rect x="${x}" y="0" width="${w}" height="${height}"/>`;
      x += w;
    }
  }
  const totalW = x + quiet;

  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${totalW} ${height}"
      width="100%" height="${height}" preserveAspectRatio="none"
      shape-rendering="crispEdges" style="display:block;width:100%">
    <rect width="${totalW}" height="${height}" fill="#fff"/>
    <g fill="#000">${bars}</g>
  </svg>`;
}

/* Артикул ВЯЗ-005 → строка для штрихкода VYAZ-005.
   ВЯЗ переводим в VYAZ, цифры и дефис оставляем как есть. */
function skuToBarcode(sku){
  return String(sku || '')
    .toUpperCase()
    .replace(/В/g,'V').replace(/Я/g,'YA').replace(/З/g,'Z');
}

/* Обратное преобразование — чтобы сканер нашёл товар,
   даже если в базе артикул записан кириллицей. */
function barcodeToSku(code){
  return String(code || '')
    .toUpperCase()
    .replace(/VYAZ/g,'ВЯЗ');
}

/* ═══════════ ЭТИКЕТКИ ДЛЯ ОТПРАВКИ ═══════════ */

const LABEL_SIZES = {
  cdek:   { w: 100, h: 150, name: 'СДЭК 100×150' },
  yandex: { w: 120, h: 75,  name: 'Яндекс 120×75' },
  pickup: { w: 100, h: 150, name: 'Самовывоз 100×150' }
};

/* esc и money уже объявлены в index.html и admin.html.
   Здесь только проверяем, что они есть, и не создаём дублей. */
function bcode_esc(s){
  if (typeof esc === 'function') return esc(s);       // берём готовую из страницы
  return String(s == null ? '' : s)
    .replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}
function bcode_money(v){
  if (typeof money === 'function') return money(v);
  return (v || 0).toLocaleString('ru-RU') + ' ₽';
}

function fmtDate(d){
  const x = new Date(d || Date.now());
  return String(x.getDate()).padStart(2,'0') + '.' +
         String(x.getMonth()+1).padStart(2,'0') + '.' + x.getFullYear();
}

/* Основной конструктор этикетки.
   order = { no, customer:{name,phone,city,address}, items:[{sku,title,size,price}],
             total, tracking, at } */
function buildLabel(service, order, opts){
  opts = opts || {};
  const isCdek = service === 'cdek';
  const isPickup = service === 'pickup';
  const c = order.customer || {};
  const track = String(order.tracking || '').trim();
  const code  = track || skuToBarcode(order.no || '');
  const items = order.items || [];

  const rows = items.map(it => `
    <div class="li">
      <span class="sk">${bcode_esc(it.sku || '')}</span>
      <span class="lt">${bcode_esc(it.title || '')}${it.size ? ' · ' + bcode_esc(it.size) : ''}</span>
    </div>`).join('');

  /* ── САМОВЫВОЗ: 100×150, крупно адрес магазина и номер заказа ── */
  if (isPickup){
    return `<div class="lbl pickup">
      <div class="head">
        <div class="brand">ВЯЗКА</div>
        <div class="no">${bcode_esc(order.no || '')}</div>
      </div>

      <div class="pkcap">ВЫДАЧА В МАГАЗИНЕ</div>
      <div class="shopbig">${bcode_esc(c.point || c.address || c.city || '—')}</div>
      ${c.address && c.address !== c.point
          ? `<div class="shopnote">${bcode_esc(c.address)}</div>` : ''}

      <div class="bc">
        ${code128SVG(code, { module: 2, height: 62 })}
        <div class="codetxt">${bcode_esc(code)}</div>
      </div>

      <div class="sect">
        <div class="cap">ПОЛУЧАТЕЛЬ</div>
        <div class="name">${bcode_esc(c.name || '—')}</div>
        <div class="phone">${bcode_esc(c.phone || '—')}</div>
      </div>

      <div class="sect items">
        <div class="cap">СОСТАВ · ${items.length} ${items.length === 1 ? 'место' : 'мест'}</div>
        ${rows || '<div class="li"><span class="lt">—</span></div>'}
      </div>

      <div class="foot">
        <span>${fmtDate(order.at)}</span>
        <span class="sum">${bcode_money(order.total)}</span>
      </div>
    </div>`;
  }

  /* ── СДЭК: вертикальная 100×150, крупный блок получателя ── */
  if (isCdek){
    return `<div class="lbl cdek">
      <div class="head">
        <div class="brand">СДЭК</div>
        <div class="no">${bcode_esc(order.no || '')}</div>
      </div>

      <div class="bc">
        ${code128SVG(code, { module: 2, height: 62 })}
        <div class="codetxt">${bcode_esc(code)}</div>
      </div>

      <div class="sect">
        <div class="cap">ПОЛУЧАТЕЛЬ</div>
        <div class="name">${bcode_esc(c.name || '—')}</div>
        <div class="phone">${bcode_esc(c.phone || '—')}</div>
      </div>

      <div class="sect">
        <div class="cap">КУДА</div>
        <div class="city">${bcode_esc(c.city || '—')}</div>
        <div class="addr">${bcode_esc(c.address || '—')}</div>
      </div>

      <div class="sect items">
        <div class="cap">СОСТАВ · ${items.length} ${items.length === 1 ? 'место' : 'мест'}</div>
        ${rows || '<div class="li"><span class="lt">—</span></div>'}
      </div>

      <div class="foot">
        <span>${fmtDate(order.at)}</span>
        <span class="sum">${bcode_money(order.total)}</span>
      </div>
    </div>`;
  }

  /* ── Яндекс: горизонтальная 120×75, две колонки ── */
  return `<div class="lbl yandex">
    <div class="yhead">
      <div class="brand">ЯНДЕКС</div>
      <div class="no">${bcode_esc(order.no || '')}</div>
      <div class="date">${fmtDate(order.at)}</div>
    </div>

    <div class="ybody">
      <div class="yleft">
        <div class="bc">${code128SVG(code, { module: 2, height: 44 })}</div>
        <div class="codetxt">${bcode_esc(code)}</div>
      </div>
      <div class="yright">
        <div class="cap">ПОЛУЧАТЕЛЬ</div>
        <div class="name">${bcode_esc(c.name || '—')}</div>
        <div class="phone">${bcode_esc(c.phone || '—')}</div>
        <div class="addr">${bcode_esc(c.city || '')}${c.city && c.address ? ', ' : ''}${bcode_esc(c.address || '')}</div>
      </div>
    </div>

    <div class="yfoot">
      <div class="yitems">${items.map(it => bcode_esc(it.sku || '')).join(' · ')}</div>
      <div class="sum">${bcode_money(order.total)}</div>
    </div>
  </div>`;
}

/* CSS этикетки. Размеры в миллиметрах — термопринтер печатает ровно это. */
function labelCSS(service){
  const s = LABEL_SIZES[service] || LABEL_SIZES.cdek;
  return `
    @page { size: ${s.w}mm ${s.h}mm; margin: 0 }
    * { box-sizing: border-box; margin: 0; padding: 0 }
    html, body { width: ${s.w}mm; height: ${s.h}mm; background: #fff }
    body { font-family: -apple-system, 'Segoe UI', Roboto, Arial, sans-serif;
           color: #000; -webkit-print-color-adjust: exact; print-color-adjust: exact }

    .lbl { width: ${s.w}mm; height: ${s.h}mm; padding: 4mm; display: flex;
           flex-direction: column; overflow: hidden }

    .cap { font-size: 6.5pt; letter-spacing: .5px; color: #000; font-weight: 700;
           text-transform: uppercase; margin-bottom: 1mm }
    .brand { font-size: 15pt; font-weight: 900; letter-spacing: -.5px }
    .no { font-size: 11pt; font-weight: 800; font-variant-numeric: tabular-nums }
    .bc { margin: 2mm 0 1mm }
    .codetxt { font-size: 8pt; font-weight: 700; letter-spacing: 1px;
               text-align: center; font-variant-numeric: tabular-nums; margin-top: .5mm }
    .sect { margin-top: 2.5mm; border-top: 0.3mm solid #000; padding-top: 1.5mm }
    .name { font-size: 12pt; font-weight: 800; line-height: 1.15; word-break: break-word }
    .phone { font-size: 10pt; font-weight: 700; margin-top: .5mm }
    .city { font-size: 10pt; font-weight: 800; word-break: break-word }
    .addr { font-size: 8.5pt; line-height: 1.25; margin-top: .5mm; word-break: break-word }

    /* САМОВЫВОЗ */
    .pickup .head { display:flex; justify-content:space-between; align-items:baseline;
                    border-bottom:0.4mm solid #000; padding-bottom:1.5mm }
    .pickup .pkcap { font-size:7.5pt; font-weight:900; letter-spacing:1.2px;
                     text-transform:uppercase; margin-top:3mm }
    .pickup .shopbig { font-size:14pt; font-weight:900; line-height:1.1; margin-top:1mm;
                       word-break:break-word }
    .pickup .shopnote { font-size:8pt; font-weight:600; margin-top:.5mm; color:#333 }
    .pickup .items { flex:1; overflow:hidden }

    /* СДЭК */
    .cdek .head { display: flex; justify-content: space-between; align-items: baseline }
    .cdek .items { flex: 1; overflow: hidden }
    .cdek .item, .li { display: flex; gap: 1.5mm; font-size: 7.5pt; line-height: 1.3;
                       margin-bottom: .8mm }
    .sk { font-weight: 800; white-space: nowrap; font-variant-numeric: tabular-nums }
    .lt { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap }
    .cdek .foot { display: flex; justify-content: space-between; align-items: baseline;
                  border-top: 0.4mm solid #000; margin-top: 1.5mm; padding-top: 1.5mm;
                  font-size: 8pt; font-weight: 700 }
    .cdek .sum { font-size: 11pt; font-weight: 900 }

    /* Яндекс */
    .yandex .yhead { display: flex; align-items: baseline; gap: 2mm;
                     border-bottom: 0.4mm solid #000; padding-bottom: 1mm }
    .yandex .date { margin-left: auto; font-size: 7pt; font-weight: 600 }
    .yandex .ybody { display: flex; gap: 3mm; flex: 1; align-items: center; padding-top: 1.5mm }
    .yandex .yleft { width: 46mm; flex: 0 0 auto }
    .yandex .yright { flex: 1; min-width: 0 }
    .yandex .yfoot { display: flex; align-items: baseline; gap: 2mm;
                     border-top: 0.4mm solid #000; padding-top: 1mm }
    .yandex .yitems { font-size: 7pt; font-weight: 700; flex: 1; min-width: 0;
                      overflow: hidden; white-space: nowrap; text-overflow: ellipsis }
    .yandex .sum { font-size: 10pt; font-weight: 900; white-space: nowrap }
  `;
}

/* Полная страница этикетки — открывается в новом окне и печатается. */
function labelPage(service, order){
  return `<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">
    <title>Этикетка ${bcode_esc(order.no || '')}</title>
    <style>${labelCSS(service)}</style></head>
    <body>${buildLabel(service, order)}
    <script>
      window.onload = function(){ setTimeout(function(){ window.print(); }, 250); };
      window.onafterprint = function(){ setTimeout(function(){ window.close(); }, 400); };
    <\/script></body></html>`;
}

/* ═══════════ ЭТИКЕТКИ НА САМИ ВЕЩИ ═══════════ */
/* Клеится на вещь: артикул + штрихкод. Потом сканером
   находим товар в админке за секунду. Размер 58×40 мм. */

function itemLabelCSS(){
  return `
    @page { size: 58mm 40mm; margin: 0 }
    * { box-sizing: border-box; margin: 0; padding: 0 }
    body { font-family: -apple-system, 'Segoe UI', Roboto, Arial, sans-serif; color: #000 }

    .grid { display: flex; flex-wrap: wrap; gap: 0 }
    .tag { width: 58mm; height: 40mm; padding: 2.5mm 3mm; display: flex;
           flex-direction: column; justify-content: space-between;
           page-break-inside: avoid; break-inside: avoid;
           border: 0.2mm dashed #bbb }
    .tag .top { display: flex; justify-content: space-between; align-items: baseline }
    .tag .sk { font-size: 13pt; font-weight: 900; letter-spacing: -.3px;
               font-variant-numeric: tabular-nums }
    .tag .sz { font-size: 9pt; font-weight: 800 }
    .tag .ttl { font-size: 6.5pt; line-height: 1.2; overflow: hidden;
                display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical }
    .tag .bc { margin-top: 1mm }
    .tag .price { font-size: 8pt; font-weight: 700; text-align: right }
    .tag .code { font-size: 6pt; letter-spacing: .8px; text-align: center;
                 font-variant-numeric: tabular-nums; margin-top: .5mm }
  `;
}

function buildItemTags(items){
  return items.map(i => `
    <div class="tag">
      <div class="top">
        <div class="sk">${bcode_esc(i.sku || '')}</div>
        <div class="sz">${bcode_esc(i.size || '')}</div>
      </div>
      <div class="ttl">${bcode_esc(i.title || '')}</div>
      <div class="bc">${code128SVG(skuToBarcode(i.sku), { module: 1.6, height: 34 })}</div>
      <div class="code">${bcode_esc(skuToBarcode(i.sku))}</div>
      <div class="price">${bcode_money(i.price)}</div>
    </div>`).join('');
}

function itemTagsPage(items){
  return `<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">
    <title>Штрихкоды · ${items.length} шт.</title>
    <style>${itemLabelCSS()}</style></head>
    <body>
      <div class="grid">${buildItemTags(items)}</div>
      <script>
        window.onload = function(){ setTimeout(function(){ window.print(); }, 300); };
        window.onafterprint = function(){ setTimeout(function(){ window.close(); }, 400); };
      <\/script>
    </body></html>`;
}
