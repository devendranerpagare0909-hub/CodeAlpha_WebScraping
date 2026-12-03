/* GDP Atlas dashboard. Vanilla JS, no dependencies. */
(() => {
  'use strict';

  const SOURCES = {
    imf: { label: 'IMF', color: 'var(--imf)', key: 'gdp_imf_usd_million', year: 'gdp_imf_year', rank: 'rank_imf' },
    worldbank: { label: 'World Bank', short: 'WB', color: 'var(--wb)', key: 'gdp_worldbank_usd_million', year: 'gdp_worldbank_year', rank: 'rank_worldbank' },
    un: { label: 'UN', color: 'var(--un)', key: 'gdp_un_usd_million', year: 'gdp_un_year', rank: 'rank_un' },
  };
  const SOURCE_KEYS = Object.keys(SOURCES);
  const PALETTE = ['#5b8def', '#f2b84b', '#4cc9a6', '#b58cff', '#ef6b73', '#6b7a99'];

  const VIEW_INFO = {
    overview: ['Overview', 'GDP by country from the IMF, the World Bank and the UN, plus fields read from 221 linked articles'],
    countries: ['Countries', 'Search, filter and sort the full dataset'],
    compare: ['Compare', 'Put up to five economies side by side'],
    quality: ['Data quality', 'Validation and comparison with the primary sources'],
    run: ['Run scraper', 'Start the scraper and watch its progress'],
  };

  const COVERAGE_FIELDS = [
    ['IMF GDP', 'gdp_imf_usd_million'], ['World Bank GDP', 'gdp_worldbank_usd_million'], ['UN GDP', 'gdp_un_usd_million'],
    ['Currency', 'currency'], ['Population', 'population'], ['GDP per capita', 'gdp_per_capita_usd'],
    ['GDP growth', 'gdp_growth_pct'], ['Inflation', 'inflation_pct'], ['HDI', 'hdi'], ['Gini', 'gini'],
    ['Exports', 'exports_usd_million'], ['Imports', 'imports_usd_million'],
  ];

  const state = {
    rows: [],
    meta: null,
    view: 'overview',
    source: 'imf',
    search: '',
    filter: 'all',
    rankSource: 'imf',
    sort: { key: 'rank', dir: 'asc' },
    compare: ['United States', 'China', 'India', 'Germany', 'Brazil'],
    jobs: {},
    qualityAuto: false,
  };

  // ---------------------------------------------------------------- helpers
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const has = value => value !== null && value !== undefined && value !== '';
  const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]
  ));
  const truncate = (text, max) => (text.length > max ? text.slice(0, Math.max(max - 1, 1)) + '…' : text);
  const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
  const animate = fn => requestAnimationFrame(() => requestAnimationFrame(fn));

  const fmtInt = value => (has(value) ? Math.round(value).toLocaleString('en-US') : '—');
  const fmtUsd = value => (has(value) ? '$' + Math.round(value).toLocaleString('en-US') : '—');
  const fmtPct = value => (has(value) ? Number(value).toFixed(1) + '%' : '—');
  const fmtNum = (value, digits = 1) => (has(value) ? Number(value).toFixed(digits) : '—');
  const fmtHdi = value => (has(value) ? Number(value).toFixed(3) : '—');
  function fmtUsdM(value) {
    if (!has(value)) return '—';
    const v = Number(value);
    if (v >= 1e6) return '$' + (v / 1e6).toFixed(2) + 'T';
    if (v >= 1e3) return '$' + (v / 1e3).toFixed(1) + 'B';
    return '$' + v.toFixed(0) + 'M';
  }
  function fmtTick(value) {
    const v = Number(value);
    const trim = n => String(Number(n.toFixed(2)));
    if (v >= 1e6) return '$' + trim(v / 1e6) + 'T';
    if (v >= 1e3) return '$' + trim(v / 1e3) + 'B';
    return '$' + trim(v) + 'M';
  }
  function median(values) {
    if (!values.length) return null;
    const sorted = values.slice().sort((a, b) => a - b);
    const middle = Math.floor(sorted.length / 2);
    return sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
  }
  function niceTicks(max, count = 4) {
    if (!(max > 0)) return [0];
    const rough = max / count;
    const power = Math.pow(10, Math.floor(Math.log10(rough)));
    const step = [1, 2, 5, 10].map(m => m * power).find(s => s >= rough) || rough;
    const ticks = [];
    for (let v = 0; v <= max * 1.0001; v += step) ticks.push(v);
    return ticks;
  }

  async function api(path, options) {
    const response = await fetch(path, options);
    let body = null;
    try { body = await response.json(); } catch { /* not JSON */ }
    if (!response.ok) {
      const error = new Error(body?.error || `Request failed (${response.status})`);
      error.status = response.status;
      error.body = body;
      throw error;
    }
    return body;
  }

  let toastTimer;
  function toast(message, bad = false) {
    const el = $('#toast');
    el.textContent = message;
    el.classList.toggle('bad', bad);
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.hidden = true; }, 3800);
  }

  const tip = $('#tooltip');
  function showTip(event, html) {
    tip.innerHTML = html;
    tip.hidden = false;
    moveTip(event);
  }
  function moveTip(event) {
    const pad = 14;
    const rect = tip.getBoundingClientRect();
    let x = event.clientX + pad;
    let y = event.clientY + pad;
    if (x + rect.width > innerWidth - 8) x = event.clientX - rect.width - pad;
    if (y + rect.height > innerHeight - 8) y = event.clientY - rect.height - pad;
    tip.style.left = Math.max(8, x) + 'px';
    tip.style.top = Math.max(8, y) + 'px';
  }
  const hideTip = () => { tip.hidden = true; };
  function hoverTip(node, html) {
    node.addEventListener('mouseenter', event => showTip(event, html));
    node.addEventListener('mousemove', moveTip);
    node.addEventListener('mouseleave', hideTip);
  }

  const SVG_NS = 'http://www.w3.org/2000/svg';
  function svgEl(tag, attrs = {}, parent) {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    if (parent) parent.appendChild(node);
    return node;
  }
  function svgText(parent, x, y, text, attrs = {}) {
    const node = svgEl('text', { x, y, ...attrs }, parent);
    node.textContent = text;
    return node;
  }
  function arcPath(cx, cy, outer, inner, start, end) {
    const large = end - start > Math.PI ? 1 : 0;
    const p = (r, angle) => `${cx + r * Math.cos(angle)} ${cy + r * Math.sin(angle)}`;
    return `M${p(outer, start)} A${outer} ${outer} 0 ${large} 1 ${p(outer, end)} `
      + `L${p(inner, end)} A${inner} ${inner} 0 ${large} 0 ${p(inner, start)} Z`;
  }

  // --------------------------------------------------------------- overview
  function renderKPIs() {
    const rows = state.rows;
    const world = state.meta?.world;
    const total = rows.reduce((sum, row) => sum + (row.gdp_imf_usd_million || 0), 0);
    const perCapita = rows.map(row => row.gdp_per_capita_usd).filter(has);
    const present = SOURCE_KEYS.map(key => rows.filter(row => has(row[SOURCES[key].key])).length);
    const cells = present.reduce((a, b) => a + b, 0);
    const kpis = [
      {
        label: 'Countries & territories', value: fmtInt(rows.length), color: 'var(--accent)',
        sub: `${state.meta?.columns.length || 0} columns · ${present[0]} with an IMF figure`,
      },
      {
        label: 'World GDP · IMF', value: fmtUsdM(world?.gdp_imf_usd_million ?? total), color: 'var(--imf)',
        sub: `published total for ${world?.gdp_imf_year ?? 'the IMF year'}`,
      },
      {
        label: 'Median GDP per capita', value: fmtUsd(median(perCapita)), color: 'var(--un)',
        sub: `from ${perCapita.length} infoboxes, latest year stated`,
      },
      {
        label: 'GDP cells filled', value: Math.round((100 * cells) / (rows.length * 3 || 1)) + '%', color: 'var(--wb)',
        sub: `IMF ${present[0]} · World Bank ${present[1]} · UN ${present[2]}`,
      },
    ];
    $('#kpi-grid').innerHTML = kpis.map(kpi => `
      <div class="kpi" style="--kpi-color:${kpi.color}">
        <div class="kpi-label">${esc(kpi.label)}</div>
        <div class="kpi-value">${esc(kpi.value)}</div>
        <div class="kpi-sub">${esc(kpi.sub)}</div>
      </div>`).join('');
  }

  function renderTopChart() {
    const host = $('#chart-top');
    host.textContent = '';
    const src = SOURCES[state.source];
    const data = state.rows
      .filter(row => has(row[src.key]))
      .sort((a, b) => b[src.key] - a[src.key])
      .slice(0, 15);
    if (!data.length) {
      host.innerHTML = '<p class="empty">No values for this source</p>';
      return;
    }
    const width = Math.max(host.clientWidth, 320);
    const rowH = 30;
    const m = { top: 6, right: 86, bottom: 26, left: Math.min(168, Math.max(120, width * 0.3)) };
    const height = m.top + data.length * rowH + m.bottom;
    const plotW = width - m.left - m.right;
    const max = data[0][src.key];
    const x = value => m.left + (value / max) * plotW;
    const root = svgEl('svg', { viewBox: `0 0 ${width} ${height}`, width, height, role: 'img', 'aria-label': `Top 15 economies by ${src.label} GDP` }, host);

    niceTicks(max, plotW < 300 ? 2 : 4).forEach(tick => {
      svgEl('line', { x1: x(tick), x2: x(tick), y1: m.top, y2: height - m.bottom, class: 'grid-line' }, root);
      svgText(root, x(tick), height - m.bottom + 17, fmtTick(tick), { 'text-anchor': 'middle' });
    });

    data.forEach((row, index) => {
      const y = m.top + index * rowH;
      const group = svgEl('g', { class: 'bar-row', tabindex: 0, role: 'button', 'aria-label': `${row.country}: ${fmtUsdM(row[src.key])}` }, root);
      svgEl('rect', { x: 0, y, width, height: rowH, fill: 'transparent' }, group);
      svgText(group, m.left - 10, y + rowH / 2, truncate(row.country, Math.floor(m.left / 7)), { 'text-anchor': 'end', 'dominant-baseline': 'middle', class: 'bar-label' });
      const bar = svgEl('rect', { x: m.left, y: y + 6, width: Math.max(x(row[src.key]) - m.left, 2), height: rowH - 12, rx: 5, fill: src.color, class: 'bar' }, group);
      bar.style.transform = 'scaleX(0)';
      bar.style.transitionDelay = `${index * 25}ms`;
      svgText(group, x(row[src.key]) + 8, y + rowH / 2, fmtUsdM(row[src.key]), { 'dominant-baseline': 'middle', class: 'bar-value' });
      const open = () => openDetail(row.country);
      group.addEventListener('click', open);
      group.addEventListener('keydown', event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); open(); } });
      hoverTip(group, `<strong>${esc(row.country)}</strong><br>${src.label}: ${fmtInt(row[src.key])} USD million (${row[src.year]})<br>Rank ${row[src.rank] ?? '—'}`);
      animate(() => { bar.style.transform = 'scaleX(1)'; });
    });
  }

  function renderDonut() {
    const host = $('#chart-donut');
    host.textContent = '';
    const src = SOURCES[state.source];
    $('#donut-source').textContent = src.label;
    const sorted = state.rows.filter(row => has(row[src.key])).sort((a, b) => b[src.key] - a[src.key]);
    const total = sorted.reduce((sum, row) => sum + row[src.key], 0);
    if (!total) {
      host.innerHTML = '<p class="empty">No values for this source</p>';
      return;
    }
    const top = sorted.slice(0, 5);
    const rest = total - top.reduce((sum, row) => sum + row[src.key], 0);
    const segments = top.map((row, index) => ({ label: row.country, value: row[src.key], color: PALETTE[index], row }));
    segments.push({ label: 'Everyone else', value: rest, color: PALETTE[5], row: null });

    const size = 210;
    const c = size / 2;
    const root = svgEl('svg', { viewBox: `0 0 ${size} ${size}`, role: 'img', 'aria-label': 'Share of world GDP' }, host);
    let angle = -Math.PI / 2;
    segments.forEach(segment => {
      const sweep = Math.max((segment.value / total) * Math.PI * 2, 0.001);
      const slice = svgEl('path', { d: arcPath(c, c, 96, 62, angle, angle + sweep), fill: segment.color, class: 'slice' }, root);
      hoverTip(slice, `<strong>${esc(segment.label)}</strong><br>${fmtUsdM(segment.value)} · ${((100 * segment.value) / total).toFixed(1)}% of the total`);
      if (segment.row) slice.addEventListener('click', () => openDetail(segment.row.country));
      angle += sweep;
    });
    svgText(root, c, c - 2, fmtUsdM(total), { 'text-anchor': 'middle', class: 'donut-center-big' });
    svgText(root, c, c + 17, `${sorted.length} economies`, { 'text-anchor': 'middle', class: 'donut-center-small' });

    const legend = document.createElement('div');
    legend.className = 'donut-legend';
    segments.forEach(segment => {
      const item = document.createElement('div');
      item.className = 'item' + (segment.row ? ' clickable' : '');
      item.innerHTML = `<span class="swatch" style="background:${segment.color}"></span>`
        + `<span class="name" title="${esc(segment.label)}">${esc(segment.label)}</span>`
        + `<span class="pct">${((100 * segment.value) / total).toFixed(1)}%</span>`;
      if (segment.row) item.addEventListener('click', () => openDetail(segment.row.country));
      legend.appendChild(item);
    });
    host.appendChild(legend);
  }

  function renderScatter() {
    const host = $('#chart-scatter');
    host.textContent = '';
    const data = state.rows.filter(row => row.population > 0 && row.gdp_per_capita_usd > 0);
    if (!data.length) {
      host.innerHTML = '<p class="empty">No rows with both population and GDP per capita</p>';
      return;
    }
    const width = Math.max(host.clientWidth, 320);
    const height = Math.min(Math.max(width * 0.4, 300), 470);
    const m = { top: 18, right: 26, bottom: 48, left: 68 };
    const plotW = width - m.left - m.right;
    const plotH = height - m.top - m.bottom;
    const xmin = 1e4, xmax = 2e9, ymin = 1e2, ymax = 4e5;
    const sx = v => m.left + ((Math.log10(v) - Math.log10(xmin)) / (Math.log10(xmax) - Math.log10(xmin))) * plotW;
    const sy = v => m.top + plotH - ((Math.log10(v) - Math.log10(ymin)) / (Math.log10(ymax) - Math.log10(ymin))) * plotH;
    const maxGdp = Math.max(...state.rows.map(row => row.gdp_imf_usd_million || 0), 1);
    const radius = v => 3.5 + 15 * Math.sqrt((v || 0) / maxGdp);
    const src = SOURCES[state.source];
    const root = svgEl('svg', { viewBox: `0 0 ${width} ${height}`, width, height, role: 'img', 'aria-label': 'Scatter plot of GDP per capita against population' }, host);

    const xTicks = [[1e4, '10K'], [1e5, '100K'], [1e6, '1M'], [1e7, '10M'], [1e8, '100M'], [1e9, '1B']];
    xTicks.forEach(([value, label]) => {
      svgEl('line', { x1: sx(value), x2: sx(value), y1: m.top, y2: m.top + plotH, class: 'grid-line' }, root);
      svgText(root, sx(value), m.top + plotH + 18, label, { 'text-anchor': 'middle' });
    });
    [[1e2, '$100'], [1e3, '$1K'], [1e4, '$10K'], [1e5, '$100K']].forEach(([value, label]) => {
      svgEl('line', { x1: m.left, x2: m.left + plotW, y1: sy(value), y2: sy(value), class: 'grid-line' }, root);
      svgText(root, m.left - 10, sy(value) + 4, label, { 'text-anchor': 'end' });
    });
    svgText(root, m.left + plotW / 2, height - 8, 'Population (log scale)', { 'text-anchor': 'middle' });
    const yTitle = svgText(root, 16, m.top + plotH / 2, 'GDP per capita, USD (log scale)', { 'text-anchor': 'middle' });
    yTitle.setAttribute('transform', `rotate(-90 16 ${m.top + plotH / 2})`);

    data.slice()
      .sort((a, b) => (b.gdp_imf_usd_million || 0) - (a.gdp_imf_usd_million || 0))
      .forEach(row => {
        const circle = svgEl('circle', {
          cx: sx(Math.min(Math.max(row.population, xmin), xmax)),
          cy: sy(Math.min(Math.max(row.gdp_per_capita_usd, ymin), ymax)),
          r: radius(row.gdp_imf_usd_million), fill: src.color, opacity: 0.7, class: 'bubble',
          tabindex: 0, role: 'button', 'aria-label': row.country,
        }, root);
        const open = () => openDetail(row.country);
        circle.addEventListener('click', open);
        circle.addEventListener('keydown', event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); open(); } });
        hoverTip(circle, `<strong>${esc(row.country)}</strong><br>Population ${fmtInt(row.population)} (${row.population_year ?? '—'})`
          + `<br>GDP per capita ${fmtUsd(row.gdp_per_capita_usd)} (${row.gdp_per_capita_year ?? '—'})<br>${src.label} GDP ${fmtUsdM(row[src.key])}`);
      });
  }

  function renderCoverage() {
    const host = $('#coverage');
    const total = state.rows.length || 1;
    host.innerHTML = COVERAGE_FIELDS.map(([label, key]) => {
      const count = state.rows.filter(row => has(row[key])).length;
      return `<div class="row"><span>${esc(label)}</span>`
        + `<div class="track"><div class="fill" data-width="${((100 * count) / total).toFixed(1)}"></div></div>`
        + `<span class="count">${count}/${total}</span></div>`;
    }).join('');
    animate(() => $$('.fill', host).forEach(el => { el.style.width = el.dataset.width + '%'; }));
  }

  // -------------------------------------------------------------- countries
  const COLUMNS = [
    { key: 'rank', label: '#', num: true, get: row => row[SOURCES[state.rankSource].rank], fmt: value => (has(value) ? value : '—') },
    { key: 'country', label: 'Country', get: row => row.country, fmt: value => esc(value) },
    { key: 'gdp_imf_usd_million', compact: fmtUsdM, label: 'IMF GDP', num: true, get: row => row.gdp_imf_usd_million, fmt: fmtInt },
    { key: 'gdp_worldbank_usd_million', compact: fmtUsdM, label: 'World Bank', num: true, get: row => row.gdp_worldbank_usd_million, fmt: fmtInt },
    { key: 'gdp_un_usd_million', compact: fmtUsdM, label: 'UN', num: true, get: row => row.gdp_un_usd_million, fmt: fmtInt },
    { key: 'population', opt: true, label: 'Population', num: true, get: row => row.population, fmt: fmtInt },
    { key: 'gdp_per_capita_usd', opt: true, label: 'GDP / capita', num: true, get: row => row.gdp_per_capita_usd, fmt: fmtUsd },
    { key: 'gdp_growth_pct', opt: true, label: 'Growth', num: true, get: row => row.gdp_growth_pct, fmt: fmtPct },
    { key: 'inflation_pct', opt: true, label: 'Inflation', num: true, get: row => row.inflation_pct, fmt: fmtPct },
    { key: 'hdi', opt: true, label: 'HDI', num: true, get: row => row.hdi, fmt: fmtHdi },
  ];

  function filteredRows() {
    const query = state.search.trim().toLowerCase();
    return state.rows.filter(row => {
      if (query && !`${row.country} ${row.wiki_title}`.toLowerCase().includes(query)) return false;
      switch (state.filter) {
        case 'complete': return SOURCE_KEYS.every(key => has(row[SOURCES[key].key]));
        case 'no-imf': return !has(row.gdp_imf_usd_million);
        case 'no-population': return !has(row.population);
        case 'no-hdi': return !has(row.hdi);
        default: return true;
      }
    });
  }

  function sortedRows(rows) {
    const column = COLUMNS.find(col => col.key === state.sort.key) || COLUMNS[0];
    const direction = state.sort.dir === 'asc' ? 1 : -1;
    return rows.slice().sort((a, b) => {
      const va = column.get(a);
      const vb = column.get(b);
      if (!has(va) && !has(vb)) return 0;
      if (!has(va)) return 1;   // missing values always last
      if (!has(vb)) return -1;
      if (typeof va === 'string') return va.localeCompare(vb) * direction;
      return (va - vb) * direction;
    });
  }

  function renderTable() {
    const table = $('#countries-table');
    const narrow = window.matchMedia('(max-width: 860px)').matches;
    $('thead', table).innerHTML = '<tr>' + COLUMNS.map(col => {
      const sorted = state.sort.key === col.key;
      const arrow = sorted ? (state.sort.dir === 'asc' ? ' ▲' : ' ▼') : '';
      return `<th scope="col" data-key="${col.key}" class="${col.num ? 'num' : ''} ${col.opt ? 'opt' : ''} ${sorted ? 'sorted' : ''}">${col.label}${arrow}</th>`;
    }).join('') + '</tr>';

    const rows = sortedRows(filteredRows());
    $('#table-count').textContent = `${rows.length} of ${state.rows.length} rows`;
    $('tbody', table).innerHTML = rows.length ? rows.map(row => '<tr data-country="' + esc(row.country) + '">' + COLUMNS.map(col => {
      const value = col.get(row);
      if (col.key === 'country') {
        return `<td><span class="country-cell"><span class="country-name">${esc(row.country)}</span>`
          + `<a class="ext" href="${esc(row.wiki_url)}" target="_blank" rel="noopener" title="Open the article">↗</a></span></td>`;
      }
      const fmt = narrow && col.compact ? col.compact : col.fmt;
      return `<td class="${col.num ? 'num' : ''} ${col.opt ? 'opt' : ''} ${has(value) ? '' : 'missing'}">${fmt(value)}</td>`;
    }).join('') + '</tr>').join('') : `<tr><td colspan="${COLUMNS.length}" class="empty">No rows match</td></tr>`;
  }

  // ----------------------------------------------------------------- drawer
  function openDetail(country) {
    const row = state.rows.find(item => item.country === country);
    if (!row) return;
    const maxGdp = Math.max(...SOURCE_KEYS.map(key => row[SOURCES[key].key] || 0), 1);
    const bars = SOURCE_KEYS.map(key => {
      const src = SOURCES[key];
      const value = row[src.key];
      const detail = has(value) ? `${row[src.year]} · rank ${row[src.rank] ?? '—'}` : 'not reported';
      return `<div class="row"><span>${src.label}</span>`
        + `<div class="track"><div class="fill" data-width="${has(value) ? ((100 * value) / maxGdp).toFixed(1) : 0}" style="background:${src.color}"></div></div>`
        + `<span class="value"><strong>${fmtUsdM(value)}</strong> <span class="muted">${detail}</span></span></div>`;
    }).join('');
    const facts = [
      ['Population', fmtInt(row.population), row.population_year],
      ['GDP per capita', fmtUsd(row.gdp_per_capita_usd), row.gdp_per_capita_year],
      ['GDP growth', fmtPct(row.gdp_growth_pct), row.gdp_growth_year],
      ['Inflation', fmtPct(row.inflation_pct), row.inflation_year],
      ['HDI', fmtHdi(row.hdi), row.hdi_year],
      ['Gini', fmtNum(row.gini), row.gini_year],
      ['Exports', fmtUsdM(row.exports_usd_million), row.exports_year],
      ['Imports', fmtUsdM(row.imports_usd_million), row.imports_year],
    ].map(([label, value, year]) => `
      <div class="fact"><div class="label">${label}</div>
      <div class="val">${esc(value)}${has(year) ? ` <span class="year">${year}</span>` : ''}</div></div>`).join('');
    const inCompare = state.compare.includes(row.country);

    const drawer = $('#drawer');
    drawer.innerHTML = `
      <div class="drawer-head">
        <div>
          <h2>${esc(row.country)}</h2>
          <a href="${esc(row.wiki_url)}" target="_blank" rel="noopener">${esc(row.wiki_title.replace(/_/g, ' '))} ↗</a>
        </div>
        <button class="btn icon" type="button" id="drawer-close" aria-label="Close">✕</button>
      </div>
      <div class="drawer-section">
        <h3>Nominal GDP by source</h3>
        <div class="source-bars">${bars}</div>
        <p class="muted small">Bars are relative to the largest of the three values.</p>
      </div>
      <div class="drawer-section">
        <h3>From the article's infobox</h3>
        <div class="facts">
          <div class="fact wide"><div class="label">Currency</div><div class="val">${esc(row.currency || '—')}</div></div>
          ${facts}
        </div>
      </div>
      <div class="drawer-actions">
        <button class="btn" type="button" id="drawer-compare">${inCompare ? 'Remove from compare' : 'Add to compare'}</button>
        <a class="btn ghost" href="#compare" id="drawer-goto">Go to comparison</a>
      </div>`;
    $('#drawer-backdrop').hidden = false;
    drawer.hidden = false;
    drawer.scrollTop = 0;
    animate(() => $$('.source-bars .fill', drawer).forEach(el => { el.style.width = el.dataset.width + '%'; }));

    $('#drawer-close').addEventListener('click', closeDetail);
    $('#drawer-compare').addEventListener('click', () => {
      toggleCompare(row.country);
      $('#drawer-compare').textContent = state.compare.includes(row.country) ? 'Remove from compare' : 'Add to compare';
    });
    $('#drawer-goto').addEventListener('click', closeDetail);
  }

  function closeDetail() {
    $('#drawer').hidden = true;
    $('#drawer-backdrop').hidden = true;
  }

  // ---------------------------------------------------------------- compare
  function toggleCompare(country) {
    if (state.compare.includes(country)) {
      state.compare = state.compare.filter(name => name !== country);
    } else if (state.compare.length >= 5) {
      toast('Five countries is the limit — remove one with × to add another');
      return;
    } else {
      state.compare = [...state.compare, country];
    }
    if (state.view === 'compare') renderCompare();
  }

  function renderCompare() {
    const chips = $('#compare-chips');
    chips.innerHTML = state.compare.length
      ? state.compare.map(name => `<span class="chip">${esc(name)}<button type="button" data-remove="${esc(name)}" aria-label="Remove ${esc(name)}">✕</button></span>`).join('')
      : '<span class="muted">No countries selected. Type a name above.</span>';
    renderCompareChart();
    renderCompareTable();
  }

  function compareRows() {
    return state.compare.map(name => state.rows.find(row => row.country === name)).filter(Boolean);
  }

  function renderCompareChart() {
    const host = $('#chart-compare');
    host.textContent = '';
    const rows = compareRows();
    if (!rows.length) {
      host.innerHTML = '<p class="empty">Add a country to compare</p>';
      return;
    }
    const width = Math.max(host.clientWidth, 320);
    const m = { top: 34, right: 16, bottom: 44, left: 64 };
    const plotH = 250;
    const height = m.top + plotH + m.bottom;
    const max = Math.max(...rows.flatMap(row => SOURCE_KEYS.map(key => row[SOURCES[key].key] || 0)), 1);
    const root = svgEl('svg', { viewBox: `0 0 ${width} ${height}`, width, height, role: 'img', 'aria-label': 'GDP by source for the selected countries' }, host);

    const legendStep = Math.max(Math.min(120, (width - m.left) / 3), 96);
    SOURCE_KEYS.forEach((key, index) => {
      const x = m.left + index * legendStep;
      svgEl('rect', { x, y: 8, width: 11, height: 11, rx: 3, fill: SOURCES[key].color }, root);
      svgText(root, x + 17, 18, width < 360 ? SOURCES[key].short : SOURCES[key].label);
    });
    niceTicks(max, 4).forEach(tick => {
      const y = m.top + plotH - (tick / max) * plotH;
      svgEl('line', { x1: m.left, x2: width - m.right, y1: y, y2: y, class: 'grid-line' }, root);
      svgText(root, m.left - 8, y + 4, fmtTick(tick), { 'text-anchor': 'end' });
    });

    const slot = (width - m.left - m.right) / rows.length;
    const barW = Math.max(Math.min(30, (slot - 22) / 3), 6);
    rows.forEach((row, index) => {
      const center = m.left + slot * index + slot / 2;
      SOURCE_KEYS.forEach((key, position) => {
        const src = SOURCES[key];
        const value = row[src.key];
        if (!has(value)) return;
        const barHeight = Math.max((value / max) * plotH, 2);
        const bar = svgEl('rect', {
          x: center + (position - 1.5) * (barW + 4) + 2, y: m.top + plotH - barHeight,
          width: barW, height: barHeight, rx: 4, fill: src.color, class: 'bar',
        }, root);
        bar.style.transformOrigin = 'center bottom';
        bar.style.transform = 'scaleY(0)';
        bar.style.transitionDelay = `${(index * 3 + position) * 40}ms`;
        animate(() => { bar.style.transform = 'scaleY(1)'; });
        hoverTip(bar, `<strong>${esc(row.country)}</strong><br>${src.label}: ${fmtInt(value)} USD million (${row[src.year]})`);
      });
      svgText(root, center, m.top + plotH + 20, truncate(row.country, Math.max(6, Math.floor(slot / 7.5))), { 'text-anchor': 'middle', class: 'bar-label' });
    });
  }

  const INDICATORS = [
    ['IMF GDP (USD million)', row => fmtInt(row.gdp_imf_usd_million)],
    ['World Bank GDP (USD million)', row => fmtInt(row.gdp_worldbank_usd_million)],
    ['UN GDP (USD million)', row => fmtInt(row.gdp_un_usd_million)],
    ['Rank by IMF', row => (has(row.rank_imf) ? '#' + row.rank_imf : '—')],
    ['Population', row => fmtInt(row.population) + (has(row.population_year) ? ` (${row.population_year})` : '')],
    ['GDP per capita', row => fmtUsd(row.gdp_per_capita_usd) + (has(row.gdp_per_capita_year) ? ` (${row.gdp_per_capita_year})` : '')],
    ['GDP growth', row => fmtPct(row.gdp_growth_pct)],
    ['Inflation', row => fmtPct(row.inflation_pct)],
    ['HDI', row => fmtHdi(row.hdi)],
    ['Gini', row => fmtNum(row.gini)],
    ['Exports', row => fmtUsdM(row.exports_usd_million)],
    ['Imports', row => fmtUsdM(row.imports_usd_million)],
    ['Currency', row => row.currency || '—'],
  ];

  function renderCompareTable() {
    const table = $('#compare-table');
    const rows = compareRows();
    if (!rows.length) {
      table.innerHTML = '<tbody><tr><td class="empty">Add a country to compare</td></tr></tbody>';
      return;
    }
    table.innerHTML = '<thead><tr><th>Indicator</th>' + rows.map(row => `<th>${esc(row.country)}</th>`).join('') + '</tr></thead>'
      + '<tbody>' + INDICATORS.map(([label, fn]) => `<tr class="indicator-row"><td class="indicator">${label}</td>`
        + rows.map(row => `<td>${esc(fn(row))}</td>`).join('') + '</tr>').join('') + '</tbody>';
  }

  function showSuggestions() {
    const input = $('#compare-input');
    const box = $('#compare-suggest');
    const query = input.value.trim().toLowerCase();
    if (!query) { box.hidden = true; return; }
    const matches = state.rows
      .filter(row => row.country.toLowerCase().includes(query) && !state.compare.includes(row.country))
      .slice(0, 8);
    box.innerHTML = matches.length
      ? matches.map(row => `<button type="button" data-add="${esc(row.country)}">${esc(row.country)}</button>`).join('')
      : '<button type="button" disabled>No match</button>';
    box.hidden = false;
  }

  // ------------------------------------------------------------------- jobs
  const JOB_VIEWS = {
    scrape: { log: '#job-log', status: '#job-status' },
    validate: { log: '#validate-log', status: '#validate-status', time: '#validate-time' },
    crosscheck: { log: '#crosscheck-log', status: '#crosscheck-status', time: '#crosscheck-time' },
  };
  const STATUS_LABEL = { queued: 'Queued', running: 'Running', succeeded: 'Succeeded', failed: 'Failed' };

  function lineClass(line) {
    if (line.startsWith('$')) return 'cmd';
    if (/\[PASS\]|\bDone:|identical|succeeded/i.test(line)) return 'good';
    if (/\[FAIL\]|ERROR|Traceback|failed/i.test(line)) return 'bad';
    if (/\[WARN\]|WARNING/.test(line)) return 'warn';
    if (/^\s{4,}/.test(line)) return 'dim';
    return '';
  }

  function appendLines(kind, lines) {
    if (!lines || !lines.length) return;
    const log = $(JOB_VIEWS[kind].log);
    const stick = log.scrollHeight - log.scrollTop - log.clientHeight < 60;
    const fragment = document.createDocumentFragment();
    lines.forEach(line => {
      const span = document.createElement('span');
      span.className = 'line ' + lineClass(line);
      span.textContent = line;
      fragment.appendChild(span);
    });
    log.appendChild(fragment);
    if (stick) log.scrollTop = log.scrollHeight;
  }

  function updateJobUi(job) {
    const view = JOB_VIEWS[job.kind];
    const pill = $(view.status);
    pill.textContent = STATUS_LABEL[job.status] || job.status;
    pill.className = 'pill ' + job.status;
    if (view.time) $(view.time).textContent = job.duration != null ? `took ${job.duration}s` : '';
    if (job.kind !== 'scrape') return;
    const label = job.preview ? 'Test run (writes to data/preview/)' : job.title;
    $('#job-subtitle').textContent = job.status === 'running' ? `${label}…` : label;
    const bar = $('#job-progress');
    if (job.status === 'running' && job.progress == null) {
      bar.classList.add('indeterminate');
      bar.style.width = '';
    } else {
      bar.classList.remove('indeterminate');
      const width = job.progress != null ? job.progress * 100 : (job.status === 'succeeded' ? 100 : 0);
      bar.style.width = width.toFixed(1) + '%';
    }
    $('#start-scrape').disabled = job.status === 'running' || job.status === 'queued';
  }

  function attachJob(job, restored = false) {
    const entry = { id: job.id, kind: job.kind, offset: 0, restored };
    state.jobs[job.kind] = entry;
    $(JOB_VIEWS[job.kind].log).textContent = '';
    updateJobUi(job);
    pollJob(entry);
  }

  async function pollJob(entry) {
    if (entry.polling) return;
    entry.polling = true;
    try {
      for (;;) {
        const job = await api(`/api/jobs/${entry.id}?offset=${entry.offset}`);
        entry.offset = job.offset;
        appendLines(entry.kind, job.log);
        updateJobUi(job);
        if (job.status === 'succeeded' || job.status === 'failed') {
          if (!entry.restored && !entry.finished) { entry.finished = true; onJobFinished(job); }
          break;
        }
        await sleep(1000);
      }
    } catch (error) {
      console.error(error);
      toast(`Lost track of the job: ${error.message}`, true);
    }
    entry.polling = false;
  }

  function onJobFinished(job) {
    refreshHistory();
    if (job.kind === 'scrape' && job.status === 'succeeded') {
      if (job.preview) {
        toast('Test run finished — preview files are in data/preview/');
        return;
      }
      loadData().then(() => toast('Scrape finished and the dataset was reloaded'));
      return;
    }
    if (job.status === 'failed') {
      toast(`${job.title} failed — see the log`, true);
    } else {
      toast(`${job.title} finished`);
    }
    if (job.kind === 'validate' && state.qualityAuto) {
      state.qualityAuto = false;
      startJob('crosscheck');
    }
  }

  async function startJob(kind, options = {}) {
    try {
      const job = await api('/api/jobs', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ kind, options }),
      });
      attachJob(job);
    } catch (error) {
      if (error.status === 409 && error.body?.job_id) {
        try {
          const running = await api(`/api/jobs/${error.body.job_id}`);
          if (running.kind === kind) {
            toast(`${running.title} is already running`);
            return;
          }
          toast(`${running.title} is still running — wait for it to finish`, true);
        } catch { /* ignore */ }
        return;
      }
      toast(error.message, true);
    }
  }

  async function refreshHistory(jobs) {
    try {
      jobs = jobs || await api('/api/jobs');
    } catch {
      return;
    }
    const host = $('#job-history');
    host.innerHTML = jobs.length ? jobs.slice(0, 8).map(job => `
      <div class="item">
        <span class="pill ${job.status}">${STATUS_LABEL[job.status] || job.status}</span>
        <span class="title">${esc(job.title)}${job.preview ? ' · test run' : ''}</span>
        <span class="muted">${job.started_at ? job.started_at.slice(11, 19) + ' UTC' : ''}</span>
        <span class="muted">${job.duration != null ? job.duration + 's' : '…'}</span>
      </div>`).join('') : '<p class="empty">No jobs yet</p>';
  }

  async function restoreJobs() {
    const jobs = await api('/api/jobs');
    const latest = {};
    jobs.forEach(job => { if (!latest[job.kind]) latest[job.kind] = job; });
    Object.values(latest).forEach(job => attachJob(job, true));
    refreshHistory(jobs);
  }

  // ------------------------------------------------------------- navigation
  function renderView() {
    if (!state.rows.length) return;
    switch (state.view) {
      case 'overview':
        renderKPIs(); renderTopChart(); renderDonut(); renderScatter(); renderCoverage();
        break;
      case 'countries': renderTable(); break;
      case 'compare': renderCompare(); break;
      case 'quality':
        if (!state.jobs.validate && !state.qualityAuto) {
          state.qualityAuto = true;
          startJob('validate');
        }
        break;
      case 'run': refreshHistory(); break;
      default: break;
    }
  }

  function showView(name) {
    if (!VIEW_INFO[name]) name = 'overview';
    state.view = name;
    $$('.view').forEach(section => { section.hidden = section.id !== `view-${name}`; });
    $$('#nav a').forEach(link => link.classList.toggle('active', link.dataset.view === name));
    $('#view-title').textContent = VIEW_INFO[name][0];
    $('#view-subtitle').textContent = VIEW_INFO[name][1];
    hideTip();
    renderView();
  }

  async function loadData() {
    const [rows, meta] = await Promise.all([api('/api/countries'), api('/api/meta')]);
    state.rows = rows;
    state.meta = meta;
    state.compare = state.compare.filter(name => rows.some(row => row.country === name));
    $('#chip-rows').textContent = `${rows.length} rows · ${meta.columns.length} columns`;
    $('#chip-retrieved').textContent = meta.retrieved_at ? `retrieved ${meta.retrieved_at.slice(0, 10)}` : '';
    if (meta.source_url) $('#source-link').href = meta.source_url;
    renderView();
  }

  // ------------------------------------------------------------------ setup
  function initTheme() {
    const saved = localStorage.getItem('gdp-atlas-theme');
    if (saved === 'light' || saved === 'dark') document.documentElement.dataset.theme = saved;
  }

  function bindEvents() {
    window.addEventListener('hashchange', () => showView(location.hash.slice(1)));

    let resizeTimer;
    window.addEventListener('resize', () => {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(() => { if (state.view === 'overview' || state.view === 'compare' || state.view === 'countries') renderView(); }, 150);
    });

    $('#theme-toggle').addEventListener('click', () => {
      const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
      document.documentElement.dataset.theme = next;
      localStorage.setItem('gdp-atlas-theme', next);
    });

    $('#source-seg').addEventListener('click', event => {
      const button = event.target.closest('button[data-source]');
      if (!button) return;
      state.source = button.dataset.source;
      $$('#source-seg button').forEach(item => item.classList.toggle('active', item === button));
      renderTopChart(); renderDonut(); renderScatter();
    });

    $('#search').addEventListener('input', event => { state.search = event.target.value; renderTable(); });
    $('#filter').addEventListener('change', event => { state.filter = event.target.value; renderTable(); });
    $('#rank-source').addEventListener('change', event => {
      state.rankSource = event.target.value;
      state.sort = { key: 'rank', dir: 'asc' };
      renderTable();
    });

    $('#countries-table thead').addEventListener('click', event => {
      const header = event.target.closest('th[data-key]');
      if (!header) return;
      const key = header.dataset.key;
      if (state.sort.key === key) {
        state.sort.dir = state.sort.dir === 'asc' ? 'desc' : 'asc';
      } else {
        state.sort = { key, dir: key === 'country' ? 'asc' : 'desc' };
      }
      renderTable();
    });
    $('#countries-table tbody').addEventListener('click', event => {
      if (event.target.closest('a')) return;
      const row = event.target.closest('tr[data-country]');
      if (row) openDetail(row.dataset.country);
    });

    $('#drawer-backdrop').addEventListener('click', closeDetail);
    document.addEventListener('keydown', event => { if (event.key === 'Escape') closeDetail(); });

    $('#compare-input').addEventListener('input', showSuggestions);
    $('#compare-input').addEventListener('focus', showSuggestions);
    $('#compare-suggest').addEventListener('click', event => {
      const button = event.target.closest('button[data-add]');
      if (!button) return;
      toggleCompare(button.dataset.add);
      $('#compare-input').value = '';
      $('#compare-suggest').hidden = true;
    });
    document.addEventListener('click', event => {
      if (!event.target.closest('.picker')) $('#compare-suggest').hidden = true;
    });
    $('#compare-chips').addEventListener('click', event => {
      const button = event.target.closest('button[data-remove]');
      if (button) toggleCompare(button.dataset.remove);
    });
    $('#compare-clear').addEventListener('click', () => { state.compare = []; renderCompare(); });

    $('#run-validate').addEventListener('click', () => { state.qualityAuto = false; startJob('validate'); });
    $('#run-crosscheck').addEventListener('click', () => { state.qualityAuto = false; startJob('crosscheck'); });

    const previewNote = () => {
      $('#preview-note').hidden = $('#opt-details').checked && $('#opt-max').value.trim() === '';
    };
    $('#opt-details').addEventListener('change', previewNote);
    $('#opt-max').addEventListener('input', previewNote);

    $('#scrape-form').addEventListener('submit', event => {
      event.preventDefault();
      const limit = $('#opt-max').value.trim();
      startJob('scrape', {
        details: $('#opt-details').checked,
        refresh: $('#opt-refresh').checked,
        delay: Number($('#opt-delay').value) || 1,
        max_details: limit === '' ? null : Number(limit),
        user_agent: $('#opt-ua').value.trim(),
      });
    });
  }

  async function init() {
    initTheme();
    bindEvents();
    showView(location.hash.slice(1) || 'overview');
    try {
      await loadData();
    } catch (error) {
      toast(`Could not load the dataset: ${error.message}`, true);
    }
    restoreJobs().catch(error => console.error(error));
  }

  init();
})();
