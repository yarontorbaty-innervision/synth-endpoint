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
    .dot.running{background:var(--amber)}.dot.completed{background:var(--green)}.dot.failed,.dot.stopping{background:var(--red)}
    .meta{color:var(--muted);font:12px monospace;margin-top:5px;word-break:break-all}.actions{display:flex;gap:10px}
    button{appearance:none;border:0;border-radius:10px;padding:11px 17px;font-weight:750;cursor:pointer}
    button:disabled{cursor:not-allowed;opacity:.42}.run{background:var(--cyan);color:#032426}.stop{background:#40212b;color:#ffb6c0}
    .grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:14px}.card{position:relative;
      min-height:190px;text-align:left;background:linear-gradient(155deg,#13232e,#0c171f);border:1px solid var(--line);
      border-radius:15px;padding:18px;transition:.16s ease;cursor:pointer}.card:hover{border-color:#456474;transform:translateY(-1px)}
    .card.selected{border-color:var(--cyan);box-shadow:0 0 0 1px var(--cyan),0 10px 34px #00e0d418}
    .card.unsupported{cursor:not-allowed;opacity:.55}.caseid{font:800 13px monospace;color:var(--cyan)}.title{font-size:18px;
      font-weight:760;margin:12px 0 22px;min-height:51px}.tags{display:flex;gap:6px;flex-wrap:wrap}.tag{font:11px monospace;
      padding:5px 7px;border:1px solid var(--line);border-radius:999px;color:var(--muted)}.tag.ready{color:var(--green);
      border-color:#2b7653}.tag.blocked{color:var(--amber);border-color:#765f2b}.foot{position:absolute;bottom:16px;right:17px;
      color:var(--muted);font:11px monospace}.section{display:flex;justify-content:space-between;align-items:end;margin:32px 0 14px}
    .section h2{font-size:18px;margin:0}.secure{color:var(--green);font:12px monospace}.empty{padding:50px;text-align:center;
      color:var(--muted)}@media(max-width:700px){main{padding:25px 16px}.statusbar{grid-template-columns:1fr}.actions{width:100%}
      button{flex:1}.grid{grid-template-columns:1fr}}
  </style>
</head>
<body><main>
  <div class="eyebrow">Innervision / Evaluation Infrastructure</div>
  <h1>Workflow Matrix Control</h1>
  <p class="sub">Run one exact, allowlisted matrix fixture without touching the worker desktop. The continuous demo rotation pauses, the fixture publishes a checksummed bundle, and rotation resumes.</p>
  <section class="statusbar">
    <div><div class="statusline"><span id="dot" class="dot"></span><strong id="phase">Loading</strong><span id="message"></span></div>
      <div id="meta" class="meta">Connecting to local control plane…</div></div>
    <div class="actions"><button id="run" class="run" disabled>Run selected case</button><button id="stop" class="stop" disabled>Stop safely</button></div>
  </section>
  <div class="section"><h2>Scenario coverage matrix</h2><span class="secure">TLS + authenticated operator access</span></div>
  <section id="grid" class="grid"><div class="empty">Loading matrix…</div></section>
</main><script>
const csrf=document.querySelector('meta[name="csrf-token"]').content;
const state={cases:[],selected:null,status:{phase:'idle'}};
const esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function api(path,options={}){const r=await fetch(path,{cache:'no-store',...options,headers:{'Content-Type':'application/json','X-CSRF-Token':csrf,...(options.headers||{})}});const j=await r.json();if(!r.ok)throw new Error(j.error||'request_failed');return j}
function renderCases(){const g=document.getElementById('grid');g.innerHTML=state.cases.map(c=>`<article class="card ${c.supported?'':'unsupported'} ${state.selected===c.id?'selected':''}" data-id="${esc(c.id)}"><div class="caseid">${esc(c.id)}</div><div class="title">${esc(c.title)}</div><div class="tags"><span class="tag ${c.supported?'ready':'blocked'}">${c.supported?'ready':'environment needed'}</span><span class="tag">${esc(c.capture_primitive)}</span><span class="tag">${esc(c.truth_status)}</span></div><div class="foot">${c.execution_count} executions</div></article>`).join('');g.querySelectorAll('.card:not(.unsupported)').forEach(el=>el.onclick=()=>{state.selected=el.dataset.id;renderCases();renderStatus()})}
function renderStatus(){const s=state.status;document.getElementById('phase').textContent=(s.phase||'idle').toUpperCase();document.getElementById('message').textContent='— '+(s.message||'Ready');document.getElementById('dot').className='dot '+(s.phase||'idle');let m=s.case_id?`Case ${s.case_id} · ${s.successful_executions||0}/${s.total_executions||0} successful`:state.selected?`Selected ${state.selected}`:'Choose a ready case';if(s.bundle_sha256)m+=` · SHA-256 ${s.bundle_sha256}`;document.getElementById('meta').textContent=m;const busy=['queued','running','stopping'].includes(s.phase);document.getElementById('run').disabled=busy||!state.selected;document.getElementById('stop').disabled=!busy}
async function refresh(){try{state.status=await api('/api/status');renderStatus()}catch(e){state.status={phase:'failed',message:e.message};renderStatus()}}
document.getElementById('run').onclick=async()=>{if(!state.selected)return;try{state.status=await api('/api/runs',{method:'POST',body:JSON.stringify({case_id:state.selected})});renderStatus()}catch(e){state.status={phase:'failed',message:e.message};renderStatus()}};
document.getElementById('stop').onclick=async()=>{try{state.status=await api('/api/runs/stop',{method:'POST',body:'{}'});renderStatus()}catch(e){state.status={...state.status,message:e.message};renderStatus()}};
(async()=>{try{state.cases=(await api('/api/cases')).cases;renderCases();await refresh();setInterval(refresh,2000)}catch(e){state.status={phase:'failed',message:e.message};renderStatus()}})();
</script></body></html>"""
