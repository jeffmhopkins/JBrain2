// Mock data: Qwen4 on a 2M pool, 20 slots. Ages in minutes since last use; busy = decoding now.
const POOL = 2097152;
const K = 1024;
const SLOTS = [
  {id:0, state:"conv", role:"Chat", label:"Slot plans", key:"this chat", used:184*K, cap:1024*K, age:0, busy:true, mine:true},
  {id:1, state:"warm", role:"Chat", label:"jerv prefix", used:29*K, cap:1024*K},
  {id:2, state:"conv", role:"Plan steps", label:"Plan step · Slot plans", used:411*K, cap:1024*K, age:3, mine:true},
  {id:3, state:"conv", role:"Research", label:"Sub-agent · llama.cpp slots", used:120*K, cap:512*K, age:0, busy:true},
  {id:4, state:"conv", role:"Research", label:"Sub-agent · KV memory", used:96*K, cap:512*K, age:0, busy:true},
  {id:5, state:"warm", role:"GrowBot", label:"GrowBot prefix", used:9*K, cap:64*K},
  {id:6, state:"conv", role:"GrowBot", label:"Dave · today", used:38*K, cap:64*K, age:2},
  {id:7, state:"warm", role:"Wiki, notes", label:"Workshop prefix", used:7*K, cap:128*K},
  {id:8, state:"conv", role:"Coder", label:"Coder · jbrain2 fix", used:140*K, cap:1024*K, age:7},
  {id:9, state:"warm", role:"Ingest", label:"Ingest and analysis", used:22*K, cap:128*K},
  {id:10, state:"conv", role:"Chat", label:"Garden layout", used:210*K, cap:1024*K, age:12, saved:true},
  {id:11, state:"warm", role:"Small", label:"Small prompts", used:3*K, cap:64*K},
  {id:12, state:"conv", role:"Browser", label:"Browse · ferry times", used:40*K, cap:128*K, age:9},
  {id:13, state:"conv", role:"Chat", label:"Taxes 2026", used:96*K, cap:1024*K, age:26, saved:true},
  {id:14, state:"warm", role:"Pet", label:"Kid pet", used:1*K, cap:32*K},
  {id:15, state:"conv", role:"Research", label:"Sub-agent · Strix Halo GTT", used:88*K, cap:512*K, age:1},
  {id:16, state:"free"},{id:17, state:"free"},{id:18, state:"free"},{id:19, state:"free"},
];
const TIMEOUT_MIN = 30;
function fmt(n){ if(n<=0) return "0"; if(n>=1048576*0.95) return (n/1048576).toFixed(1).replace(/\.0$/,"")+"M"; return Math.max(1,Math.round(n/K))+"k"; }
function pct(n,d){ return d>0?Math.round(Math.min(n/d,1)*100):0; }
function ago(m){ return m===0?"now":m+" min ago"; }
function totals(){
  const used=s=>s.used||0;
  const mine=SLOTS.filter(s=>s.mine).reduce((a,s)=>a+used(s),0);
  const conv=SLOTS.filter(s=>s.state==="conv"&&!s.mine).reduce((a,s)=>a+used(s),0);
  const warm=SLOTS.filter(s=>s.state==="warm").reduce((a,s)=>a+used(s),0);
  return {mine,conv,warm,free:Math.max(POOL-mine-conv-warm,0),all:mine+conv+warm};
}
// The idle conversation released first: oldest last use, never a busy one.
function nextOut(){ return SLOTS.filter(s=>s.state==="conv"&&!s.busy).sort((a,b)=>b.age-a.age)[0]; }
function header(){
  const t=totals();
  const mineN=SLOTS.filter(s=>s.mine).length;
  return `<div class="grab"></div><h2>Context</h2>
  <div class="tabs"><button class="on">Live slots</button><button>Disk cache</button></div>
  <p class="model">Qwen4 35B-A3B · Q8 engram · Pooled engine · reasoning High</p>
  <div class="tiles"><div class="tile"><div class="l">This chat</div><div class="v">${pct(t.mine,POOL)}%</div><div class="s">${fmt(t.mine)} of the pool, in ${mineN} slots</div></div>
  <div class="tile"><div class="l">Whole KV pool</div><div class="v">${pct(t.all,POOL)}%</div><div class="s">${fmt(t.all)} of ${fmt(POOL)} in use</div></div></div>
  <div class="poolbar"><span style="width:${t.mine/POOL*100}%;background:var(--steel)"></span><span style="width:${t.conv/POOL*100}%;background:var(--violet)"></span><span style="width:${t.warm/POOL*100}%;background:var(--green)"></span></div>
  <div class="legend"><span><i class="key k-mine"></i>This chat ${fmt(t.mine)}</span><span><i class="key k-conv"></i>Other conversations ${fmt(t.conv)}</span><span><i class="key k-warm"></i>Warm ${fmt(t.warm)}</span><span><i class="key"></i>Free ${fmt(t.free)}</span></div>`;
}
function detail(s){
  if(s.state==="free") return `<div>Empty. The next new conversation or re-warm lands here.</div>`;
  if(s.state==="warm") return `<div>Holds the ${s.role} prefix, ready. A new ${s.role.toLowerCase()} conversation starts here, and another slot is warmed to replace it.</div><div>Released only after every idle conversation.</div>`;
  const left=TIMEOUT_MIN-s.age;
  return `<div>${s.role} · last used ${ago(s.age)}${s.busy?" · working now":""}</div>
  <div>${s.busy?"Never released while working.":`Released in ${left} min if idle, or sooner if a turn needs room.`}</div>
  ${s.saved?`<div style="color:var(--green)">⤒ Saved to disk, comes back in a few seconds</div>`:""}`;
}
function timeoutControl(){
  return `<div class="timeout"><span>Release idle conversations after</span><select><option>10 min</option><option selected>30 min</option><option>1 hour</option><option>4 hours</option></select></div>`;
}
function wireRows(root){
  root.querySelectorAll(".row").forEach(r=>r.addEventListener("click",()=>r.classList.toggle("open")));
  root.querySelectorAll(".tabs button").forEach(b=>b.addEventListener("click",()=>{}));
}
