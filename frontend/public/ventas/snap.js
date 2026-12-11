function fmtUsd(v) {
  if (v === null || v === undefined || v === '') return '—';
  if (typeof v !== 'number') return v;
  const n = Math.round(v);
  if (n === 0) return '-'; // norma: un cero real en una tabla se muestra "-"
  return n.toLocaleString('en-US');
}
function fmtNum(v, dec) {
  if (v === null || v === undefined || v === '') return '—';
  if (typeof v !== 'number') return v;
  if (Math.round(v * Math.pow(10, dec || 0)) === 0) return '-'; // norma: un cero real en una tabla se muestra "-"
  return v.toLocaleString('en-US', {minimumFractionDigits: dec||0, maximumFractionDigits: dec||0});
}
function fmtPct(v) {
  if (v === null || v === undefined || v === '') return '—';
  if (v === 'N/A') return '-'; // misma norma que fmtUsd/fmtNum: "-" en vez de "N/A" (pedido de Ezequiel 2026-11-03)
  if (typeof v !== 'number') return v;
  return (v*100).toFixed(1) + '%';
}
function pctClass(v) {
  if (typeof v !== 'number') return 'na';
  return v >= 0 ? 'pos' : 'neg';
}
function td(content, cls) {
  return `<td class="${cls||''}">${content}</td>`;
}

// ---------- Sales by Line of Business (conectado en vivo 2026-10-19 a
// /api/ventas/snap -- ver backend/snap.py. Last Year solo se muestra
// cuando hay dato real del mismo rango. Budget por línea agregado
// 2026-11-02 -- misma fuente que el Budget TOTAL de Panel de Ventas
// (Budget_Dinamico.xlsx clasificado por línea, ver snap.py), cubre los 12
// meses del ejercicio 2026-2027.) ----------
const SBL_TOTAL_ROWS = new Set(['TOTAL SALES TO THIRD PARTIES', 'TOTAL SALES', 'Total Grupo Colome Brand', 'Total Buyers Own Brand (BOB)', 'Total Intercompany Sales', 'Direct-to-consumer Channel',
  // Sales by Market (2026-11-03)
  'Total Domestic', 'Total Export', 'Total Branded Wine', 'Total Buyers Own Brand', 'TOTAL',
  // Sales by Market: subtotales de zona con desglose país por país debajo
  'Total Caribbean', 'Total Latin America', 'Europe', 'Asia Pacific and Middle East']);

function renderSbl(rows, sinLink) {
  let html = `<table><thead>
    <tr class="grp">
      <th></th>
      <th class="grp" colspan="5">Sales Value (USD 000s)</th>
      <th></th>
      <th class="grp" colspan="5">9 Litre Equivalent</th>
    </tr>
    <tr>
      <th>Línea de negocio</th>
      <th>Actual</th><th>Last Year</th><th>% vs LY</th><th>Budget</th><th>% vs Bud</th>
      <th></th>
      <th>Actual</th><th>Last Year</th><th>% vs LY</th><th>Budget</th><th>% vs Bud</th>
    </tr>
  </thead><tbody>`;

  rows.forEach(r => {
    if (r === null) { html += `<tr class="spacer"><td colspan="12"></td></tr>`; return; }
    const isTotal = SBL_TOTAL_ROWS.has(r.label);
    html += `<tr class="${isTotal ? 'total' : ''}">`;
    html += td(sinLink ? r.label : `<a href="#" class="sbl-link" data-label="${r.label.replace(/"/g, '&quot;')}">${r.label}</a>`, 'label');
    html += td(fmtUsd(r.usd_act));
    html += td(fmtUsd(r.usd_ly));
    html += td(fmtPct(r.usd_vs_ly), pctClass(r.usd_vs_ly));
    html += td(fmtUsd(r.usd_bud));
    html += td(fmtPct(r.usd_vs_bud), pctClass(r.usd_vs_bud));
    html += `<td></td>`;
    html += td(fmtNum(r.lit_act));
    html += td(fmtNum(r.lit_ly));
    html += td(fmtPct(r.lit_vs_ly), pctClass(r.lit_vs_ly));
    html += td(fmtNum(r.lit_bud));
    html += td(fmtPct(r.lit_vs_bud), pctClass(r.lit_vs_bud));
    html += `</tr>`;
  });

  html += `</tbody></table>
  <div class="legend-inline">
    <span><span class="swatch" style="background:var(--good)"></span> Por encima de LY</span>
    <span><span class="swatch" style="background:var(--bad)"></span> Por debajo de LY</span>
  </div>`;
  return html;
}

