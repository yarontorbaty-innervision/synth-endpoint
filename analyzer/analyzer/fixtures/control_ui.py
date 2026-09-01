# ruff: noqa: E501
"""Embedded operator UI for the fixture control plane."""

CONTROL_UI = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <meta name="csrf-token" content="__CSRF_TOKEN__">
  <title>Synth Matrix Control</title>
  <style>
    :root{color-scheme:dark;--bg:#071018;--panel:#101d27;--line:#263947;--ink:#eaf4f7;
      --muted:#8fa7b3;--cyan:#3dd6d0;--green:#55dc92;--amber:#ffc857;--red:#ff6b7a}
    *{box-sizing:border-box}body{margin:0;background:radial-gradient(circle at 80% 0,#123340 0,
      var(--bg) 42%);color:var(--ink);font:15px/1.45 Inter,ui-sans-serif,system-ui,sans-serif}
    main{max-width:1180px;margin:auto;padding:38px 28px 70px}.eyebrow{color:var(--cyan);font:700 12px/1
      monospace;letter-spacing:.16em;text-transform:uppercase}h1{font-size:clamp(30px,5vw,52px);margin:10px 0 8px;
      letter-spacing:-.04em}.sub{color:var(--muted);max-width:720px}.statusbar{display:grid;
      grid-template-columns:1fr auto;gap:20px;align-items:center;background:#0b171f;border:1px solid var(--line);
      border-radius:16px;padding:18px 20px;margin:30px 0}.statusline{display:flex;align-items:center;gap:10px}
    .dot{width:10px;height:10px;border-radius:50%;background:var(--muted);box-shadow:0 0 12px currentColor}
    .dot.running{background:var(--amber)}.dot.completed,.dot.regular,.dot.recording{background:var(--green)}.dot.failed,.dot.stopping{background:var(--red)}
    .meta{color:var(--muted);font:12px monospace;margin-top:5px;word-break:break-all}.actions{display:flex;gap:10px}
    button{appearance:none;border:0;border-radius:10px;padding:11px 17px;font-weight:750;cursor:pointer}
    button:disabled{cursor:not-allowed;opacity:.42}.run{background:var(--cyan);color:#032426}.stop{background:#40212b;color:#ffb6c0}
    .agentbar{display:grid;grid-template-columns:1fr auto;gap:20px;align-items:center;background:#102129;
      border:1px solid #2b5961;border-radius:16px;padding:18px 20px;margin:-14px 0 30px}.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:14px}.card{position:relative;
      min-height:190px;text-align:left;background:linear-gradient(155deg,#13232e,#0c171f);border:1px solid var(--line);
      border-radius:15px;padding:18px;transition:.16s ease;cursor:pointer}.card:hover{border-color:#456474;transform:translateY(-1px)}
    .card.selected{border-color:var(--cyan);box-shadow:0 0 0 1px var(--cyan),0 10px 34px #00e0d418}
    .card.regular{min-height:160px;background:linear-gradient(145deg,#16313a,#102029)}
    .card.unsupported{cursor:not-allowed;opacity:.55}.caseid{font:800 13px monospace;color:var(--cyan)}.title{font-size:18px;
      font-weight:760;margin:12px 0 22px;min-height:51px}.tags{display:flex;gap:6px;flex-wrap:wrap}.tag{font:11px monospace;
      padding:5px 7px;border:1px solid var(--line);border-radius:999px;color:var(--muted)}.tag.ready{color:var(--green);
      border-color:#2b7653}.tag.blocked{color:var(--amber);border-color:#765f2b}.foot{position:absolute;bottom:16px;right:17px;
      color:var(--muted);font:11px monospace}.section{display:flex;justify-content:space-between;align-items:end;margin:32px 0 14px}
    .section h2{font-size:18px;margin:0}.secure{color:var(--green);font:12px monospace}.empty{padding:50px;text-align:center;
      color:var(--muted)}.artifacts{display:flex;gap:12px;flex-wrap:wrap;margin-top:10px;font:12px monospace}.artifacts a,.history a{color:var(--cyan)}
    .history{display:grid;gap:9px}.history-row{display:grid;grid-template-columns:90px 110px 1fr auto;gap:12px;align-items:center;
      background:#0b171f;border:1px solid var(--line);border-radius:11px;padding:12px 14px}.history-id,.stream{font:12px monospace;color:var(--muted);word-break:break-all}
    @media(max-width:700px){main{padding:25px 16px}.statusbar,.agentbar{grid-template-columns:1fr}.actions{width:100%}.history-row{grid-template-columns:1fr}
      button{flex:1}.grid{grid-template-columns:1fr}}
  </style>
</head>
<body><main>
  <div class="eyebrow">Innervision / Evaluation Infrastructure</div>
  <h1>Workflow Matrix Control</h1>
  <p class="sub">Start Worker 02's regular 5-application / 300-variant rotation or run one exact, allowlisted matrix fixture without touching the worker desktop. Every fixture run gets a dedicated Desktop Agent stream plus an inspectable, checksummed copy of the exact Synth workflow JSON.</p>
  <section class="statusbar">
    <div><div class="statusline"><span id="dot" class="dot"></span><strong id="phase">Loading</strong><span id="message"></span></div>
      <div id="meta" class="meta">Connecting to local control plane…</div><div id="artifacts" class="artifacts"></div></div>
    <div class="actions"><button id="run" class="run" disabled>Run selected case</button><button id="stop" class="stop" disabled>Stop safely</button></div>
  </section>
  <section class="agentbar">
    <div><div class="statusline"><span id="agent-dot" class="dot"></span><strong>Desktop Agent recording</strong><span id="agent-state">— Loading</span></div>
      <div id="agent-meta" class="meta">Reading capture state…</div></div>
    <div class="actions"><button id="agent-start" class="run" disabled>Start recording</button><button id="agent-stop" class="stop" disabled>Stop recording</button></div>
  </section>
  <div class="section"><h2>Worker modes</h2><span class="secure">Allowlisted actions only</span></div>
  <section id="regular" class="grid"><div class="empty">Loading regular catalog…</div></section>
  <div class="section"><h2>Scenario coverage matrix</h2><span class="secure">TLS + authenticated operator access</span></div>
  <section id="grid" class="grid"><div class="empty">Loading matrix…</div></section>
  <div class="section"><h2>Recent matrix runs</h2><span class="secure">Agent stream + immutable Synth source</span></div>
  <section id="history" class="history"><div class="empty">No matrix runs yet.</div></section>
</main><script>
const csrf=document.querySelector('meta[name="csrf-token"]').content;
const state={cases:[],regular:null,runs:[],selected:null,status:{phase:'idle'},recording:{state:'loading',active_stream_count:0,message:'Loading'}};
const esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const sourceUrl=r=>typeof r.source_url==='string'&&/^\/api\/runs\/[0-9a-f]{32}\/source$/.test(r.source_url)?r.source_url:null;
async function api(path,options={}){const r=await fetch(path,{cache:'no-store',...options,headers:{'Content-Type':'application/json','X-CSRF-Token':csrf,...(options.headers||{})}});const j=await r.json();if(!r.ok)throw new Error(j.error||'request_failed');return j}
function select(id){state.selected=id;renderRegular();renderCases();renderStatus()}
function renderRegular(){const g=document.getElementById('regular'),r=state.regular;if(!r){g.innerHTML='<div class="empty">Regular catalog unavailable</div>';return}const counts=r.application_count&&r.variant_count?`${r.application_count} applications · ${r.variant_count} variants`:'catalog metadata unavailable';g.innerHTML=`<article class="card regular ${r.supported?'':'unsupported'} ${state.selected==='regular'?'selected':''}" data-id="regular"><div class="caseid">REGULAR RUN</div><div class="title">${esc(r.title)}</div><div class="tags"><span class="tag ${r.supported?'ready':'blocked'}">${r.supported?'ready':'unavailable'}</span><span class="tag">continuous</span><span class="tag">${esc(counts)}</span></div><div class="foot">original Worker 02 rotation</div></article>`;const card=g.querySelector('.card:not(.unsupported)');if(card)card.onclick=()=>select('regular')}
function renderCases(){const g=document.getElementById('grid');g.innerHTML=state.cases.map(c=>`<article class="card ${c.supported?'':'unsupported'} ${state.selected===c.id?'selected':''}" data-id="${esc(c.id)}"><div class="caseid">${esc(c.id)}</div><div class="title">${esc(c.title)}</div><div class="tags"><span class="tag ${c.supported?'ready':'blocked'}">${c.supported?'ready':'environment needed'}</span><span class="tag">${esc(c.capture_primitive)}</span><span class="tag">${esc(c.truth_status)}</span></div><div class="foot">${c.execution_count} executions</div></article>`).join('');g.querySelectorAll('.card:not(.unsupported)').forEach(el=>el.onclick=()=>select(el.dataset.id))}
function renderStatus(){const s=state.status,phase=s.phase||'idle',regular=state.selected==='regular';document.getElementById('phase').textContent=phase.toUpperCase();document.getElementById('message').textContent='— '+(s.message||'Ready');document.getElementById('dot').className='dot '+phase;let m=s.mode==='regular'?'Regular worker rotation':s.case_id?`Case ${s.case_id} · ${s.successful_executions||0}/${s.total_executions||0} successful`:regular?'Selected regular worker rotation':state.selected?`Selected ${state.selected}`:'Choose a worker mode or ready case';if(s.stream_id)m+=` · Stream ${s.stream_id}`;if(s.bundle_sha256)m+=` · Bundle SHA-256 ${s.bundle_sha256}`;document.getElementById('meta').textContent=m;const u=sourceUrl(s);document.getElementById('artifacts').innerHTML=(s.stream_id?`<span>Desktop stream: <strong>${esc(s.stream_id)}</strong></span>`:'')+(u?`<a href="${esc(u)}" target="_blank" rel="noopener">View exact Synth source JSON</a>${s.source_sha256?`<span>Source SHA-256 ${esc(s.source_sha256)}</span>`:''}`:'');const busy=['queued','running','stopping','regular'].includes(phase);const run=document.getElementById('run');run.textContent=regular?'Start regular run':'Run selected case';run.disabled=busy||!state.selected;document.getElementById('stop').disabled=!((s.mode==='regular'&&phase==='regular')||(s.mode==='fixture'&&['queued','running'].includes(phase)))}
function renderHistory(){const g=document.getElementById('history');if(!state.runs.length){g.innerHTML='<div class="empty">No matrix runs yet.</div>';return}g.innerHTML=state.runs.map(r=>{const u=sourceUrl(r),stream=r.stream_id?`Stream ${esc(r.stream_id)}`:'Stream pending';return `<article class="history-row"><strong>${esc(r.case_id||'—')} · ${esc((r.phase||'unknown').toUpperCase())}</strong><span class="history-id">${esc((r.request_id||'').slice(0,12))}</span><span class="stream">${stream}<br>${esc(r.started_at||'')}</span>${u?`<a href="${esc(u)}" target="_blank" rel="noopener">View Synth JSON</a>`:'<span class="history-id">Source pending</span>'}</article>`}).join('')}
function renderRecording(){const r=state.recording,s=r.state||'unknown',intent=r.intent||null,fixtureManaged=state.status.mode==='fixture'&&['queued','running','stopping'].includes(state.status.phase),busy=s==='changing'||fixtureManaged,wantsRecording=['recording','paused'].includes(intent),canStart=['stopped','disconnected'].includes(s)&&!wantsRecording,canStop=['recording','paused'].includes(s)||(s==='disconnected'&&wantsRecording);document.getElementById('agent-dot').className='dot '+s;document.getElementById('agent-state').textContent='— '+s.toUpperCase();document.getElementById('agent-meta').textContent=(fixtureManaged?'Managed automatically for this matrix run':(r.message||'Ready'))+` · intent ${intent||'unknown'} · ${r.active_stream_count||0} open artifact stream director${r.active_stream_count===1?'y':'ies'}`;document.getElementById('agent-start').disabled=busy||!canStart;document.getElementById('agent-stop').disabled=busy||!canStop}
async function refresh(){try{const [worker,recording,runs]=await Promise.all([api('/api/status'),api('/api/desktop/recording'),api('/api/runs')]);state.status=worker;state.recording=recording;state.runs=runs.runs||[];renderStatus();renderRecording();renderHistory()}catch(e){state.status={phase:'failed',message:e.message};renderStatus()}}
document.getElementById('run').onclick=async()=>{if(!state.selected)return;try{const path=state.selected==='regular'?'/api/regular/start':'/api/runs';const body=state.selected==='regular'?'{}':JSON.stringify({case_id:state.selected});state.status=await api(path,{method:'POST',body});renderStatus()}catch(e){state.status={phase:'failed',message:e.message};renderStatus()}};
document.getElementById('stop').onclick=async()=>{try{const path=state.status.mode==='regular'?'/api/regular/stop':'/api/runs/stop';state.status=await api(path,{method:'POST',body:'{}'});renderStatus()}catch(e){state.status={...state.status,message:e.message};renderStatus()}};
async function setRecording(action){const path=action==='start'?'/api/desktop/recording/start':'/api/desktop/recording/stop';state.recording={...state.recording,state:'changing',message:`${action==='start'?'Starting':'Stopping'} recording…`};renderRecording();try{state.recording=await api(path,{method:'POST',body:'{}'})}catch(e){state.recording={...state.recording,state:'failed',message:e.message}}renderRecording()}
document.getElementById('agent-start').onclick=()=>setRecording('start');
document.getElementById('agent-stop').onclick=()=>setRecording('stop');
(async()=>{try{const catalog=await api('/api/cases');state.cases=catalog.cases;state.regular=catalog.regular;renderRegular();renderCases();await refresh();setInterval(refresh,2000)}catch(e){state.status={phase:'failed',message:e.message};renderStatus()}})();
</script></body></html>"""
