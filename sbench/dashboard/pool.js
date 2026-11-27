/* ===== module: participant pool (employer exchange) — published aggregates only ===== */
const PDIMS = [['role', 'Роль'], ['role_level', 'Роль × уровень'], ['area', 'Профобласть'], ['area_level', 'Профобласть × уровень'],
               ['role_industry', 'Роль × отрасль'], ['role_region', 'Роль × регион']];
const PS = {dim: 'role', metric: 'salary', q: ''};

function renderPool() {
  const sec = $('#m-pool');
  if (!POOL_ON) {
    sec.innerHTML = `<div class="card"><h2>Пул участников</h2><div class="empty">Пул не подключён к этому дашборду.<br>
      Соберите дашборд командой <code>python3 -m sbench build --pool</code> — в него попадут только опубликованные ячейки пула
      (от ${META.pool_min_orgs || 5} организаций), без названий организаций и строк.</div></div>`;
    return;
  }
  const dims = new Set(POOL.map(c => c.dim));
  sec.innerHTML = `<div class="card"><h2>Пул участников: рынок по данным работодателей</h2>
    <div class="note">Оклады и вилки, которые организации загрузили на платформу обмена. Каждая организация учитывается один раз (медиана по её сотрудникам на позиции);
    ячейка показана, только если в ней данные не менее чем ${DATA.pool.min_orgs} организаций. Названия и коды организаций в дашборд не попадают. Суммы gross, ₸/мес. Данные актуальны на ${esc(META.built)}.</div>
    <div class="kpis" id="pKpi"></div>
    <div class="toolbar"><label>Срез <select id="pDim">${PDIMS.filter(([k]) => dims.has(k)).map(([k, l]) => `<option value="${k}" ${k === PS.dim ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
      <label>Показатель <select id="pMetric"><option value="salary" ${PS.metric === 'salary' ? 'selected' : ''}>Оклады</option><option value="range" ${PS.metric === 'range' ? 'selected' : ''}>Вилки</option></select></label>
      <input type="search" id="pQ" placeholder="поиск по роли / области" style="width:240px" value="${esc(PS.q)}">
      <span style="margin-left:auto"></span><button id="pCsv">Скачать CSV</button></div>
    <div id="pTable"></div></div>`;
  $('#pDim').onchange = e => { PS.dim = e.target.value; drawPool(); };
  $('#pMetric').onchange = e => { PS.metric = e.target.value; drawPool(); };
  $('#pQ').oninput = e => { PS.q = e.target.value.trim().toLowerCase(); drawPool(); };
  $('#pCsv').onclick = () => { const rows = poolRows(); download('pool_market.csv', toCsv([DATA.pool.fields, ...rows.map(c => DATA.pool.fields.map(f => c[f]))])); };
  drawPool();
}
function poolRows() {
  return POOL.filter(c => c.dim === PS.dim && c.metric === PS.metric && (!PS.q || `${c.role || ''} ${c.area || ''}`.toLowerCase().includes(PS.q)))
             .sort((a, b) => b.n_orgs - a.n_orgs || String(a.role || a.area).localeCompare(String(b.role || b.area), 'ru'));
}
function drawPool() {
  const rows = poolRows(), all = POOL.filter(c => c.metric === 'salary' && c.dim === 'role');
  $('#pKpi').innerHTML = [['Опубликовано ячеек', POOL.length, ''], ['Ролей с данными', all.length, 'роль, оклады'], ['Макс. организаций в ячейке', Math.max(0, ...POOL.map(c => c.n_orgs)), ''],
    ['Порог публикации', DATA.pool.min_orgs, 'организаций']].map(([l, v, s]) => `<div class="kpi m"><div class="l">${l}</div><div class="v">${v}</div><div class="s">${s}</div></div>`).join('');
  if (!rows.length) { $('#pTable').innerHTML = '<div class="empty">Нет опубликованных ячеек по этому срезу. Ячейка скрыта, пока в ней меньше ' + DATA.pool.min_orgs + ' организаций.</div>'; return; }
  const hasLvl = PS.dim.includes('level'), hasInd = PS.dim === 'role_industry', hasReg = PS.dim === 'role_region', isRange = PS.metric === 'range';
  const lo = Math.min(...rows.map(c => c.range_min ?? c.p25)), hi = Math.max(...rows.map(c => c.range_max ?? c.p75));
  const W = 170, X = v => 4 + (v - lo) / (hi - lo || 1) * (W - 8);
  const bar = c => `<svg width="${W}" height="16"><rect x="${X(c.p25)}" y="3" width="${Math.max(2, X(c.p75) - X(c.p25))}" height="10" rx="2" fill="var(--band)"/><rect x="${X(c.median) - 1.5}" y="0" width="3" height="16" fill="var(--med)"/></svg>`;
  $('#pTable').innerHTML = `<div class="tw"><table><thead><tr><th class="l">${PS.dim.startsWith('area') ? 'Профобласть' : 'Роль'}</th>${hasLvl ? '<th class="l">Уровень</th>' : ''}${hasInd ? '<th class="l">Отрасль</th>' : ''}${hasReg ? '<th class="l">Регион</th>' : ''}
    <th>Орг.</th><th>Чел.</th><th>P25</th><th>Медиана</th><th>P75</th>${isRange ? '<th>Мин вилки</th><th>Макс вилки</th><th>Ширина</th>' : ''}<th class="l">P25–P75</th><th></th></tr></thead><tbody>${rows.map((c, i) =>
    `<tr><td>${esc(c.role || c.area)}</td>${hasLvl ? `<td class="l">${esc(c.level)}</td>` : ''}${hasInd ? `<td class="l">${esc(c.industry)}</td>` : ''}${hasReg ? `<td class="l">${esc(c.region)}</td>` : ''}
    <td>${c.n_orgs}</td><td>${c.n_people}</td><td>${fmt(c.p25)}</td><td class="med">${fmt(c.median)}</td><td>${fmt(c.p75)}</td>
    ${isRange ? `<td>${fmt(c.range_min)}</td><td>${fmt(c.range_max)}</td><td>${c.width_pct == null ? '—' : String(c.width_pct).replace('.', ',') + '%'}</td>` : ''}
    <td class="l">${bar(c)}</td><td><button class="link" data-ref="${i}">→ рыночная точка</button></td></tr>`).join('')}</tbody></table></div>
    <div class="note">«→ рыночная точка» передаёт медиану в калькулятор вилок и бюджет ФОТ. В режиме «Вилки» медиана — по серединам вилок организаций.</div>`;
  $('#pTable').onclick = e => {
    const i = e.target.dataset.ref; if (i == null) return;
    const c = rows[+i], label = `пул участников: ${c.role || c.area}${c.level ? ', ' + c.level : ''}${c.industry ? ', ' + c.industry : ''}${c.region ? ', ' + c.region : ''} (${c.n_orgs} орг.)`;
    setRef({value: c.median, label, kind: 'pool', p25: c.p25, p75: c.p75}); e.target.textContent = '✓ принято';
  };
}