// ---------- FdelMotte: SNAP real, ESTRUCTURA DISTINTA (2026-11-02,
// pedido explícito de Ezequiel -- mostró el SNAP real de Ariel: 2 tablas
// independientes "Por variedad"/"Por canal", cada una con su propio
// "Grand total", nunca la jerarquía Domestic/Export/DTC/BOB/Intercompany
// de Sales by Line of Business que se reusaba para esta pestaña desde el
// 2026-10-22). Sin popup "Sales by Market" (esa lógica asume la
// clasificación de línea de negocio de Colomé, que ya no aplica acá) --
// filas de texto plano, no links. Moneda ARS, no USD (ver docstring de
// `_agregado_fdelmotte` en snap.py -- el total reconcilia exacto en ARS,
// no en USD). ----------
function renderFdelmotteTabla(titulo, rows) {
  // table-layout:fixed + ancho explícito en la 1ra columna (pedido
  // explícito de Ezequiel 2026-11-02: "fijate que por variedad y por
  // canal queden alineadas sus columnas") -- sin esto cada tabla
  // autoajusta el ancho de su columna de etiqueta según el texto más
  // largo QUE ELLA TIENE (las variedades son más largas que los
  // canales), así que las columnas de datos de ambas tablas no quedaban
  // una debajo de la otra. Mismo ancho fijo en las 2 tablas -> alineadas
  // siempre, sin importar qué tan largo sea el texto de cada una.
  let html = `<h4 style="margin:0 0 8px;font-size:13px;font-weight:600;color:var(--ink)">${titulo}</h4><table style="table-layout:fixed;width:100%"><colgroup>
    <col style="width:260px">
    <col><col><col><col style="width:28px"><col><col><col>
  </colgroup><thead>
    <tr class="grp">
      <th></th>
      <th class="grp" colspan="3">Sales Value (ARS 000s)</th>
      <th></th>
      <th class="grp" colspan="3">9 Litre Equivalent</th>
    </tr>
    <tr>
      <th></th>
      <th>Actual</th><th>Last Year</th><th>% vs LY</th>
      <th></th>
      <th>Actual</th><th>Last Year</th><th>% vs LY</th>
    </tr>
  </thead><tbody>`;
  rows.forEach(r => {
    const isTotal = r.label === 'Grand total';
    html += `<tr class="${isTotal ? 'total' : ''}">`;
    html += td(r.label, 'label');
    html += td(fmtUsd(r.ars));
    html += td(fmtUsd(r.ars_ly));
    html += td(fmtPct(r.ars_vs_ly), pctClass(r.ars_vs_ly));
    html += `<td></td>`;
    html += td(fmtNum(r.cajas));
    html += td(fmtNum(r.cajas_ly));
    html += td(fmtPct(r.cajas_vs_ly), pctClass(r.cajas_vs_ly));
    html += `</tr>`;
  });
  html += `</tbody></table>`;
  return html;
}

function renderFdelmotte(rowsVariedad, rowsCanal) {
  return renderFdelmotteTabla('Por variedad', rowsVariedad)
    + '<div style="height:28px"></div>'
    + renderFdelmotteTabla('Por canal', rowsCanal);
}

