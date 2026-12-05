import React, {FormEvent, useCallback, useEffect, useMemo, useState} from "react";
import {createRoot} from "react-dom/client";

type Session = {token:string;role:string;account:string|null};
type Mandate = {capital:number;target:number;tolerance:string;horizon:number;cash_floor:number;loss_capacity:number;feasible:boolean;reason:string;version:number;end:string};
type Holding = {symbol:string;name?:string;kind?:string;sector?:string;units:number;avg_price?:number;invested?:number;price?:number;value:number;pnl?:number;pnl_pct?:number;day_pnl?:number;weight?:number};
type Order = {day:string;symbol:string;name:string;quantity:number;price:number;fee:number;value:number};
type Portfolio = {
  planning_ceiling:number;account:string;day:string;value:number;cash:number;unsettled:number;
  net_capital?:number;invested_cost?:number;holdings_value?:number;total_pnl?:number;holdings_pnl?:number;day_pnl?:number;opening_value?:number;next_allocation_session?:string|null;
  paused:boolean;mandate:Mandate;holdings:Holding[];orders?:Order[];
  history:{day:string;value:number;benchmark:number}[];
  traces:{day:string;decision?:string;reason?:string;fill?:string;regime:string;attempts?:{symbol:string;reason:string}[]}[]
};
type Simulation = {day:string;running:boolean;completed:number;total:number;error:string|null;source?:string};
type Risk = {var95:number;cvar95:number;drawdown:number;volatility:number;goal_probability:number;horizon_days:number;paths:number;scenarios:Record<string,number>};
type Audit = {fills_checked:number;findings:string[];passive_episodes:number;open_passive_episodes:number;longest_passive_days?:number};
type AdminAccount = {account:string;capital:number;nav:number;cash:number;return_pct:number;target:number;tolerance:string;feasible:boolean;paused:boolean;holdings:number;fills:number;open_alerts:number;last_day:string|null};
type AdminRejection = {account:string;day:string;symbol:string;quantity:number;reason:string;stage:string};
type BaselineRow = {mean_cagr:number;mean_volatility:number;mean_sharpe_rf_6_5pct:number|null;mean_max_drawdown:number;mean_benchmark_excess:number;goal_attainment_rate:number;fills:number;audit_findings:number};
type AdminOverview = {accounts:AdminAccount[];rejections:AdminRejection[];audit:Audit;baselines:Record<string,BaselineRow>|null};
type TechData = {rsi_14:number;macd_hist_pct:number;bb_pct_b:number;atr_14_pct:number;sma_50_200:number;pos_52w:number;rel_volume:number;obv_trend_21d:number;signal:string};
type FundData = {pe:number|null;pb:number|null;roe:number|null;net_margin:number|null;op_margin:number|null;debt_to_equity:number|null;rev_growth:number|null;fcf_yield:number|null;div_yield:number;rating:string};
type ResearchAsset = {symbol:string;name:string;kind:string;sector:string;price:number;executable:boolean;forecast_annual:number;volatility:number;verdict:string;technicals:TechData;fundamentals:FundData};
type ResearchResp = {day:string;regime:string;model:string;assets:ResearchAsset[]};

const inr=(v:number)=>new Intl.NumberFormat("en-IN",{style:"currency",currency:"INR",minimumFractionDigits:0,maximumFractionDigits:2}).format(v/100);
const signedInr=(v:number)=>(v>0?"+":"")+inr(v);
const pct=(v:number)=>(v*100).toFixed(2)+"%";
const signedPct=(v:number)=>(v>0?"+":"")+(v*100).toFixed(2)+"%";

async function api<T>(route:string,token="",method="GET",body?:unknown):Promise<T>{
  const headers:Record<string,string>={"Content-Type":"application/json"};
  if(token)headers["Authorization"]="Bearer "+token;
  const r=await fetch("/api/v1/"+route,{method,headers,body:body===undefined?undefined:JSON.stringify(body)});
  const text=await r.text();
  let d:any={};
  try{d=text?JSON.parse(text):{}}catch{d={detail:text||r.statusText}}
  if(!r.ok){
    if(r.status===401&&token) window.dispatchEvent(new Event("aegis-session-expired"));
    const detail=Array.isArray(d.detail)?d.detail.map((v:{loc:(string|number)[];msg:string})=>v.loc.slice(1).join(" ")+": "+v.msg).join(". "):d.detail;
    throw Error(typeof detail==="string"&&detail?detail:`Request failed (${r.status})`);
  }
  return d as T;
}

function Brand(){return <div className="brand"><span className="mark" aria-hidden="true">Λ</span>Aegis</div>}

