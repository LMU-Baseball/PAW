(() => {
'use strict';
const G = window.GRID;
const $ = (s, el = document) => el.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

/* ---------- storage (falls back to memory when the browser blocks it) ---------- */
// In PAW the page and its API share one sign-in: a PAW coach is a coach here (no PIN).
const PAW = window.PAW_REHAB || {};
const API = PAW.api || '';
let mem = { profiles:{}, status:{} };
const coach = { token: PAW.is_coach ? 'paw' : null, checkins:[], err:'' };
function load(){ return mem; }
async function api(path, opt = {}){
  const headers = { 'Content-Type':'application/json', 'X-CSRFToken': PAW.csrf || '' };
  const r = await fetch(API + path, { credentials:'same-origin', ...opt, headers });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(body.detail || 'Request failed'), { status:r.status });
  return body;
}
async function refresh(){
  const [st, pf] = await Promise.all([api('/api/status'), api('/api/profiles')]);
  mem.status = st; mem.profiles = pf;
  if (coach.token) { try { coach.checkins = await api('/api/coach/checkins'); } catch(e){ if (e.status===403) coach.token = null; } }
}

/* ---------- dates ---------- */
const MONTHS = ['January','February','March','April','May','June','July','August','September','October','November','December'];
const DOW = ['Sun','Mon','Tue','Wed','Thu','Fri','Sat'];
const toD = iso => { const [y,m,d] = iso.split('-').map(Number); return new Date(y, m-1, d); };
const iso = d => `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;
const addDays = (s, n) => { const d = toD(s); d.setDate(d.getDate()+n); return iso(d); };
const fmt = (s, o = {month:'short', day:'numeric'}) => toD(s).toLocaleDateString('en-US', o);
const laToday = () => { const p = new Intl.DateTimeFormat('en-CA',{timeZone:'America/Los_Angeles',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date()); return p; };
const ALL_DATES = [...new Set(Object.values(G.players).flatMap(p => p.days.map(d => d.date)))].sort();
const MIN_D = ALL_DATES[0] || laToday(), MAX_D = ALL_DATES[ALL_DATES.length-1] || laToday();
const clamp = s => s < MIN_D ? MIN_D : s > MAX_D ? MAX_D : s;
const TODAY = laToday();

/* ---------- parse a grid entry ---------- */
function parse(raw){
  if (raw == null || String(raw).trim() === '') return { type:'none' };
  const s = String(raw).trim();
  if (/^off$/i.test(s)) return { type:'off', raw:s };
  if (/^__+$/.test(s)) return { type:'none', raw:s };
  if (/surg/i.test(s)) return { type:'surg', raw:s };
  const [flat, pen] = s.split('//').map(x => x && x.trim());
  const sets = [...(flat||'').matchAll(/(\d+)\s*x\s*(\d+)/gi)].map(m => ({ reps:+m[1], dist:+m[2] }));
  let maxDist = sets.length ? Math.max(...sets.map(x => x.dist)) : 0;
  const ft = [...(flat||'').matchAll(/(\d+)(?:\s*-\s*(\d+))?(\+)?\s*ft/gi)];
  if (!sets.length && ft.length) maxDist = Math.max(...ft.map(m => +(m[2]||m[1])));
  const throws = sets.reduce((a,b) => a + b.reps, 0);
  const week = (s.match(/week\s*(\d+)/i)||[])[1];
  const eff = s.match(/\((\d+)\s*-\s*(\d+)\)/);
  let bp = null;
  if (pen){ const m = pen.match(/BP\s*(\d+)\s*:?\s*(.*)/i); const detail = m ? m[2].trim() : pen; const pitches = [...detail.replace(/\(.*?\)/g,'').matchAll(/(\d+)\s*(?:P|FB|CH|SL|CB)?/gi)].reduce((a,x)=>a+ +x[1],0); bp = { n: m ? +m[1] : null, detail, pitches, effort:(detail.match(/\((\d+-\d+)\)/)||[])[1] }; }
  let level = /\bhigh\b/i.test(s) ? 'high' : /\bmod\b/i.test(s) ? 'mod' : /\blow\b/i.test(s) ? 'low' : null;
  if (!level) level = maxDist >= 135 ? 'high' : maxDist >= 90 ? 'mod' : 'low';
  return { type:'throw', raw:s, sets, throws, maxDist, plus: ft.some(m => m[3]), week: week ? +week : null, effort: eff ? `${eff[1]}–${eff[2]}%` : null, bp, level, fg: /\(FG\)|flat ground/i.test(s), deload: /deload/i.test(s) };
}

/* ---------- build model ---------- */
const STATUS = { program:'On program', injured:'Not throwing' };

const P = G.order.map(name => {
  const src = G.players[name];
  const byDate = {};
  for (const d of src.days){
    const e = byDate[d.date] ??= { date:d.date, tabs:new Set(), entries:[], code:[], sprint:[] };
    e.tabs.add(d.tab);
    if (d.throw != null) e.entries.push(d.throw);
    if (d.code && !/^(n\/a|off)$/i.test(d.code)) e.code.push(d.code);
    if (d.sprint && !/^(n\/a|off)$/i.test(d.sprint)) e.sprint.push(d.sprint);
  }
  const days = Object.values(byDate).sort((a,b)=>a.date<b.date?-1:1).map(e => {
    const parts = e.entries.map(parse);
    const throwsP = parts.filter(x => x.type==='throw');
    let main;
    if (throwsP.length) {
      main = throwsP.length === 1 ? throwsP[0] : { ...throwsP[throwsP.length-1], raw: throwsP.map(x=>x.raw).join('  +  '), throws: throwsP.reduce((a,b)=>a+b.throws,0), maxDist: Math.max(...throwsP.map(x=>x.maxDist)), level: throwsP.some(x=>x.level==='high')?'high':throwsP[0].level, dup:true };
    } else main = parts.find(x=>x.type==='surg') || parts.find(x=>x.type==='off') || { type:'none' };
    return { date:e.date, tabs:[...e.tabs], p:main, code:[...new Set(e.code)].join(' · '), sprint:[...new Set(e.sprint)].join(' · '), dup: e.entries.length > 1 };
  });
  const dayMap = Object.fromEntries(days.map(d => [d.date, d]));
  const thr = days.filter(d => d.p.type==='throw');
  const ahead = thr.some(d => d.date >= TODAY);
  return { name, full: src.full || src.name, last: src.last || src.name, photo: src.photo || '', initial:(src.last || src.name || '?')[0], tabs:src.tabs, days, dayMap, thr, def: { status: ahead ? 'program' : 'injured', note:'' } };
});
const byName = Object.fromEntries(P.map(p => [p.name, p]));

function prof(p){ const s = load().profiles[p.name] || {}; return { status: STATUS[s.status] ? s.status : p.def.status, injury: s.injury ?? p.def.injury ?? '', procedure: s.procedure ?? p.def.procedure ?? '', surgeryDate: s.surgeryDate ?? p.def.surgeryDate ?? '', trainer: s.trainer || '', notes: s.notes ?? '' }; }
/* throwing group first, then not throwing; alphabetical by last name inside each group */
const roster = () => [...P].sort((a,b) => (prof(a).status==='program'?0:1) - (prof(b).status==='program'?0:1) || a.last.localeCompare(b.last));
const av = (p, cls='') => { const st = prof(p).status; return p.photo ? `<img class="avatar ${st} ${cls}" src="${esc(p.photo)}" alt="" width="80" height="80">` : `<span class="avatar ${st} ${cls}">${esc(p.initial)}</span>`; };
const doneOf = name => load().status[name] || {};
const ciOf = name => coach.checkins.filter(c => c.player === name);
const SCALE = {
  1:['Hurt','Pain or unable to throw. Stop, tell your coach, and check with the trainer or PT.'],
  2:['Sore','Below normal. Talk to your coach before you throw.'],
  3:['Decent','Some soreness, but fully able to throw at limited intent.'],
  4:['Good','Minor fatigue. Ready for the planned work.'],
  5:['Excellent','Arm feels phenomenal. No limitations.'],
};
const scoreCls = v => v >= 4 ? 'ok' : v === 3 ? 'warn' : 'bad';
const scoreWord = v => v >= 4 ? 'Good to go' : v === 3 ? 'Limited intent' : 'Hold · check in with him';
function ciBadges(name, d){ const ph = doneOf(name)[d] || []; if (!ph.length) return ''; return `<span class="ci-badges">${['pre','post'].map(k => `<span class="ci ${ph.includes(k)?'on':''}">${k==='pre'?'Pre':'Post'}${ph.includes(k)?' ✓':''}</span>`).join('')}</span>`; }

/* month groups */
const MONTH_KEYS = [...new Set(G.tabs.map(t => t.replace(/\s*\(\d\)\s*$/,'')))];
function monthDates(m){ // m like 'December'
  const tabs = G.tabs.filter(t => t.startsWith(m));
  return ALL_DATES.filter(d => P.some(p => p.dayMap[d] && p.dayMap[d].tabs.some(t => tabs.includes(t))));
}
const monthOf = d => MONTHS[toD(d).getMonth()];

/* ---------- helpers ---------- */
function intPill(p){
  if (!p || p.type==='none') return '<span class="int none">—</span>';
  if (p.type==='off') return '<span class="int off">Off</span>';
  if (p.type==='surg') return '<span class="int surg">Surgery</span>';
  if (p.bp) return `<span class="int bp">BP ${p.bp.n ?? ''}</span>`;
  return `<span class="int ${p.level}">${p.level==='mod'?'Mod':p.level}</span>`;
}
function summary(p){
  if (!p || p.type==='none') return 'Nothing listed';
  if (p.type==='off') return 'Off day';
  if (p.type==='surg') return 'Surgery';
  const bits = [];
  if (p.throws) bits.push(`${p.throws} throws`);
  if (p.maxDist) bits.push(`out to ${p.maxDist}${p.plus?'+':''} ft`);
  if (p.effort) bits.push(`${p.effort} effort`);
  if (p.bp) bits.push(`Bullpen ${p.bp.n ?? ''}${p.bp.pitches?` · ${p.bp.pitches} pitches`:''}`);
  if (p.fg) bits.push('flat ground');
  if (p.deload) bits.push('deload');
  return bits.join(' · ') || p.raw;
}
const nextThrow = (p, from) => p.thr.find(d => d.date >= from);
const lastThrow = (p, from) => [...p.thr].reverse().find(d => d.date <= from);
const curWeek = (p, from) => { let w=null; for (const d of p.days){ if (d.date>from) break; if (d.p.week) w=d.p.week; } return w; };
function toast(msg){ const t = $('#toast'); t.textContent = msg; t.classList.add('show'); clearTimeout(toast.t); toast.t = setTimeout(()=>t.classList.remove('show'), 2200); }

const footer = () => `
<footer class="foot">
  <img class="ghostlion" src="assets/lion-head.png" alt="">
  <div class="foot-inner">
    <img src="assets/lion-head.png" alt="LMU Lions head">
    <div><div class="w">LMU <span>Baseball</span></div><div class="s">Lions Arm Care · Pitching Rehab</div></div>
    <div class="right">Built on the Bluff</div>
  </div>
</footer>`;

/* ---------- state + router (in-memory) ---------- */
const state = { view:'home', player:null, date: clamp(TODAY), filter:'all', month: monthOf(clamp(TODAY)), pmonth:null, pdate:null };
function go(view, extra = {}){ closeDrawer(); Object.assign(state, { view }, extra); render(); window.scrollTo({top:0}); $('#app').focus({preventScroll:true}); }
document.addEventListener('click', e => {
  const g = e.target.closest('[data-go]'); if (g){ go(g.dataset.go); return; }
  const pl = e.target.closest('[data-player]'); if (pl){ const n = pl.dataset.player; const inCoach = state.view==='coach'; go('player', { player:n, from: inCoach ? 'coach' : null, coachList: inCoach && !$('#drawer').hidden && pl.closest('#drawer') ? state.coachList : null, pmonth: state.view==='grid' ? state.month : monthOf(state.date), pdate: pl.dataset.date || state.date }); return; }
  const cl = e.target.closest('[data-clist]'); if (cl){ openCoachList(cl.dataset.clist); return; }
  if (e.target.closest('[data-coachback]')){ const k = state.coachList; go('coach'); if (k) openCoachList(k); return; }
  const c = e.target.closest('[data-close]'); if (c){ closeDrawer(); return; }
});
document.addEventListener('keydown', e => { if (e.key==='Escape') closeDrawer(); });

const EMPTY = () => `<div class="page"><section class="section"><div class="empty-state"><b>No pitchers in rehab yet</b>${coach.token ? 'Put a pitcher in the Rehab group from the Pitching Grid’s Roster button, and type his throwing plan on his grid row.' : 'Nothing to show yet.'}</div></section></div>`;
function render(){
  if (!coach.token) document.querySelectorAll('.coach-tab').forEach(t => t.hidden = true);
  if (!P.length){ $('#app').innerHTML = EMPTY() + footer(); return; }
  document.querySelectorAll('.tab').forEach(t => t.classList.toggle('active', t.dataset.go === state.view || (state.view==='player' && t.dataset.go===(state.from==='coach'?'coach':'roster'))));
  const app = $('#app');
  app.innerHTML = ({ home:viewHome, roster:viewRoster, grid:viewGrid, player:viewPlayer, coach:viewCoach }[state.view])() + footer();
  bind[state.view]?.();
}

/* ---------- HOME ---------- */
function viewHome(){
  const d = state.date;
  const counts = { program:0, injured:0 }; P.forEach(p => counts[prof(p).status]++); const throwingToday = P.filter(p => p.dayMap[d]?.p.type==='throw').length;
  const rows = roster().map(p => {
    const day = p.dayMap[d]; const st = prof(p).status; const pp = day?.p;
    const nx = (!pp || pp.type!=='throw') ? nextThrow(p, d) : null;
    return `<button class="today-row" data-player="${esc(p.name)}" data-date="${d}">
      <div class="who">${av(p)}<div><div class="pname">${p.full}</div><span class="chip ${st}">${STATUS[st]}</span></div></div>
      <div class="what"><div class="t">${intPill(pp)}&nbsp; ${esc(summary(pp))}</div>
        <div class="s">${pp?.type==='throw' ? esc(pp.raw) : nx ? `Next throw: ${fmt(nx.date,{weekday:'short',month:'short',day:'numeric'})}` : esc(p.def.note)}</div></div>
      <div>${ciBadges(p.name, d) || (pp?.type==='throw' ? '<span class="faint small">Check in →</span>' : '')}</div>
    </button>`; }).join('');
  const week = Array.from({length:7}, (_,i) => addDays(d, i)).filter(x => x <= MAX_D);
  return `<div class="page">
  <section class="hero">
    <img class="hero-lion" src="assets/lion-head.png" alt="" aria-hidden="true">
    <div class="hero-inner">
      <div>
        <p class="hero-kicker">LMU Baseball · Pitching Rehab</p>
        <img class="hero-word" src="assets/bluff-wordmark.png" alt="Built on the Bluff">
        <p class="hero-sub">Every rehab process is different for every guy. Check the daily schedule and get to work. Lions Strong.</p>
        <label class="date-pill"><span>Day</span><input type="date" id="homeDate" value="${d}" min="${MIN_D}" max="${MAX_D}" aria-label="Choose day"></label>
      </div>
      <div class="kpis">
        <button class="kpi" data-go="roster"><div class="num">${P.length}</div><div class="lbl">Pitchers in rehab</div></button>
        <button class="kpi program" data-filter="program"><div class="num">${counts.program}</div><div class="lbl">On a throwing program</div></button>
        <button class="kpi injured" data-filter="injured"><div class="num">${counts.injured}</div><div class="lbl">Not throwing yet</div></button>
        <button class="kpi confirm" data-go="grid"><div class="num">${throwingToday}</div><div class="lbl">Throwing ${d===TODAY?'today':'this day'}</div></button>
      </div>
    </div>
  </section>
  <section class="section">
    <div class="section-head"><h2 class="h2">${d===TODAY?'Today':'Plan'} · <em>${fmt(d,{weekday:'long',month:'long',day:'numeric'})}</em></h2><span class="muted small">Tap a pitcher to see his plan and check in before and after throwing</span></div>
    <div class="today-list">${rows}</div>
  </section>
  <section class="section">
    <div class="section-head"><h2 class="h2">Next 7 <em>days</em></h2><button class="btn ghost" data-go="grid">Open full grid</button></div>
    ${gridTable(week, roster().filter(p => week.some(x => p.dayMap[x])), true)}
  </section>
  </div>`;
}

/* ---------- GRID table ---------- */
function gridTable(dates, players, compact){
  if (!players.length) return '<div class="empty-state"><b>No rehab rows</b>Nothing scheduled this month.</div>';
  const head = dates.map(x => `<th class="${x===TODAY?'today':''}">${DOW[toD(x).getDay()]}<b>${toD(x).getDate()}</b></th>`).join('');
  const body = players.map(p => {
    const cells = dates.map(x => {
      const day = p.dayMap[x]; const pp = day?.p; const ph = doneOf(p.name)[x] || [];
      const blank = !pp || pp.type==='none';
      return `<td><button class="cell ${blank?'blank':''}" data-cell="${esc(p.name)}|${x}" aria-label="${p.full} ${fmt(x)}: ${esc(summary(pp))}">${intPill(pp)}${pp?.type==='throw' && pp.maxDist ? `<span class="d">${pp.maxDist}${pp.plus?'+':''}′${pp.throws?` · ${pp.throws}`:''}</span>`:''}${ph.length?`<span class="d" style="color:var(--green)">✓ ${ph.length===2?'Pre + Post':ph[0]==='pre'?'Pre':'Post'}</span>`:''}</button></td>`;
    }).join('');
    return `<tr><th class="name" scope="row"><button class="brand" data-player="${esc(p.name)}" style="gap:8px">${av(p,'xs')}<span class="pname" style="font-size:17px">${p.full}</span></button></th>${cells}</tr>`;
  }).join('');
  return `<div class="grid-wrap"><table class="tg"><thead><tr><th class="name">Pitcher</th>${head}</tr></thead><tbody>${body}</tbody></table></div>
  <div class="legend"><span><span class="int low">Low</span></span><span><span class="int mod">Mod</span></span><span><span class="int high">High</span></span><span><span class="int bp">BP</span> bullpen day</span><span><span class="int off">Off</span></span><span><span class="int surg">Surgery</span></span><span><span class="int none">—</span> nothing listed (injured / not throwing)</span>${compact?'':'<span>Numbers: max distance (ft) · total throws</span>'}</div>`;
}

function viewGrid(){
  const m = state.month; const dates = monthDates(m);
  const players = roster();
  const active = players.filter(p => dates.some(d => p.dayMap[d]?.p.type==='throw')).length;
  return `<div class="page">
  <section class="section">
    <div class="section-head"><div><p class="hero-kicker" style="margin-bottom:8px">Rehab group · ${m}</p><h2 class="h2">Throwing <em>grid</em></h2></div>
      <button class="btn ghost" id="csvBtn">Export CSV</button></div>
    <div class="monthbar" role="tablist">${MONTH_KEYS.map(k => { const has = P.some(p => monthDates(k).some(d => p.dayMap[d]?.p.type==='throw')); return `<button role="tab" data-month="${k}" class="${k===m?'on':''}">${k.slice(0,3)}${has?'<span class="dot" title="Throwing scheduled"></span>':''}</button>`; }).join('')}</div>
    <p class="muted small" style="margin:12px 0">${players.length} pitchers in the rehab group · ${active} with throwing scheduled in ${m}. Tap any day for the full workload and to check in.</p>
    ${gridTable(dates, players)}
  </section></div>`;
}

/* ---------- ROSTER ---------- */
function viewRoster(){
  const f = state.filter; const d = clamp(TODAY);
  const list = roster().filter(p => f==='all' || prof(p).status===f);
  const cards = list.map((p,i) => {
    const pr = prof(p); const nx = nextThrow(p, d); const ls = lastThrow(p, d); const wk = curWeek(p, d);
    const total = p.thr.reduce((a,x)=>a+x.p.throws,0); const maxD = Math.max(0,...p.thr.map(x=>x.p.maxDist));
    const logs = Object.keys(doneOf(p.name)).length;
    return `<button class="card pcard" data-player="${esc(p.name)}">
      <span class="num-bg">${String(i+1).padStart(2,'0')}</span>
      <div class="top"><div style="display:flex;gap:12px;align-items:center">${av(p,'lg')}<div class="pname">${p.full}</div></div><span class="chip ${pr.status}">${STATUS[pr.status]}</span></div>
      <div class="meta">
        <div><span>Next throw</span><b>${nx ? fmt(nx.date) : '—'}</b></div>
        <div><span>${wk ? 'Current week' : 'Last throw'}</span><b>${wk ? 'Week '+wk : ls ? fmt(ls.date) : '—'}</b></div>
        <div><span>Total throws</span><b>${total || '—'}</b></div>
        <div><span>Max distance</span><b>${maxD ? maxD+' ft' : '—'}</b></div>
      </div>
      <div class="note">${esc(prof(p).notes || p.def.note)}${logs?` · ${logs} day${logs>1?'s':''} checked in`:''}</div>
    </button>`; }).join('');
  return `<div class="page"><section class="section">
    <div class="section-head"><div><p class="hero-kicker" style="margin-bottom:8px">${P.length} pitchers · Rehab group</p><h2 class="h2">Rehab <em>roster</em></h2></div>
      <div class="seg" role="group" aria-label="Filter">${[['all','All'],['program','On program'],['injured','Not throwing']].map(([k,l])=>`<button data-filt="${k}" class="${f===k?'on':''}">${l}</button>`).join('')}</div></div>
    ${list.length ? `<div class="roster">${cards}</div>` : '<div class="empty-state"><b>No pitchers here</b>Try another filter.</div>'}
  </section></div>`;
}

/* ---------- PLAYER ---------- */
function ladder(pp){
  if (!pp || pp.type!=='throw' || (!pp.sets.length && !pp.maxDist)) return '<p class="muted small">No distance work listed for this day.</p>';
  const MAXF = 160; const sets = pp.sets.length ? pp.sets : [{reps:null, dist:pp.maxDist}];
  const agg = {}; sets.forEach(s => agg[s.dist] = (agg[s.dist]||0) + (s.reps||0));
  const ticks = '';
  const rungs = Object.entries(agg).map(([dist,reps],ix) => { const sz = reps ? 10 + Math.min(reps,25)*.6 : 14; return `<span class="rung" style="left:${dist/MAXF*100}%;width:${sz}px;height:${sz}px;background:${dist>=135?'var(--crimson-2)':dist>=90?'var(--sky)':'#fff'}"><i class="${ix%2?'dn':''}">${reps?reps+'×':''}${dist}</i></span>`; }).join('');
  return `<div class="ladder"><div class="track"></div>${ticks}${rungs}</div>`;
}
function volChart(p, dates){
  const W = 640, H = 170, pl = 30, pb = 22, pt = 12; const n = dates.length || 1; const bw = (W-pl-8)/n;
  const vals = dates.map(d => p.dayMap[d]?.p); const maxT = Math.max(60, ...vals.map(v => v?.throws||0)); const maxD = 160;
  const bars = vals.map((v,i) => { if (!v || v.type!=='throw') return ''; const h = (v.throws||0)/maxT*(H-pt-pb); const x = pl+i*bw+bw*.18; const c = v.bp?'var(--gold)':v.level==='high'?'var(--crimson-2)':v.level==='mod'?'var(--blue)':'var(--sky)'; return `<rect x="${x.toFixed(1)}" y="${(H-pb-h).toFixed(1)}" width="${(bw*.64).toFixed(1)}" height="${Math.max(h,2).toFixed(1)}" rx="2" fill="${c}"><title>${fmt(dates[i])}: ${esc(summary(v))}</title></rect>`; }).join('');
  const pts = vals.map((v,i) => v?.type==='throw' && v.maxDist ? [pl+i*bw+bw/2, H-pb-(v.maxDist/maxD)*(H-pt-pb)] : null).filter(Boolean);
  const line = pts.length>1 ? `<polyline points="${pts.map(p=>p.map(n=>n.toFixed(1)).join(',')).join(' ')}" fill="none" stroke="#fff" stroke-width="1.5" stroke-dasharray="3 3" opacity=".7"/>` : '';
  const dots = pts.map(p => `<circle cx="${p[0].toFixed(1)}" cy="${p[1].toFixed(1)}" r="3" fill="#fff"/>`).join('');
  const lbl = dates.map((d,i) => (i%3===0) ? `<text x="${(pl+i*bw+bw/2).toFixed(1)}" y="${H-6}" fill="var(--faint)" font-size="10" text-anchor="middle">${toD(d).getDate()}</text>` : '').join('');
  const grid = [0,.5,1].map(f => `<line x1="${pl}" x2="${W-8}" y1="${(H-pb-f*(H-pt-pb)).toFixed(1)}" y2="${(H-pb-f*(H-pt-pb)).toFixed(1)}" stroke="rgba(255,255,255,.07)"/><text x="${pl-6}" y="${(H-pb-f*(H-pt-pb)+3).toFixed(1)}" fill="var(--faint)" font-size="10" text-anchor="end">${Math.round(f*maxT)}</text>`).join('');
  return `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Throws per day and max distance">${grid}${bars}${line}${dots}${lbl}</svg>
  <div class="legend" style="margin-top:4px"><span>Bars: throws per day (colored by intensity)</span><span>White line: max distance (0–160 ft)</span></div>`;
}
function calendar(p, m, sel){
  const dates = monthDates(m); if (!dates.length) return '';
  // render the calendar month (use the month of the dates)
  const ref = dates.find(d => monthOf(d)===m) || dates[0]; const y = toD(ref).getFullYear(), mo = toD(ref).getMonth();
  const first = new Date(y, mo, 1); const days = new Date(y, mo+1, 0).getDate();
  let html = DOW.map(d => `<div class="dow">${d[0]}</div>`).join('') + Array.from({length:first.getDay()},()=>'<div class="day empty"></div>').join('');
  const logs = doneOf(p.name);
  for (let i=1;i<=days;i++){
    const d = iso(new Date(y,mo,i)); const day = p.dayMap[d]; const pp = day?.p; const lg = logs[d];
    html += `<button class="day ${pp&&pp.type!=='none'?'has':''} ${d===TODAY?'today':''}" data-pday="${d}" style="${d===sel?'border-color:var(--sky);background:var(--ink-3)':''}" aria-label="${fmt(d)}: ${esc(summary(pp))}">
      <span class="n">${i}</span>${pp && pp.type!=='none' ? intPill(pp) : ''}${pp?.type==='throw'&&pp.maxDist?`<span class="v">${pp.maxDist}′${pp.throws?` · ${pp.throws}`:''}</span>`:''}
      ${lg?`<span class="logdot" style="background:var(--green)" title="Checked in"></span>`:''}</button>`;
  }
  return `<div class="cal">${html}</div>`;
}

function viewPlayer(){
  const p = byName[state.player]; if (!p) return viewRoster();
  const pr = prof(p); const m = state.pmonth || monthOf(clamp(TODAY)); const sel = state.pdate || clamp(TODAY);
  const dates = monthDates(m); const mthr = dates.map(d => p.dayMap[d]).filter(x => x?.p.type==='throw');
  const day = p.dayMap[sel]; const pp = day?.p;
  const logs = Object.entries(doneOf(p.name)).sort().reverse();
  const tot = mthr.reduce((a,x)=>a+x.p.throws,0); const mx = Math.max(0,...mthr.map(x=>x.p.maxDist));
  const wk = curWeek(p, clamp(TODAY)); const bps = mthr.filter(x=>x.p.bp).length;
  return `<div class="page">
  ${state.from==='coach' && coach.token ? '<button class="back" data-coachback>← Back to coaches view</button>' : '<button class="back" data-go="roster">← Back to roster</button>'}
  <section class="card prof-head">
    <span class="bgword">${esc(p.last)}</span>
    ${av(p)}
    <div><h1 class="pname">${p.full}</h1><div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:8px"><span class="chip ${pr.status}">${STATUS[pr.status]}</span>${wk?`<span class="chip plain">Week ${wk}</span>`:''}${pr.surgeryDate?`<span class="chip plain">Surgery ${fmt(pr.surgeryDate,{month:'short',day:'numeric',year:'numeric'})}</span>`:''}</div>
      <p class="muted small" style="margin:10px 0 0;max-width:70ch">${esc(pr.notes || p.def.note)}</p>${pr.injury?`<p class="small" style="margin:6px 0 0"><b>Injury:</b> ${esc(pr.injury)}${pr.procedure?` · ${esc(pr.procedure)}`:''}</p>`:''}</div>
    <div class="act"><button class="btn" id="logBtn">Arm check-in · ${fmt(sel)}</button></div>
  </section>
  ${coach.token ? coachPanel(p) : ''}

  <section class="section">
    <div class="section-head"><h2 class="h2">Throwing <em>progression</em></h2></div>
    <div class="monthbar">${MONTH_KEYS.map(k => { const has = monthDates(k).some(d => p.dayMap[d]?.p.type==='throw'); return `<button data-pmonth="${k}" class="${k===m?'on':''}">${k.slice(0,3)}${has?'<span class="dot"></span>':''}</button>`; }).join('')}</div>
    <div class="two" style="margin-top:14px">
      <div class="card panel">
        <h3>${m}</h3>
        <div class="stat-row"><div class="stat"><b>${mthr.length}</b><span>Throw days</span></div><div class="stat"><b>${tot||'—'}</b><span>Total throws</span></div><div class="stat"><b>${mx?mx+'′':'—'}</b><span>Max distance</span></div>${bps?`<div class="stat"><b>${bps}</b><span>Bullpens</span></div>`:''}</div>
        ${calendar(p, m, sel)}
      </div>
      <div class="card panel">
        <h3>${fmt(sel,{weekday:'long',month:'long',day:'numeric'})}</h3>
        <div>${intPill(pp)} <span style="font-weight:600">&nbsp;${esc(summary(pp))}</span></div>
        ${ladder(pp)}
        ${pp?.type==='throw' ? `<div class="block"><div class="k">The plan</div>${esc(pp.raw)}${pp.sets.length?`<div class="sets">${pp.sets.map(s=>`<span><b>${s.reps}×</b> ${s.dist} ft</span>`).join('')}</div>`:''}</div>`:''}
        ${pp?.bp ? `<div class="block"><div class="k">Bullpen ${pp.bp.n ?? ''}</div>${esc(pp.bp.detail)}</div>`:''}
        ${day?.code||day?.sprint ? `<div class="block"><div class="k">Conditioning</div>${esc(day.sprint||day.code)}</div>`:''}
        ${day?.dup ? `<p class="small" style="color:var(--gold)">Two throwing entries are listed for this date. Both are shown above.</p>`:''}
        ${!pp || pp.type==='none' ? `<div class="empty-state" style="margin-top:12px"><b>Nothing scheduled</b>${pr.status==='injured'?'Currently hurt and not throwing.':'Nothing on the plan for this day.'}</div>`:''}
        ${doneOf(p.name)[sel] ? `<div class="block"><div class="k">Check-ins</div>${ciBadges(p.name, sel)}</div>`:''}
      </div>
    </div>
    ${mthr.length ? `<div class="card panel" style="margin-top:16px"><h3>${m} workload</h3>${volChart(p, dates)}</div>` : ''}
  </section>

  <section class="section two">
    <div class="card panel">
      <h3>Arm check-ins</h3>
      <p class="muted small" style="margin:0 0 12px">Rate your arm from 1 to 5 before you throw and again after. Only coaches see your scores.</p>
      ${logs.length ? `<div class="log-list">${logs.map(([d]) => `<button class="log-item" data-pday="${d}" style="text-align:left;color:inherit"><span class="pain ok">✓</span><span><b>${fmt(d,{weekday:'short',month:'short',day:'numeric'})}</b><br><span class="muted small">${esc(summary(p.dayMap[d]?.p))}</span></span>${ciBadges(p.name, d)}</button>`).join('')}</div>`
        : '<div class="empty-state"><b>No check-ins yet</b>Pick a day on the calendar and tap “Arm check-in.”</div>'}
    </div>
    <form class="card panel" id="profForm">
      <fieldset ${coach.token?'':'disabled'} style="border:0;padding:0;margin:0;min-width:0">
      <h3>Rehab profile</h3>
      <div class="field"><label for="f-status">Status</label><select id="f-status" name="status">${Object.entries(STATUS).map(([k,l])=>`<option value="${k}" ${pr.status===k?'selected':''}>${l}</option>`).join('')}</select></div>
      <div class="row2"><div class="field"><label for="f-inj">Injury</label><input id="f-inj" name="injury" value="${esc(pr.injury)}" placeholder="e.g. UCL sprain"></div>
      <div class="field"><label for="f-proc">Procedure</label><select id="f-proc" name="procedure">${['','Non-surgical','Minor surgery','Major surgery'].map(o=>`<option ${pr.procedure===o?'selected':''} value="${o}">${o||'Select'}</option>`).join('')}</select></div></div>
      <div class="row2"><div class="field"><label for="f-surg">Surgery / clearance date</label><input type="date" id="f-surg" name="surgeryDate" value="${esc(pr.surgeryDate)}"></div>
      <div class="field"><label for="f-at">AT / PT contact</label><input id="f-at" name="trainer" value="${esc(pr.trainer)}" placeholder="Name"></div></div>
      <div class="field"><label for="f-notes">Notes</label><textarea id="f-notes" name="notes" placeholder="Restrictions, cues, milestones">${esc(pr.notes)}</textarea></div>
      ${coach.token ? '<button class="btn" type="submit">Save profile</button>' : '<p class="small muted">Coaches can edit profiles from the Coaches tab.</p>'}
      </fieldset>
    </form>
  </section>
  </div>`;
}

/* ---------- COACHES ---------- */
function trendChart(list){
  if (!list.length) return '<p class="muted small" style="margin:8px 0">No check-ins yet.</p>';
  const dates = [...new Set(list.map(c => c.date))].sort().slice(-14);
  const W = 520, H = 130, pl = 24, pr = 10, pt = 10, pb = 20; const n = dates.length;
  const xs = i => pl + (n===1 ? (W-pl-pr)/2 : i/(n-1)*(W-pl-pr)); const ys = v => H-pb-((v-1)/4)*(H-pt-pb);
  const series = ph => dates.map((d,i) => { const c = list.find(x => x.date===d && x.phase===ph); return c ? [xs(i), ys(c.score), c] : null; }).filter(Boolean);
  const line = (pts, col) => (pts.length>1 ? `<polyline points="${pts.map(q=>q[0].toFixed(1)+','+q[1].toFixed(1)).join(' ')}" fill="none" stroke="${col}" stroke-width="2"/>` : '') + pts.map(q => `<circle cx="${q[0].toFixed(1)}" cy="${q[1].toFixed(1)}" r="4" fill="${col}" stroke="var(--ink-2)" stroke-width="1.5"><title>${fmt(q[2].date)} ${q[2].phase}: ${q[2].score}/5</title></circle>`).join('');
  const grid = [1,2,3,4,5].map(v => `<line x1="${pl}" x2="${W-pr}" y1="${ys(v)}" y2="${ys(v)}" stroke="${v===3?'rgba(240,168,58,.35)':'rgba(255,255,255,.06)'}" ${v===3?'stroke-dasharray="3 4"':''}/><text x="${pl-6}" y="${ys(v)+3}" fill="var(--faint)" font-size="10" text-anchor="end">${v}</text>`).join('');
  const lbl = dates.map((d,i) => (n<=7 || i%2===0 || i===n-1) ? `<text x="${xs(i).toFixed(1)}" y="${H-5}" fill="var(--faint)" font-size="10" text-anchor="middle">${toD(d).getMonth()+1}/${toD(d).getDate()}</text>` : '').join('');
  return `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Arm score trend">${grid}${line(series('pre'),'var(--sky)')}${line(series('post'),'var(--crimson-2)')}${lbl}</svg>`;
}
function latestStatus(list){
  if (!list.length) return null;
  const last = [...list].sort((a,b) => a.date===b.date ? (a.phase==='post'?1:-1)-(b.phase==='post'?1:-1) : a.date<b.date?-1:1).pop();
  const pre = list.find(c => c.date===last.date && c.phase==='pre'); const post = list.find(c => c.date===last.date && c.phase==='post');
  let cls = scoreCls(last.score), word = scoreWord(last.score);
  if (pre && post && pre.score - post.score >= 2 && cls!=='bad') { cls = 'warn'; word = 'Monitor · dropped after throwing'; }
  return { last, pre, post, cls, word };
}
const COACH_LISTS = {
  throwing:{ title:'Throwing today', none:'Nobody is scheduled to throw today.' },
  pre:{ title:'Pre-throw check-ins', none:'No pre-throw check-ins yet today.' },
  post:{ title:'Post-throw check-ins', none:'No post-throw check-ins yet today.' },
  flagged:{ title:'Flagged pitchers', none:'Nobody is flagged. A pitcher shows up here when his latest score is 1 or 2.' },
};
function coachGroups(){
  const d = clamp(TODAY), all = roster();
  const throwing = all.filter(p => p.dayMap[d]?.p.type==='throw');
  const has = ph => all.filter(p => coach.checkins.some(c => c.player===p.name && c.date===d && c.phase===ph));
  return { d, throwing, pre:has('pre'), post:has('post'), flagged: all.filter(p => latestStatus(ciOf(p.name))?.cls==='bad') };
}
const origNote = c => c.original10 ? ` <span class="faint">(entered as ${c.original10}/10)</span>` : '';
function statusBox(st){ return st ? `<div class="cc-status ${st.cls}"><b>${st.last.score}</b><span>${esc(st.word)}</span></div>` : '<div class="cc-status none"><b>—</b><span>No check-ins</span></div>'; }
function lastLine(st){ return st ? `<p class="small muted" style="margin:10px 0 0">Last check-in: <b style="color:var(--text)">${fmt(st.last.date,{weekday:'short',month:'short',day:'numeric'})}</b> · Pre ${st.pre?st.pre.score:'—'} · Post ${st.post?st.post.score:'—'}${st.post&&st.post.completed===0?' · stopped early':''}</p>${[st.pre,st.post].filter(c=>c&&c.notes).map(c=>`<p class="small cc-note"><b>${c.phase==='pre'?'Pre':'Post'}:</b> ${esc(c.notes)}</p>`).join('')}` : ''; }
function openCoachList(key){
  const g = coachGroups(), L = COACH_LISTS[key]; state.coachList = key;
  const row = p => { const st = latestStatus(ciOf(p.name)); const today = coach.checkins.filter(c => c.player===p.name && c.date===g.d); const one = ph => today.find(c => c.phase===ph);
    const c = key==='pre' ? one('pre') : key==='post' ? one('post') : st?.last;
    return `<button class="cl-row" data-player="${esc(p.name)}" data-date="${g.d}">${av(p,'lg')}<span class="cl-main"><span class="pname">${p.full}</span><span class="small muted">${esc(summary(p.dayMap[g.d]?.p))}</span>${c ? `<span class="small">${key==='pre'||key==='post' ? '' : `${fmt(c.date)} · ${c.phase==='pre'?'Pre-throw':'Post-throw'} · `}${esc(SCALE[c.score][0])}${c.notes?`: ${esc(c.notes)}`:''}</span>` : ''}</span>${c ? `<span class="pain ${scoreCls(c.score)}">${c.score}</span>` : '<span class="small faint">No score</span>'}<span class="cl-go" aria-hidden="true">›</span></button>`; };
  const list = g[key]; const waiting = key==='pre'||key==='post' ? g.throwing.filter(p => !list.includes(p)) : [];
  $('#drawer-body').innerHTML = `<p class="hero-kicker" style="margin:0 0 6px">${fmt(g.d,{weekday:'long',month:'long',day:'numeric'})}</p><h2 id="drawer-title">${L.title}</h2>
    <p class="small muted" style="margin:6px 0 16px">${list.length} pitcher${list.length===1?'':'s'}. Tap a name for the full profile.</p>
    ${list.length ? `<div class="cl">${list.map(row).join('')}</div>` : `<div class="empty-state">${L.none}</div>`}
    ${waiting.length ? `<h3 class="cl-h">Scheduled, not checked in</h3><div class="cl">${waiting.map(row).join('')}</div>` : ''}`;
  $('#drawer').hidden = false; $('.drawer-x').focus();
}
function coachPanel(p){
  const list = ciOf(p.name), st = latestStatus(list);
  return `<section class="section"><div class="section-head"><h2 class="h2">Arm <em>scores</em></h2><span class="muted small">Visible to coaches only</span></div>
    <div class="card panel coach-detail"><div>${statusBox(st)}${lastLine(st)}</div>
      <div>${trendChart(list)}${list.length ? trendLegend : ''}</div>
      ${list.length ? `<div class="log-list">${[...list].reverse().map(checkinRow).join('')}</div>` : ''}</div></section>`;
}
const trendLegend = '<div class="legend" style="margin:6px 0 0"><span><span class="sw" style="background:var(--sky)"></span>Pre-throw</span><span><span class="sw" style="background:var(--crimson-2)"></span>Post-throw</span></div>';
const checkinRow = c => `<div class="log-item"><span class="pain ${scoreCls(c.score)}">${c.score}</span><span><b>${c.phase==='pre'?'Pre-throw':'Post-throw'}</b> · ${fmt(c.date,{weekday:'short',month:'short',day:'numeric'})}${origNote(c)}<br><span class="muted small">${c.completed===0?'Stopped early · ':c.completed===1?'Full session · ':''}${esc(c.notes||'No notes')}</span></span><span></span></div>`;
function viewCoach(){
  if (!coach.token) return `<div class="page"><section class="section"><div class="card panel coach-lock">
    <img src="assets/lion-head.png" alt="" style="width:72px;margin:0 auto 10px">
    <p class="hero-kicker" style="text-align:center;margin-bottom:6px">Coaches only</p>
    <h2 class="h2" style="text-align:center">Coaches <em>view</em></h2>
    <p class="muted small" style="text-align:center;margin:8px 0 0">Sign in to PAW with a coach account to see arm-score trends and check-ins.</p>
  </div></section></div>`;
  const g = coachGroups(), d = g.d;
  const S = roster().map(p => ({ p, list: ciOf(p.name), st: latestStatus(ciOf(p.name)) }));
  const cards = S.map(({p, list, st}) => {
    const pr = prof(p); const day = p.dayMap[d]; const pp = day?.p; const nx = nextThrow(p, addDays(d,1));
    return `<article class="card panel coach-card">
      <div class="cc-head"><button class="brand" data-player="${esc(p.name)}" data-date="${d}">${av(p,'lg')}<div><div class="pname">${p.full}</div><span class="chip ${pr.status}">${STATUS[pr.status]}</span></div></button>
        ${statusBox(st)}</div>
      ${lastLine(st)}
      ${trendChart(list)}
      <div class="cc-plan"><div><div class="k">Today · ${fmt(d)}</div>${intPill(pp)} <span class="small">&nbsp;${esc(summary(pp))}</span>${pp?.type==='throw'?`<div class="small muted" style="margin-top:4px">${esc(pp.raw)}</div>`:''}</div>
        <div><div class="k">Next throw</div>${nx ? `${intPill(nx.p)} <span class="small">&nbsp;${fmt(nx.date,{weekday:'short',month:'short',day:'numeric'})} · ${esc(summary(nx.p))}</span>` : `<span class="small muted">${pr.status==='injured'?'Not throwing yet':'Nothing scheduled'}</span>`}</div></div>
    </article>`; }).join('');
  const recent = [...coach.checkins].sort((a,b)=>b.created_at-a.created_at).slice(0,12);
  return `<div class="page"><section class="section">
    <div class="section-head"><div><p class="hero-kicker" style="margin-bottom:8px">Coaches only · ${fmt(d,{weekday:'long',month:'long',day:'numeric'})}</p><h2 class="h2">Coaches <em>view</em></h2></div>
      <div style="display:flex;gap:8px;flex-wrap:wrap"><button class="btn ghost" id="ciCsv">Export check-ins</button></div></div>
    <div class="kpis coach-kpis">
      ${[['throwing','','Throwing today'],['pre','program','Pre-throw check-ins today'],['post','program','Post-throw check-ins today'],['flagged','injured','Flagged <span style="white-space:nowrap">(score 1–2)</span>']].map(([k,c,l]) => `<button class="kpi ${c}" data-clist="${k}" aria-haspopup="dialog"><span class="num">${g[k].length}</span><span class="lbl">${l}</span><span class="kpi-go">View pitchers ›</span></button>`).join('')}
    </div>
    <div class="legend" style="margin:14px 0"><span><span class="sw" style="background:var(--sky)"></span>Pre-throw score</span><span><span class="sw" style="background:var(--crimson-2)"></span>Post-throw score</span><span>4–5 good to go · 3 limited intent · 1–2 hold</span></div>
    <div class="coach-grid">${cards}</div>
  </section>
  <section class="section"><div class="card panel"><h3>Latest check-ins</h3>
    ${recent.length ? `<div class="log-list">${recent.map(c => `<div class="log-item"><span class="pain ${scoreCls(c.score)}">${c.score}</span><span><b>${byName[c.player].full}</b> · ${c.phase==='pre'?'Pre-throw':'Post-throw'} · ${fmt(c.date,{weekday:'short',month:'short',day:'numeric'})}${origNote(c)}<br><span class="muted small">${c.completed===0?'Stopped early · ':c.completed===1?'Full session · ':''}${esc(c.notes||'No notes')}</span></span><button class="btn ghost sm" data-del="${c.id}" aria-label="Remove check-in">Remove</button></div>`).join('')}</div>` : '<div class="empty-state"><b>No check-ins yet</b>They show up here as pitchers submit them.</div>'}
  </div></section></div>`;
}