// ---------- Stat tiles ----------
function statTile(label, value, delta, deltaLabel) {
  const cls = delta === null || delta === 'N/A' ? '' : (delta >= 0 ? 'up' : 'down');
  const arrow = delta === null || delta === 'N/A' ? '' : (delta >= 0 ? '▲' : '▼');
  const deltaHtml = (delta === null || delta === 'N/A') ? '' : `<div class="delta ${cls}">${arrow} ${(Math.abs(delta)*100).toFixed(1)}% ${deltaLabel}</div>`;
  return `<div class="stat-tile"><div class="label">${label}</div><div class="value">${value}</div>${deltaHtml}</div>`;
}

function cerrarModalMercado() {
  const m = document.getElementById('sblMercadoModal');
  if (m) m.remove();
}
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') cerrarModalMercado(); });

// ---------- Instancia de SNAP (2026-10-22, pedido explícito de Ezequiel
// "llevá FdelMotte al mismo formato que Consolidado"): antes este archivo
// solo sabía renderizar UNA pestaña (Consolidado, contra variables/ids
// globales). Convertido a fábrica para que Consolidado y FdelMotte sean
// dos instancias independientes de la MISMA lógica (stats, tabla, popup
// "Sales by Market" por línea) en vez de que FdelMotte tuviera su propio
// render aparte (gráficos de barras sin comparativo LY, en app.js) --
// ver backend/snap.py para el `fdelmotte=1` que distingue el universo de
// filas en el backend. ----------
function crearSnapInstance({ dataElId, rootElId, qs, esFdelMotte, esMercado }) {
  const root = document.getElementById(rootElId);
  if (!root) return null;
  let RAW = JSON.parse(document.getElementById(dataElId).textContent);
  const statRowEl = root.querySelector('.stat-row');
  const sblTableEl = root.querySelector('.sbl-table-mount');
  const periodBtns = root.querySelectorAll('.period-toggle button');
  let periodoActivo = 'mes';

  function renderStats(period) {
    // Sales by Market / Ventas por Región (2026-11-03) -- sin tarjetas de
    // stat arriba (la fila TOTAL de la tabla ya resume lo mismo), esta
    // instancia no tiene `.stat-row` en el DOM (ver content.html).
    if (esMercado) return;
    if (esFdelMotte) {
      const rows = period === 'mes' ? RAW.fdelmotte_canal_mes : RAW.fdelmotte_canal_ytd;
      const total = rows.find(r => r.label === 'Grand total');
      const domestic = rows.find(r => r.label === 'Grupo Colome Domestic');
      const exportRow = rows.find(r => r.label === 'Grupo Colome Export');
      let html = '';
      html += statTile('Total Sales (ARS 000s)', '$' + fmtUsd(total.ars), total.ars_vs_ly, 'vs LY');
      html += statTile('9L Equivalent (cajas)', fmtNum(total.cajas), total.cajas_vs_ly, 'vs LY');
      html += statTile('Doméstico (ARS 000s)', '$' + fmtUsd(domestic ? domestic.ars : 0), domestic ? domestic.ars_vs_ly : 'N/A', 'vs LY');
      html += statTile('Export (ARS 000s)', '$' + fmtUsd(exportRow ? exportRow.ars : 0), exportRow ? exportRow.ars_vs_ly : 'N/A', 'vs LY');
      statRowEl.innerHTML = html;
      return;
    }
    const rows = period === 'mes' ? RAW.sbl_mes : RAW.sbl_ytd;
    const total = rows.find(r => r && r.label === 'TOTAL SALES');
    const domestic = rows.find(r => r && r.label === 'Grupo Colome Domestic');
    const exportRow = rows.find(r => r && r.label === 'Grupo Colome Export');
    let html = '';
    html += statTile('Total Sales (USD 000s)', '$' + fmtUsd(total.usd_act), total.usd_vs_ly, 'vs LY');
    html += statTile('9L Equivalent (cajas)', fmtNum(total.lit_act), total.lit_vs_ly, 'vs LY');
    html += statTile('Doméstico (USD 000s)', '$' + fmtUsd(domestic.usd_act), domestic.usd_vs_ly, 'vs LY');
    html += statTile('Export (USD 000s)', '$' + fmtUsd(exportRow.usd_act), exportRow.usd_vs_ly, 'vs LY');
    statRowEl.innerHTML = html;
  }

  function render(period) {
    periodoActivo = period;
    renderStats(period);
    if (esFdelMotte) {
      const variedad = period === 'mes' ? RAW.fdelmotte_variedad_mes : RAW.fdelmotte_variedad_ytd;
      const canal = period === 'mes' ? RAW.fdelmotte_canal_mes : RAW.fdelmotte_canal_ytd;
      sblTableEl.innerHTML = renderFdelmotte(variedad, canal);
      return;
    }
    // Sales by Market (2026-11-03, pedido explícito de Ezequiel: "la info
    // de ventas por region, se vea encolumnada igual que el snap en la
    // hoja sales by market") -- reusa renderSbl() tal cual, las filas de
    // `ventas_mercado()` (snap.py) tienen el MISMO shape que las de SBL
    // (label/usd_act/usd_ly/usd_bud/lit_.../gm_act).
    // Sin drill-down (pedido explícito de Ezequiel 2026-12-11: "saca el
    // drill down en la hoja ventas por region") -- el popup de Sales by
    // Market filtra por línea de negocio (desglose_mercado), pero el label
    // de esta tabla es una región/país, nunca matchea ninguna línea y el
    // popup salía siempre vacío ("Sin datos para esta línea en el
    // período"). En vez de ese falso drill-down, filas de texto plano.
    if (esMercado) {
      sblTableEl.innerHTML = renderSbl(period === 'mes' ? RAW.mercado_mes : RAW.mercado_ytd, true);
      return;
    }
    sblTableEl.innerHTML = renderSbl(period === 'mes' ? RAW.sbl_mes : RAW.sbl_ytd);
  }

  // Popup "Sales by Market" por línea (2026-10-21) -- usa el MISMO rango
  // que la pestaña activa de ESTA instancia (Monthly: RAW.periodo
  // completo; YTD: RAW.desde_ytd/RAW.hasta_ytd tal cual los da el backend).
  function rangoActivo() {
    if (periodoActivo === 'ytd') return { desde: RAW.desde_ytd, hasta: RAW.hasta_ytd };
    const [y, m] = RAW.periodo.split('-').map(Number);
    const desde = `${RAW.periodo}-01`;
    const ultimoDia = new Date(y, m, 0).getDate(); // día 0 del mes siguiente = último día de este mes
    const hasta = `${RAW.periodo}-${String(ultimoDia).padStart(2, '0')}`;
    return { desde, hasta };
  }

  async function abrirModalMercado(label) {
    cerrarModalMercado();
    const { desde, hasta } = rangoActivo();
    const overlay = document.createElement('div');
    overlay.id = 'sblMercadoModal';
    overlay.className = 'modal-overlay';
    overlay.innerHTML = `<div class="modal-box">
      <div class="modal-head"><h3>${label} — Sales by Market</h3><button type="button" class="modal-close">&times;</button></div>
      <p class="modal-sub">${desde} a ${hasta}</p>
      <div class="modal-body"><div class="empty">Cargando…</div></div>
    </div>`;
    document.body.appendChild(overlay);
    overlay.addEventListener('click', (e) => { if (e.target === overlay) cerrarModalMercado(); });
    overlay.querySelector('.modal-close').addEventListener('click', cerrarModalMercado);

    const r = await fetch(`/api/ventas/snap/mercado?label=${encodeURIComponent(label)}&desde=${desde}&hasta=${hasta}${qs ? '&' + qs : ''}`);
    if (r.status === 401) { window.location.href = '/'; return; }
    const data = await r.json();
    const body = overlay.querySelector('.modal-body');
    if (!data.rows.length) {
      body.innerHTML = '<div class="empty">Sin datos para esta línea en el período.</div>';
      return;
    }
    const totalUsd = data.rows.reduce((s, r) => s + r.usd, 0);
    const totalCajas = data.rows.reduce((s, r) => s + r.cajas, 0);
    const rowsOrdenadas = [...data.rows].sort((a, b) => b.usd - a.usd);
    let html = `<table class="tight mkt-table"><thead><tr>
      <th class="l">Mercado</th><th>USD 000s</th><th>Cajas 9L</th><th>% del total</th>
    </tr></thead><tbody>`;
    rowsOrdenadas.forEach(row => {
      const pct = totalUsd ? row.usd / totalUsd * 100 : 0;
      html += `<tr>
        <td class="label">${row.mercado}</td>
        <td>${fmtUsd(row.usd)}</td>
        <td>${fmtNum(row.cajas)}</td>
        <td class="mkt-pct-cell">
          <div class="mkt-bar"><div class="mkt-bar-fill" style="width:${pct.toFixed(1)}%"></div></div>
          <span class="mkt-pct-val">${totalUsd ? pct.toFixed(1) + '%' : '—'}</span>
        </td>
      </tr>`;
    });
    html += `</tbody><tfoot><tr class="total">
      <td class="label">TOTAL</td>
      <td>${fmtUsd(totalUsd)}</td>
      <td>${fmtNum(totalCajas)}</td>
      <td class="mkt-pct-cell"><span class="mkt-pct-val">100%</span></td>
    </tr></tfoot></table>`;
    body.innerHTML = html;
  }

  sblTableEl.addEventListener('click', (e) => {
    const link = e.target.closest('.sbl-link');
    if (!link) return;
    e.preventDefault();
    abrirModalMercado(link.dataset.label);
  });

  // Pestañas Monthly/YTD (movidas del sidebar al contenido -- pedido
  // explícito de Ezequiel 2026-10-19, "solo exponer sales by line, en dos
  // pestañas monthly/ytd"). El botón YTD muestra el rango real del backend
  // (RAW.desde_ytd/hasta_ytd, ver snap.py); Monthly muestra RAW.periodo.
  function etiquetarPeriodos() {
    const btnYtd = root.querySelector('.period-toggle button[data-period="ytd"]');
    if (btnYtd) btnYtd.textContent = `YTD (${RAW.desde_ytd} a ${RAW.hasta_ytd})`;
  }

  periodBtns.forEach(btn => {
    btn.addEventListener('click', () => {
      periodBtns.forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      render(btn.dataset.period);
    });
  });

  etiquetarPeriodos();
  render('mes');

  return {
    async refetch(mes) {
      const r = await fetch(`/api/ventas/snap?mes=${encodeURIComponent(mes)}${qs ? '&' + qs : ''}`);
      if (r.status === 401) { window.location.href = '/'; return; }
      RAW = await r.json();
      etiquetarPeriodos();
      render(periodoActivo);
    },
  };
}