function Chart({history,capital}:{history:{day:string;value:number;benchmark:number}[];capital:number}){
  const [hover,setHover]=useState<number|null>(null);
  if(!history.length)return <p className="empty">The first replay session will add a valuation here.</p>;
  const points=history.map(h=>h.value);
  const reference=history.map(h=>h.benchmark*capital);
  const all=[...points,...reference],min=Math.min(...all)*.992,span=Math.max(1,Math.max(...all)*1.008-min);
  const xAt=(i:number)=>8+584*i/Math.max(1,points.length-1);
  const yAt=(v:number)=>166-148*(v-min)/span;
  const line=(v:number[])=>v.map((n,i)=>(i?"L":"M")+xAt(i).toFixed(2)+" "+yAt(n).toFixed(2)).join(" ");
  const area=line(points)+` L${xAt(points.length-1).toFixed(2)} 166 L${xAt(0).toFixed(2)} 166 Z`;
  const idx=hover!==null&&hover>=0&&hover<history.length?hover:history.length-1;
  const cur=history[idx],refVal=reference[idx];
  const diff=cur.value-refVal;
  return <div className="chartwrap">
    <div className="charttooltip num">
      <span><strong>{cur.day}</strong></span>
      <span>Portfolio: <strong>{inr(cur.value)}</strong></span>
      <span>Nifty 50 Mandate Bench: <strong>{inr(refVal)}</strong></span>
      <span className={diff>=0?"pos":"neg"}>Alpha: {signedInr(diff)}</span>
    </div>
    <svg role="img" aria-label={"Portfolio value from "+inr(points[0])+" to "+inr(points.at(-1)!)} viewBox="0 0 600 176" className="chart"
      onMouseMove={e=>{const r=e.currentTarget.getBoundingClientRect();const rel=Math.max(0,Math.min(1,(e.clientX-r.left-8/600*r.width)/(r.width*584/600)));setHover(Math.round(rel*(history.length-1)))}}
      onMouseLeave={()=>setHover(null)}>
      <defs><linearGradient id="aegisArea" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#00b386" stopOpacity="0.22"/><stop offset="100%" stopColor="#00b386" stopOpacity="0.01"/></linearGradient></defs>
      <path d="M8 38H592M8 80H592M8 122H592M8 166H592" stroke="#eef2f6" strokeWidth="1" fill="none"/>
      <path d={area} fill="url(#aegisArea)"/>
      {reference.length>0&&<path d={line(reference)} fill="none" stroke="#94a3b8" strokeDasharray="5 4" strokeWidth="1.8"/>}
      <path d={line(points)} fill="none" stroke="#00b386" strokeWidth="2.5"/>
      <line x1={xAt(idx)} y1={14} x2={xAt(idx)} y2={166} stroke="#cbd5e1" strokeDasharray="3 3"/>
      <circle cx={xAt(idx)} cy={yAt(cur.value)} r="4.5" fill="#00b386" stroke="#fff" strokeWidth="2"/>
    </svg>
    <div className="legend"><span><i/>Portfolio value</span><span><i/>Mandate benchmark</span></div>
  </div>;
}

const COLORS=["#00b386","#3b82f6","#f59e0b","#8b5cf6","#cbd5e1"];
function AllocationDonut({holdings,cash,value}:{holdings:Holding[];cash:number;value:number}){
  const slices=useMemo(()=>{
    const groups:Record<string,number>={"Equities":0,"ETFs & Gold":0,"Mutual Funds":0,"Bonds & G-Secs":0,"Cash":Math.max(0,cash)};
    for(const h of holdings){
      if(h.kind==="equity")groups["Equities"]+=h.value;
      else if(h.kind==="etf")groups["ETFs & Gold"]+=h.value;
      else if(h.kind==="fund")groups["Mutual Funds"]+=h.value;
      else groups["Bonds & G-Secs"]+=h.value;
    }
    const denom=Math.max(1,value);
    return Object.entries(groups).filter(([,v])=>v>0).map(([label,v],i)=>({label,val:v,frac:v/denom,color:COLORS[i%COLORS.length]}));
  },[holdings,cash,value]);
  let acc=0;
  const r=42,c=2*Math.PI*r;
  return <div className="donutrow">
    <svg width="116" height="116" viewBox="0 0 116 116" aria-label="Asset allocation breakdown">
      <circle cx="58" cy="58" r={r} fill="none" stroke="#eef1f6" strokeWidth="16"/>
      {slices.map(s=>{
        const dash=s.frac*c,off=-acc*c;acc+=s.frac;
        return <circle key={s.label} cx="58" cy="58" r={r} fill="none" stroke={s.color} strokeWidth="16" strokeDasharray={`${dash} ${c}`} strokeDashoffset={off} transform="rotate(-90 58 58)"/>;
      })}
      <text x="58" y="55" textAnchor="middle" fontSize="11" fill="#64748b" fontWeight="600">Invested</text>
      <text x="58" y="71" textAnchor="middle" fontSize="13" fill="#111827" fontWeight="700">{value>0?((1-cash/value)*100).toFixed(0)+"%":"0%"}</text>
    </svg>
    <div className="alloclist">
      {slices.map(s=><div className="allocitem" key={s.label}>
        <div className="allochead"><span>{s.label}</span><span className="num">{(s.frac*100).toFixed(1)}% · {inr(s.val)}</span></div>
        <div className="bar"><span style={{width:`${Math.min(100,s.frac*100)}%`,background:s.color}}/></div>
      </div>)}
    </div>
  </div>;
}

function Auth({done}:{done:(s:Session)=>void}){
  const [signup,setSignup]=useState(false),[err,error]=useState(""),[busy,setBusy]=useState(false);
  async function submit(e:FormEvent<HTMLFormElement>){
    e.preventDefault();const f=new FormData(e.currentTarget);error("");setBusy(true);
    const uname=String(f.get("username")||"").trim();
    const pwd=String(f.get("password")||"");
    if(!/^[a-zA-Z0-9_.-]{3,60}$/.test(uname)){
      error("Username must be 3–60 characters (letters, numbers, _, ., - — no spaces).");
      setBusy(false);return;
    }
    if(pwd.length<10){
      error("Password must be at least 10 characters.");
      setBusy(false);return;
    }
    if(signup){
      if(!(Number(f.get("amount"))>=1)){
        error("Enter an investment amount of at least ₹1.");
        setBusy(false);return;
      }
    }
    const credentials={username:uname,password:pwd};
    try{
      if(signup)await api("clients","","POST",{...credentials,...preferences(f)});
      done(await api<Session>("login","","POST",credentials));
    }catch(e){error(String((e as Error).message))}finally{setBusy(false)}
  }
  return <main className="entry"><aside><Brand/><div className="intro"><p className="kicker">Autonomous Indian Portfolio Desk</p><h1>Invest with<br/>guardrails.</h1><p>Seven specialized agents managing real NSE equities, ETFs, AMFI mutual funds, and BSE government bonds under strict mandate compliance.</p></div><div className="period">January 2025 <span>—</span> Today</div></aside><section className="signin"><div><p className="kicker">Client &amp; Advisor Portal</p><h2>{signup?"Open a simulated portfolio":"Sign in to Aegis"}</h2><form noValidate onSubmit={submit}><label>Username<input name="username" required minLength={3} maxLength={60} autoComplete="username" placeholder="e.g. taneesh_01 (no spaces)"/></label><label>Password<input name="password" type="password" required minLength={10} autoComplete={signup?"new-password":"current-password"} placeholder="Minimum 10 characters"/></label>{signup&&<Prefs/>}{err&&<p className="error" role="alert">{err}</p>}<button disabled={busy}>{busy?"Working…":signup?"Confirm & create portfolio":"Sign in"} <span>→</span></button></form><button className="link" onClick={()=>{setSignup(!signup);error("")}}>{signup?"Back to sign in":"Create a new simulated account"}</button></div></section></main>;
}