/* ---------- drawer: day detail + log form ---------- */
function openDay(name, d, phase){
  const p = byName[name]; const day = p.dayMap[d]; const pp = day?.p; const done = doneOf(name)[d] || [];
  phase = phase || (done.includes('pre') && !done.includes('post') ? 'post' : 'pre');
  $('#drawer-body').innerHTML = `
    <p class="hero-kicker" style="margin:0 0 6px">${fmt(d,{weekday:'long',month:'long',day:'numeric',year:'numeric'})}</p>
    <div class="dr-who">${av(p,'lg')}<h2 id="drawer-title">${p.full}</h2></div>
    <div style="margin:8px 0 4px">${intPill(pp)} <b>&nbsp;${esc(summary(pp))}</b></div>
    ${ladder(pp)}
    ${pp?.raw ? `<div class="block"><div class="k">The plan</div>${esc(pp.raw)}</div>` : ''}
    ${day?.sprint ? `<div class="block"><div class="k">Conditioning</div>${esc(day.sprint)}</div>`:''}
    <form id="logForm" class="block" style="margin-top:18px">
      <div class="k">Arm check-in</div>
      <div class="seg" role="group" aria-label="Check-in type" style="margin:6px 0 14px">${['pre','post'].map(k => `<button type="button" data-phase="${k}" class="${k===phase?'on':''}">${k==='pre'?'Pre-throw':'Post-throw'}${done.includes(k)?' ✓':''}</button>`).join('')}</div>
      <fieldset class="scale"><legend>How does your arm feel?</legend>
        ${[1,2,3,4,5].map(v => `<label class="sc ${scoreCls(v)}"><input type="radio" name="score" value="${v}" required><b>${v}</b><span class="sc-t"><strong>${SCALE[v][0]}</strong><small>${SCALE[v][1]}</small></span></label>`).join('')}
      </fieldset>
      ${phase==='post' ? `<div class="field"><label for="l-done">Finished the plan?</label><select id="l-done" name="done"><option value="1">Yes, full session</option><option value="0">No, stopped early</option></select></div>` : ''}
      <div class="field"><label for="l-notes">Notes for the coaches</label><textarea id="l-notes" name="notes" placeholder="${phase==='pre'?'Soreness, sleep, anything to flag before throwing':'How it felt, where you felt it, recovery'}"></textarea></div>
      <div style="display:flex;gap:8px;flex-wrap:wrap"><button class="btn" type="submit">Submit ${phase==='pre'?'pre-throw':'post-throw'}</button><button class="btn ghost" type="button" data-player="${esc(name)}" data-date="${d}">Open profile</button></div>
      <p class="small faint" style="margin:10px 0 0">Only coaches see your scores and notes. This does not send an alert, so tell your coach directly if your arm hurts.</p>
    </form>`;
  const dr = $('#drawer'); dr.hidden = false; $('.drawer-x').focus();
  document.querySelectorAll('[data-phase]').forEach(b => b.addEventListener('click', () => openDay(name, d, b.dataset.phase)));
  $('#logForm').addEventListener('submit', async e => { e.preventDefault(); const f = new FormData(e.target); const btn = e.target.querySelector('[type=submit]'); btn.disabled = true;
    try { await api('/api/checkin', { method:'POST', body: JSON.stringify({ player:name, date:d, phase, score5:+f.get('score'), completed: phase==='post' ? f.get('done')==='1' : null, notes:(f.get('notes')||'').trim() }) });
      await refresh(); closeDrawer(); render(); toast(`${phase==='pre'?'Pre-throw':'Post-throw'} check-in sent · ${p.full}`);
    } catch(err){ btn.disabled = false; toast(err.status===400 ? err.message : 'Could not send. Check your connection and try again.'); } });
}
function closeDrawer(){ const dr = $('#drawer'); if (dr.hidden) return; dr.hidden = true; if (state.view==='coach' && state.coachList) $(`[data-clist="${state.coachList}"]`)?.focus({preventScroll:true}); }