const snapInstances = [
  crearSnapInstance({ dataElId: 'colome-data', rootElId: 'snapConsolidado', qs: '' }),
  crearSnapInstance({ dataElId: 'colome-data-fm', rootElId: 'snapFdelMotte', qs: 'fdelmotte=1', esFdelMotte: true }),
  // Sales by Market / Ventas por Región (2026-11-03) -- reusa el MISMO
  // colome-data que Consolidado (mercado_mes/mercado_ytd viajan en el
  // mismo /api/ventas/snap, ver snap.py), así que cambiar el mes en el
  // selector de Sales Performance refetchea esta instancia también
  // (está en este mismo array).
  crearSnapInstance({ dataElId: 'colome-data', rootElId: 'rgMercado', qs: '', esMercado: true }),
].filter(Boolean);

// Toggle Consolidado/FdelMotte -- MOVIDO ACÁ desde app.js (2026-11-02,
// bug real reportado por Ezequiel: "hay un cierto fantasma en la
// pestaña familia del monte, me costo que lo muestre, me mostraba
// primero... el sales performance consolidado"). Causa: al entrar
// directo a Sales Performance (hash #snap o sin hash), page.tsx carga
// snap.js rápido (Etapa 1) pero app.js recién en segundo plano (Etapa 2,
// tarda varios segundos -- app.js es para Panel de Ventas/Región, no
// tiene nada que ver con este toggle). El listener vivía en app.js, así
// que clickear "FdelMotte" ANTES de que app.js terminara de cargar no
// hacía nada -- el radio se tildaba (estado nativo del navegador) pero
// el div no cambiaba, "pareciendo" que seguía mostrando Consolidado.
// Acá, en snap.js, el listener queda disponible desde el primer momento
// en que la pantalla es usable.
document.querySelectorAll('input[name="snapTab"]').forEach(r => {
  r.addEventListener('change', e => {
    const fm = e.target.value === 'fdelmotte';
    document.getElementById('snapConsolidado').hidden = fm;
    document.getElementById('snapFdelMotte').hidden = !fm;
  });
});