function preferences(f:FormData){return {capital_paise:Math.round(Number(f.get("amount"))*100),tolerance:f.get("tolerance"),horizon_months:Number(f.get("horizon")),liquidity:Number(f.get("cash"))/100,loss_capacity:Number(f.get("capacity"))/100,confirmed:true}}

const PRESETS=[
  {id:"growth",name:"Growth",desc:"High risk · 60m",amount:150000,tolerance:"high",horizon:60,cash:5,capacity:40},
  {id:"balanced",name:"Balanced",desc:"Medium risk · 36m",amount:150000,tolerance:"balanced",horizon:36,cash:5,capacity:25},
  {id:"conservative",name:"Conservative",desc:"Low risk · 36m",amount:150000,tolerance:"low",horizon:36,cash:10,capacity:15},
  {id:"short",name:"Short-Term",desc:"Safe · 12m",amount:100000,tolerance:"low",horizon:12,cash:15,capacity:10},
];

function Prefs({m}:{m?:Mandate}){
  const uid=React.useId();
  const [preset,setPreset]=useState(m?"":"balanced");
  const [amount,setAmount]=useState(m?m.capital/100:150000);
  const [tolerance,setTolerance]=useState(m?.tolerance||"balanced");
  const [horizon,setHorizon]=useState(m?.horizon||36);
  const [cash,setCash]=useState(m?Math.round(m.cash_floor*100):5);
  const [capacity,setCapacity]=useState(m?Math.round(m.loss_capacity*100):25);
  function pick(p:typeof PRESETS[number]){
    setPreset(p.id);
    if(!m)setAmount(p.amount);
    setTolerance(p.tolerance);
    setHorizon(p.horizon);
    setCash(p.cash);
    setCapacity(p.capacity);
  }
  return <>
    <div className="presets" role="group" aria-label="Portfolio presets">
      {PRESETS.map(p=><button type="button" key={p.id} className={`preset ${preset===p.id?"active":""}`} onClick={()=>pick(p)}>
        <span>{p.name}</span><small>{p.desc}</small>
      </button>)}
    </div>
    <div className="field">
      <div className="fieldtop">
        <label htmlFor={uid+"amt"}>Investment amount (₹)</label>
        {!m&&<div className="chiprow">
          {[50000,150000,500000,1000000].map(v=><button type="button" key={v} className={`chip ${amount===v?"active":""}`} onClick={()=>setAmount(v)}>₹{v>=100000?(v/100000)+"L":(v/1000)+"k"}</button>)}
        </div>}
      </div>
      <input id={uid+"amt"} name="amount" type="number" min="1" step=".01" required value={amount} onChange={e=>{setPreset("");setAmount(Number(e.target.value))}} readOnly={!!m}/>
    </div>
    <div className="formgrid">
      <div className="field">
        <div className="fieldtop"><label htmlFor={uid+"tol"}>Risk tolerance</label></div>
        <select id={uid+"tol"} name="tolerance" value={tolerance} onChange={e=>{setPreset("");setTolerance(e.target.value)}}>
          <option value="low">Low · Debt &amp; G-Sec tilted</option>
          <option value="balanced">Balanced · Mixed Equity/Debt</option>
          <option value="high">High · Equity &amp; ETF tilted</option>
        </select>
      </div>
      <div className="field">
        <div className="fieldtop">
          <label htmlFor={uid+"hor"}>Horizon (months)</label>
          <div className="chiprow">
            {[12,36,60].map(v=><button type="button" key={v} className={`chip ${horizon===v?"active":""}`} onClick={()=>{setPreset("");setHorizon(v)}}>{v}m</button>)}
          </div>
        </div>
        <input id={uid+"hor"} name="horizon" type="number" min="1" max="480" value={horizon} onChange={e=>{setPreset("");setHorizon(Number(e.target.value))}} required/>
      </div>
    </div>
    <details className="advbox">
      <summary>Risk &amp; cash limits · {cash}% cash floor · {capacity}% max drawdown</summary>
      <div className="formgrid">
        <label>Liquidity floor (%)<input name="cash" type="number" min="0" max="100" value={cash} onChange={e=>{setPreset("");setCash(Number(e.target.value))}} required/></label>
        <label>Loss capacity (%)<input name="capacity" type="number" min="1" max="100" value={capacity} onChange={e=>{setPreset("");setCapacity(Number(e.target.value))}} required/></label>
      </div>
    </details>
  </>;
}