/* ---------- CSV ---------- */
function exportCSV(){
  const rows = [['Pitcher','Status','Date','Intensity','Total throws','Max distance (ft)','Plan','Conditioning']];
  roster().forEach(p => { const st = STATUS[prof(p).status]; p.days.forEach(d => { const pp = d.p; if (pp.type==='none') return; rows.push([p.full, st, d.date, pp.type==='throw'?(pp.bp?'BP':pp.level):pp.type, pp.throws||'', pp.maxDist||'', pp.raw||'', d.sprint||'']); }); });
  download(rows, 'lmu-rehab-throwing.csv');
}
function download(rows, file){
  const csv = rows.map(r => r.map(v => `"${String(v).replace(/"/g,'""')}"`).join(',')).join('\n');
  const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([csv],{type:'text/csv'})); a.download = file; document.body.appendChild(a); a.click(); a.remove(); toast('CSV downloaded');
}

/* ---------- per-view bindings ---------- */
const bind = {
  home(){
    $('#homeDate').addEventListener('change', e => { if (e.target.value){ state.date = clamp(e.target.value); render(); } });
    document.querySelectorAll('[data-filter]').forEach(b => b.addEventListener('click', () => go('roster', { filter:b.dataset.filter })));
    bindCells();
  },
  grid(){ document.querySelectorAll('[data-month]').forEach(b => b.addEventListener('click', () => { state.month = b.dataset.month; render(); })); $('#csvBtn').addEventListener('click', exportCSV); bindCells(); },
  coach(){
    $('#ciCsv')?.addEventListener('click', () => download([['Pitcher','Date','Type','Arm score','Finished plan','Notes'], ...coach.checkins.map(c => [byName[c.player].full, c.date, c.phase==='pre'?'Pre-throw':'Post-throw', c.score, c.completed==null?'':c.completed?'Yes':'No', c.notes||''])], 'lmu-arm-checkins.csv'));
    document.querySelectorAll('[data-del]').forEach(b => b.addEventListener('click', async () => { try { await api(`/api/coach/checkins/${b.dataset.del}`, { method:'DELETE' }); await refresh(); render(); toast('Check-in removed'); } catch(e){ toast('Could not remove.'); } }));
  },
  roster(){ document.querySelectorAll('[data-filt]').forEach(b => b.addEventListener('click', () => { state.filter = b.dataset.filt; render(); })); },
  player(){
    document.querySelectorAll('[data-pmonth]').forEach(b => b.addEventListener('click', () => { state.pmonth = b.dataset.pmonth; const p = byName[state.player]; const first = monthDates(state.pmonth).find(d => p.dayMap[d]?.p.type==='throw') || monthDates(state.pmonth).find(d=>monthOf(d)===state.pmonth); if (first) state.pdate = first; render(); }));
    document.querySelectorAll('[data-pday]').forEach(b => b.addEventListener('click', () => { state.pdate = b.dataset.pday; state.pmonth = monthOf(b.dataset.pday); render(); }));
    $('#logBtn').addEventListener('click', () => openDay(state.player, state.pdate || clamp(TODAY)));
    $('#profForm').addEventListener('submit', async e => { e.preventDefault(); if (!coach.token) return; const f = Object.fromEntries(new FormData(e.target));
      try { load().profiles[state.player] = await api(`/api/coach/profiles/${encodeURIComponent(state.player)}`, { method:'PUT', body: JSON.stringify(f) }); render(); toast('Profile saved'); } catch(err){ toast(err.status===400 ? err.message : 'Could not save profile. Reload the page if it keeps happening.'); } });
  }
};
function bindCells(){ document.querySelectorAll('[data-cell]').forEach(b => b.addEventListener('click', () => { const [n,d] = b.dataset.cell.split('|'); openDay(n,d); })); }

(async () => {
  $('#app').innerHTML = '<div class="page"><p class="muted" style="padding:40px 0">Loading…</p></div>';
  try { await refresh(); } catch(e){ console.warn('API unavailable', e); toast('Check-ins are offline right now.'); }
  render();
  setInterval(async () => { if (!$('#drawer').hidden) return; try { await refresh(); if (['home','coach','grid'].includes(state.view) && !document.activeElement?.matches('input,textarea,select')) render(); } catch(e){} }, 60000);
})();
})();