// ---------- Selector de mes en el sidebar (pedido explícito de Ezequiel
// 2026-10-19: "en el sidebar tiene que decir qué mes querés ver... en el
// caso de ytd, hasta qué mes"). Un solo <select> compartido por AMBAS
// pestañas (Consolidado y FdelMotte, 2026-10-22) -- elegir un mes distinto
// refetchea las dos instancias para que se mantengan sincronizadas. ----------
const NOMBRES_MES = ['Ene', 'Feb', 'Mar', 'Abr', 'May', 'Jun', 'Jul', 'Ago', 'Sep', 'Oct', 'Nov', 'Dic'];
function labelMes(m) {
  const [a, mm] = m.split('-').map(Number);
  return `${NOMBRES_MES[mm - 1]} ${a}`;
}

function poblarSelectorMes() {
  const sel = document.getElementById('snapMesSel');
  if (!sel) return;
  const RAW = JSON.parse(document.getElementById('colome-data').textContent);
  // Último valor de `meses_disponibles` es el mes EN CURSO (agregado
  // 2026-12-11 -- ver `_meses_disponibles` en snap.py), para que se pueda
  // monitorear sin esperar al cierre; se marca aparte porque sus datos
  // todavía pueden cambiar, a diferencia de los meses cerrados.
  const disponibles = RAW.meses_disponibles || [];
  const mesEnCurso = disponibles[disponibles.length - 1];
  sel.innerHTML = disponibles
    .map(m => `<option value="${m}" ${m === RAW.periodo ? 'selected' : ''}>${labelMes(m)}${m === mesEnCurso ? ' (en curso)' : ''}</option>`)
    .join('');
}
poblarSelectorMes();

const snapMesSel = document.getElementById('snapMesSel');
const snapMesStatus = document.getElementById('snapMesStatus');
if (snapMesSel) {
  snapMesSel.addEventListener('change', async (e) => {
    // Feedback visual (2026-11-03, Ezequiel: "tarda bastante... no dice ni
    // cargando ni nada, el usuario no sabe si se tildó, si no anda o qué")
    // -- antes el refetch corría sin ningún indicador. Atenúa las 2 tablas
    // (Consolidado + FdelMotte) y deshabilita el selector mientras refetchea.
    snapMesSel.disabled = true;
    if (snapMesStatus) snapMesStatus.hidden = false;
    ['snapConsolidado', 'snapFdelMotte'].forEach(id => {
      const el = document.getElementById(id);
      if (el) el.classList.add('snap-loading');
    });
    try {
      await Promise.all(snapInstances.map(inst => inst.refetch(e.target.value)));
    } finally {
      snapMesSel.disabled = false;
      if (snapMesStatus) snapMesStatus.hidden = true;
      ['snapConsolidado', 'snapFdelMotte'].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.classList.remove('snap-loading');
      });
    }
  });
}