function Workspace({s,logout}:{s:Session;logout:()=>void}){
  const [adding,setAdding]=useState(false),[notice,setNotice]=useState(""),[requestKey,setRequestKey]=useState(""),[ids,setIds]=useState<{id:string;label:string}[]>([]),[id,select]=useState(s.account||""),[p,portfolio]=useState<Portfolio|null>(null),[sim,simulation]=useState<Simulation|null>(null),[risk,setRisk]=useState<Risk|null>(null),[audit,setAudit]=useState<Audit|null>(null),[adminData,setAdminData]=useState<AdminOverview|null>(null),[research,setResearch]=useState<ResearchResp|null>(null),[selectedSym,setSelectedSym]=useState<string>(""),[alerts,setAlerts]=useState<{cause:string;opened:string;closed:string|null}[]>([]),[tab,setTab]=useState("Holdings"),[filter,setFilter]=useState(""),[err,error]=useState(""),[busy,setBusy]=useState(false),[edit,setEdit]=useState(false);
  const revision=React.useRef(0);
  const refresh=useCallback(async()=>{
    const generation=++revision.current;
    const list=await api<{id:string;label:string}[]>("accounts",s.token);if(generation!==revision.current)return;setIds(list);
    const key=id||list[0]?.id;if(!key)return;if(!id)select(key);
    const [port,status,r,a]=await Promise.all([api<Portfolio>("portfolios/"+key,s.token),api<Simulation>("simulations",s.token),api<Risk>("risk/"+key,s.token),api<{cause:string;opened:string;closed:string|null}[]>("alerts/"+key,s.token)]);
    if(generation!==revision.current)return;
    portfolio(port);simulation(status);setRisk(r);setAlerts(a);
  },[id,s]);
  useEffect(()=>{refresh().catch(e=>error(e.message));},[refresh]);
  useEffect(()=>{if(!sim?.running)return;const timer=setInterval(()=>refresh().catch(e=>error(e.message)),1200);return()=>clearInterval(timer)},[sim?.running,refresh]);
  const act=async(fn:()=>Promise<unknown>)=>{setBusy(true);error("");try{await fn();await refresh()}catch(e){error((e as Error).message)}finally{setBusy(false)}};

  const netCap=p?.net_capital ?? p?.mandate.capital ?? 0;
  const totalPnl=p?.total_pnl ?? (p?p.value-netCap:0);
  const totalPnlPct=netCap>0?totalPnl/netCap:0;
  const dayPnl=p?.day_pnl ?? 0;
  const dayBase=p?.opening_value ?? 0;
  const dayPnlPct=dayBase>0?dayPnl/dayBase:0;
  const investedCost=p?.invested_cost ?? 0;
  const holdingsVal=p?.holdings_value ?? (p?p.value-p.cash-p.unsettled:0);
  const filteredHoldings=(p?.holdings||[]).filter(h=>(h.symbol+" "+(h.name||"")+" "+(h.sector||"")).toLowerCase().includes(filter.toLowerCase()));

  return <div className="shell">
    <header>
      <Brand/>
      <div className="navmeta"><span className="navdot"/><span>{sim?.source||"Real Indian market · NSE / AMFI / BSE"}</span></div>
      <span className="spacer"/>
      <div className="acctbar">
        <select className="acctselect" aria-label="Account" value={id} onChange={e=>{select(e.target.value);portfolio(null);setEdit(false)}}>{ids.map(v=><option key={v.id} value={v.id}>{v.label}</option>)}</select>
        <button className="btn-sm" onClick={()=>{setAdding(true);setNotice("");error("");setRequestKey(crypto.randomUUID())}}>+ New Account</button>
        <button className="quiet btn-sm" onClick={logout}>Sign out</button>
      </div>
    </header>

    <main className="desk">
      <div className="topbar">
        <div>
          <p className="kicker">{s.role==="admin"?"Administrator Desk":"Investor Dashboard"}</p>
          <h1>{ids.find(x=>x.id===id)?.label || "Portfolio"} · Holdings &amp; Analytics</h1>
        </div>
        <a href="/assets/nse.html" className="muted" style={{textDecoration:"none",fontWeight:600}}>NSE Market Snapshot →</a>
      </div>

      {notice&&<p className="notice" role="status">{notice}</p>}
      {err&&<p className="error" role="alert">{err}</p>}

      {adding&&<div className="modalbg" role="dialog" aria-modal="true" aria-labelledby="new-acct-title" onClick={e=>{if(e.target===e.currentTarget&&!busy)setAdding(false)}}>
        <section className="card modalcard">
          <div className="sectionhead">
            <div><p className="kicker">New Portfolio</p><h2 id="new-acct-title">Open a portfolio account</h2></div>
            <button type="button" className="iconbtn" aria-label="Close" disabled={busy} onClick={()=>setAdding(false)}>×</button>
          </div>
          <form onSubmit={async e=>{
            e.preventDefault();if(busy)return;const f=new FormData(e.currentTarget);setBusy(true);error("");
            try{
              const raw=String(f.get("label")||"").trim();
              const tol=String(f.get("tolerance")||"balanced");
              const label=raw||(tol.charAt(0).toUpperCase()+tol.slice(1)+" #"+(ids.length+1));
              const created=await api<{account:string;feasible:boolean}>("accounts",s.token,"POST",{...preferences(f),label,request_key:requestKey});
              setIds(prev=>[{id:created.account,label},...prev.filter(x=>x.id!==created.account)]);
              select(created.account);portfolio(null);setTab("Holdings");setEdit(false);setAdding(false);
              setNotice(created.feasible?label+" account opened and invested.":label+" account created — review mandate limits to allocate.");
            }catch(e){error((e as Error).message)}finally{setBusy(false)}
          }}>
            <label>Account name (optional)<input autoFocus name="label" maxLength={80} placeholder="Auto-named if left blank (e.g. Growth Portfolio)"/></label>
            <Prefs/>
            <div className="modalactions">
              <button type="button" className="quiet" disabled={busy} onClick={()=>setAdding(false)}>Cancel</button>
              <button disabled={busy}>{busy?"Deploying…":"Open & deploy portfolio →"}</button>
            </div>
          </form>
        </section>
      </div>}

      {sim&&<section className="clock">
        <span className="dot"/><strong>Market Close: {sim.day}</strong>
        <span>Session {sim.completed} of {sim.total}</span>
        <span className="spacer"/>
        {s.role==="admin"&&<>
          <button className="quiet btn-sm" disabled={busy||sim.running||sim.completed===sim.total} onClick={()=>act(()=>api("simulations/step",s.token,"POST"))}>Next session</button>
          <button className="btn-sm" disabled={busy||sim.completed===sim.total} onClick={()=>act(()=>api("simulations/"+(sim.running?"pause":"start"),s.token,"POST"))}>{sim.running?"Pause replay":"Run replay"}</button>
        </>}
        {sim.error&&<span role="alert" className="neg">{sim.error}</span>}
      </section>}

      <nav aria-label="Portfolio views">
        {["Holdings","Research","Orders & Decisions","Risk & Alerts","Mandate & Funds",...(s.role==="admin"?["Admin Overview","Audit"]:[])].map(t=>
          <button key={t} className={tab===t?"active":""} onClick={()=>{setTab(t);if(t==="Audit")act(async()=>setAudit(await api<Audit>("audit",s.token)));if(t==="Admin Overview")act(async()=>setAdminData(await api<AdminOverview>("admin/overview",s.token)));if(t==="Research"&&!research)act(async()=>{const r=await api<ResearchResp>("research",s.token);setResearch(r);if(r.assets.length&&!selectedSym)setSelectedSym(r.assets[0].symbol)})}}>{t}</button>
        )}
      </nav>

      {!p?<p className="empty">Loading portfolio…</p>:<>
      {tab==="Holdings"&&<>
        {(!p.holdings.length||(p.mandate.feasible&&p.value>0&&p.cash/p.value>p.mandate.cash_floor+.12&&p.next_allocation_session))&&
          <section className="card banner">
            <div>
              <h2>{p.mandate.feasible?(p.next_allocation_session?"Cash ready for deployment":"No remaining allocation sessions"):"Allocation paused — mandate review required"}</h2>
              <p className="muted" style={{margin:"6px 0 0"}}>{!p.mandate.feasible
                ?"Portfolio mandate limits need adjustment before allocation."
                :!p.next_allocation_session?"There are no later market sessions available within this mandate. Cash is held at the latest valuation.":`${pct(p.cash/Math.max(1,p.value))} is currently in cash. Run agent allocation across available market sessions.`}</p>
            </div>
            {!p.mandate.feasible
              ?<button onClick={()=>{setTab("Mandate & Funds");setEdit(true)}}>Review mandate limits</button>
              :<button disabled={busy||p.paused||p.cash<=0||!p.next_allocation_session} onClick={()=>act(async()=>{const result=await api<{invested:boolean}>("portfolios/"+id+"/allocate",s.token,"POST");setNotice(result.invested?"Allocation completed.":"Cash retained. Check Orders & Decisions.")})}>Allocate funds</button>}
          </section>}

        <section className="hero">
          <div className="hero-main">
            <p className="lbl">Current Portfolio Value</p>
            <p className="bigval num">{inr(p.value)}</p>
            <span className={`pill num ${totalPnl>=0?"pos":"neg"}`}>
              Total Returns: {signedInr(totalPnl)} ({signedPct(totalPnlPct)})
            </span>
          </div>
          <div className="kpi">
            <p className="lbl">Invested in Assets</p>
            <strong className="num">{inr(holdingsVal)}</strong>
            <span className="sub muted num">Cost basis: {inr(investedCost)}</span>
          </div>
          <div className="kpi">
            <p className="lbl">1D P&amp;L</p>
            <strong className={`num ${dayPnl>=0?"pos":"neg"}`}>{signedInr(dayPnl)}</strong>
            <span className={`sub num ${dayPnl>=0?"pos":"neg"}`}>{dayBase>0?signedPct(dayPnlPct):"—"}</span>
          </div>
          <div className="kpi">
            <p className="lbl">Available Cash</p>
            <strong className="num">{inr(p.cash)}</strong>
            <span className="sub muted num">{p.value>0?((p.cash/p.value)*100).toFixed(1)+"%":"0%"} of portfolio</span>
          </div>
          <div className="kpi">
            <p className="lbl">Mandate / Regime</p>
            <strong className="num" style={{textTransform:"capitalize"}}>{p.mandate.tolerance} risk · {p.mandate.horizon}m</strong>
            <span className="sub muted">{p.traces[0]?.regime ? `Regime: ${p.traces[0].regime}` : `Cash floor ${pct(p.mandate.cash_floor)}`}</span>
          </div>
        </section>

        <div className="panels">
          <section className="card">
            <div className="sectionhead"><h2>Portfolio Growth vs Benchmark</h2><span className="tag">{p.history.length} sessions</span></div>
            <Chart history={p.history} capital={p.mandate.capital}/>
          </section>
          <section className="card">
            <div className="sectionhead"><h2>Asset Allocation</h2><span className="muted num">Cash floor {pct(p.mandate.cash_floor)}</span></div>
            <AllocationDonut holdings={p.holdings} cash={p.cash} value={p.value}/>
          </section>
        </div>

        <section className="card">
          <div className="toolbar">
            <div style={{display:"flex",alignItems:"center",gap:10}}>
              <h2>Holdings ({p.holdings.length})</h2>
              <span className="pill neutral num">{p.value>0?((holdingsVal/p.value)*100).toFixed(1)+"% invested":"0%"}</span>
            </div>
            <input className="searchbox" placeholder="Filter symbol, fund, or sector…" value={filter} onChange={e=>setFilter(e.target.value)}/>
          </div>
          {filteredHoldings.length?<div className="tablewrap"><table>
            <thead><tr><th>Instrument</th><th>Qty</th><th>Avg. Cost</th><th>LTP</th><th>Invested</th><th>Cur. Val</th><th>P&amp;L</th><th>Weight</th></tr></thead>
            <tbody>{filteredHoldings.map(v=>{
              const pnl=v.pnl??0, ppct=v.pnl_pct??0, wt=(v.weight??(p.value>0?v.value/p.value:0))*100;
              return <tr key={v.symbol}>
                <td><div className="sym">{v.symbol} <span className="tag">{v.kind||"asset"}</span></div><div className="subname">{v.name||v.sector||""}</div></td>
                <td className="num">{v.units}</td>
                <td className="num">{v.avg_price?inr(v.avg_price):"—"}</td>
                <td className="num">{v.price?inr(v.price):"—"}</td>
                <td className="num">{v.invested?inr(v.invested):"—"}</td>
                <td className="num"><strong>{inr(v.value)}</strong></td>
                <td className={`num ${pnl>=0?"pos":"neg"}`}>{signedInr(pnl)}<div style={{fontSize:11}}>{signedPct(ppct)}</div></td>
                <td className="num">{wt.toFixed(1)}%<span className="wbar"><span style={{width:`${Math.min(100,wt)}%`}}/></span></td>
              </tr>;
            })}</tbody>
          </table></div>:<p className="empty">All assets are currently held in cash.</p>}
        </section>
      </>}

      {tab==="Research"&&<div style={{display:"flex",flexDirection:"column",gap:18}}>
        {!research?<p className="empty">Loading Agent 2 technical &amp; fundamental research…</p>:(()=>{
          const sel=research.assets.find(a=>a.symbol===selectedSym)||research.assets[0];
          const heldSet=new Set((p?.holdings||[]).map(h=>h.symbol));
          return <>
            {sel&&<div className="panels-eq">
              <section className="card">
                <div className="sectionhead"><h2>{sel.symbol} · {sel.name}</h2><span className={`tag ${sel.verdict.includes("High")?"buy":""}`}>{sel.verdict}</span></div>
                <p className="muted" style={{marginTop:0}}>{sel.sector} · {sel.kind.toUpperCase()} · LTP {inr(sel.price)} · Agent 2 Forecast: <strong className={sel.forecast_annual>=0?"pos":"neg"}>{signedPct(sel.forecast_annual)} p.a.</strong> (Vol {pct(sel.volatility)})</p>
                <dl>
                  <dt>RSI (14-Day)</dt><dd className="num">{sel.technicals.rsi_14.toFixed(1)} · {sel.technicals.signal}</dd>
                  <dt>MACD Histogram (% Px)</dt><dd className={`num ${sel.technicals.macd_hist_pct>=0?"pos":"neg"}`}>{(sel.technicals.macd_hist_pct*100).toFixed(2)}%</dd>
                  <dt>Bollinger %B (20,2σ)</dt><dd className="num">{(sel.technicals.bb_pct_b*100).toFixed(1)}%</dd>
                  <dt>SMA 50 / 200 Spread</dt><dd className={`num ${sel.technicals.sma_50_200>=0?"pos":"neg"}`}>{signedPct(sel.technicals.sma_50_200)}</dd>
                  <dt>52W Range Position</dt><dd className="num">{(sel.technicals.pos_52w*100).toFixed(1)}%</dd>
                  <dt>ATR (14D Volatility)</dt><dd className="num">{(sel.technicals.atr_14_pct*100).toFixed(2)}%</dd>
                  <dt>Relative Volume / OBV</dt><dd className="num">{sel.technicals.rel_volume.toFixed(2)}x · OBV {sel.technicals.obv_trend_21d>=0?"+":""}{sel.technicals.obv_trend_21d.toFixed(2)}</dd>
                </dl>
              </section>
              <section className="card">
                <div className="sectionhead"><h2>Point-in-Time Fundamentals</h2><span className="tag">{sel.fundamentals.rating}</span></div>
                <p className="muted" style={{marginTop:0}}>As of {research.day} · Model: {research.model} · Regime: {research.regime}</p>
                <dl>
                  <dt>P/E Ratio</dt><dd className="num">{sel.fundamentals.pe!==null?sel.fundamentals.pe.toFixed(2)+"x":"—"}</dd>
                  <dt>P/B Ratio</dt><dd className="num">{sel.fundamentals.pb!==null?sel.fundamentals.pb.toFixed(2)+"x":"—"}</dd>
                  <dt>Return on Equity (ROE)</dt><dd className={`num ${(sel.fundamentals.roe||0)>=0.15?"pos":""}`}>{sel.fundamentals.roe!==null?pct(sel.fundamentals.roe):"—"}</dd>
                  <dt>Net Profit Margin</dt><dd className="num">{sel.fundamentals.net_margin!==null?pct(sel.fundamentals.net_margin):"—"}</dd>
                  <dt>Debt / Equity</dt><dd className="num">{sel.fundamentals.debt_to_equity!==null?sel.fundamentals.debt_to_equity.toFixed(2):"—"}</dd>
                  <dt>Revenue YoY Growth</dt><dd className={`num ${(sel.fundamentals.rev_growth||0)>=0?"pos":"neg"}`}>{sel.fundamentals.rev_growth!==null?signedPct(sel.fundamentals.rev_growth):"—"}</dd>
                  <dt>Dividend / Coupon Yield</dt><dd className="num">{pct(sel.fundamentals.div_yield)}</dd>
                </dl>
              </section>
            </div>}
            <section className="card">
              <div className="sectionhead"><h2>Investigated Universe ({research.assets.length} Instruments)</h2><span className="tag">Click row for deep-dive</span></div>
              <div className="tablewrap"><table>
                <thead><tr><th>Symbol</th><th>LTP</th><th>Forecast</th><th>RSI (14)</th><th>Tech Signal</th><th>P/E</th><th>ROE</th><th>D/E</th><th>Fund View</th><th>Verdict</th></tr></thead>
                <tbody>{research.assets.map(a=><tr key={a.symbol} style={{cursor:"pointer",background:a.symbol===sel?.symbol?"#f0fdf9":undefined}} onClick={()=>setSelectedSym(a.symbol)}>
                  <td><div className="sym">{a.symbol} {heldSet.has(a.symbol)&&<span className="tag buy">HELD</span>}</div><div className="subname">{a.name}</div></td>
                  <td className="num">{inr(a.price)}</td>
                  <td className={`num ${a.forecast_annual>=0?"pos":"neg"}`}>{signedPct(a.forecast_annual)}</td>
                  <td className="num">{a.technicals.rsi_14.toFixed(1)}</td>
                  <td><span className="tag">{a.technicals.signal}</span></td>
                  <td className="num">{a.fundamentals.pe!==null?a.fundamentals.pe.toFixed(1):"—"}</td>
                  <td className="num">{a.fundamentals.roe!==null?pct(a.fundamentals.roe):"—"}</td>
                  <td className="num">{a.fundamentals.debt_to_equity!==null?a.fundamentals.debt_to_equity.toFixed(2):"—"}</td>
                  <td className="muted" style={{fontSize:12}}>{a.fundamentals.rating}</td>
                  <td><span className={`tag ${a.verdict.includes("High")?"buy":""}`}>{a.verdict}</span></td>
                </tr>)}</tbody>
              </table></div>
            </section>
          </>;
        })()}
      </div>}

      {tab==="Orders & Decisions"&&<div className="panels-eq">
        <section className="card">
          <div className="sectionhead"><h2>Executed Tradebook</h2><span className="tag">{p.orders?.length||0} fills</span></div>
          {p.orders&&p.orders.length?<div className="tablewrap"><table>
            <thead><tr><th>Date</th><th>Side</th><th>Instrument</th><th>Qty</th><th>Fill Price</th><th>Fee</th></tr></thead>
            <tbody>{p.orders.map((o,i)=><tr key={o.day+o.symbol+i}>
              <td className="num">{o.day}</td>
              <td><span className={`tag ${o.quantity>0?"buy":"sell"}`}>{o.quantity>0?"BUY":"SELL"}</span></td>
              <td><div className="sym">{o.symbol}</div><div className="subname">{o.name}</div></td>
              <td className="num">{Math.abs(o.quantity)}</td>
              <td className="num">{inr(o.price)}</td>
              <td className="num">{inr(o.fee)}</td>
            </tr>)}</tbody>
          </table></div>:<p className="empty">No executed fills yet.</p>}
        </section>
        <section className="card">
          <div className="sectionhead"><h2>Agent Decision Log</h2><span className="tag">7-Agent Trace</span></div>
          {p.traces.length?p.traces.map(t=><div className="entryrow" key={t.day}>
            <time>{t.day}</time>
            <div>
              <strong>{t.decision||t.fill||"Surveillance review"}</strong> <span className="tag">{t.regime}</span>
              <p>{t.reason||"Portfolio evaluated"}</p>
              {t.attempts?.map((v,i)=><p key={i} className="neg">Compliance blocked {v.symbol}: {v.reason}</p>)}
            </div>
          </div>):<p className="empty">Decisions appear after the first session.</p>}
        </section>
      </div>}

      {tab==="Risk & Alerts"&&risk&&<div className="panels-eq">
        <section className="card">
          <div className="sectionhead"><h2>Agent 7 · Modeled Downside &amp; Stress</h2><span className="tag">{risk.paths} paths</span></div>
          <dl>
            {Object.entries(risk.scenarios).map(([k,v])=><React.Fragment key={k}><dt>{k.replaceAll("_"," ")}</dt><dd className="neg">{pct(v)}</dd></React.Fragment>)}
            <dt>Annualized Volatility</dt><dd>{pct(risk.volatility)}</dd>
            <dt>Daily VaR (95%)</dt><dd>{pct(risk.var95)}</dd>
            <dt>Daily CVaR (95%)</dt><dd>{pct(risk.cvar95)}</dd>
            <dt>Max Historical Drawdown</dt><dd>{pct(risk.drawdown)}</dd>
            <dt>Goal Attainment Probability</dt><dd className="pos">{pct(risk.goal_probability)}</dd>
          </dl>
          <p className="muted" style={{marginTop:14}}>{risk.paths} resampled block-bootstrap paths over {risk.horizon_days} remaining days ({sim?.source||"Real Indian market"}).</p>
        </section>
        <section className="card">
          <div className="sectionhead"><h2>Agent 3 · Surveillance Alerts</h2><span className="tag">{alerts.length}</span></div>
          {alerts.length?alerts.map(a=><div className="entryrow" key={a.opened+a.cause}>
            <time>{a.opened}</time>
            <div><strong>{a.cause}</strong><p>{a.closed?`Resolved on ${a.closed}`:"Active alert"}</p></div>
          </div>):<p className="empty">No alerts recorded. Mandate in good standing.</p>}
        </section>
      </div>}

      {tab==="Mandate & Funds"&&<div className="panels-eq">
        <section className="card">
          <div className="sectionhead"><h2>Investment Mandate</h2><span className={`pill ${p.mandate.feasible?"pos":"neg"}`}>{p.mandate.feasible?"Confirmed":"Infeasible"} · v{p.mandate.version}</span></div>
          <p className="muted">{p.mandate.tolerance} risk tolerance · {p.mandate.horizon}m horizon (ends {p.mandate.end}) · {p.mandate.reason}.</p>
          {edit?<form onSubmit={e=>{e.preventDefault();const body=preferences(new FormData(e.currentTarget));act(async()=>{await api("mandates/"+id,s.token,"PUT",body);setEdit(false);setTab("Holdings")})}}><Prefs m={p.mandate}/><button disabled={busy}>Save &amp; re-evaluate mandate</button></form>
          :<button className="quiet" onClick={()=>setEdit(true)}>Revise mandate</button>}
        </section>
        <section className="card">
          <div className="sectionhead"><h2>Funds &amp; Trading Controls</h2></div>
          <form onSubmit={e=>{e.preventDefault();const f=new FormData(e.currentTarget);act(()=>api("transactions/"+id,s.token,"POST",{amount_paise:Math.round(Number(f.get("amount"))*100)*(f.get("kind")==="withdraw"?-1:1),event:crypto.randomUUID()}))}}>
            <label>Cash movement<select name="kind"><option>deposit</option><option>withdraw</option></select></label>
            <label>Amount (₹)<input type="number" min=".01" step=".01" name="amount" required/></label>
            <button disabled={busy}>Record cash flow</button>
          </form>
          <button className="link" style={{marginTop:12}} disabled={busy} onClick={()=>act(()=>api("portfolios/"+id+"/pause?paused="+!p.paused,s.token,"POST"))}>{p.paused?"Resume account trading":"Pause account trading"}</button>
        </section>
      </div>}

      {tab==="Admin Overview"&&<div style={{display:"flex",flexDirection:"column",gap:18}}>
        {!adminData?<p className="empty">Loading fleet overview…</p>:<>
          <section className="card">
            <div className="sectionhead"><h2>All Managed Accounts ({adminData.accounts.length})</h2><span className="tag">Fills: {adminData.audit.fills_checked} · Findings: {adminData.audit.findings.length}</span></div>
            <div className="tablewrap"><table>
              <thead><tr><th>Account</th><th>Tolerance</th><th>Capital</th><th>Current NAV</th><th>Return</th><th>Holdings</th><th>Fills</th><th>Alerts</th><th>Status</th></tr></thead>
              <tbody>{adminData.accounts.map(a=><tr key={a.account} style={{cursor:"pointer"}} onClick={()=>{select(a.account);setTab("Holdings")}}>
                <td><strong>{a.account}</strong></td>
                <td><span className="tag">{a.tolerance}</span></td>
                <td className="num">{inr(a.capital)}</td>
                <td className="num"><strong>{inr(a.nav)}</strong></td>
                <td className={`num ${a.return_pct>=0?"pos":"neg"}`}>{signedPct(a.return_pct)}</td>
                <td className="num">{a.holdings}</td>
                <td className="num">{a.fills}</td>
                <td className="num">{a.open_alerts}</td>
                <td>{!a.feasible?<span className="tag sell">Infeasible</span>:a.paused?<span className="tag">Paused</span>:<span className="tag buy">Active</span>}</td>
              </tr>)}</tbody>
            </table></div>
          </section>
          <div className="panels-eq">
            <section className="card">
              <div className="sectionhead"><h2>Compliance Rejections ({adminData.rejections.length})</h2><span className="tag">Fail-closed Agent 5</span></div>
              {adminData.rejections.length?<div className="tablewrap"><table>
                <thead><tr><th>Day</th><th>Account</th><th>Symbol</th><th>Stage</th><th>Reason</th></tr></thead>
                <tbody>{adminData.rejections.slice(0,40).map((r,i)=><tr key={r.account+r.day+r.symbol+i}>
                  <td className="num">{r.day}</td><td>{r.account}</td><td>{r.symbol}</td><td><span className="tag">{r.stage}</span></td><td className="neg">{r.reason}</td>
                </tr>)}</tbody>
              </table></div>:<p className="empty">No compliance rejections recorded.</p>}
            </section>
            <section className="card">
              <div className="sectionhead"><h2>Strategy &amp; Baseline Benchmarks</h2><span className="tag">2Y 50-Acct</span></div>
              {adminData.baselines?<div className="tablewrap"><table>
                <thead><tr><th>Strategy</th><th>Mean CAGR</th><th>Sharpe (6.5%)</th><th>Max DD</th><th>Excess</th><th>Goal %</th></tr></thead>
                <tbody>{Object.entries(adminData.baselines).map(([k,b])=><tr key={k}>
                  <td><strong>{k}</strong></td>
                  <td className={`num ${b.mean_cagr>=0?"pos":"neg"}`}>{signedPct(b.mean_cagr)}</td>
                  <td className="num">{b.mean_sharpe_rf_6_5pct??"—"}</td>
                  <td className="num neg">{pct(b.mean_max_drawdown)}</td>
                  <td className={`num ${b.mean_benchmark_excess>=0?"pos":"neg"}`}>{signedPct(b.mean_benchmark_excess)}</td>
                  <td className="num">{pct(b.goal_attainment_rate)}</td>
                </tr>)}</tbody>
              </table></div>:<p className="empty">Run python -m benchmarks.run_benchmarks to populate baselines.</p>}
            </section>
          </div>
        </>}
      </div>}

      {tab==="Audit"&&<section className="card">
        <div className="sectionhead"><h2>Independent Reconciliation Audit</h2></div>
        {audit?<><dl>
          <dt>Fills verified</dt><dd>{audit.fills_checked}</dd>
          <dt>Audit findings</dt><dd className={audit.findings.length?"neg":"pos"}>{audit.findings.length}</dd>
          <dt>Passive breach episodes</dt><dd>{audit.passive_episodes}</dd>
          <dt>Still open</dt><dd>{audit.open_passive_episodes}</dd>
        </dl>{audit.findings.map(v=><p className="error" key={v}>{v}</p>)}</>:<p className="empty">Checking the ledger…</p>}
      </section>}
      </>}
    </main>
  </div>;
}

function App(){
  const [s,set]=useState<Session|null>(()=>{
    try{
      const saved=localStorage.getItem("aegis.session")||sessionStorage.getItem("aegis.session");
      return saved?JSON.parse(saved):null;
    }catch{return null}
  });
  function clear(){localStorage.removeItem("aegis.session");sessionStorage.removeItem("aegis.session");set(null)}
  useEffect(()=>{
    const onStorage=(e:StorageEvent)=>{
      if(e.key==="aegis.session"){
        try{set(e.newValue?JSON.parse(e.newValue):null)}catch{set(null)}
      }
    };
    window.addEventListener("aegis-session-expired",clear);
    window.addEventListener("storage",onStorage);
    return()=>{window.removeEventListener("aegis-session-expired",clear);window.removeEventListener("storage",onStorage)};
  },[]);
  return s?<Workspace key={s.token} s={s} logout={()=>{api("logout",s.token,"POST").catch(()=>{});clear()}}/>:<Auth done={session=>{localStorage.setItem("aegis.session",JSON.stringify(session));set(session)}}/>;
}
createRoot(document.getElementById("root")!).render(<App/>);
