"""Self-contained Mini App shell; sensitive content is inserted only as text."""


def render(nonce):
    template = """<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'nonce-NONCE' https://telegram.org; style-src 'nonce-NONCE'; connect-src 'self'; base-uri 'none'; form-action 'none'"><script src="https://telegram.org/js/telegram-web-app.js"></script><title>Knowly</title><style nonce="NONCE">
:root{
  color-scheme: light;
  --bg: #f5f6fa;
  --surface: #ffffff;
  --surface-raised: #ffffff;
  --soft: #edf1f7;
  --soft-hover: #e2e7f0;
  --ink: #0f172a;
  --muted: #52617b;
  --subtle: #8a9bb5;
  --line: #e3e8f2;
  --accent: #315cfd;
  --accent-hover: #214ad6;
  --accent-text: #ffffff;
  --accent-soft: #eef2ff;
  --accent-border: #c7d5fd;
  --hero: #1e1b4b;
  --shadow: 0 10px 24px -4px rgba(15,23,42,0.06), 0 3px 8px -2px rgba(15,23,42,0.04);
  --shadow-sm: 0 2px 6px -1px rgba(15,23,42,0.05);
  --shadow-lg: 0 20px 35px -8px rgba(15,23,42,0.12);
  --badge-bg: #f43f5e;
  --badge-text: #ffffff;
  --success: #10b981;
  --success-bg: #ecfdf5;
  --success-text: #065f46;
  --warning-bg: #fffbeb;
  --warning-border: #fde68a;
  --warning-text: #92400e;
}
:root[data-theme=dark]{
  color-scheme: dark;
  --bg: #0b0f19;
  --surface: #131926;
  --surface-raised: #182030;
  --soft: #1d2538;
  --soft-hover: #26314a;
  --ink: #f8fafc;
  --muted: #94a3b8;
  --subtle: #64748b;
  --line: #222c42;
  --accent: #4c71fe;
  --accent-hover: #6384ff;
  --accent-text: #ffffff;
  --accent-soft: rgba(76,113,254,0.15);
  --accent-border: rgba(76,113,254,0.3);
  --hero: #1e1b4b;
  --shadow: 0 12px 28px -4px rgba(0,0,0,0.45);
  --shadow-sm: 0 2px 6px -1px rgba(0,0,0,0.3);
  --shadow-lg: 0 24px 40px -8px rgba(0,0,0,0.6);
  --badge-bg: #f43f5e;
  --badge-text: #ffffff;
  --success: #34d399;
  --success-bg: rgba(16,185,129,0.15);
  --success-text: #6ee7b7;
  --warning-bg: #2d2415;
  --warning-border: #78350f;
  --warning-text: #fde68a;
}
*{box-sizing:border-box}
html{min-width:0}
body{
  margin:0;
  color:var(--ink);
  background:var(--bg);
  font:14.5px/1.55 "SF Pro Text",-apple-system,BlinkMacSystemFont,"Inter","Segoe UI",Roboto,sans-serif;
  -webkit-font-smoothing:antialiased;
  -moz-osx-font-smoothing:grayscale;
  letter-spacing:-0.01em;
}
button,input,select,textarea{font:inherit}
button{
  min-height:44px;
  border:1px solid transparent;
  border-radius:12px;
  padding:10px 16px;
  background:var(--soft);
  color:var(--ink);
  font-weight:600;
  font-size:13.5px;
  letter-spacing:-0.01em;
  cursor:pointer;
  transition:all .15s cubic-bezier(0.16,1,0.3,1);
  display:inline-flex;
  align-items:center;
  justify-content:center;
  gap:6px;
}
button:hover{background:var(--soft-hover)}
button:active{transform:scale(.98)}
button:disabled{opacity:.5;cursor:not-allowed}
button:focus-visible,summary:focus-visible,input:focus-visible,textarea:focus-visible,select:focus-visible{
  outline:3px solid var(--accent);
  outline-offset:2px;
}
.app-shell{
  max-width:620px;
  margin:0 auto;
  padding:0 clamp(16px,4.5vw,26px) calc(90px + env(safe-area-inset-bottom));
  min-height:100dvh;
}
.topbar{
  display:flex;
  align-items:center;
  justify-content:space-between;
  gap:12px;
  padding:calc(14px + env(safe-area-inset-top)) 0 14px;
  border-bottom:1px solid var(--line);
  margin-bottom:16px;
}
.topbar button{
  min-width:40px;
  width:40px;
  height:40px;
  min-height:40px;
  padding:0;
  border:1px solid var(--line);
  border-radius:12px;
  background:var(--surface);
  color:var(--ink);
  font-size:17px;
  line-height:1;
  display:grid;
  place-items:center;
  box-shadow:var(--shadow-sm);
}
.topbar button:hover{background:var(--soft)}
.brand{display:flex;align-items:center;gap:10px}
.brand-mark{
  display:grid;
  place-items:center;
  width:32px;
  height:32px;
  border-radius:10px;
  background:var(--accent);
  color:#fff;
  font-size:17px;
  font-weight:800;
  letter-spacing:-1px;
}
.brand-name{
  font-size:19px;
  letter-spacing:-0.03em;
  font-weight:800;
  color:var(--ink);
  font-family:"SF Pro Display",-apple-system,BlinkMacSystemFont,"Inter",sans-serif;
}
.brand-live{
  display:inline-flex;
  align-items:center;
  gap:6px;
  font-size:11px;
  font-weight:650;
  color:var(--muted);
  background:var(--soft);
  padding:3px 9px;
  border-radius:20px;
  letter-spacing:-0.01em;
}
.brand-dot{width:6px;height:6px;border-radius:50%;background:var(--success)}
.intro{padding:2px 0 8px}
.eyebrow{display:none}
.intro h1{
  margin:0 0 4px;
  font-size:23px;
  letter-spacing:-0.035em;
  line-height:1.2;
  font-weight:800;
  font-family:"SF Pro Display",-apple-system,BlinkMacSystemFont,"Inter",sans-serif;
}
.intro p{margin:0;color:var(--muted);font-size:13.5px;line-height:1.45}

/* Sidebar Drawer */
.sidebar-backdrop{
  position:fixed;
  inset:0;
  background:rgba(15,23,42,0.5);
  backdrop-filter:blur(6px);
  -webkit-backdrop-filter:blur(6px);
  z-index:990;
  opacity:0;
  pointer-events:none;
  transition:opacity .25s ease;
}
.sidebar-backdrop.open{opacity:1;pointer-events:auto}
.sidebar{
  position:fixed;
  top:0;
  bottom:0;
  left:0;
  width:310px;
  max-width:85vw;
  background:var(--surface);
  z-index:1000;
  transform:translateX(-100%);
  transition:transform .28s cubic-bezier(0.16,1,0.3,1);
  box-shadow:var(--shadow-lg);
  display:flex;
  flex-direction:column;
  padding:calc(16px + env(safe-area-inset-top)) 16px calc(16px + env(safe-area-inset-bottom));
  overflow-y:auto;
}
.sidebar.open{transform:translateX(0)}
.sidebar-header{
  display:flex;
  align-items:center;
  justify-content:space-between;
  padding-bottom:14px;
  margin-bottom:10px;
  border-bottom:1px solid var(--line);
}
.sidebar-close{
  width:36px;
  height:36px;
  min-height:36px;
  border-radius:10px;
  border:1px solid var(--line);
  background:var(--soft);
  color:var(--muted);
  font-size:14px;
  display:grid;
  place-items:center;
  cursor:pointer;
}
.sidebar-close:hover{background:var(--soft-hover);color:var(--ink)}
.sidebar-section-title{
  font-size:10.5px;
  font-weight:750;
  text-transform:uppercase;
  letter-spacing:0.07em;
  color:var(--subtle);
  margin:16px 8px 6px;
}
.sidebar-link{
  width:100%;
  min-height:44px;
  border:0;
  border-radius:12px;
  background:transparent;
  color:var(--ink);
  font-size:14px;
  font-weight:600;
  display:flex;
  align-items:center;
  gap:12px;
  padding:9px 12px;
  cursor:pointer;
  text-align:left;
  transition:all .12s ease;
  position:relative;
}
.sidebar-link:hover{background:var(--soft)}
.sidebar-link[aria-pressed=true]{
  background:var(--accent-soft);
  color:var(--accent);
  font-weight:700;
}
.sidebar-icon{font-size:17px;width:22px;text-align:center;flex-shrink:0}

/* Bottom Navigation Bar (Option B) */
.bottom-nav{
  position:fixed;
  bottom:0;
  left:0;
  right:0;
  height:62px;
  padding:6px clamp(16px,5vw,32px) calc(6px + env(safe-area-inset-bottom));
  background:rgba(255,255,255,0.85);
  backdrop-filter:blur(18px);
  -webkit-backdrop-filter:blur(18px);
  border-top:1px solid var(--line);
  display:flex;
  justify-content:space-around;
  align-items:center;
  z-index:800;
  box-shadow:0 -4px 16px rgba(15,23,42,0.03);
}
:root[data-theme=dark] .bottom-nav{
  background:rgba(19,25,38,0.85);
}
.bottom-nav .nav-tab{
  position:relative;
  flex:1 1 0;
  max-width:130px;
  height:50px;
  min-height:50px;
  padding:4px 2px;
  border:0;
  border-radius:12px;
  background:transparent;
  color:var(--muted);
  font-size:11px;
  font-weight:600;
  text-align:center;
  line-height:1.2;
  display:flex;
  flex-direction:column;
  align-items:center;
  justify-content:center;
  cursor:pointer;
  user-select:none;
  transition:all .15s ease;
}
.bottom-nav .nav-tab .nav-tab-icon{display:block;font-size:18px;line-height:19px;margin-bottom:2px}
.bottom-nav .nav-tab:hover{background:var(--soft)}
.bottom-nav .nav-tab[aria-pressed=true]{
  background:var(--accent-soft);
  color:var(--accent);
  font-weight:750;
}
.badge{
  position:absolute;
  top:3px;
  right:calc(50% - 18px);
  min-width:17px;
  height:17px;
  padding:0 4px;
  border-radius:9px;
  background:var(--badge-bg);
  color:var(--badge-text);
  font-size:10px;
  font-weight:800;
  line-height:17px;
  text-align:center;
  pointer-events:none;
  box-shadow:0 1px 3px rgba(244,63,94,0.4);
}
.sidebar-link .badge{right:12px;top:calc(50% - 8px)}

#status{
  min-height:22px;
  padding:8px 4px 6px;
  color:var(--muted);
  font-size:13px;
  font-weight:550;
}
#status:empty{display:none}
main{min-width:0}

/* Elevated, Spacious Cards */
.card{
  padding:20px 22px;
  margin:16px 0;
  border:1px solid var(--line);
  border-radius:20px;
  background:var(--surface);
  box-shadow:var(--shadow);
  overflow-wrap:anywhere;
  transition:all .15s ease;
}
.card .card{
  background:var(--bg);
  box-shadow:none;
  padding:14px 16px;
  margin:10px 0;
  border-radius:14px;
}
.card h2{
  font-size:18px;
  line-height:1.35;
  letter-spacing:-0.025em;
  margin:0 0 10px;
  font-weight:750;
  font-family:"SF Pro Display",-apple-system,BlinkMacSystemFont,"Inter",sans-serif;
}
.card h3,.card h4{
  font-size:15px;
  margin:12px 0 6px;
  letter-spacing:-0.015em;
  font-weight:650;
}

/* Feed Tag Row & Subject Badges */
.card-tag-row{
  display:flex;
  align-items:center;
  gap:8px;
  margin-bottom:12px;
  flex-wrap:wrap;
}
.subject-tag{
  font-size:11px;
  font-weight:750;
  text-transform:uppercase;
  letter-spacing:0.06em;
  padding:4px 10px;
  border-radius:8px;
  background:var(--soft);
  color:var(--ink);
  border:1px solid var(--line);
  line-height:1.2;
}
.subject-tag.physics{
  background:#eff6ff;
  color:#1e40af;
  border-color:#bfdbfe;
}
.subject-tag.math{
  background:#ecfdf5;
  color:#065f46;
  border-color:#a7f3d0;
}
:root[data-theme=dark] .subject-tag.physics{
  background:rgba(30,64,175,0.25);
  color:#93c5fd;
  border-color:rgba(147,197,253,0.3);
}
:root[data-theme=dark] .subject-tag.math{
  background:rgba(6,95,70,0.25);
  color:#6ee7b7;
  border-color:rgba(110,231,183,0.3);
}
.duration-tag{
  font-size:11.5px;
  font-weight:650;
  padding:4px 9px;
  border-radius:8px;
  background:var(--soft);
  color:var(--muted);
  display:inline-flex;
  align-items:center;
  gap:4px;
}
.status-tag{
  font-size:11px;
  font-weight:700;
  padding:4px 10px;
  border-radius:8px;
  margin-left:auto;
  letter-spacing:0.02em;
}
.status-tag.active{background:var(--accent-soft);color:var(--accent)}
.status-tag.done{background:var(--success-bg);color:var(--success-text)}

/* Clean, Spacious Metadata Rows */
.task-meta-row{
  display:flex;
  flex-wrap:wrap;
  align-items:center;
  gap:10px;
  margin:10px 0 14px;
  color:var(--muted);
  font-size:13px;
}
.task-deadline-badge{
  display:inline-flex;
  align-items:center;
  gap:5px;
  font-weight:600;
  color:var(--ink);
}

/* Feed Proposal Card */
.feed-proposal-card{
  background:var(--surface);
  border:2px solid var(--accent);
  border-radius:20px;
  padding:20px 22px;
  margin:14px 0 20px;
  box-shadow:0 8px 24px -4px rgba(49,92,253,0.14);
}
.feed-proposal-card h2{
  font-size:17.5px;
  margin:0 0 6px;
  color:var(--ink);
  font-weight:800;
}
.feed-proposal-desc{
  font-size:13.5px;
  margin:6px 0 14px;
  color:var(--muted);
  line-height:1.45;
}
.feed-tag.tag-proposal{
  background:var(--accent);
  color:var(--accent-text);
  font-size:11px;
  font-weight:750;
  padding:4px 10px;
  border-radius:8px;
  letter-spacing:0.04em;
}

.proposal-alert-card{
  background:var(--accent-soft);
  border:1px solid var(--accent-border);
  border-radius:16px;
  padding:16px 18px;
  margin:10px 0 16px;
  display:flex;
  align-items:center;
  justify-content:space-between;
  gap:12px;
}
.proposal-alert-card h2{font-size:15px;margin:0 0 3px;color:var(--accent);font-weight:750}
.proposal-alert-card .meta{font-size:12.5px;margin:0;color:var(--ink);opacity:.85}
.proposal-alert-card button{
  flex-shrink:0;
  min-height:38px;
  padding:8px 14px;
  font-size:13px;
  background:var(--accent);
  color:var(--accent-text);
  border-radius:10px;
  font-weight:650;
}
.issues-alert{
  color:var(--warning-text);
  background:var(--warning-bg);
  border:1px solid var(--warning-border);
  border-radius:10px;
  padding:8px 12px;
  font-size:12.5px;
  font-weight:600;
  margin:10px 0;
}
.meta{color:var(--muted);font-size:13.5px;line-height:1.5;margin:8px 0}
.muted,small{color:var(--muted)}
.actions{display:flex;flex-wrap:wrap;gap:10px;margin-top:16px}
.primary{
  background:var(--accent);
  color:var(--accent-text);
  box-shadow:0 3px 10px rgba(49,92,253,0.25);
}
.primary:hover{background:var(--accent-hover)}
.edit{
  margin:12px 0;
  border:1px dashed var(--line);
  border-radius:14px;
  background:var(--soft);
  padding:12px 16px;
}
.edit summary{color:var(--accent);font-weight:700;font-size:13.5px;cursor:pointer}
.form label{display:block;color:var(--ink);font-size:13.5px;font-weight:650;margin:16px 0 0}
.form input,.form textarea,.form select{
  display:block;
  width:100%;
  min-width:0;
  min-height:46px;
  margin-top:6px;
  padding:10px 14px;
  border:1px solid var(--line);
  border-radius:12px;
  background:var(--bg);
  color:var(--ink);
  font-size:14.5px;
  font-weight:400;
  transition:all .15s ease;
}
.form input:focus,.form textarea:focus,.form select:focus{
  border-color:var(--accent);
  box-shadow:0 0 0 3px var(--accent-soft);
  outline:none;
}
.form input[type=checkbox]{
  display:inline-block;
  vertical-align:middle;
  width:18px;
  min-height:18px;
  margin:0 8px 0 0;
  accent-color:var(--accent);
}
.form input[type=file]{padding:10px;font-size:13px}
.form input[type=file]::file-selector-button{
  border:0;
  border-radius:8px;
  margin-right:10px;
  padding:7px 12px;
  background:var(--accent-soft);
  color:var(--accent);
  font-weight:700;
}
.form>button{margin-top:16px}
.message-text,.message-context,.document-page{white-space:pre-wrap}
.message-context{
  opacity:.85;
  font-size:13px;
  border-left:3px solid var(--accent);
  padding-left:10px;
  margin:8px 0;
}
.document-page table{border-collapse:collapse;display:block;overflow:auto}
.document-page td{border:1px solid var(--line);padding:8px}
.welcome{
  padding:22px;
  border-radius:20px;
  background:var(--surface);
  border:1px solid var(--line);
  color:var(--ink);
}
.welcome h2,.welcome .meta{color:var(--ink)}
.welcome h2{font-size:17px;margin:0 0 6px;font-weight:750}
.welcome .meta{color:var(--muted);font-size:13.5px}
.welcome-steps{margin:12px 0 0;padding:0;list-style:none;counter-reset:step}
.welcome-steps li{
  display:flex;
  gap:12px;
  margin:10px 0;
  color:var(--ink);
  font-size:13.5px;
  align-items:center;
}
.welcome-steps li:before{
  counter-increment:step;
  content:counter(step);
  display:grid;
  place-items:center;
  flex:0 0 24px;
  height:24px;
  border-radius:8px;
  background:var(--accent-soft);
  color:var(--accent);
  font-size:11.5px;
  font-weight:750;
}
.welcome .primary{background:var(--accent);color:#fff}
.form .primary{width:100%}
@media(min-width:600px){
  .form .primary{width:auto;min-width:180px}
}
</style></head><body>
<div id="sidebar-backdrop" class="sidebar-backdrop" aria-hidden="true"></div>
<aside id="sidebar" class="sidebar" aria-label="Меню навигации" aria-hidden="true">
  <div class="sidebar-header">
    <div class="brand">
      <span class="brand-mark" aria-hidden="true">k</span>
      <span class="brand-name">knowly</span>
    </div>
    <button id="sidebar-close" type="button" class="sidebar-close" aria-label="Закрыть меню">✕</button>
  </div>
  <div class="sidebar-nav">
    <div class="sidebar-section-title">Главное</div>
    <button data-view="tasks" class="sidebar-link" aria-pressed="true"><span class="sidebar-icon">🏠</span>Лента на сегодня</button>
    <button data-view="proposals" class="sidebar-link" aria-pressed="false"><span class="sidebar-icon">⚡</span>Предложения<span id="sidebar-prop-badge" class="badge" hidden></span></button>
    <button data-view="plan" class="sidebar-link" aria-pressed="false"><span class="sidebar-icon">◷</span>Учебный план</button>
    <div class="sidebar-section-title">Инструменты</div>
    <button data-view="documents" class="sidebar-link" aria-pressed="false"><span class="sidebar-icon">▤</span>Материалы</button>
    <button data-view="messages" class="sidebar-link" aria-pressed="false"><span class="sidebar-icon">💬</span>Сообщения канала</button>
    <button data-view="chats" class="sidebar-link" aria-pressed="false"><span class="sidebar-icon">🛡</span>Права чатов</button>
    <button data-view="schedule" class="sidebar-link" aria-pressed="false"><span class="sidebar-icon">⏰</span>Учебное время</button>
    <button data-view="cards" class="sidebar-link" aria-pressed="false"><span class="sidebar-icon">🗂</span>Повторение</button>
    <button data-view="events" class="sidebar-link" aria-pressed="false"><span class="sidebar-icon">📅</span>Календарь</button>
    <button data-view="drafts" class="sidebar-link" aria-pressed="false"><span class="sidebar-icon">📝</span>Черновики</button>
    <div class="sidebar-section-title">Система</div>
    <button data-view="onboarding" class="sidebar-link" aria-pressed="false"><span class="sidebar-icon">🚀</span>Подключение бота</button>
    <button data-view="settings" class="sidebar-link" aria-pressed="false"><span class="sidebar-icon">⚙️</span>Настройки</button>
  </div>
</aside>
<div class="app-shell">
  <header class="topbar">
    <button id="sidebar-open" type="button" aria-label="Меню" title="Меню">☰</button>
    <div class="brand"><span class="brand-mark" aria-hidden="true">k</span><span class="brand-name">knowly</span><span class="brand-live"><span class="brand-dot"></span>онлайн</span></div>
    <button id="reload" type="button" aria-label="Обновить данные" title="Обновить данные">↻</button>
  </header>
  <div class="intro"><div class="eyebrow"></div><h1>Задачи</h1><p>Текущие задания и учебный список</p></div>
  <details id="more-nav" style="display:none"><summary></summary><div class="more-links"></div></details>
  <div id="status" role="status">Загружаем…</div>
  <main id="content"></main>
</div>
<nav class="bottom-nav" aria-label="Быстрая навигация">
  <button data-view="tasks" class="nav-tab" aria-pressed="true"><span class="nav-tab-icon" aria-hidden="true">🏠</span><span class="nav-tab-label">Лента</span></button>
  <button data-view="proposals" class="nav-tab" aria-pressed="false"><span class="nav-tab-icon" aria-hidden="true">⚡</span><span class="nav-tab-label">Предложения</span><span id="prop-badge" class="badge" hidden></span></button>
  <button data-view="plan" class="nav-tab" aria-pressed="false"><span class="nav-tab-icon" aria-hidden="true">◷</span><span class="nav-tab-label">План</span></button>
</nav>
<script nonce="NONCE">
const tg=window.Telegram?.WebApp, content=document.querySelector('#content'),status=document.querySelector('#status');let state=null,view='tasks',page=0,documentPage=0,busy=false,navVersion=0,navigationEpoch=0,studyTimer=null,documentQuestionEpoch=0,selectedProposalId=null;const extractRequests=new Map(),studyRequests=new Map(),studyTimerCaptures=new Map(),packRequests=new Map(),drillRequests=new Map();
function id(){const b=new Uint8Array(16);crypto.getRandomValues(b);return Array.from(b,x=>x.toString(16).padStart(2,'0')).join('')}
let pendingTaskCreate=null;
async function createTaskWithRetry(fields,revision){
  const signature=JSON.stringify(fields);
  if(pendingTaskCreate&&pendingTaskCreate.signature!==signature)throw new Error('Предыдущий запрос мог сохраниться. Проверьте список задач и верните прежние данные или обновите приложение.');
  if(!pendingTaskCreate)pendingTaskCreate={signature,body:{...fields,request_id:id(),expected_revision:revision}};
  let result;try{result=await call('/task/create',pendingTaskCreate.body)}catch(e){if(e.httpStatus>=400&&e.httpStatus<500){pendingTaskCreate=null;if(e.httpStatus===409)e.message='Проверьте список задач и обновите данные перед повтором.'}throw e}
  pendingTaskCreate=null;return result;
}
async function call(path,extra={}){const r=await fetch(location.pathname+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({init_data:tg.initData,...extra}),cache:'no-store'});if(!r.ok){let e;try{e=await r.json()}catch{}const code=e?.detail?.code;const errors={INVALID_LOCAL_TASK_TIME:'Это местное время неоднозначно или не существует из-за перевода часов. Выберите другое время.',CALENDAR_STALE:'Календарь требует обновления. Синхронизируйте его или временно исключите из плана.',CALENDAR_OUTSIDE_WINDOW:'Период расчёта выходит за пределы данных календаря. Выберите меньший период или обновите календарь.',CALENDAR_WINDOW_INVALID:'Не удалось проверить период календаря. Обновите его настройки.',PLAN_SOURCE_UNAVAILABLE:'План содержит задачу с недоступным источником. Проверьте доступ к источникам и обновите план.',YOUTUBE_METADATA_DISABLED:'Сведения YouTube пока не включены на сервере.',YOUTUBE_NOT_CONFIGURED:'YouTube Data API пока не настроен.',YOUTUBE_CONSENT_REQUIRED:'Разрешите сведения YouTube в настройках.',YOUTUBE_VIDEO_UNAVAILABLE:'Видео недоступно или не является публичным.',YOUTUBE_RATE_LIMITED:'YouTube временно ограничил запросы. Попробуйте позже.',YOUTUBE_API_UNAVAILABLE:'YouTube временно недоступен. Попробуйте позже.',YOUTUBE_INVALID_RESPONSE:'Не удалось проверить ответ YouTube.',CLOUD_CONSENT_REQUIRED:'Разрешите нужный вид обработки Groq в настройках и повторите запрос.',CLOUD_PROFILE_REQUIRED:'Для облачного ИИ нужен настроенный взрослый профиль и страна.',DOCUMENT_PERMISSION_REQUIRED:'Доступ ИИ к этому материалу отключён или источник недоступен.',OFFLINE_MODE:'Облачные подключения недоступны в локальном режиме.',MICROSOFT_NOT_CONFIGURED:'Подключение Microsoft ещё не настроено администратором Knowly.',GRAPH_CURSOR_EXPIRED:'Срок синхронизации истёк. Начните вход заново и выберите полную сверку.'};const error=new Error(errors[code]||(r.status===409?'Данные изменились или план недоступен. Обновите экран.':r.status===403?'Доступ отключён. Проверьте привязку и разрешения.':r.status===422?'Проверьте введённые данные и сроки.':'Не удалось выполнить действие. Попробуйте ещё раз.'));error.httpStatus=r.status;throw error}return r.json()}
function element(tag,text,cls){const e=document.createElement(tag);e.textContent=text;if(cls)e.className=cls;return e}
function button(text,handler,cls){const b=element('button',text,cls);b.onclick=handler;return b}
async function action(work){if(busy)return;busy=true;const previous=status.textContent,epoch=navigationEpoch;status.textContent='Выполняем…';content.setAttribute('aria-busy','true');try{await work()}catch(e){if(epoch===navigationEpoch)status.textContent=e.message}finally{if(epoch===navigationEpoch&&status.textContent==='Выполняем…')status.textContent=previous;content.setAttribute('aria-busy','false');busy=false}}
function base(title){let c=element('section','','card');c.append(element('h2',title));content.append(c);return c}
function archiveCard(item,card){card.append(button('Убрать из повторения',()=>action(async()=>{if(!confirm('Убрать эту карточку из повторения?'))return;await call('/card/archive',{card_id:item.id,expected_version:item.version});await refresh();status.textContent='Карточка убрана из повторения.'})))}
function updateProposalBadge(){const badges=[document.querySelector('#prop-badge'),document.querySelector('#sidebar-prop-badge')].filter(Boolean);const count=state?.pending_proposals_count||0;for(const badge of badges){if(count>0){badge.textContent=count>99?'99+':String(count);badge.hidden=false;badge.style.display='block'}else{badge.textContent='';badge.hidden=true;badge.style.display='none'}}}
async function refresh(){state=await call('/data',{page});updateProposalBadge();await show()}
async function showSchedule(ticket){
  status.textContent='Загружаем учебное время…';
  const result=await call('/schedule');if(ticket!==navVersion)return;const current=result.schedule;
  status.textContent='Выберите доступное время для учёбы';
  const c=base('Учебное время'), form=element('div','','form');
  c.append(element('div','Окна задаются по местному времени. Существующие занятые периоды и исключения сохранятся с теми же местными часами; сроки задач не изменятся.','meta'));
  const zoneLabel=element('label','Часовой пояс (например, Asia/Qyzylorda)'), zone=document.createElement('input');
  zone.value=current?.timezone||state.timezone||'Asia/Qyzylorda';zone.maxLength=100;zoneLabel.append(zone);form.append(zoneLabel);
  const rows=element('div');form.append(rows);
  const days=['Понедельник','Вторник','Среда','Четверг','Пятница','Суббота','Воскресенье'];
  function addRow(slot){
    const row=element('div','','card'), dayLabel=element('label','День'), day=document.createElement('select');
    for(const [i,label] of days.entries()){let option=element('option',label);option.value=String(i);day.append(option)}
    day.value=String(slot.weekday);dayLabel.append(day);row.append(dayLabel);
    function timeField(label,value){const box=element('label',label),input=document.createElement('input');input.type='time';input.required=true;input.value=value.slice(0,5);box.append(input);row.append(box);return input}
    const start=timeField('Начало',slot.start),end=timeField('Конец',slot.end);
    row.append(button('Удалить окно',()=>row.remove()));rows.append(row);
    row.getValues=()=>({weekday:Number(day.value),start:start.value,end:end.value});
  }
  for(const slot of current?.available_windows||[])addRow(slot);
  const presets=element('div','','actions');
  presets.append(
    button('По будням 16:00–18:00',()=>{rows.replaceChildren();for(let d=0;d<5;d++)addRow({weekday:d,start:'16:00',end:'18:00'});status.textContent='Заполнены окна по будням 16:00–18:00. Нажмите «Сохранить».'}),
    button('Ежедневно 18:00–20:00',()=>{rows.replaceChildren();for(let d=0;d<7;d++)addRow({weekday:d,start:'18:00',end:'20:00'});status.textContent='Заполнены ежедневные окна 18:00–20:00. Нажмите «Сохранить».'}),
    button('Очистить окна',()=>{rows.replaceChildren();status.textContent='Все окна очищены.'})
  );
  form.append(presets);
  form.append(button('Добавить окно',()=>addRow({weekday:0,start:'16:00',end:'17:00'})));
  form.append(button('Сохранить',()=>action(async()=>{
    const slots=Array.from(rows.children,row=>row.getValues());
    if(!zone.value.trim()||slots.some(s=>!s.start||!s.end||s.end<=s.start)){status.textContent='Укажите часовой пояс и корректное время начала и окончания каждого окна.';return}
    if(!confirm('Сохранить учебное время и часовой пояс? Это заменит все доступные учебные окна.'))return;
    await call('/schedule/save',{expected_revision:result.revision,schedule:{timezone:zone.value.trim(),available_windows:slots}});
    await refresh();status.textContent='Учебное время сохранено.';
  }),'primary'));c.append(form);
}
function redactPastedContacts(text){
  let emails=0,phones=0;
  let value=text.replace(/[A-Z0-9._%+-]{1,64}@[A-Z0-9.-]{1,253}\\.[A-Z]{2,63}/gi,()=>{emails++;return '[адрес скрыт]'});
  value=value.replace(/(^|[^\\w+])([+]?\\d[\\d ()-]{8,26}\\d)(?!\\d)/g,(whole,prefix,candidate)=>{
    const digits=candidate.replace(/\\D/g,'');
    if(digits.length<10||digits.length>15||/^\\d{4}-\\d{1,2}-\\d{1,2}(?:\\s|$)/.test(candidate)||/^\\d{1,2}-\\d{1,2}-\\d{2,4}(?:\\s|$)/.test(candidate))return whole;
    phones++;return prefix+'[номер скрыт]';
  });
  return {text:value,emails,phones};
}
function youtubeMetadataCard(ticket){
  const card=base('Видео YouTube'),form=element('div','','form'),label=element('label','Ссылка на видео'),input=document.createElement('input'),output=element('div','','document-answer');
  input.type='url';input.maxLength=1000;input.placeholder='https://www.youtube.com/watch?v=…';label.append(input);
  form.append(element('div','По запросу Google получит идентификатор видео и сетевые данные сервера. Нужно разрешение в настройках. Содержимое видео и субтитры не загружаются и ИИ не вызывается.','meta'),label);
  input.oninput=()=>output.replaceChildren();
  form.append(button('Получить сведения',()=>action(async()=>{
    const url=input.value.trim();if(!url){status.textContent='Вставьте ссылку на видео.';return}
    if(!confirm('Отправить идентификатор этого видео в YouTube Data API?'))return;
    const epoch=documentQuestionEpoch;output.replaceChildren();status.textContent='Получаем сведения о видео…';
    const result=await call('/youtube-metadata',{url,confirms_request:true});
    if(ticket!==navVersion||epoch!==documentQuestionEpoch||document.hidden||input.value.trim()!==url)return;
    output.append(element('h3',result.title),element('div','Канал: '+result.channel),element('div','Опубликовано: '+new Date(result.published_at).toLocaleDateString('ru-RU')));
    if(result.duration_iso8601)output.append(element('div','Длительность: '+youtubeDuration(result.duration_iso8601)));
    output.append(element('div',result.caption_available===true?'YouTube сообщает о наличии субтитров; их содержание недоступно Knowly.':result.caption_available===false?'YouTube не сообщает о наличии субтитров.':'Сведения о субтитрах отсутствуют.','meta'));
    if(/^[A-Za-z0-9_-]{11}$/.test(result.video_id)){const link=element('a','Открыть на YouTube');link.href='https://www.youtube.com/watch?v='+result.video_id;link.target='_blank';link.rel='noopener noreferrer';output.append(link)}
    status.textContent='Сведения о видео получены.';
  }),'primary'),output);card.append(form);
}
function youtubeDuration(value){
  const match=/^P(?:(\\d+)D)?(?:T(?:(\\d+)H)?(?:(\\d+)M)?(?:(\\d+)S)?)?$/.exec(value);
  if(!match)return value;
  return [match[1]&&match[1]+' д',match[2]&&match[2]+' ч',match[3]&&match[3]+' мин',match[4]&&match[4]+' с'].filter(Boolean).join(' ')||'0 с';
}
function redactPastedLinks(text){
  let links=0;const value=text.replace(/https?:\\/\\/[^\\s<>"']+/gi,match=>{
    const suffix=match.match(/[.,!?;:)\\]]+$/)?.[0]||'';links++;return '[ссылка скрыта]'+suffix;
  });return {text:value,links};
}
async function showDocuments(ticket){
  status.textContent='Загружаем материалы…';
  const result=await call('/documents',{page:documentPage});if(ticket!==navVersion)return;
  status.textContent=result.items.length?'Ваши материалы':'Материалов пока нет.';
  const upload=base('Добавить материал'),form=element('div','','form'),picker=document.createElement('input');
  picker.type='file';picker.accept='.txt,.pdf,.docx,.pptx,.xlsx,.png,.jpg,.jpeg,.vtt,.srt';form.append(picker);
  form.append(element('div','До 10 МиБ. ИИ сможет использовать материал только при наличии разрешения на обработку; доступ к отдельному материалу можно отключить ниже.','meta'));
  const captionRightsLabel=element('label',''),captionRights=document.createElement('input');captionRights.type='checkbox';captionRightsLabel.hidden=true;captionRightsLabel.append(captionRights,document.createTextNode(' У меня есть право загрузить и передать эти субтитры на обработку'));form.append(captionRightsLabel);
  picker.onchange=()=>{captionRights.checked=false;captionRightsLabel.hidden=!/\.(vtt|srt)$/i.test(picker.files[0]?.name||'')};
  form.append(button('Загрузить',()=>action(async()=>{
    if(!picker.files.length){status.textContent='Выберите файл.';return}const file=picker.files[0];
    if(file.size>10*1024*1024){status.textContent='Размер файла больше 10 МиБ.';return}
    const isCaptions=/\.(vtt|srt)$/i.test(file.name);if(isCaptions&&file.size>1024*1024){status.textContent='Файл субтитров должен быть не больше 1 МиБ.';return}if(isCaptions&&!captionRights.checked){status.textContent='Подтвердите право на обработку субтитров.';return}
    const data=new FormData();data.append('init_data',tg.initData);data.append('file',file);status.textContent='Загружаем и обрабатываем материал…';
    if(isCaptions)data.append('confirmed_caption_rights','true');
    const response=await fetch(location.pathname+'/document/upload',{method:'POST',body:data,cache:'no-store'});
    if(!response.ok){status.textContent='Не удалось обработать файл. Проверьте формат и обновите список перед повторной отправкой.';return}
    const uploaded=await response.json();documentPage=0;await show();status.textContent=uploaded.coverage==='complete'?'Материал загружен.':'Материал загружен, но полнота чтения не гарантирована.';
  }),'primary'));upload.append(form);
  const paste=base('Найти задания в тексте'),pasteForm=element('div','','form'),input=document.createElement('textarea');
  input.rows=6;input.maxLength=20000;input.placeholder='Вставьте текст, который вы можете передать на обработку';
  const inputLabel=element('label','Текст');inputLabel.append(input);pasteForm.append(inputLabel);
  const cleanup=element('div','','actions');
  cleanup.append(button('Скрыть контакты',()=>{const result=redactPastedContacts(input.value);input.value=result.text;status.textContent='Скрыто адресов: '+result.emails+', возможных номеров: '+result.phones+'. Проверьте текст перед отправкой.'}));
  cleanup.append(button('Скрыть ссылки',()=>{const result=redactPastedLinks(input.value);input.value=result.text;status.textContent='Скрыто ссылок: '+result.links+'. Проверьте текст перед отправкой.'}));pasteForm.append(cleanup);
  pasteForm.append(element('div','Кнопки меняют текст только в этом поле. Они находят не все личные данные: имена и другие сведения могут остаться. Проверьте результат и при необходимости исправьте вручную.','meta'));
  const rightsLabel=element('label',''),rights=document.createElement('input');rights.type='checkbox';rightsLabel.append(rights,document.createTextNode(' У меня есть право передать этот текст на обработку'));pasteForm.append(rightsLabel);
  pasteForm.append(element('div','Текст сохранится в ваших материалах и может участвовать в поиске по ним, пока доступ ИИ разрешён. При действующем разрешении облачный ИИ получит его для поиска заданий. Для переписок учитывайте права участников и условия сервиса. Найденные задания нужно проверить.','meta'));
  async function savePastedText(extract){
    const value=input.value;if(!value.trim()){status.textContent='Вставьте текст.';return}if(value.length>20000){status.textContent='Текст слишком длинный: не более 20 000 символов.';return}if(!rights.checked){status.textContent='Подтвердите право на передачу текста.';return}
    const question=extract?'Сохранить текст в материалах и передать его настроенному ИИ для поиска заданий? При облачной обработке текст получит провайдер.':'Сохранить текст в материалах без немедленного вызова ИИ? В дальнейшем материал может использоваться при разрешённом поиске.';
    if(!confirm(question))return;
    const data=new FormData();data.append('init_data',tg.initData);data.append('file',new File([value],'selected-text.txt',{type:'text/plain'}));data.append('index_document','false');status.textContent='Сохраняем текст…';
    let response;try{response=await fetch(location.pathname+'/document/upload',{method:'POST',body:data,cache:'no-store'})}catch{status.textContent='Не удалось подтвердить сохранение. Проверьте материалы перед повторной отправкой.';return}
    if(!response.ok){status.textContent='Не удалось сохранить текст. Проверьте материалы перед повторной отправкой.';return}
    let uploaded;try{uploaded=await response.json()}catch{status.textContent='Не удалось подтвердить сохранение. Проверьте материалы перед повторной отправкой.';return}if(!uploaded.id){status.textContent='Не удалось подтвердить сохранение. Проверьте материалы перед повторной отправкой.';return}input.value='';rights.checked=false;
    if(!extract){documentPage=0;await show();status.textContent='Текст сохранён в материалах. ИИ для этого действия не вызывался.';return}
    const request=id();extractRequests.set(uploaded.id,request);status.textContent='Ищем задания…';
    let extracted;try{extracted=await call('/document/extract',{document_id:uploaded.id,request_id:request})}catch{documentPage=0;await show();status.textContent='Текст сохранён в материалах, но обработка не завершена. Проверьте разрешение на ИИ и попробуйте из раздела «Материалы».';return}
    extractRequests.delete(uploaded.id);if(extracted.proposal_id){view='proposals';navigationEpoch++;await show();status.textContent='Проверьте найденные задания перед подтверждением.';return}
    const messages={scanned:'Доступный текст просмотрен. Это не гарантия, что ИИ нашёл все задания.',completed:'Часть текста просмотрена. Новых заданий нет; можно продолжить.',split:'Текст разделён на меньшие части. Продолжите обработку в материалах.',unresolved:'Не удалось надёжно разобрать часть текста.',busy:'Материал уже обрабатывается.',needs_review:'Сначала проверьте предыдущее предложение.'};documentPage=0;await show();status.textContent='Текст сохранён. '+(messages[extracted.status]||'Проверьте состояние материала.');
  }
  const pasteActions=element('div','','actions');pasteActions.append(button('Сохранить без ИИ',()=>action(()=>savePastedText(false))),button('Передать агенту',()=>action(()=>savePastedText(true)),'primary'));pasteForm.append(pasteActions);paste.append(pasteForm);
  const sourceInbox=base('Сообщения подключённого источника');sourceInbox.append(element('div','Можно вручную открыть недавнее сообщение, проверить его и отдельно задать вопрос. Сообщения разрешённого источника также могут автоматически обрабатываться для поиска заданий при действующих настройках и разрешениях. Выбор здесь не отключает фоновую обработку. Личные чаты через QR здесь не подключены.','meta'),button('Посмотреть сообщения',()=>action(showSourceMessages)));
  for(const item of result.items){
    const c=base(item.name),row=element('div','','actions'),allowed=item.ai_allowed===1;
    c.append(element('div',(item.kind||'Файл')+' · '+(allowed?'ИИ может использовать материал при наличии отдельного разрешения':'Использование ИИ запрещено'),'meta'));
    const ask=element('details','','edit'),askForm=element('div','','form'),question=document.createElement('textarea'),answerBox=element('div','','document-answer');
    ask.append(element('summary','Спросить по материалу'));question.rows=3;question.maxLength=2000;question.placeholder='Что нужно узнать из этого материала?';
    const questionLabel=element('label','Ваш вопрос');questionLabel.append(question);askForm.append(questionLabel);
    askForm.append(element('div','Можно найти до четырёх фрагментов по словам без вызова ИИ либо отдельно запросить ответ агента. При облачном ответе провайдер получит ваш вопрос и фрагменты материала. Поиск требует разрешения на использование этого материала.','meta'));
    askForm.append(button('Найти фрагменты без ИИ',()=>action(async()=>{
      const value=question.value.trim();if(!value){status.textContent='Напишите слова для поиска.';return}const epoch=documentQuestionEpoch;answerBox.replaceChildren();status.textContent='Ищем фрагменты…';
      const response=await call('/document/excerpts',{document_id:item.id,question:value});if(ticket!==navVersion||epoch!==documentQuestionEpoch||!ask.isConnected||!ask.open||document.hidden)return;
      if(!response.excerpts.length)answerBox.append(element('p','Совпадений по словам не найдено. Попробуйте другие формулировки.'));
      for(const excerpt of response.excerpts)answerBox.append(element('blockquote',excerpt.text));
      answerBox.append(element('div',(response.more_matches?'Показана только часть совпадений. ':'')+(response.coverage!=='complete'?'Полнота чтения материала не подтверждена. ':'')+'Поиск приблизительный: фрагмент может не содержать ответа. ИИ не вызывался.','meta'));status.textContent='Фрагменты материала';
    })));
    askForm.append(button('Получить ответ',()=>action(async()=>{
      const value=question.value.trim();if(!value){status.textContent='Напишите вопрос.';return}if(!confirm('Передать вопрос и выбранные фрагменты материала настроенному ИИ?'))return;
      const epoch=documentQuestionEpoch;answerBox.replaceChildren();status.textContent='Ищем ответ в материале…';
      const response=await call('/document/ask',{document_id:item.id,question:value});if(ticket!==navVersion||epoch!==documentQuestionEpoch||!ask.isConnected||!ask.open||document.hidden)return;
      if(response.status==='insufficient_evidence')answerBox.append(element('p','В выбранных фрагментах не нашлось достаточных сведений. Попробуйте уточнить вопрос.'));
      for(const finding of response.findings){answerBox.append(element('p',finding.statement),element('blockquote','«'+finding.quote+'»'));if(finding.comparison_warnings?.length)answerBox.append(element('div','Проверьте: числа, их порядок или отрицание в ответе и цитате отличаются. Это приблизительная подсказка.','meta'))}
      answerBox.append(element('div',(response.selection_incomplete?'Просмотрена только часть текста. ':'')+(response.coverage!=='complete'?'Полнота чтения документа не подтверждена. ':'')+(!response.lexical_match?'По словам вопроса совпадений не найдено; показаны начальные фрагменты. ':'')+'Цитаты найдены в тексте, но смысл ответа автоматически не проверен.','meta'));status.textContent='Ответ по материалу';
    }),'primary'));askForm.append(answerBox);ask.append(askForm);ask.addEventListener('toggle',()=>{if(!ask.open){documentQuestionEpoch++;answerBox.replaceChildren()}});c.append(ask);
    row.append(button('Открыть',()=>action(async()=>showDocument(item.id)),'primary'));
    row.append(button('Найти задания',()=>action(async()=>{
      if(!confirm('Обработать следующую часть файла настроенным ИИ? Облачный провайдер получит текст при действующем разрешении. Результат потребуется проверить.'))return;
      let request=extractRequests.get(item.id);if(!request){request=id();extractRequests.set(item.id,request)}status.textContent='Ищем задания в следующей части файла…';
      const result=await call('/document/extract',{document_id:item.id,request_id:request});extractRequests.delete(item.id);
      if(result.proposal_id){view='proposals';navigationEpoch++;await show();status.textContent='Проверьте найденные задания; для продолжения чтения вернитесь к материалу.';return}
      const messages={scanned:'Доступный текст просмотрен. Это не гарантия, что ИИ нашёл все задания.',completed:'Часть текста просмотрена. Новых заданий нет; можно продолжить.',split:'Часть текста разделена на меньшие фрагменты; нажмите ещё раз.',unresolved:'Этот фрагмент не удалось надёжно разобрать.',busy:'Файл уже обрабатывается. Попробуйте позже.',needs_review:'Сначала проверьте предыдущее предложение.'};
      const progress=result.progress?' Просмотрено '+result.progress.examined_chars+' из '+result.progress.total_chars+' символов.':'';status.textContent=(messages[result.status]||'Проверьте состояние файла.')+progress;
    })));
    row.append(button(allowed?'Запретить ИИ':'Разрешить ИИ',()=>action(async()=>{
      if(!confirm(allowed?'Запретить ИИ использовать этот материал?':'Разрешить использование этого материала ИИ при наличии разрешения на обработку?'))return;
      await call('/document/permission',{document_id:item.id,expected_revision:result.revision,ai_allowed:!allowed});await show();
    })));
    row.append(button('Удалить',()=>action(async()=>{
      if(!confirm('Удалить материал «'+item.name+'»? Очистка исходного файла будет выполнена в фоне.'))return;
      await call('/document/delete',{document_id:item.id,expected_revision:result.revision});await show();status.textContent='Материал удалён; очистка исходного файла поставлена в очередь.';
    })));c.append(row);
  }
  const controls=element('div','','actions');
  if(documentPage>0)controls.append(button('← Назад',()=>action(async()=>{documentPage--;await show()})));
  if(result.has_next)controls.append(button('Дальше →',()=>action(async()=>{documentPage++;await show()})));
  content.append(controls);
}
async function showSourceMessages(){
  const query=typeof arguments[0]==='string'?arguments[0]:'';
  const filters=arguments[1]||{},parameters={};if(query)parameters.query=query;if(filters.hours&&filters.hours!==24)parameters.hours=filters.hours;if(filters.chat_id)parameters.chat_id=filters.chat_id;if(filters.hide_low_signal)parameters.hide_low_signal=true;
  const ticket=++navVersion;content.replaceChildren();status.textContent='Загружаем список источника…';
  const result=await call('/source-messages',parameters);if(ticket!==navVersion)return;
  const info=base('Сообщения источников');info.append(element('div','Показано до 20 доступных сообщений из последних 100 записей за 24 часа этого подключения; список может быть неполным. Личные чаты через QR здесь недоступны. Фильтры меняют только этот список, не настройки сбора.','meta'),button('← К материалам',()=>action(show)));
  const search=document.createElement('input');search.type='search';search.maxLength=120;search.value=query;search.placeholder='Например, алгебра';const searchLabel=element('label','Найти в сообщениях');searchLabel.append(search);
  const period=document.createElement('select'),periodLabel=element('label','Период');for(const hours of [1,6,12,24]){const option=element('option',hours+' ч');option.value=String(hours);period.append(option)}period.value=String(filters.hours||24);periodLabel.append(period);
  const chat=document.createElement('select'),chatLabel=element('label','Чат'),allChats=element('option','Все доступные чаты');allChats.value='';chat.append(allChats);for(const id of result.channels||[]){const option=element('option','Чат '+id);option.value=id;chat.append(option)}if(filters.chat_id&&!(result.channels||[]).includes(filters.chat_id)){const option=element('option','Чат недоступен');option.value=filters.chat_id;chat.append(option)}chat.value=filters.chat_id||'';chatLabel.append(chat);
  const noise=document.createElement('input');noise.type='checkbox';noise.checked=!!filters.hide_low_signal;const noiseLabel=element('label','');noiseLabel.append(noise,document.createTextNode(' Скрыть точные повторы и короткие ответы'));
  const apply=async(requireQuery)=>{const value=search.value.trim();if((requireQuery||value)&&value.length<2){status.textContent='Введите не менее двух символов.';return}await showSourceMessages(value,{hours:Number(period.value),chat_id:chat.value,hide_low_signal:noise.checked})};
  info.append(searchLabel,periodLabel,chatLabel,noiseLabel,element('div','Поиск по точному фрагменту текста без ИИ. Короткие ответы, в том числе «да» и «нет», могут быть важны. Фильтр не проверяет смысл и достоверность; отключите его, чтобы посмотреть все сообщения.','meta'));if(filters.hide_low_signal)info.append(element('div','Скрыто в просмотренной части: '+result.hidden_low_signal,'meta'));info.append(button('Найти',()=>action(()=>apply(true))),button('Применить фильтры',()=>action(()=>apply(false))),button('Показать все',()=>action(showSourceMessages)));
  const selected=new Map(),selectionList=element('div','','document-answer'),groupOutput=element('div','','document-answer'),groupQuestion=document.createElement('textarea'),groupRights=document.createElement('input');let selectionVersion=0;
  groupQuestion.rows=3;groupQuestion.maxLength=2000;groupQuestion.placeholder='Что узнать из выбранных сообщений?';groupRights.type='checkbox';
  const groupQuestionLabel=element('label','Общий вопрос');groupQuestionLabel.append(groupQuestion);const groupRightsLabel=element('label','');groupRightsLabel.append(groupRights,document.createTextNode(' У меня есть необходимые права на обработку всех выбранных сообщений'));
  function renderSelection(){selectionVersion++;groupRights.checked=false;groupOutput.replaceChildren();selectionList.replaceChildren();if(!selected.size)selectionList.append(element('div','Откройте и выберите до трёх сообщений.','meta'));for(const [key,value] of selected)selectionList.append(element('div','Чат '+value.item.channel_id+' · '+new Date(value.item.occurred_at).toLocaleString('ru-RU')),button('Убрать из вопроса',()=>{selected.delete(key);renderSelection()}))}
  info.append(element('h3','Общий вопрос по сообщениям'),element('div','Откройте и проверьте до трёх сообщений. Настроенный ИИ получит все выбранные тексты и вопрос; модель может ошибаться.','meta'),selectionList,groupQuestionLabel,groupRightsLabel,button('Спросить по выбранным',()=>action(async()=>{const value=groupQuestion.value.trim(),entries=[...selected.values()];if(!entries.length){status.textContent='Сначала откройте и выберите сообщения.';return}if(entries.some(entry=>entry.epoch!==documentQuestionEpoch)||document.hidden){status.textContent='Откройте выбранные сообщения заново.';return}if(!value){status.textContent='Напишите общий вопрос.';return}if(!groupRights.checked){status.textContent='Подтвердите права на все выбранные сообщения.';return}if(!confirm('Передать вопрос и все выбранные сообщения настроенному ИИ?'))return;const epoch=documentQuestionEpoch,version=selectionVersion;groupOutput.replaceChildren();status.textContent='Ищем ответ в выбранных сообщениях…';const response=await call('/source-messages/ask',{messages:entries.map(entry=>({message_id:entry.item.id,review_token:entry.token})),question:value,confirms_rights:true});if(ticket!==navVersion||epoch!==documentQuestionEpoch||version!==selectionVersion||document.hidden)return;if(response.status==='insufficient_evidence')groupOutput.append(element('p','В выбранных сообщениях недостаточно данных для ответа.'));for(const finding of response.findings){groupOutput.append(element('p',finding.statement),element('blockquote','«'+finding.quote+'»'),element('div','Чат '+finding.channel_id+' · '+new Date(finding.occurred_at).toLocaleString('ru-RU'),'meta'));if(finding.comparison_warnings?.length)groupOutput.append(element('div','Проверьте: числа, их порядок или отрицание в ответе и цитате отличаются. Это приблизительная подсказка.','meta'))}groupOutput.append(element('div','Цитаты найдены в выбранных сообщениях; смысл ответа автоматически не проверен.','meta'));status.textContent='Ответ по выбранным сообщениям';}),'primary'),groupOutput);renderSelection();
  if(!result.items.length)info.append(element('p',query?'Совпадений в просмотренных сообщениях нет.':'Доступных сообщений нет.'));
  for(const item of result.items){
    const card=base('Чат '+item.channel_id+' · '+new Date(item.occurred_at).toLocaleString('ru-RU')),preview=element('div','','document-answer'),output=element('div','','document-answer'),form=element('div','','form'),question=document.createElement('textarea');
    let token=null,previewEpoch=-1;question.rows=3;question.maxLength=2000;question.placeholder='Что вы хотите узнать из сообщения?';
    const questionLabel=element('label','Вопрос');questionLabel.append(question);
    const rights=document.createElement('input');rights.type='checkbox';const rightsLabel=element('label','');rightsLabel.append(rights,document.createTextNode(' У меня есть необходимые права и разрешения для передачи этого сообщения на обработку'));
    const open=button('Открыть сообщение',()=>action(async()=>{const epoch=documentQuestionEpoch;token=null;preview.replaceChildren();output.replaceChildren();rights.checked=false;draftRights.checked=false;quote.value='';if(selected.delete(item.id))renderSelection();const current=await call('/source-message',{message_id:item.id,query:query||undefined,hours:Number(filters.hours||24),chat_id:filters.chat_id||undefined});if(ticket!==navVersion||epoch!==documentQuestionEpoch||document.hidden)return;token=current.review_token;previewEpoch=epoch;if(current.relevance_explanation){const expText=typeof current.relevance_explanation==='object'?current.relevance_explanation.summary:current.relevance_explanation;if(expText)preview.append(element('div','Почему найдено: '+expText,'meta'));if(current.relevance_explanation.signal)preview.append(element('div',current.relevance_explanation.signal,'meta'))}if(current.context&&current.context.length){const before=current.context.filter(c=>c.position==='before'),after=current.context.filter(c=>c.position==='after');if(before.length){preview.append(element('div','Контекст чата до сообщения:','meta'));for(const msg of before)preview.append(element('p',msg.text,'message-context'))}preview.append(element('div','Выбранное сообщение:','meta'));preview.append(element('p',current.text,'message-text'));if(after.length){preview.append(element('div','Контекст чата после сообщения:','meta'));for(const msg of after)preview.append(element('p',msg.text,'message-context'))}}else{preview.append(element('p',current.text,'message-text'))}status.textContent='Проверьте сообщение, контекст и права на его обработку.'}));
    const select=button('Добавить в общий вопрос',()=>{if(!token||previewEpoch!==documentQuestionEpoch||document.hidden){status.textContent='Сначала откройте сообщение заново.';return}if(!selected.has(item.id)&&selected.size>=3){status.textContent='Можно выбрать не более трёх сообщений.';return}selected.set(item.id,{item,token,epoch:previewEpoch});renderSelection();status.textContent='Сообщение добавлено в общий вопрос.'});
    form.append(questionLabel,rightsLabel,element('div','При облачной обработке провайдер получит вопрос и текст выбранного сообщения. Флажок не устанавливает права других участников или разрешение платформы. Ответ не сохраняется в истории.','meta'));
    form.append(button('Задать вопрос',()=>action(async()=>{const value=question.value.trim();if(!token||previewEpoch!==documentQuestionEpoch){status.textContent='Сначала откройте сообщение заново.';return}if(!value){status.textContent='Напишите вопрос.';return}if(!rights.checked){status.textContent='Подтвердите права на обработку.';return}if(!confirm('Передать вопрос и показанное сообщение настроенному ИИ?'))return;const epoch=documentQuestionEpoch;output.replaceChildren();status.textContent='Ищем ответ…';const response=await call('/source-message/ask',{message_id:item.id,question:value,confirms_rights:true,review_token:token});if(ticket!==navVersion||epoch!==documentQuestionEpoch||document.hidden)return;if(response.status==='insufficient_evidence')output.append(element('p','В этом сообщении недостаточно данных для ответа.'));for(const finding of response.findings){output.append(element('p',finding.statement),element('blockquote','«'+finding.quote+'»'));if(finding.comparison_warnings?.length)output.append(element('div','Проверьте: числа, их порядок или отрицание в ответе и цитате отличаются. Это приблизительная подсказка.','meta'))}output.append(element('div','Цитата найдена в сообщении; смысл ответа автоматически не проверен.','meta'));status.textContent='Ответ по сообщению';}),'primary'));
    const draft=element('details','','edit'),draftForm=element('div','','form'),title=document.createElement('input'),quote=document.createElement('textarea'),draftRights=document.createElement('input');let pendingDraft=null;
    draft.append(element('summary','Создать предложение из сообщения'));title.maxLength=300;title.className='source-manual-input';quote.rows=3;quote.maxLength=1000;quote.className='source-manual-input';draftRights.type='checkbox';
    const titleLabel=element('label','Название задания');titleLabel.append(title);const quoteLabel=element('label','Точная цитата из сообщения');quoteLabel.append(quote);const draftRightsLabel=element('label','');draftRightsLabel.append(draftRights,document.createTextNode(' У меня есть право использовать это сообщение для задания'));
    draftForm.append(element('div','Создаётся только предложение без ИИ. Название и цитата сохранятся; срок и длительность нужно указать на следующем экране, затем отдельно подтвердить задачу. Если ответ не пришёл, проверьте раздел предложений перед новым запросом.','meta'),titleLabel,quoteLabel,draftRightsLabel,button('Подготовить предложение',()=>action(async()=>{
      if(!token||previewEpoch!==documentQuestionEpoch||document.hidden){status.textContent='Сначала откройте сообщение заново.';return}const taskTitle=title.value.trim(),sourceQuote=quote.value;
      if(!taskTitle||!sourceQuote.trim()){status.textContent='Укажите название и точную цитату из сообщения.';return}if(!draftRights.checked){status.textContent='Подтвердите право использовать сообщение.';return}if(!confirm('Сохранить предложение с этой цитатой? Задача появится в плане только после отдельного подтверждения.'))return;
      if(!pendingDraft)pendingDraft={request_id:id()};const epoch=documentQuestionEpoch;let response;
      try{response=await call('/source-message/proposal',{message_id:item.id,review_token:token,request_id:pendingDraft.request_id,title:taskTitle,quote:sourceQuote,confirms_rights:true})}catch(e){if(e.httpStatus>=400&&e.httpStatus<500){pendingDraft=null;if(e.httpStatus===409)e.message='Данные изменились или запрос уже использован. Проверьте предложения и откройте сообщение заново.'}throw e}
      if(ticket!==navVersion||epoch!==documentQuestionEpoch||document.hidden)return;if(response.status!=='pending'){status.textContent='Это предложение уже обработано. Проверьте список задач и предложений.';return}selectedProposalId=response.proposal_id;view='proposals';navigationEpoch++;await show();status.textContent='Уточните срок и длительность, затем подтвердите предложение.';
    }),'primary'));draft.append(draftForm);card.append(open,select,preview,form,output,draft);
  }
  status.textContent='Выберите сообщение для просмотра.';
}
async function showDocument(ident){
  const ticket=navVersion;status.textContent='Загружаем материал…';const value=await call('/document',{document_id:ident});if(ticket!==navVersion)return;const preview=value.preview,pages=preview.pages||[];
  content.replaceChildren();status.textContent=preview.partial===true?'В документе есть непрочитанные части.':preview.partial===false?'':'Полнота чтения документа не проверена.';
  const c=base(value.name),controls=element('div','','actions'),display=element('div','','document-page');let index=0;
  function renderPage(){display.replaceChildren();if(!pages.length){display.append(element('p','Нет страниц для просмотра.'));return}const p=pages[index];display.append(element('h3',(index+1)+' / '+pages.length+' · '+(p.title||'')));const warnings=p.coverage?.warnings||[],ocr=warnings.includes('pdf_ocr_unverified')||(preview.fidelity==='ocr_text'&&preview.engine!=='tesseract-local-mixed'&&!warnings.includes('ocr_page_empty'));if(ocr)display.append(element('p','Текст этой страницы распознан автоматически и может содержать ошибки. Сверьте с оригиналом.','meta'));else if(warnings.includes('pdf_page_no_text')||warnings.includes('pdf_image_content')||warnings.includes('ocr_page_empty'))display.append(element('p','На этой странице часть содержимого может быть не прочитана. Проверьте оригинал.','meta'));for(const block of p.blocks||[]){if(block.type==='table'){const table=element('table');for(const values of block.rows||[]){let tr=element('tr');for(const cell of values)tr.append(element('td',String(cell)));table.append(tr)}display.append(table)}else display.append(element('p',block.text||''))}}
  controls.append(button('←',()=>{index=Math.max(0,index-1);renderPage()}),button('→',()=>{index=Math.min(pages.length-1,index+1);renderPage()}),button('Полный экран',async()=>{try{await c.requestFullscreen()}catch{status.textContent='Полный экран недоступен в этом окне.'}}),button('К материалам',()=>action(show)));
  c.append(controls,display);renderPage();
}
async function showCalendars(ticket){
  status.textContent='Загружаем календари…';const result=await call('/calendars');if(ticket!==navVersion)return;status.textContent='Календарь';
  const upcoming=base('Ближайшие события');
  if(!state.events.length)upcoming.append(element('div','Нет ближайших событий.','meta'));
  for(const event of state.events)upcoming.append(element('div',event.title+' · '+new Date(event.start_at*1000).toLocaleString('ru-RU',{timeZone:event.timezone})+' ('+event.timezone+')'));
  for(const calendar of result.items){
    const card=base(calendar.name),row=element('div','','actions'),enabled=!!calendar.enabled,watch=!!calendar.watch_enabled;
    card.append(element('div',(enabled?'Учитывается в плане':'Не учитывается в плане')+' · '+calendar.timezone,'meta'));
    if(calendar.watch_last_error)card.append(element('div',watch?'Наблюдение включено, но есть ошибка синхронизации. Напоминания по этому календарю приостановлены.':'Наблюдение остановлено из-за ошибки. Напоминания приостановлены; проверьте подключение календаря.','meta'));else if(calendar.watch_stale)card.append(element('div','Синхронизация просрочена: планирование и напоминания остановятся до обновления календаря или отключения источника.','meta'));else if(watch)card.append(element('div',enabled?'Наблюдение Graph включено.':'Наблюдение приостановлено, пока календарь исключён из плана.','meta'));
    if(calendar.change_notice_pending)card.append(element('div','Изменения календаря сохранены. Уведомление ожидает обработки очереди или обновления лимита отправки.','meta'));
    if(calendar.graph_connected){
      const fmt=value=>new Date(value*1000).toLocaleString('ru-RU',{timeZone:calendar.timezone});
      if(calendar.watch_last_success_at)card.append(element('div','Последняя успешная синхронизация: '+fmt(calendar.watch_last_success_at)+' ('+calendar.timezone+').','meta'));
      if(calendar.graph_window)card.append(element('div','Период Graph: '+fmt(calendar.graph_window.start_at)+' — до '+fmt(calendar.graph_window.end_at)+' не включительно ('+calendar.timezone+'). За пределами периода планирование остановится.','meta'));
      else card.append(element('div','Период Graph недоступен. Проверьте подключение календаря перед планированием.','meta'));
      card.append(element('div',!watch?'Наблюдение выключено: сохранённые события не обновляются автоматически.':calendar.window_policy_error?'Настройки расширения периода недоступны.':calendar.window_policy?(enabled?'Автоматическое расширение периода включено: ':'Расширение периода приостановлено: ')+calendar.window_policy.lookback_days+' дней назад и '+calendar.window_policy.ahead_days+' дней вперёд.':'Период не продлевается автоматически. При устаревшей синхронизации планирование остановится.','meta'));
    }
    row.append(button(enabled?'Исключить из плана':'Учитывать в плане',()=>action(async()=>{if(!confirm(enabled?'Исключить события календаря из планирования? Сохранённые данные останутся.':'Снова учитывать события этого календаря?'))return;await call('/calendar/toggle',{calendar_id:calendar.id,expected_version:calendar.version,enabled:!enabled});await refresh();status.textContent='Настройка календаря обновлена.'})));
    if(watch&&!calendar.window_policy_error&&(enabled||calendar.window_policy)){const enabledWindow=!!calendar.window_policy;row.append(button(enabledWindow?'Выключить расширение периода':'Включить расширение периода',()=>action(async()=>{const msg=enabledWindow?'Остановить автоматическое расширение периода?':'Разрешить автоматически читать календарь за 7 дней до текущей даты и на 84 дня вперёд? Сверка запускается за 21 день до конца периода.';if(!confirm(msg))return;await call('/calendar/watch/window',{calendar_id:calendar.id,enabled:!enabledWindow,expected_watch_version:calendar.watch_version,expected_policy_version:calendar.window_policy_version,acknowledges_expanded_access:!enabledWindow});await show();status.textContent=enabledWindow?'Расширение периода выключено.':'Расширение периода включено.'})));}
    if(watch||calendar.watch_last_error)row.append(button('Остановить наблюдение',()=>action(async()=>{if(!confirm('Остановить фоновое наблюдение и удалить сохранённый ключ обновления? События останутся в календаре.'))return;await call('/calendar/watch/disable',{calendar_id:calendar.id,expected_version:calendar.watch_version});await show();status.textContent='Наблюдение остановлено.'})));card.append(row);
  }
  const reminder=result.reminder||{enabled:false,version:0},notices=base('Уведомления календаря'),noticeForm=element('div','','form'),noticeLabel=element('label','За сколько минут до события'),lead=document.createElement('input'),changesLabel=element('label',''),changes=document.createElement('input');
  lead.type='number';lead.min='5';lead.max='1440';lead.value=reminder.lead_minutes||15;noticeLabel.append(lead);changes.type='checkbox';changes.checked=!!reminder.notify_changes;changesLabel.append(changes,document.createTextNode('Также уведомлять об изменениях наблюдаемого календаря'));noticeForm.append(noticeLabel,changesLabel,element('div','При сохранении получателем станет этот чат, часовой пояс возьмётся из учебного расписания, тихие часы будут 22:00–08:00.','meta'));
  notices.append(element('div',reminder.enabled?'Включены · часовой пояс '+reminder.timezone+(reminder.quiet_start&&reminder.quiet_end?' · тихие часы '+reminder.quiet_start+'–'+reminder.quiet_end:' · тихие часы не настроены'):'Выключены. После включения сообщения будут приходить в этот личный чат; тихие часы 22:00–08:00.','meta'));
  noticeForm.append(button(reminder.enabled?'Сохранить уведомления':'Включить уведомления',()=>action(async()=>{const minutes=Number(lead.value);if(!Number.isInteger(minutes)||minutes<5||minutes>1440){status.textContent='Укажите от 5 до 1440 минут.';return}if(!confirm('Включить уведомления календаря в этом личном чате с выбранными настройками?'))return;await call('/calendar/reminders',{enabled:true,expected_version:reminder.version,lead_minutes:minutes,notify_changes:changes.checked});await show();status.textContent='Уведомления календаря включены.'}),'primary'));
  if(reminder.enabled)noticeForm.append(button('Выключить уведомления',()=>action(async()=>{if(!confirm('Выключить уведомления календаря?'))return;await call('/calendar/reminders',{enabled:false,expected_version:reminder.version});await show();status.textContent='Уведомления календаря выключены.'})));notices.append(noticeForm);
  const create=base('Новый календарь'),createForm=element('div','','form');
  function field(parent,label,value,type='text'){const box=element('label',label),input=document.createElement('input');input.type=type;input.value=value;box.append(input);parent.append(box);return input}
  const name=field(createForm,'Название','Учёба'),zone=field(createForm,'Часовой пояс',state.timezone);
  createForm.append(button('Создать календарь',()=>action(async()=>{
    if(!name.value.trim()||!zone.value.trim()){status.textContent='Укажите название и часовой пояс.';return}
    await call('/calendar/create',{calendar:{name:name.value.trim(),timezone:zone.value.trim()}});await show();status.textContent='Календарь создан.';
  }),'primary'));create.append(createForm);
  if(!result.items.length)return;
  const ms=base('Microsoft Calendar'),msForm=element('div','','form'),msSelectLabel=element('label','Календарь Knowly'),msSelect=document.createElement('select');
  for(const calendar of result.items){const option=element('option',calendar.name+' · '+calendar.timezone+(calendar.enabled?'':' · отключён'));option.value=calendar.id;msSelect.append(option)}msSelectLabel.append(msSelect);msForm.append(msSelectLabel);
  const msStart=field(msForm,'Начало периода включительно','','date'),msEnd=field(msForm,'Конец периода не включается','','date'),msBackgroundLabel=element('label',''),msBackground=document.createElement('input'),msResetLabel=element('label',''),msReset=document.createElement('input'),msOutput=element('div'),msOpen=button('Открыть вход Microsoft',()=>{if(msUrl)tg.openLink(msUrl)});let msUrl=null;msOpen.hidden=true;
  msSelect.onchange=()=>{msUrl=null;msOpen.hidden=true;msOutput.replaceChildren()};msBackground.type='checkbox';msBackgroundLabel.append(msBackground,document.createTextNode('Разрешить фоновое обновление этого календаря'));msReset.type='checkbox';msResetLabel.append(msReset,document.createTextNode('Восстановить синхронизацию: сверить полный снимок выбранного периода'));msForm.append(msBackgroundLabel,msResetLabel,element('div','Microsoft попросит доступ к основному календарю и профилю. Изменения появятся в Knowly только после просмотра и подтверждения. Для повторного подключения выберите прежний период и тот же аккаунт Microsoft.','meta'));
  msForm.append(button('Подготовить вход Microsoft',()=>action(async()=>{if(!msStart.value||!msEnd.value||msEnd.value<=msStart.value){status.textContent='Укажите период календаря.';return}if(!confirm('Разрешить Microsoft прочитать календарь за выбранный период'+(msBackground.checked?' и включить фоновое наблюдение после подтверждения':'')+'?'))return;const value=await call('/calendar/microsoft/start',{calendar_id:msSelect.value,start:msStart.value,end_exclusive:msEnd.value,acknowledges_calendar_access:true,background:msBackground.checked,acknowledges_background_access:msBackground.checked,reset_cursor:msReset.checked});msUrl=value.launch_url;msOpen.hidden=false;msOutput.replaceChildren(element('div','Код для входа: '+value.pairing_code,'meta'));status.textContent='Откройте вход и введите код, затем вернитесь сюда.'}),'primary'),msOpen);
  msForm.append(button('Проверить вход и изменения',()=>action(async()=>{const state=await call('/calendar/microsoft/current',{calendar_id:msSelect.value});if(state.status==='pending'){msUrl=state.launch_url;msOpen.hidden=false;msOutput.replaceChildren(element('div','Код для входа: '+state.pairing_code,'meta'));status.textContent='Откройте вход и введите код.';return}if(!state.session_id||!['received','authorized','review'].includes(state.status)){status.textContent=state.status==='redirected'?'Завершите вход Microsoft в браузере и вернитесь сюда.':state.status==='applied'?'Календарь уже подключён.':'Вход не завершён или устарел. Начните подключение заново.';return}const draft=await call('/calendar/microsoft/preview',{session_id:state.session_id});msOutput.replaceChildren();msOutput.append(element('h3','Проверьте изменения'),element('div','Добавится: '+draft.added+' · изменится: '+draft.updated+' · удалится: '+draft.removed),element('div','Проверьте период и изменения перед применением.','meta'));const zone=result.items.find(item=>item.id===msSelect.value)?.timezone||'UTC';function fmt(item){return item.title+' · '+new Date(item.start_at*1000).toLocaleString('ru-RU',{timeZone:zone})+' — '+new Date(item.end_at*1000).toLocaleString('ru-RU',{timeZone:zone})+' ('+zone+')'}function group(title,items,render){if(!items?.length)return;const box=element('section','','card'),list=element('div');let offset=0;const more=button('Показать ещё',()=>next());function next(){for(const item of items.slice(offset,offset+25))list.append(element('div',render(item),'meta'));offset=Math.min(items.length,offset+25);more.hidden=offset>=items.length}box.append(element('h4',title+' · '+items.length),list,more);msOutput.append(box);next()}group('Добавятся',draft.added_events,fmt);group('Изменятся',draft.updated_events,item=>'Было: '+fmt(item.before)+' → Станет: '+fmt(item.after));group('Удалятся',draft.removed_events,fmt);msOutput.append(button('Подтвердить изменения',()=>action(async()=>{if(!confirm('Применить просмотренные изменения календаря?'))return;const value=await call('/calendar/microsoft/apply',{session_id:state.session_id,confirm_import:true});await refresh();await show();status.textContent=value.monitoring_enabled?'Календарь подключён, фоновое наблюдение включено.':'Снимок календаря добавлен.'}),'primary'));status.textContent='Проверьте изменения.'})));msForm.append(button('Отменить подключение',()=>action(async()=>{const value=await call('/calendar/microsoft/current',{calendar_id:msSelect.value});if(!value.session_id||value.status==='applied'){status.textContent=value.status==='applied'?'Подключение уже применено. Чтобы прекратить обновления, остановите наблюдение в карточке календаря.':'Нет незавершённого подключения.';return}if(!confirm('Отменить подключение и удалить временные данные входа?'))return;await call('/calendar/microsoft/cancel',{session_id:value.session_id});msOutput.replaceChildren();msUrl=null;msOpen.hidden=true;status.textContent='Подключение отменено.'})));msForm.append(msOutput);ms.append(msForm);
  const imports=base('Импорт файла .ics'),form=element('div','','form'),selectLabel=element('label','Календарь'),select=document.createElement('select');
  for(const calendar of result.items){const option=element('option',calendar.name+' · '+calendar.timezone+(calendar.enabled?'':' · отключён'));option.value=calendar.id;select.append(option)}selectLabel.append(select);form.append(selectLabel);
  const start=field(form,'Начало периода включительно','','date'),end=field(form,'Конец периода не включается','','date'),file=field(form,'Файл .ics','','file');file.accept='.ics,text/calendar';
  const modeLabel=element('label','Режим импорта'),mode=document.createElement('select');for(const [value,title] of [['merge','Добавить или обновить события'],['replace_range','Заменить события в выбранном периоде']]){const option=element('option',title);option.value=value;mode.append(option)}modeLabel.append(mode);form.append(modeLabel);
  form.append(element('div','Можно выбрать от 1 до 93 дней. В режиме замены отсутствующие в файле события этого календаря в указанном периоде будут удалены. До подтверждения изменения не применяются.','meta'));
  const previewBox=element('div');
  form.append(button('Проверить импорт',()=>action(async()=>{
    if(!start.value||!end.value||end.value<=start.value||!file.files.length){status.textContent='Выберите период и файл .ics.';return}
    if(file.files[0].size>1024*1024){status.textContent='Файл календаря больше 1 МиБ.';return}
    const rangeStart=start.value,rangeEnd=end.value;const data=new FormData();data.append('init_data',tg.initData);data.append('calendar_id',select.value);data.append('start',rangeStart);data.append('end_exclusive',rangeEnd);data.append('mode',mode.value);data.append('file',file.files[0]);status.textContent='Проверяем календарь…';
    const response=await fetch(location.pathname+'/calendar/preview',{method:'POST',body:data,cache:'no-store'});
    if(!response.ok){status.textContent='Не удалось проверить импорт. Проверьте формат, период и доступ к календарю.';return}
    const draft=await response.json();previewBox.replaceChildren();previewBox.append(element('h3','Проверьте изменения'));previewBox.append(element('div','Добавится: '+draft.added+' · изменится: '+draft.updated+' · удалится: '+draft.removed));
    previewBox.append(element('div','Период: '+rangeStart+' — до '+rangeEnd+' не включительно. '+(draft.mode==='replace_range'?'Замена событий за период.':'Добавление и обновление событий.'),'meta'));
    const calendarZone=result.items.find(c=>c.id===draft.calendar_id)?.timezone||state.timezone;
    function formatEvent(event){const fmt=value=>new Date(value*1000).toLocaleString('ru-RU',{timeZone:calendarZone});return event.title+' · '+fmt(event.start_at)+' — '+fmt(event.end_at)+' ('+calendarZone+')'}
    function group(title,items,format){if(!items.length)return;const section=element('section','','card'),list=element('div');let offset=0;section.append(element('h4',title+' · '+items.length),list);const more=button('Показать ещё',()=>next());function next(){for(const item of items.slice(offset,offset+25))list.append(element('div',format(item),'meta'));offset=Math.min(items.length,offset+25);more.hidden=offset>=items.length}section.append(more);previewBox.append(section);next()}
    group('Добавятся',draft.added_events,formatEvent);
    group('Изменятся',draft.updated_events,item=>'Было: '+formatEvent(item.before)+' → Станет: '+formatEvent(item.after));
    group('Удалятся',draft.removed_events,formatEvent);
    previewBox.append(button('Применить импорт',()=>action(async()=>{if(!confirm('Применить проверенные изменения календаря?'))return;await call('/calendar/apply',{calendar_id:draft.calendar_id,preview_id:draft.id,digest:draft.digest});await refresh();status.textContent='Календарь обновлён.'}),'primary'));status.textContent='Проверьте изменения перед подтверждением.';
  }),'primary'));form.append(previewBox);imports.append(form);
}
function showSources(cfg){
  const intro=base('Источники и чаты');intro.append(element('div','Разрешения действуют только для подключённых ботов и официальных интеграций. Добавление ID не даёт доступа к личному аккаунту или чату, куда бот не подключён.','meta'));
  intro.append(element('div','Официальные webhook-адаптеры изолированы по аккаунту и чатам. Личные WhatsApp или Telegram чаты через QR к серверному ИИ не подключаются.','meta'));
  if(cfg.sources_truncated)intro.append(element('div','Показаны первые 100 источников.','meta'));
  const own=location.pathname.split('/').filter(Boolean).pop();
  for(const source of cfg.sources){
    const card=base(source.platform+' · '+source.id),enabled=!!source.enabled,current=source.id===own,row=element('div','','actions');
    card.append(element('div',(enabled?'Включён':'Отключён')+(current?' · текущий бот':''),'meta'));
    row.append(button(enabled?'Отключить источник':'Включить источник',()=>action(async()=>{
      const msg=enabled?(current?'Отключить текущего бота? Mini App перестанет открываться; восстановить доступ можно через другой подключённый клиент или API.':'Отключить источник и его обработку?'):'Включить источник и ранее разрешённые каналы?';if(!confirm(msg))return;
      await call('/settings/source',{target_source_id:source.id,expected_revision:cfg.revision,enabled:!enabled});if(current&&enabled){content.replaceChildren();status.textContent='Текущий бот отключён. Для восстановления нужен другой подключённый клиент или API.';return}await show();status.textContent='Настройка источника обновлена.';
    })));card.append(row);
    const list=element('div');for(const channel of source.channels){const line=element('div','','actions');line.append(element('span',channel));line.append(button('Убрать',()=>action(async()=>{
      if(!confirm('Убрать этот чат из разрешённых? Если это текущий чат агента, доступ к Mini App прекратится; для восстановления потребуется повторная привязка.'))return;
      await call('/settings/source-channels',{target_source_id:source.id,expected_revision:cfg.revision,channels:source.channels.filter(value=>value!==channel)});content.replaceChildren();await refresh();status.textContent='Разрешённые чаты обновлены.';
    })));list.append(line)}card.append(list);
    const form=element('div','','form'),label=element('label','Добавить разрешённый ID чата'),input=document.createElement('input');label.append(input);form.append(label,button('Добавить',()=>action(async()=>{
      const value=input.value.trim();if(!value){status.textContent='Укажите ID чата.';return}if(!confirm('Разрешить выбранный канал этому источнику? Привязка агента не создаётся автоматически.'))return;
      await call('/settings/source-channels',{target_source_id:source.id,expected_revision:cfg.revision,channels:[...source.channels,value]});await show();status.textContent='Разрешённые чаты обновлены.';
    })));card.append(form);
  }
}
async function showBusinessSettings(){
  let bus;try{bus=await call('/telegram-business')}catch{return}
  const c=base('Telegram Business');
  c.append(element('div','Подключение бизнес-аккаунта Telegram к боту. Поддерживаются только личные (private) чаты. Группы и каналы Bot API в Business-режиме не поддерживаются.','meta'));
  if(!bus.configured||bus.status==='not_configured'){
    c.append(element('div','Telegram Business не настроен для этого бота. Подключение настраивается через API при включённом режиме предварительного просмотра.','muted'));
    return;
  }
  if(bus.status==='revoked'){
    c.append(element('div','Подключение отозвано (версия '+bus.version+'). Сохранённые правила и идентификаторы удалены.','muted'));
    return;
  }
  c.append(element('div','Подключение настроено · версия '+bus.version+(bus.owner_chat_id?' · чат владельца: '+bus.owner_chat_id:''),'meta'));
  c.append(element('div','Сохранение новых сообщений выключено. Просмотр доступен только для ранее сохранённых сообщений.','meta'));
  c.append(element('div','Правила выбранных личных чатов ('+bus.rules.length+'):','meta'));
  const ruleList=element('div');
  for(const r of bus.rules){
    const row=element('div','','actions');
    const desc='Чат '+r.chat_id+' · тема: '+r.topic+' · направление: '+r.direction+(r.match_all?' · все сообщения':(r.include.length?' · включает: '+r.include.join(','):''))+(r.exclude.length?' · исключает: '+r.exclude.join(','):'');
    row.append(element('span',desc));
    ruleList.append(row);
  }
  c.append(ruleList);
  if(bus.consent_preview_available){
    const consent=await call('/telegram-business/collection-consent');
    const box=element('div','','form');
    box.append(element('div','Предварительное согласие на выбранные чаты','section-title'));
    box.append(element('div','Это настройка для будущего пилота: сбор сообщений и ИИ сейчас выключены. Она не подтверждает согласие собеседников.','meta'));
    const states={not_granted:'Не сохранено',recorded:'Сохранено',expired:'Истекло',settings_changed:'Настройки изменились',revoked:'Отозвано'};
    box.append(element('div','Статус: '+(states[consent.status]||'Недоступно'),'meta'));
    if(consent.expires_at)box.append(element('div','Истекает: '+new Date(consent.expires_at*1000).toLocaleString()+' · будущий срок хранения: '+consent.retention_hours+' ч','meta'));
    const duration=document.createElement('select'),retention=document.createElement('select');
    for(const hours of [24,72,168])for(const select of [duration,retention]){const option=element('option',hours===24?'1 день':hours===72?'3 дня':'7 дней');option.value=String(hours);select.append(option)}
    const durationLabel=element('label','Срок согласия');durationLabel.append(duration);box.append(durationLabel);
    const retentionLabel=element('label','Будущий срок хранения (пока не применяется)');retentionLabel.append(retention);box.append(retentionLabel);
    const ack=document.createElement('input');ack.type='checkbox';
    const ackLabel=element('label','Понимаю, что настройка относится к выбранным чатам и пока не включает сбор.');ackLabel.append(ack);box.append(ackLabel);
    box.append(button('Сохранить предварительное согласие',()=>action(async()=>{
      if(!ack.checked){status.textContent='Подтвердите, что понимаете условия.';return}
      if(!confirm('Сохранить предварительное согласие? Сбор сообщений и ИИ останутся выключены.'))return;
      await call('/telegram-business/collection-consent/grant',{expected_binding_version:bus.version,expected_version:consent.version,duration_hours:Number(duration.value),retention_hours:Number(retention.value),acknowledges_scope:true,acknowledges_not_active:true});
      await show();status.textContent='Предварительное согласие сохранено. Сбор выключен.';
    })));
    if(consent.version>0&&consent.status!=='revoked')box.append(button('Отозвать согласие и удалить сообщения',()=>action(async()=>{
      if(!confirm('Отозвать согласие и удалить сохранённые сообщения этого подключения?'))return;
      await call('/telegram-business/collection-consent/revoke',{expected_version:consent.version});
      await show();status.textContent='Согласие отозвано, сохранённые сообщения удалены.';
    })));
    c.append(box);
  }
  const review=element('div','','form');
  c.append(review);
  async function businessPage(page){
    review.replaceChildren();
    const result=await call('/telegram-business/inbox',{page});
    review.append(element('div','Только ранее полученные сообщения выбранных личных чатов. История Telegram не загружается; ИИ не получает текст.','meta'));
    if(!result.items.length)review.append(element('div','Сообщений на этой странице нет. Доставка событий Telegram отдельно не проверена.','muted'));
    for(const item of result.items){
      const card=element('div','','card');
      card.append(element('div','Чат '+item.chat_id+' · '+item.topic+' · '+item.occurred_at,'meta'));
      const content=element('div');
      card.append(button('Показать текст',()=>action(async()=>{
        content.replaceChildren();
        try{
          const message=await call('/telegram-business/message',{message_id:item.id,expected_version:result.version});
          content.append(element('div',message.text));
        }catch(error){review.replaceChildren();throw error}
      })));
      card.append(content);review.append(card);
    }
    const pages=element('div','','actions');
    if(page>0)pages.append(button('Назад',()=>action(()=>businessPage(page-1))));
    if(result.has_more&&page<1000)pages.append(button('Дальше',()=>action(()=>businessPage(page+1))));
    review.append(pages);
  }
  if(bus.review_available)c.append(button('Показать полученные сообщения',()=>action(()=>businessPage(0))));
  const row=element('div','','actions');
  row.append(button('Отозвать подключение',()=>action(async()=>{
    if(!confirm('Отозвать подключение Telegram Business? Настройки и правила будут удалены.'))return;
    await call('/telegram-business/revoke',{expected_version:bus.version});
    await show();
    status.textContent='Подключение Telegram Business отозвано.';
  })));
  c.append(row);
}
async function showMessages(ticket){
  status.textContent='Загружаем черновики…';const result=await call('/message-drafts');if(ticket!==navVersion)return;status.textContent='Сообщения отправляются только после отдельного подтверждения.';
  const c=base('Новый черновик'),form=element('div','','form'),label=element('label','Разрешённый получатель'),select=document.createElement('select');
  for(const channel of result.channels){let option=element('option',channel);option.value=channel;select.append(option)}label.append(select);form.append(label);
  const textLabel=element('label','Текст сообщения'),input=document.createElement('textarea');input.rows=4;input.maxLength=4000;textLabel.append(input);form.append(textLabel);let draftRequest=null,draftContent=null;
  form.append(element('div','Доступны только получатели, заранее разрешённые для этого бота. Создание черновика не отправляет сообщение.','meta'));
  form.append(button('Создать черновик',()=>action(async()=>{if(!select.value||!input.value.trim()){status.textContent='Выберите получателя и введите сообщение.';return}const current=JSON.stringify([select.value,input.value]);if(current!==draftContent){draftContent=current;draftRequest=id()}await call('/message-draft/create',{channel_id:select.value,text:input.value,request_id:draftRequest});await show();status.textContent='Черновик создан. Проверьте его перед отправкой.'}),'primary'));c.append(form);
  if(!result.items.length)content.append(element('p','Черновиков пока нет.','muted'));
  const labels={awaiting_confirmation:'Ожидает подтверждения',expired:'Срок подтверждения истёк',queued:'В очереди на отправку',sending:'Отправляется',accepted_by_provider:'Провайдер принял отправку; прочтение не подтверждено',not_sent:'Не отправлено: условия изменились или проверка не пройдена',cancelled:'Отменено',failed:'Ошибка — проверьте чат перед повтором',unknown:'Результат неизвестен — проверьте чат перед повтором'};
  for(const draft of result.items){const card=base('Черновик'),row=element('div','','actions');let state=draft.delivery_state;if(!state){const delivery=draft.delivery;state=draft.status==='pending'?'awaiting_confirmation':draft.status==='cancelled'?'cancelled':delivery?.status==='pending'?'queued':delivery?.status==='running'?'sending':delivery?.status==='completed'&&delivery.result?.status==='sent'?'accepted_by_provider':delivery?.status==='completed'&&delivery.result?.status==='discarded'?'not_sent':delivery?.status==='cancelled'?'cancelled':delivery?.status==='failed'?'failed':'unknown'}
    if(draft.content_redacted||!draft.content)card.append(element('div','Содержимое скрыто: доступ или исходный материал изменился.','meta'));else card.append(element('div','Получатель: '+draft.content.channel_id,'meta'),element('div',draft.content.text,'message-text'));
    card.append(element('div',labels[state]||labels.unknown,'meta'));
    if(!draft.content_redacted&&draft.content&&draft.status==='pending'&&state!=='expired')row.append(button('Подтвердить отправку',()=>action(async()=>{if(!confirm('Отправить это сообщение указанному получателю?'))return;await call('/message-draft/confirm',{draft_id:draft.id,digest:draft.digest});await show();status.textContent='Сообщение поставлено в очередь. Проверьте статус доставки.'}),'primary'));
    if(draft.status==='pending'||(draft.status==='applied'&&state==='queued'))row.append(button('Отменить',()=>action(async()=>{if(!confirm('Отменить черновик или ещё не начавшуюся отправку?'))return;await call('/message-draft/cancel',{draft_id:draft.id});await show();status.textContent='Отменено.'})));card.append(row);
  }
}
async function showProposals(ticket){
  const selectedId=arguments[1]||null;
  status.textContent='Загружаем предложения…';const result=await call('/proposals',selectedId?{proposal_id:selectedId}:{});if(ticket!==navVersion)return;
  status.textContent=result.items.length?'Проверьте каждое предложение':'Нет ожидающих предложений';
  if(selectedId)content.append(button('Все предложения',()=>action(async()=>{selectedProposalId=null;await show()})));
  const labels={resize_task:'Изменить длительность',move_task:'Перенести начало',complete_task:'Завершить задачу',create_task:'Добавить задачу',update_task:'Изменить задание',cancel_task:'Отменить задание'},states={scheduled:'запланирована',completed:'выполнена',cancelled:'отменена',needs_review:'нуждается в проверке'};
  const issueLabels={title:'название',deadline:'срок',duration_minutes:'длительность',subject:'предмет'};
  function dateText(value){return new Date(value).toLocaleString('ru-RU',{timeZone:state.timezone})+' ('+state.timezone+')'}
  for(const proposal of result.items){
    for(const [i,a] of proposal.actions.entries()){
      if(proposal.action_states[i]!=='pending')continue;
      const c=base((i+1)+'. '+(labels[a.tool]||'Действие')),task=a.task||{},target=proposal.action_targets[i],matches=proposal.duplicate_suggestions.filter(m=>m.action_index===i),issues=proposal.issues[i]||[];
      if(a.tool==='create_task'){
        c.append(element('div',task.title||'Название нужно уточнить'));
        c.append(element('div',task.deadline?'Срок: '+dateText(task.deadline):'Срок нужно уточнить','meta'));
        c.append(element('div',task.duration_minutes?'Длительность: '+task.duration_minutes+' мин':'Длительность нужно уточнить','meta'));
        if(task.subject)c.append(element('div','Предмет: '+task.subject,'meta'));
        if(task.exam_weight)c.append(element('div','Вес экзамена: '+task.exam_weight,'meta'));
        const edit=element('details','','edit');edit.append(element('summary','Исправить данные'));const form=element('div','','form');
        function field(key,label,value){const box=element('label',label),input=document.createElement('input');input.value=value;box.append(input);form.append(box);let verified=null;if(issues.includes(key)&&value){const mark=element('label',''),check=document.createElement('input');check.type='checkbox';mark.append(check,document.createTextNode('Подтверждаю это значение'));form.append(mark);verified=check}return {input,initial:String(value).trim(),verified}}
        const fields={title:field('title','Название',task.title||''),subject:field('subject','Предмет',task.subject||''),duration_minutes:field('duration_minutes','Минуты',task.duration_minutes||''),deadline:field('deadline','Срок с часовым поясом, например 2026-11-10T18:00:00+05:00',task.deadline||'')};
        form.append(element('div','Можно сохранить одно поле и уточнить остальные позже. Неопределённое значение без изменения нужно подтвердить отдельно.','meta'));
        form.append(button('Сохранить',()=>action(async()=>{const changes={};for(const [key,f] of Object.entries(fields)){const value=f.input.value.trim();if(value===f.initial&&!f.verified?.checked)continue;if(!value&&key!=='subject'){status.textContent='Заполните изменённое поле.';return}if(key==='duration_minutes'){const n=Number(value);if(!Number.isInteger(n)||n<5||n>480){status.textContent='Укажите от 5 до 480 минут.';return}changes[key]=n}else changes[key]=value}if(!Object.keys(changes).length){status.textContent='Измените или подтвердите хотя бы одно поле.';return}await call('/proposal/edit',{proposal_id:proposal.proposal_id,expected_version:proposal.version,index:i,...changes});await show();status.textContent='Исправления сохранены; остальные поля ещё могут требовать проверки.'}),'primary'));edit.append(form);c.append(edit);
      }else if(target){
        c.append(element('div',target.title));
        c.append(element('div','Сейчас: '+target.minutes+' мин, осталось '+target.remaining_minutes+' мин · срок '+dateText(target.deadline),'meta'));
        c.append(element('div','Состояние: '+(states[target.status]||target.status)+(target.not_before?' · начало не раньше '+dateText(target.not_before):''),'meta'));
        if(a.tool==='resize_task')c.append(element('div','Новая длительность: '+a.duration_minutes+' мин'));
        if(a.tool==='move_task')c.append(element('div','Начать не раньше: '+dateText(a.not_before)));
        if(a.tool==='complete_task')c.append(element('div','Отметить эту задачу выполненной.'));
        if(a.tool==='cancel_task')c.append(element('div','Предлагается отменить это задание.'));
        if(a.tool==='update_task'){
          const corrected=proposal.corrected_fields?.[String(i)]||[];
          if(task.title&&task.title!==target.title)c.append(element('div','Новое название: '+task.title));
          if(corrected.includes('subject'))c.append(element('div','Новый предмет: '+task.subject));
          if(a.duration_minutes!=null)c.append(element('div','Новая длительность: '+a.duration_minutes+' мин'));
          if(a.deadline)c.append(element('div','Новый срок: '+dateText(a.deadline)));
          const edit=element('details','','edit');edit.append(element('summary','Уточнить изменение'));const form=element('div','','form'),fields={};
          function updateField(key,label,value){const box=element('label',label),input=document.createElement('input');input.value=value;box.append(input);form.append(box);let verified=null;if(issues.includes(key)&&value){const mark=element('label',''),check=document.createElement('input');check.type='checkbox';mark.append(check,document.createTextNode('Подтверждаю это значение'));form.append(mark);verified=check}fields[key]={input,initial:String(value).trim(),verified}}
          if(task.title||issues.includes('title'))updateField('title','Новое название',task.title||target.title||'');
          if(corrected.includes('subject')||issues.includes('subject'))updateField('subject','Новый предмет',corrected.includes('subject')?task.subject:'');
          if(a.duration_minutes!=null||issues.includes('duration_minutes'))updateField('duration_minutes','Новая длительность в минутах',a.duration_minutes??'');
          if(a.deadline||issues.includes('deadline'))updateField('deadline','Новый срок с часовым поясом',a.deadline||'');
          form.append(element('div','Проверьте значения; при необходимости уточните каждое поле отдельно.','meta'));
          form.append(button('Сохранить уточнение',()=>action(async()=>{const changes={};for(const [key,f] of Object.entries(fields)){const value=f.input.value.trim();if(value===f.initial&&!f.verified?.checked)continue;if(!value){status.textContent='Заполните изменённое поле.';return}if(key==='duration_minutes'){const n=Number(value);if(!Number.isInteger(n)||n<5||n>480){status.textContent='Укажите от 5 до 480 минут.';return}changes[key]=n}else changes[key]=value}if(!Object.keys(changes).length){status.textContent='Измените или подтвердите хотя бы одно поле.';return}await call('/proposal/edit',{proposal_id:proposal.proposal_id,expected_version:proposal.version,index:i,...changes});await show();status.textContent='Уточнение сохранено; проверьте предложение перед применением.'}),'primary'));edit.append(form);c.append(edit);
        }
        if(a.tool==='cancel_task'&&issues.length)c.append(element('div','Отмена требует уточнения. Отклоните предложение и запросите уточнение.','meta'));
      }else c.append(element('div','Задача недоступна или её больше нельзя безопасно проверить.','meta'));
      if(a.evidence)c.append(element('div','Источник: «'+a.evidence+'»','meta'));
      if(issues.length)c.append(element('div','Нужно уточнить: '+issues.map(i=>issueLabels[i]||i).join(', '),'meta issues-alert'));
      if(matches.length){c.append(element('div','Возможно, есть похожие задачи или предложения:'));for(const m of matches)c.append(element('div',(m.proposal_action_index!=null?'Предложение '+(m.proposal_action_index+1)+': ':'Задача: ')+m.title+' · срок '+dateText(m.deadline)+(m.proposal_action_index!=null?'':' · '+(states[m.status||'scheduled']||m.status)),'meta'));c.append(element('div','Проверьте их: автоматического объединения не будет.','meta'))}
      const row=element('div','','actions');
      if(!issues.length&&(a.tool==='create_task'||(target&&(target.status==='scheduled'||(['update_task','cancel_task'].includes(a.tool)&&target.status==='needs_review'))))){
        row.append(button(matches.length?'Создать как новую':'Подтвердить',()=>action(async()=>{
          const question=matches.length?'Несмотря на похожие задачи, создать отдельную новую задачу?':'Применить только это действие?';if(!confirm(question))return;
          await call('/proposal/apply',{proposal_id:proposal.proposal_id,expected_version:proposal.version,indices:[i],review_token:proposal.review_tokens[i],acknowledge_duplicates:matches.length>0});await refresh();status.textContent='Действие применено.';
        }),'primary'));
      }
      row.append(button('Отклонить',()=>action(async()=>{if(!confirm('Отклонить только это предложение?'))return;await call('/proposal/discard',{proposal_id:proposal.proposal_id,expected_version:proposal.version,index:i});await show();status.textContent='Предложение отклонено.'})));c.append(row);
    }
  }
}
let cardPage=0,cardCursors=[null];
async function showCards(ticket){
  status.textContent='Загружаем карточки…';
  const result=cardPage===0?{items:state.cards,next_cursor:state.cards_next_cursor}:await call('/cards/page',cardCursors[cardPage]);
  if(ticket!==navVersion)return;status.textContent=result.items.length?'Карточки к повторению':'На этой странице карточек нет.';
  const manage=base('Вся колода');manage.append(element('div','Просматривайте будущие и архивные карточки, исправляйте свои вопросы и ответы.','meta'),button('Управлять карточками',()=>action(()=>showManagedCards(false))));
  for(const item of result.items){const c=base(item.prompt||'Карточка');if(item.source_unavailable){c.append(element('div','Карточка недоступна: проверьте источник и текущую версию материалов.','meta'));archiveCard(item,c);continue}
    const row=element('div','','actions');row.append(button('Показать ответ',()=>action(async()=>{const value=await call('/card',{card_id:item.id});row.replaceChildren();c.append(element('div','Ответ: '+value.answer));if(value.note)c.append(element('div',value.note,'meta'));for(const [label,rating] of [['Не помню','again'],['Сложно','hard'],['Хорошо','good'],['Легко','easy']])row.append(button(label,()=>action(async()=>{await call('/card/review',{card_id:item.id,expected_version:value.version,rating,request_id:id()});await refresh()})))}),'primary'));c.append(row);archiveCard(item,c);
  }
  const pages=element('div','','actions');if(cardPage>0)pages.append(button('← Назад',()=>action(async()=>{cardPage--;await show()})));if(result.next_cursor)pages.append(button('Дальше →',()=>action(async()=>{cardCursors=cardCursors.slice(0,cardPage+1);cardCursors.push(result.next_cursor);cardPage++;await show()})));content.append(pages);
  const c=base('Новая карточка'),form=element('div','','form');function field(label){const box=element('label',label),input=document.createElement('input');box.append(input);form.append(box);return input}const subject=field('Предмет'),topic=field('Тема'),question=field('Вопрос'),answer=field('Ответ');form.append(button('Создать',()=>action(async()=>{if(!subject.value.trim()||!topic.value.trim()||!question.value.trim()||!answer.value.trim()){status.textContent='Заполните все поля карточки.';return}await call('/card/create',{subject:subject.value.trim(),topic:topic.value.trim(),prompt:question.value.trim(),answer:answer.value.trim(),request_id:id()});cardPage=0;cardCursors=[null];await refresh()}),'primary'));c.append(form);
}
async function showManagedCards(archived=false,cursor=null,previous=[]){
  if(document.hidden)return;const ticket=++navVersion;content.replaceChildren();status.textContent='Загружаем колоду…';
  const result=await call('/cards/manage',{archived,...(cursor||{})});if(ticket!==navVersion||document.hidden)return;
  const head=base(archived?'Архив карточек':'Все активные карточки');head.append(element('div','Будущие карточки здесь тоже видны. Ответ открывается отдельно.','meta'),button(archived?'Активные карточки':'Архив',()=>action(()=>showManagedCards(!archived))),button('← К повторению',()=>action(show)));
  if(!result.items.length)head.append(element('div','На этой странице карточек нет.','meta'));
  for(const item of result.items){
    const card=base(item.prompt||'Карточка'),details=element('div','','document-answer'),row=element('div','','actions');
    card.append(element('div',(item.subject||'Предмет')+' · '+(item.topic||'Тема')+' · '+(archived?'в архиве':'следующий повтор: '+new Date(item.due_at*1000).toLocaleString('ru-RU',{timeZone:state.timezone})),'meta'));
    if(item.source_unavailable)card.append(element('div','Источник недоступен. Его текст не показывается; карточку можно убрать или удалить.','meta'));
    else row.append(button('Открыть',()=>action(async()=>{const epoch=documentQuestionEpoch;details.replaceChildren();const data=await call('/card/manage',{card_id:item.id});if(ticket!==navVersion||epoch!==documentQuestionEpoch||document.hidden)return;
      if(data.linked){details.append(element('div','Связанная карточка: для изменения создайте новую.','meta'),element('div','Ответ: '+data.answer));if(data.note)details.append(element('div',data.note,'meta'));return}
      const form=element('div','','form');function field(label,value,max){const wrap=element('label',label),input=document.createElement('textarea');input.value=value;input.maxLength=max;input.rows=3;wrap.append(input);form.append(wrap);return input}
      const prompt=field('Вопрос',data.prompt,2000),answer=field('Ответ',data.answer,4000),note=field('Примечание',data.note||'',4000);form.append(element('div','Изменение вопроса или ответа вернёт карточку к повторению.','meta'),button('Сохранить',()=>action(async()=>{if(!prompt.value.trim()||!answer.value.trim()){status.textContent='Заполните вопрос и ответ.';return}if(!confirm('Сохранить изменения карточки?'))return;await call('/card/edit',{card_id:item.id,expected_version:data.version,prompt:prompt.value,answer:answer.value,note:note.value});if(ticket===navVersion&&!document.hidden)await showManagedCards(archived,cursor,previous)}),'primary'));details.append(form);
    })));
    row.append(button(archived?'Восстановить':'В архив',()=>action(async()=>{if(!confirm(archived?'Вернуть карточку в колоду?':'Убрать карточку в архив?'))return;await call('/card/archive',{card_id:item.id,expected_version:item.version,archived:!archived});if(ticket===navVersion&&!document.hidden)await showManagedCards(archived,cursor,previous)})));
    row.append(button('Удалить',()=>action(async()=>{if(!confirm('Удалить карточку и историю её оценок без возможности восстановления?'))return;await call('/card/delete',{card_id:item.id,expected_version:item.version,confirm_delete:true});if(ticket===navVersion&&!document.hidden)await showManagedCards(archived,cursor,previous)})));card.append(row,details);
  }
  const pages=element('div','','actions');if(previous.length)pages.append(button('← Назад',()=>action(()=>showManagedCards(archived,previous[previous.length-1],previous.slice(0,-1)))));if(result.next_cursor)pages.append(button('Дальше →',()=>action(()=>showManagedCards(archived,result.next_cursor,[...previous,cursor]))));content.append(pages);status.textContent=archived?'Архив карточек':'Все активные карточки';
}
function voiceConsent(cfg){
  const c=base('Голосовые сообщения'),enabled=!!cfg.grants.voice_stt;
  c.append(element('div','Без этого разрешения Knowly использует локальное распознавание, если оно установлено. С разрешением аудио будет отправляться Groq для расшифровки; разрешение действует один час. Текст попадёт в историю чата.','meta'));
  c.append(button(enabled?'Отозвать разрешение Groq на аудио':'Разрешить Groq распознавать аудио на час',()=>action(async()=>{
    if(!confirm(enabled?'Отозвать разрешение Groq на обработку голосовых?':'Разрешить Groq получать голосовые сообщения для расшифровки в течение часа?'))return;
    await call('/settings/voice-consent',{enabled:!enabled,confirms_data_processing:!enabled});await show();
  })));
}
function webSearchConsent(cfg){
  const c=base('Поиск в интернете'),enabled=!!cfg.grants.web_search;
  c.append(element('div','Brave получит только ваш поисковый запрос, когда вы попросите найти в интернете или видео. Разрешение действует один час. Для обобщения результатов моделью необходимо отдельное разрешение на чат. Поиск может расходовать квоту сервиса.','meta'));
  c.append(button(enabled?'Отключить поиск':'Разрешить поиск на час',()=>action(async()=>{
    if(!confirm(enabled?'Отозвать разрешение на поиск через Brave?':'Разрешить передачу поисковых запросов в Brave на один час?'))return;
    await call('/settings/web-search-consent',{enabled:!enabled,confirms_data_processing:!enabled});await show();
  })));
}
function youtubeMetadataConsent(cfg){
  const c=base('Сведения о видео YouTube'),enabled=!!cfg.grants.youtube_metadata;
  c.append(element('div',(cfg.youtube_metadata_available?'Сервис настроен. ':'Сервис пока не настроен администратором Knowly. ')+'Для выбранного видео Google получит его идентификатор и сетевые данные сервера. Разрешение действует один час; обработка видео, субтитров и ИИ не входит в эту функцию.','meta'));
  const policies=element('div','','meta');for(const [title,url] of [['Условия YouTube','https://www.youtube.com/t/terms'],['Конфиденциальность Google','https://policies.google.com/privacy']]){const link=element('a',title);link.href=url;link.target='_blank';link.rel='noopener noreferrer';policies.append(link,document.createTextNode(' · '))}c.append(policies);
  const toggle=button(enabled?'Отозвать разрешение':'Разрешить сведения о видео на час',()=>action(async()=>{
    if(!confirm(enabled?'Отозвать разрешение YouTube?':'Разрешить отправку идентификаторов выбранных видео в YouTube Data API на один час?'))return;
    await call('/settings/youtube-metadata-consent',{enabled:!enabled,confirms_data_processing:!enabled});await show();
  }));toggle.disabled=!enabled&&!cfg.youtube_metadata_available;c.append(toggle);
}
function pageReadConsent(cfg){
  const c=base('Чтение страниц'),enabled=!!cfg.grants.page_read;
  c.append(element('div','По вашей просьбе Knowly откроет указанную общедоступную HTTPS-страницу. Сайт увидит IP сервера, а текст может быть передан модели при отдельном разрешении на чат. Не отправляйте личные или секретные ссылки. Разрешение действует час.','meta'));
  c.append(button(enabled?'Отключить чтение страниц':'Разрешить чтение страниц на час',()=>action(async()=>{
    if(!confirm(enabled?'Отключить чтение веб-страниц?':'Разрешить Knowly открывать указанные вами общедоступные страницы на один час?'))return;
    await call('/settings/page-read-consent',{enabled:!enabled,confirms_data_processing:!enabled});await show();
  })));
}
function voiceReplySettings(cfg){
  const v=cfg.voice_reply||{mode:'text',language:'ru',variant:'default',speed:175,version:0},c=base('Голосовые ответы');
  c.append(element('div','Ответ сначала приходит текстом. Необязательное голосовое создаётся локально, его звучание зависит от установленного eSpeak NG. Длинный ответ озвучивается частично.','meta'));
  function select(label,items,value){const wrap=element('label',label),control=document.createElement('select');for(const [id,title] of items){const option=element('option',title);option.value=id;control.append(option)}control.value=String(value);wrap.append(control);c.append(wrap);return control}
  const mode=select('Когда отвечать голосом', [['text','Только текст'],['voice','На голосовые сообщения'],['always','На все ответы агента'],['request','Когда я попрошу']],v.mode);
  const language=select('Язык голоса', [['ru','Русский'],['kk','Қазақша'],['en','English']],v.language);
  const variant=select('Вариант голоса', [['default','Стандартный'],['f3','Вариант 1'],['m3','Вариант 2']],v.variant);
  const speeds=[['130','Медленно'],['175','Обычно'],['220','Быстро']];if(!speeds.some(item=>item[0]===String(v.speed)))speeds.push([String(v.speed),v.speed+' слов/мин']);
  const speed=select('Скорость речи',speeds,v.speed);
  c.append(button('Сохранить настройки голоса',()=>action(async()=>{
    await call('/settings/voice-reply',{mode:mode.value,language:language.value,variant:variant.value,speed:Number(speed.value),expected_version:v.version});
    await show();status.textContent='Настройки голосовых ответов сохранены.';
  })));
}
function studyConsent(cfg){
  const c=base('Разрешение на учебные материалы'),enabled=!!(cfg.grants&&cfg.grants.study),row=element('div','','actions');
  const nowSec=Math.floor(Date.now()/1000);
  const studyMin=enabled?Math.max(0,Math.round((cfg.grants.study-nowSec)/60)):0;
  c.append(element('div',enabled?'Groq получает задачу, проверенный фрагмент и найденные материалы для наборов повторения. Разрешение активно ещё ~'+studyMin+' мин.':'При создании и обновлении набора Groq получает задачу, проверенный фрагмент задания и найденные разрешённые материалы. Разрешение действует один час; генерация расходует квоту.','meta'));
  if(enabled){
    row.append(button('⚡ Продлить на 1 час',()=>action(async()=>{
      await call('/settings/study-consent',{enabled:true,confirms_data_processing:true});
      await show();
      status.textContent='Разрешение на материалы продлено на 1 час.';
    }),'primary'));
    row.append(button('Отозвать',()=>action(async()=>{
      if(!confirm('Отозвать разрешение на обработку учебных материалов?'))return;
      await call('/settings/study-consent',{enabled:false,confirms_data_processing:false});
      await show();
      status.textContent='Разрешение отозвано.';
    })));
  }else{
    row.append(button('Разрешить на 1 час',()=>action(async()=>{
      await call('/settings/study-consent',{enabled:true,confirms_data_processing:true});
      await show();
      status.textContent='Разрешение сохранено на один час.';
    }),'primary'));
  }
  c.append(row);
}
function studyPackPanel(card,item){
  const details=element('details','','edit');details.append(element('summary','Учебные материалы и версии'));const panel=element('div');details.append(panel);card.append(details);let loaded=false,pollEpoch=0;
  async function prepareCard(question,resource,container){const preview=await call('/study/pack/mistake',{task_id:item.id,expected_resource:resource,question_id:question.id});container.replaceChildren();container.append(element('div','Проверьте карточку: '+preview.question),element('div','Ответ: '+preview.answer),element('div','Ответ создан ИИ и может содержать ошибки. Карточка зависит от доступа к текущей версии материалов.','meta'));if(preview.stale)container.append(element('div','Задача изменилась: материалы могут устареть.','meta'));const form=element('div','','form'),subjectLabel=element('label','Предмет'),subject=document.createElement('input'),topicLabel=element('label','Тема'),topic=document.createElement('input');subject.value=item.subject||'Общее';topic.value=item.title||'';subjectLabel.append(subject);topicLabel.append(topic);form.append(subjectLabel,topicLabel);let saved=null;form.append(button('Сохранить карточку',()=>action(async()=>{if(!subject.value.trim()||!topic.value.trim()){status.textContent='Укажите предмет и тему.';return}if(!confirm('Сохранить связанную карточку для повторения?'))return;if(!saved)saved={task_id:item.id,expected_resource:resource,question_id:question.id,subject:subject.value.trim(),topic:topic.value.trim(),request_id:id(),confirm_creation:true};subject.readOnly=true;topic.readOnly=true;try{await call('/card/from-mistake',saved);container.replaceChildren(element('div','Карточка сохранена в разделе «Повторение».'));status.textContent='Карточка сохранена.'}catch(e){if(e.httpStatus===403||e.httpStatus===409||e.httpStatus===422){saved=null;subject.readOnly=false;topic.readOnly=false}throw e}}),'primary'));container.append(form)}
  function packContent(container,pack,resource=null,reviewMode=false){container.append(element('h4',pack.title),element('div',pack.summary));for(const slide of pack.slides){container.append(element('div',slide.title,'meta'));for(const bullet of slide.bullets)container.append(element('div','• '+bullet,'meta'))}container.append(element('div','Вопросов для тренировки: '+pack.drills.length+'. Проверяйте факты по исходным материалам.','meta'));
    if(!resource)return;for(const [number,question] of pack.drills.entries()){const box=element('details','','edit'),row=element('div','','actions'),result=element('div','','meta'),key=JSON.stringify([resource,question.id]);box.append(element('summary','Вопрос '+(number+1)),element('div',question.question),row,result);if(reviewMode)result.append(button('Создать карточку',()=>action(()=>prepareCard(question,resource,result))));const pending=drillRequests.get(key);for(const [index,option] of question.options.entries()){const choice=button(option,()=>action(async()=>{let request=drillRequests.get(key);if(request&&request.answer_index!==index){status.textContent='Сначала повторите проверку предыдущего ответа.';return}if(!request){request={task_id:item.id,expected_resource:resource,question_id:question.id,answer_index:index,request_id:id()};drillRequests.set(key,request)}for(const b of row.children)b.disabled=b!==choice;try{const answer=await call('/study/pack/answer',request);drillRequests.delete(key);row.replaceChildren();result.textContent=(answer.correct?'Верно. ':'Проверьте ответ. ')+answer.explanation;if(!answer.correct)result.append(button('Создать карточку',()=>action(()=>prepareCard(question,resource,result))))}catch(e){if(e.httpStatus===409||e.httpStatus===403||e.httpStatus===422)drillRequests.delete(key);throw e}}));if(pending&&pending.answer_index!==index)choice.disabled=true;row.append(choice)}container.append(box)}
  }
  async function poll(job){const epoch=++pollEpoch;async function check(){if(epoch!==pollEpoch||!details.isConnected||!details.open)return;try{const value=await call('/study/pack/job',{job_id:job});if(epoch!==pollEpoch||!details.isConnected)return;if(value.status==='completed'){packRequests.delete(item.id);await loadPack();status.textContent='Учебные материалы готовы.';return}if(!['pending','running'].includes(value.status)){packRequests.delete(item.id);status.textContent='Генерация не завершена. Проверьте разрешение и повторите запрос.';return}status.textContent='Подготавливаем учебные материалы…';setTimeout(check,3000)}catch(e){status.textContent='Не удалось проверить состояние. Откройте этот раздел снова.'}}await check()}
  async function start(expected){const prompt=expected?'Создать новую версию? Groq получит задачу и разрешённые фрагменты; существующая версия и её попытки сохранятся.':'Создать учебные материалы? Groq получит задачу и разрешённые фрагменты.';if(!confirm(prompt))return;
    const signature=expected||'new';let request=packRequests.get(item.id);if(request&&request.signature!==signature){status.textContent='Сначала проверьте результат предыдущей обработки.';return}if(!request){request={signature,request_id:id()};packRequests.set(item.id,request)}
    let queued;try{queued=await call(expected?'/study/pack/regenerate':'/study/pack/generate',expected?{task_id:item.id,expected_resource:expected,request_id:request.request_id,confirm_regeneration:true}:{task_id:item.id,request_id:request.request_id,confirm_generation:true})}catch(e){if(e.httpStatus===403||e.httpStatus===409||e.httpStatus===422)packRequests.delete(item.id);throw e}request.job=queued.job_id;await poll(queued.job_id);
  }
  async function oldVersion(resource,page=0){const result=await call('/study/pack',{task_id:item.id,resource_id:resource,page});panel.replaceChildren();panel.append(element('div','Предыдущая версия · сохранена '+new Date(result.archived_at).toLocaleString('ru-RU',{timeZone:state.timezone}),'meta'));packContent(panel,result.content);panel.append(element('h4','История ответов'));if(!result.attempts.length)panel.append(element('div','Ответов на этой странице нет.','meta'));for(const attempt of result.attempts)panel.append(element('div',new Date(attempt.created_at).toLocaleString('ru-RU',{timeZone:state.timezone})+' · вопрос '+attempt.question_id+' · '+(attempt.correct?'верно':'ошибка'),'meta'));const pages=element('div','','actions');if(page>0)pages.append(button('← Назад',()=>action(()=>oldVersion(resource,page-1))));if(result.has_more)pages.append(button('Дальше →',()=>action(()=>oldVersion(resource,page+1))));pages.append(button('К текущему набору',()=>action(()=>loadPack())));panel.append(pages)}
  async function reviewMistakes(expected){const result=await call('/study/pack',{task_id:item.id,page:0});if(result.status!=='ready'||result.resource_id!==expected){await loadPack();status.textContent='Учебный набор изменился. Откройте повторение заново.';return}panel.replaceChildren();if(result.stale)panel.append(element('div','Задача изменилась: материалы могут устареть.','meta'));const ids=new Set(result.review_question_ids||[]),drills=result.content.drills.filter(q=>ids.has(q.id));if(drills.length)packContent(panel,{title:'Повторение ошибок',summary:'Вопросы, на которые последний ответ был неверным.',slides:[],drills},result.resource_id,true);else panel.append(element('div','Вопросов с последним неверным ответом сейчас нет.','meta'));panel.append(button('Обновить список',()=>action(()=>reviewMistakes(expected))),button('К материалам',()=>action(()=>loadPack())))}
  async function loadPack(page=0){const result=await call('/study/pack',{task_id:item.id,page});panel.replaceChildren();if(result.status==='ready'){if(result.stale)panel.append(element('div','Задача изменилась: материалы могут устареть.','meta'));const reviewCount=(result.review_question_ids||[]).length;panel.append(button('Повторить ошибки ('+reviewCount+')',()=>action(()=>reviewMistakes(result.resource_id))));packContent(panel,result.content,result.resource_id);const names=result.sources.filter(source=>source.kind==='document').map(source=>source.name);panel.append(element('div',names.length?'Документы среди источников: '+names.join(', '):'Документы среди записанных источников отсутствуют.','meta'));panel.append(element('div','Список источников не подтверждает каждое утверждение.','meta'));if(result.history!==null)panel.append(button('Обновить материалы',()=>action(()=>start(result.resource_id))))}else{panel.append(element('div','Учебных материалов пока нет.','meta'));panel.append(button('Создать материалы',()=>action(()=>start(null)),'primary'))}if(result.history===null){panel.append(element('div','История версий доступна на основном сервере.','meta'));const pending=packRequests.get(item.id);if(pending?.job)await poll(pending.job);return}panel.append(element('h4','Предыдущие версии'));if(!result.history.items.length)panel.append(element('div','Доступных версий на этой странице нет.','meta'));for(const old of result.history.items)panel.append(button(old.title+' · '+new Date(old.archived_at).toLocaleDateString('ru-RU',{timeZone:state.timezone}),()=>action(()=>oldVersion(old.resource_id))));const pages=element('div','','actions');if(page>0)pages.append(button('← Назад',()=>action(()=>loadPack(page-1))));if(result.history.has_more)pages.append(button('Дальше →',()=>action(()=>loadPack(page+1))));panel.append(pages);const pending=packRequests.get(item.id);if(pending?.job)await poll(pending.job)}
  details.addEventListener('toggle',()=>{if(!details.open){pollEpoch++;loaded=false;return}if(!loaded){loaded=true;action(async()=>{try{await loadPack()}catch(e){loaded=false;throw e}})}});
}
const STUDY_TIMER_LIMIT=480*60*1000;
function studyTimerElapsed(timer,now=Date.now()){
  return Math.min(STUDY_TIMER_LIMIT,timer.elapsed+(timer.running?Math.max(0,now-timer.started):0));
}
function pauseHiddenStudyTimer(){
  if(studyTimer?.running&&studyTimer.pauseWhenHidden){studyTimer.elapsed=studyTimerElapsed(studyTimer);studyTimer.running=false}
}
function consumeStudyTimer(captured){
  if(!captured||studyTimer!==captured.timer)return;
  const now=Date.now();studyTimer.elapsed=Math.max(0,studyTimerElapsed(studyTimer,now)-captured.elapsed);
  if(studyTimer.running)studyTimer.started=now;
  if(!studyTimer.running&&studyTimer.elapsed===0)studyTimer=null;
}
function studyTimerPanel(parent,item,input,onCapture){
  const box=element('div','','form'),time=element('div','00:00:00','meta'),hint=element('div','','meta'),row=element('div','','actions');
  box.append(element('div','Таймер занятия'),time,hint);parent.append(box);
  const pauseOnHide=document.createElement('input');pauseOnHide.type='checkbox';pauseOnHide.checked=studyTimer?.task===item.id&&!!studyTimer.pauseWhenHidden;
  const pauseLabel=element('label','');pauseLabel.append(pauseOnHide,document.createTextNode(' Ставить таймер на паузу при сворачивании'));box.append(pauseLabel);
  pauseOnHide.addEventListener('change',()=>{if(studyTimer?.task===item.id)studyTimer.pauseWhenHidden=pauseOnHide.checked;update()});
  const toggle=button('Начать',()=>{
    if(studyTimer&&studyTimer.task!==item.id)return;
    const now=Date.now();
    if(!studyTimer)studyTimer={task:item.id,elapsed:0,started:now,running:true,pauseWhenHidden:pauseOnHide.checked};
    else if(studyTimer.running){studyTimer.elapsed=studyTimerElapsed(studyTimer,now);studyTimer.running=false}
    else if(studyTimer.elapsed<STUDY_TIMER_LIMIT){studyTimer.started=now;studyTimer.running=true}
    update();
  });
  const use=button('Подставить минуты',()=>{
    if(!studyTimer||studyTimer.task!==item.id||studyTimer.running||input.readOnly)return;
    const minutes=Math.floor(studyTimer.elapsed/60000);if(minutes<1)return;
    input.value=String(minutes);onCapture({timer:studyTimer,elapsed:minutes*60000,minutes});update();
  });
  const reset=button('Сбросить',()=>{
    if(studyTimer&&confirm('Сбросить несохранённое время таймера?')){studyTimer=null;onCapture(null);update()}
  });
  row.append(toggle,use,reset);box.append(row);
  function update(){
    const own=studyTimer?.task===item.id,other=!!studyTimer&&!own;
    if(own)pauseOnHide.checked=!!studyTimer.pauseWhenHidden;
    if(own&&studyTimer.running&&studyTimerElapsed(studyTimer)>=STUDY_TIMER_LIMIT){studyTimer.elapsed=STUDY_TIMER_LIMIT;studyTimer.running=false}
    const seconds=own?Math.floor(studyTimerElapsed(studyTimer)/1000):0,h=Math.floor(seconds/3600),m=Math.floor(seconds%3600/60),s=seconds%60,pad=n=>String(n).padStart(2,'0');
    time.textContent=pad(h)+':'+pad(m)+':'+pad(s);
    hint.textContent=other?'Таймер уже запущен для другой задачи. Сначала завершите или сбросьте его.':'Время сохраняется только после подтверждения ниже. Подставленные из таймера записанные минуты вычитаются, секунды остаются. При закрытии или перезагрузке Mini App таймер сбрасывается. '+(pauseOnHide.checked?'При сворачивании отсчёт ставится на паузу.':'В фоне отсчёт продолжается.');
    toggle.textContent=own?(studyTimer.running?'Пауза':'Продолжить'):'Начать';toggle.disabled=other||(own&&!studyTimer.running&&studyTimer.elapsed>=STUDY_TIMER_LIMIT);
    pauseOnHide.disabled=other;
    use.disabled=!own||studyTimer.running||studyTimer.elapsed<60000||input.readOnly;reset.disabled=!studyTimer;
  }
  update();const clock=setInterval(()=>{if(!box.isConnected){clearInterval(clock);return}update()},1000);
}
async function studyPanel(card,item){
  const details=element('details','','edit');details.append(element('summary','Учебные занятия'));const panel=element('div');details.append(panel);card.append(details);
  let loaded=false;
  async function loadHistory(page=0){
    const history=await call('/study/history',{task_id:item.id,page});panel.replaceChildren();
    panel.append(element('div','Изучено: '+history.progress.studied_minutes+' мин · осталось по оценке: '+history.progress.remaining_minutes+' мин','meta'));
    if(history.task_title){const src=history.task_source_type==='message'?'сообщение':history.task_source_type==='document'?'материал':'прямой ввод';panel.append(element('div','Связанное задание: '+history.task_title+(history.task_subject?' · '+history.task_subject:'')+' · источник: '+src,'meta'))}
    panel.append(element('div','Запись времени не завершает задачу автоматически.','meta'));
    if(!history.history_available)panel.append(element('div','История на этом устройстве недоступна; учтённые суммы показаны выше.','meta'));
    if(item.status==='scheduled'){
      const form=element('div','','form'),label=element('label','Минуты занятия (1–480)'),input=document.createElement('input');input.type='number';input.min='1';input.max='480';input.step='1';let capturedTimer=null;
      const pending=studyRequests.get(item.id);if(pending){input.value=pending.minutes;input.readOnly=true;form.append(element('div','Повторите сохранение предыдущей записи, чтобы узнать результат.','meta'))}studyTimerPanel(panel,item,input,value=>{capturedTimer=value});label.append(input);form.append(label);
      form.append(button('Записать занятие',()=>action(async()=>{
        const minutes=Number(input.value);if(!Number.isInteger(minutes)||minutes<1||minutes>480){status.textContent='Укажите от 1 до 480 минут.';return}
        if(!confirm('Записать '+minutes+' мин занятий по этой задаче?'))return;
        let request=studyRequests.get(item.id);if(!request){request={task_id:item.id,minutes,expected_revision:history.revision,request_id:id()};studyRequests.set(item.id,request);if(capturedTimer)studyTimerCaptures.set(request.request_id,{...capturedTimer,elapsed:Math.min(minutes,capturedTimer.minutes)*60000})}input.readOnly=true;
        let result;try{result=await call('/study/record',request)}catch(e){if(e.httpStatus===409){studyTimerCaptures.delete(request.request_id);studyRequests.delete(item.id);await refresh();status.textContent='Данные изменились. Проверьте историю и повторите запись.'}throw e}
        studyRequests.delete(item.id);if(result.status!=='voided')consumeStudyTimer(studyTimerCaptures.get(request.request_id));studyTimerCaptures.delete(request.request_id);await refresh();status.textContent=result.status==='voided'?'Эта запись уже была отменена.':'Занятие записано: '+result.minutes+' мин; зачтено в оценку '+result.credited_minutes+' мин.';
      }),'primary'));panel.append(form);
    }
    if(!history.sessions.length)panel.append(element('div','Записей занятий пока нет.','meta'));
    for(const session of history.sessions){const row=element('div','','actions'),when=new Date(session.created_at).toLocaleString('ru-RU',{timeZone:state.timezone});row.append(element('span',when+' · '+session.minutes+' мин · '+(session.status==='voided'?'отменено':'записано')));
      if(session.void_available)row.append(button('Отменить запись',()=>action(async()=>{if(!confirm('Отменить эту запись занятия?'))return;await call('/study/void',{session_id:session.session_id,expected_revision:history.revision});await refresh();status.textContent='Запись занятия отменена.'})));panel.append(row)}
    const pages=element('div','','actions');if(page>0)pages.append(button('← Назад',()=>action(()=>loadHistory(page-1))));if(history.has_more)pages.append(button('Дальше →',()=>action(()=>loadHistory(page+1))));panel.append(pages);
  }
  details.addEventListener('toggle',()=>{if(details.open&&!loaded){loaded=true;action(async()=>{try{await loadHistory()}catch(e){loaded=false;throw e}})}});
}
const pendingTaskActions=new Map();
async function taskActionWithRetry(kind,item,extra={},expectedRevision=state.revision){
  const key=kind+':'+item.id,signature=JSON.stringify(extra);let pending=pendingTaskActions.get(key);
  if(pending&&pending.signature!==signature)throw new Error('Предыдущий запрос мог сохраниться. Проверьте задачу и откройте приложение заново перед изменением данных.');
  if(!pending){pending={signature,body:{task_id:item.id,expected_revision:expectedRevision,request_id:id(),...extra}};pendingTaskActions.set(key,pending)}
  try{const result=await call('/task/'+kind,pending.body);pendingTaskActions.delete(key);return result}
  catch(e){if(e.httpStatus>=400&&e.httpStatus<500)pendingTaskActions.delete(key);else e.message='Ответ не получен. Повторите действие или проверьте состояние задачи.';throw e}
}
function taskCorrectionPanel(card,item,ticket){
  const panel=element('div','','document-answer');
  card.append(button('Изменить задачу',()=>action(async()=>{
    const epoch=documentQuestionEpoch;panel.replaceChildren();
    const data=await call('/task/details',{task_id:item.id});
    if(ticket!==navVersion||epoch!==documentQuestionEpoch||document.hidden)return;
    const form=element('div','','form'),inputs={},parts=new Intl.DateTimeFormat('en-CA',{timeZone:state.timezone,year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'}).formatToParts(new Date(data.deadline)),part=name=>parts.find(x=>x.type===name).value;
    const localDeadline=part('year')+'-'+part('month')+'-'+part('day')+'T'+part('hour')+':'+part('minute')+':'+part('second');
    for(const [key,label,value] of [['title','Название',data.title],['subject','Предмет',data.subject],['duration_minutes','Длительность, минут',String(data.minutes)],['deadline_local','Срок ('+state.timezone+')',localDeadline]]){
      const wrapper=element('label',label),input=document.createElement('input');input.type=key==='duration_minutes'?'number':key==='deadline_local'?'datetime-local':'text';if(key==='duration_minutes'){input.min='5';input.max='480';input.step='1'}if(key==='deadline_local')input.step='1';input.value=value;inputs[key]=input;wrapper.append(input);form.append(wrapper);
    }
    const localOriginal=inputs.deadline_local.value;
    form.append(element('div','Время указывается в часовом поясе расписания. При изменении названия или предмета проверьте учебные материалы.','meta'));
    form.append(button('Сохранить изменения',()=>action(async()=>{
      const values={title:inputs.title.value.trim(),subject:inputs.subject.value.trim(),duration_minutes:Number(inputs.duration_minutes.value),deadline_local:inputs.deadline_local.value.trim()};
      if(!values.title||!values.subject||!Number.isInteger(values.duration_minutes)||values.duration_minutes<5||values.duration_minutes>480||!values.deadline_local){status.textContent='Проверьте название, предмет, срок и длительность от 5 до 480 минут.';return}
      const original={title:data.title,subject:data.subject,duration_minutes:data.minutes,deadline_local:localOriginal},changes={};for(const key of Object.keys(values))if(values[key]!==original[key])changes[key]=values[key];
      if(!Object.keys(changes).length){status.textContent='Нет изменений для сохранения.';return}
      if(!confirm('Сохранить изменения задачи?'))return;
      try{await call('/task/correct',{task_id:item.id,expected_revision:data.revision,...changes})}catch(e){if(e.httpStatus===409){await refresh();status.textContent='Данные изменились. Откройте задачу заново и проверьте изменения.';return}throw e}
      await refresh();status.textContent='Задача обновлена. Проверьте план и связанные материалы.';
    }),'primary'),button('Закрыть',()=>panel.replaceChildren()));panel.replaceChildren(form);
  })),panel);
}
const pendingTaskCancellations=new Map();
function cancelledTasksPanel(ticket){
  const card=base('Отменённые задачи'),output=element('div','','document-answer');
  async function loadPage(page){
    const epoch=documentQuestionEpoch;output.replaceChildren();const data=await call('/task/cancelled',{page});
    if(ticket!==navVersion||epoch!==documentQuestionEpoch||document.hidden)return;
    if(!data.items.length)output.append(element('div','Здесь пока нет отменённых задач.','meta'));
    for(const item of data.items){const row=element('div','','actions');row.append(element('span',item.title+' · срок '+new Date(item.deadline).toLocaleString('ru-RU',{timeZone:state.timezone})));
      row.append(button('Вернуть в план',()=>action(async()=>{if(!confirm('Вернуть задачу в план?'))return;await taskActionWithRetry('restore',item,{},item.revision);await refresh();status.textContent='Задача возвращена в план.'})));output.append(row)}
    const pages=element('div','','actions');if(page>0)pages.append(button('← Назад',()=>action(()=>loadPage(page-1))));if(data.has_next)pages.append(button('Дальше →',()=>action(()=>loadPage(page+1))));output.append(pages);
  }
  card.append(element('div','Отменённые задачи сохраняются и не занимают время в плане.','meta'),button('Показать отменённые',()=>action(()=>loadPage(0))),output);
}
function appendTaskCancellation(row,item){
  if(item.status!=='scheduled')return;
  row.append(button('Отменить задачу',()=>action(async()=>{
    if(!confirm('Убрать задачу из плана? Её данные сохранятся.'))return;
    let request=pendingTaskCancellations.get(item.id);
    if(!request){request={task_id:item.id,expected_revision:state.revision,request_id:id()};pendingTaskCancellations.set(item.id,request)}
    let result;try{result=await call('/task/cancel',request)}catch(e){if(e.httpStatus>=400&&e.httpStatus<500)pendingTaskCancellations.delete(item.id);else e.message='Ответ не получен. Повторите отмену или обновите список задач.';throw e}
    pendingTaskCancellations.delete(item.id);await refresh();
    if(result.status==='undone'){status.textContent='Отмена уже была возвращена.';return}
    status.textContent='Задача убрана из плана. ';
    if(result.undo_available)status.append(button('Вернуть задачу',()=>action(async()=>{
      if(!confirm('Вернуть задачу в план?'))return;
      try{await call('/task/undo',{action_id:result.action_id,expected_revision:result.after_revision})}catch(e){if(e.httpStatus===409){await refresh();status.textContent='Данные изменились: автоматически вернуть задачу уже нельзя.';return}throw e}
      await refresh();status.textContent='Задача возвращена в план.';
    })));
  })));
}
function appendClearPostponement(row,item){
  if(item.status!=='scheduled'||!item.not_before)return;
  row.append(button('Снять перенос',()=>action(async()=>{if(!confirm('Снять ограничение начала? Срок сдачи не изменится.'))return;await taskActionWithRetry('clear-postpone',item);await refresh();status.textContent='Ограничение начала снято; план можно пересчитать.'})));
}
function planHorizonPanel(ticket){
  const card=base('Обзор нагрузки'),form=element('div','','form'),period=document.createElement('select'),limit=document.createElement('input'),output=element('div','','document-answer');
  for(const days of [7,14,30]){const option=element('option',days+' дней');option.value=String(days);period.append(option)}period.value='7';
  const periodLabel=element('label','Период');periodLabel.append(period);limit.type='number';limit.min='30';limit.max='720';limit.step='1';limit.placeholder='Без ограничения';const limitLabel=element('label','Пробный предел минут в день');limitLabel.append(limit);
  form.append(element('div','Посмотрите расчёт и проверьте возможные проблемы со сроками. Он не сохраняет новый план и не меняет учебные окна. Уже сохранённые занятия сохраняют своё время, даже если превышают пробный предел.','meta'),periodLabel,limitLabel);
  form.append(button('Рассчитать обзор',()=>action(async()=>{
    const days=Number(period.value),raw=limit.value.trim(),max=raw?Number(raw):null;if(![7,14,30].includes(days)||(raw&&(!Number.isInteger(max)||max<30||max>720))){status.textContent='Укажите дневной предел от 30 до 720 минут или оставьте поле пустым.';return}
    const epoch=documentQuestionEpoch;output.replaceChildren();status.textContent='Рассчитываем нагрузку…';const data=await call('/plan/horizon',{days,max_daily_minutes:max});if(ticket!==navVersion||epoch!==documentQuestionEpoch||document.hidden||period.value!==String(days)||limit.value.trim()!==raw)return;
    const metrics=data.horizon_metrics;output.append(element('div','Период: '+metrics.start_date+' — '+metrics.end_date+' · '+data.timezone),element('div','Запланировано за период: '+metrics.total_study_minutes+' мин'));
    output.append(element('div',max?'Свободные окна включают и время сверх пробного дневного предела.':'Свободные окна рассчитаны по текущим настройкам и календарям.','meta'));
    for(const day of data.days)output.append(element('div',day.plan_date+' · занятия '+day.scheduled_minutes+' мин · свободные окна '+day.free_minutes+' мин'+(day.is_overloaded?' · ⚠️ перегружен':'')+(day.pacing_over_limit?' · сохранённые занятия превышают пробный предел':'')));
    if(data.deadline_alerts.length){output.append(element('h3','Проверьте сроки'));for(const alert of data.deadline_alerts)output.append(element('div',alert.title+' · не размещено '+alert.deficit_minutes+' мин · срок '+new Date(alert.deadline).toLocaleString('ru-RU',{timeZone:data.timezone})));if(data.deadline_alerts_truncated)output.append(element('div','Показаны первые 20 предупреждений.','meta'))}
    else output.append(element('div','В этом расчёте нет предупреждений по срокам внутри периода.','meta'));
    output.append(element('div','Это приблизительный расчёт, а не гарантия выполнения. Изменение задач, окон или календаря может изменить результат.','meta'));status.textContent='Обзор нагрузки готов.';
  }),'primary'),output);card.append(form);
}
async function downloadPlan(ticket){
  if(!confirm('Скачать снимок плана на неделю? Файл содержит названия задач и время занятий. После импорта он не будет обновляться автоматически.'))return;
  status.textContent='Готовим календарь…';
  const response=await fetch(location.pathname+'/plan/export.ics',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({init_data:tg.initData}),cache:'no-store'});
  if(!response.ok)throw new Error('Не удалось подготовить файл. Обновите план и проверьте доступ к источникам.');
  if(!response.headers.get('content-type')?.toLowerCase().startsWith('text/calendar'))throw new Error('Не удалось получить файл календаря.');
  const blob=await response.blob();if(ticket!==navVersion||document.hidden)return;
  if(typeof URL.createObjectURL!=='function')throw new Error('Этот клиент не поддерживает скачивание. Откройте приложение в браузере.');
  const url=URL.createObjectURL(blob);try{const link=document.createElement('a');link.href=url;link.download='knowly-plan.ics';document.body.append(link);link.click();link.remove();status.textContent='Файл подготовлен. Если загрузка не началась, откройте приложение в браузере.'}finally{setTimeout(()=>URL.revokeObjectURL(url),30000)}
}
async function showChatPermissions(ticket){
  status.textContent='Загружаем права чатов…';
  try{
    const [chatsRes,draftsRes,notesRes]=await Promise.all([call('/chats'),call('/chats/drafts',{status:'pending'}),call('/chats/public-notes',{})]);
    if(ticket!==navVersion)return;
    const chats=chatsRes.chats||[],drafts=draftsRes.drafts||[],publicNotes=notesRes.notes||[],badges=chatsRes.badges||{off:'🚫 Off',read_only:'👁 Read-Only',draft_approve:'📝 Draft & Approve',auto_reply:'🤖 Auto-Reply'};
    status.textContent='Чаты: '+chats.length+' · черновики: '+drafts.length+' · заметки: '+publicNotes.length;
    const intro=base('Доступ по чатам (строго opt-in)');
    intro.append(element('div','Новые группы и диалоги всегда создаются в режиме 🚫 Off. В Draft & Approve и Auto-Reply модель видит только сообщения этого чата.','meta'));
    if(!chats.length)intro.append(element('div','Подключённых чатов пока нет. Добавьте бота в группу и разрешите чтение.','muted'));
    for(const ch of chats){
      const card=base(ch.chat_title||ch.chat_id);
      const tagRow=element('div','','card-tag-row');
      tagRow.append(element('span',badges[ch.chat_mode]||ch.chat_mode,'status-tag active'),element('span',ch.platform||'telegram','duration-tag'));
      card.prepend(tagRow);
      card.append(element('div','ID: '+ch.chat_id+' · тема: '+(ch.reply_scope||'schedule_and_tasks')+' · лимит автоответов: '+(ch.max_replies_per_hour??3)+'/ч · заметки: '+(ch.allow_public_notes?'вкл':'выкл'),'meta'));
      const row=element('div','','actions');
      for(const mode of ['off','read_only','draft_approve','auto_reply']){
        const btn=button((ch.chat_mode===mode?'✅ ':'')+(badges[mode]||mode),()=>action(async()=>{
          await call('/chats/permission',{chat_id:ch.chat_id,chat_mode:mode,platform:ch.platform||'telegram',chat_title:ch.chat_title||ch.chat_id});
          await show();
          status.textContent='Режим обновлён: '+(badges[mode]||mode);
        }),ch.chat_mode===mode?'primary':'');
        row.append(btn);
      }
      row.append(button(ch.allow_public_notes?'📚 Заметки: ВКЛ':'📚 Заметки: ВЫКЛ',()=>action(async()=>{
        await call('/chats/permission',{chat_id:ch.chat_id,chat_mode:ch.chat_mode||'off',allow_public_notes:!ch.allow_public_notes,platform:ch.platform||'telegram',chat_title:ch.chat_title||ch.chat_id});
        await show();
        status.textContent='Публичные заметки чата: '+(!ch.allow_public_notes?'включены':'выключены');
      })));
      card.append(row);
    }
    const pubCard=base('📚 Публичная база класса');
    pubCard.append(element('div','Только заметки, привязанные к чату (при включённых публичных заметках), попадают в ответы. Личные задачи и чужие чаты остаются полностью изолированными.','meta'));
    const pubDetails=element('details','','edit');
    pubDetails.append(element('summary','Добавить публичную заметку ('+publicNotes.length+')'));
    const pubForm=element('div','','form'),titleLbl=element('label','Название'),titleInp=document.createElement('input'),bodyLbl=element('label','Содержание'),bodyInp=document.createElement('textarea'),scopeLbl=element('label','Чат'),scopeSel=document.createElement('select');
    titleInp.maxLength=160;titleInp.placeholder='Например, Расписание звонков';titleLbl.append(titleInp);
    bodyInp.rows=3;bodyInp.maxLength=4000;bodyInp.placeholder='1 пара 08:30–10:00, ауд. 305';bodyLbl.append(bodyInp);
    const gOpt=document.createElement('option');gOpt.value='';gOpt.textContent='Все чаты с включёнными заметками';scopeSel.append(gOpt);
    for(const ch of chats){const o=document.createElement('option');o.value=ch.chat_id;o.textContent=ch.chat_title||ch.chat_id;scopeSel.append(o)}
    scopeLbl.append(scopeSel);
    pubForm.append(scopeLbl,titleLbl,bodyLbl,button('Сохранить заметку',()=>action(async()=>{
      if(!titleInp.value.trim()||!bodyInp.value.trim()){status.textContent='Заполните название и содержание заметки.';return}
      await call('/chats/public-notes/add',{chat_id:scopeSel.value,title:titleInp.value.trim(),content:bodyInp.value.trim()});
      titleInp.value='';bodyInp.value='';await show();status.textContent='Публичная заметка сохранена.';
    }),'primary'));
    pubDetails.append(pubForm);pubCard.append(pubDetails);
    for(const pn of publicNotes){
      const nRow=element('div','','actions');
      nRow.append(element('span',pn.title+' ('+(pn.chat_id?'чат '+pn.chat_id:'глобальная')+'): '+String(pn.content||'').slice(0,90),'meta'));
      nRow.append(button('Удалить',()=>action(async()=>{
        await call('/chats/public-notes/delete',{note_id:pn.id});
        await show();status.textContent='Заметка удалена.';
      })));
      pubCard.append(nRow);
    }
    const draftsCard=base('Черновики ответов (Draft & Approve)');
    if(!drafts.length)draftsCard.append(element('div','Ожидающих подтверждения черновиков нет.','muted'));
    for(const dr of drafts){
      const dBox=element('div','','card');
      dBox.append(element('strong',(dr.chat_title||dr.chat_id)+' · '+(dr.trigger_sender||'Участник')));
      dBox.append(element('div','Вопрос: '+(dr.trigger_text||''),'meta'));
      const form=element('div','','form'),label=element('label','Текст ответа');
      const editor=document.createElement('textarea');editor.rows=3;editor.value=dr.draft_text||'';
      label.append(editor);form.append(label);
      const dRow=element('div','','actions');
      dRow.append(button('✅ Отправить',()=>action(async()=>{
        const edited=editor.value.trim();
        await call('/chats/draft/approve',{draft_id:dr.id,edited_text:edited||null});
        await show();
        status.textContent='Черновик подтверждён.';
      }),'primary'));
      dRow.append(button('❌ Отклонить',()=>action(async()=>{
        await call('/chats/draft/reject',{draft_id:dr.id});
        await show();
        status.textContent='Черновик отклонён.';
      })));
      form.append(dRow);dBox.append(form);draftsCard.append(dBox);
    }
  }catch(e){
    if(ticket===navVersion)status.textContent=e.message;
  }
}
async function showByobOnboarding(ticket){
  status.textContent='Загружаем статус подключения…';
  try{
    const ob=await call('/onboarding/byob');
    if(ticket!==navVersion)return;
    status.textContent=ob.ready_for_first_plan?'Бот готов к работе':'Настройка своего бота (BYOB)';
    const summary=base('Guided BYOB-онбординг');
    summary.append(element('div',ob.ready_for_first_plan?'Все ключевые шаги пройдены — можно собирать первый учебный план.':'Выполните шаги ниже без ручных команд разработчика:','meta'));
    for(const st of (ob.steps||[])){
      const sRow=element('div','','card-tag-row');
      const badgeText=st.status==='done'?'✅ Готово':(st.status==='blocked'?'⛔ Заблокировано':'⏳ Требует действия');
      sRow.append(element('span',badgeText,st.status==='done'?'status-tag done':'status-tag active'),element('strong',st.title));
      summary.append(sRow,element('div',st.detail||'','meta'));
      for(const diag of (st.diagnostics||[]))summary.append(element('div','• '+diag,'muted'));
    }
    const tokenCard=base('Токен @BotFather и проверка Webhook');
    const form=element('div','','form'),tokLbl=element('label','Токен Telegram-бота (123456:ABC...)'),tokInp=document.createElement('input');
    tokInp.type='password';tokInp.placeholder='Вставьте новый токен из @BotFather';tokLbl.append(tokInp);
    form.append(tokLbl);
    const diagBox=element('div','','meta');
    const btnRow=element('div','','actions');
    btnRow.append(button('Сохранить токен',()=>action(async()=>{
      if(!tokInp.value.trim()){status.textContent='Введите токен бота.';return}
      await call('/onboarding/byob/credentials',{bot_token:tokInp.value.trim()});
      tokInp.value='';await show();status.textContent='Токен зашифрован и сохранён.';
    }),'primary'));
    btnRow.append(button('Проверить токен и webhook',()=>action(async()=>{
      const res=await call('/onboarding/byob/verify');
      diagBox.textContent=res.diagnostic||'Проверка завершена.';
      status.textContent=res.ok?'Webhook подтверждён':'Диагностика обновлена';
    })));
    btnRow.append(button('Создать код привязки',()=>action(async()=>{
      const lk=await call('/onboarding/byob/link-code');
      diagBox.textContent='Отправьте боту в ЛС: '+lk.command+' (действует '+Math.round((lk.expires_in_seconds||600)/60)+' мин)';
      status.textContent='Код привязки создан.';
    })));
    form.append(btnRow,diagBox);tokenCard.append(form);
  }catch(e){
    if(ticket===navVersion)status.textContent=e.message;
  }
}
async function show(ticket=++navVersion){content.replaceChildren();updateProposalBadge();document.querySelectorAll('[data-view]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.view===view)));const moreNav=document.querySelector('#more-nav');if(moreNav)moreNav.dataset.active=String(!['tasks','proposals','plan','documents'].includes(view));const headings={tasks:['Задачи','Текущие задания и учебный список'],proposals:['Предложения','Проверьте задания перед подтверждением'],plan:['Учебный план','Расписание и свободные окна'],documents:['Материалы','Конспекты, документы и файлы'],messages:['Сообщения канала','Недавние сообщения подключённого источника'],chats:['Права чатов','Режимы доступа и черновики ответов'],onboarding:['Подключение бота','Пошаговая настройка своего бота (BYOB)'],schedule:['Учебное время','Настройте доступные часы для занятий'],drafts:['Черновики','Подготовленные ответы для отправки'],cards:['Повторение','Интервальное повторение карточек'],events:['Календарь','Учебные события и расписание'],settings:['Настройки','Подключения и разрешения']};const heading=headings[view]||headings.tasks;document.querySelector('.intro h1').textContent=heading[0];document.querySelector('.intro p').textContent=heading[1];status.textContent='';if(!state){status.textContent='Загружаем…';return}if(view==='plan'){status.textContent='Загружаем план…';try{const plan=await call('/plan');if(ticket!==navVersion)return;status.textContent='Часовой пояс: '+plan.timezone;planHorizonPanel(ticket);const exportCard=base('План в календаре');exportCard.append(element('div','Скачайте снимок недели в .ics. Изменения в Knowly не обновят импортированный календарь автоматически.','meta'),button('Скачать календарь',()=>action(()=>downloadPlan(ticket))));for(const day of plan.days){let c=base(day.plan_date);if(day.daily_metrics){const m=day.daily_metrics;c.append(element('div','Занятия: '+m.scheduled_minutes+' мин · свободные окна: '+m.free_minutes+' мин'+(m.is_overloaded?' · ⚠️ день перегружен':''),'meta'))}if(!day.steps.length)c.append(element('div','Нет запланированных шагов','muted'));for(const step of day.steps){let from=new Date(step.start).toLocaleTimeString('ru-RU',{hour:'2-digit',minute:'2-digit',timeZone:plan.timezone}),to=new Date(step.end).toLocaleTimeString('ru-RU',{hour:'2-digit',minute:'2-digit',timeZone:plan.timezone});let chunkLabel='';if(step.total_chunks_estimated&&step.total_chunks_estimated>1){chunkLabel=' (часть '+step.chunk_index+'/'+step.total_chunks_estimated+(step.is_continuation?' · продолжение':'')+')'}c.append(element('div',from+'–'+to+' · '+step.title+chunkLabel))}if(day.unscheduled&&day.unscheduled.length){for(const u of day.unscheduled){c.append(element('div','⚠️ Не размещено: '+(u.title||'Задача')+' ('+(u.explanation||u.reason)+')','meta'))}}}if(plan.unplanned_count){let warning=base('Остаток на последний день недели');warning.append(element('div','Планировщик не разместил это время в последний день. Часть задач может быть запланирована на другие дни или иметь более поздний срок. Проверьте план, учебные окна и дедлайны.','meta'));for(const item of plan.unplanned){warning.append(element('div',item.title+' · осталось '+item.remaining_minutes+' мин'+(item.explanation?' · '+item.explanation:(item.reason==='deadline_passed'?' · срок прошёл':''))))}if(plan.unplanned_count>plan.unplanned.length)warning.append(element('div','Показано '+plan.unplanned.length+' из '+plan.unplanned_count,'meta'))}}catch(e){if(ticket===navVersion)status.textContent=e.message}return}
if(view==='schedule'){await showSchedule(ticket);return}
if(view==='documents'){youtubeMetadataCard(ticket);await showDocuments(ticket);return}
if(view==='events'){await showCalendars(ticket);return}
if(view==='chats'){await showChatPermissions(ticket);return}
if(view==='onboarding'){await showByobOnboarding(ticket);return}
if(view==='settings'){
  status.textContent='Загружаем настройки…';
  try{
    const cfg=await call('/settings');
    if(ticket!==navVersion)return;
    status.textContent='Настройки аккаунта';
    const nowSec=Math.floor(Date.now()/1000);
    const chatActive=!!(cfg.grants&&cfg.grants.chat);
    const studyActive=!!(cfg.grants&&cfg.grants.study);
    const allActive=chatActive&&studyActive;
    const chatLeft=chatActive?Math.max(0,Math.round((cfg.grants.chat-nowSec)/60)):0;
    const studyLeft=studyActive?Math.max(0,Math.round((cfg.grants.study-nowSec)/60)):0;
    let quick=base('⚡ Продление разрешений ИИ');
    let quickDesc='';
    if(allActive){
      quickDesc='Все разрешения активны (чат: ~'+chatLeft+' мин, материалы: ~'+studyLeft+' мин). Нажмите кнопку ниже, чтобы продлить все таймеры ещё на полный час (60 мин).';
    }else if(chatActive||studyActive){
      quickDesc='Частичные разрешения. Нажмите кнопку ниже, чтобы включить и продлить все разрешения (чат, файлы и учебные материалы) на 1 час.';
    }else{
      quickDesc='Разрешения на облачный ИИ не активны или истекли. Нажмите кнопку ниже, чтобы активировать все разрешения на 1 час для работы бота.';
    }
    quick.append(element('div',quickDesc,'meta'));
    let quickRow=element('div','','actions');
    quickRow.append(button(allActive?'⚡ Продлить всё ещё на 1 час':'⚡ Включить и продлить всё на 1 час',()=>action(async()=>{
      await call('/settings/consent',{enabled:true,confirms_data_processing:true});
      await call('/settings/study-consent',{enabled:true,confirms_data_processing:true});
      try{await call('/settings/voice-consent',{enabled:true,confirms_data_processing:true});}catch(e){}
      await show();
      status.textContent='Все разрешения ИИ успешно продлены на 1 час!';
    }),'primary'));
    if(chatActive||studyActive){
      quickRow.append(button('Отозвать всё',()=>action(async()=>{
        if(!confirm('Отозвать все разрешения на облачный ИИ?'))return;
        await call('/settings/consent',{enabled:false,confirms_data_processing:false});
        await call('/settings/study-consent',{enabled:false,confirms_data_processing:false});
        await show();
        status.textContent='Все разрешения отозваны.';
      })));
    }
    quick.append(quickRow);
    let c=base('Облачный ИИ (чат и задания)');
    c.append(element('div',chatActive?'Groq получает ваши запросы и извлекает задания из чата. Разрешение активно ещё ~'+chatLeft+' мин.':'Groq может получать ваш запрос, связанные задачи и историю. Для файлов используется отдельная обработка. Разрешение для чата и извлечения действует один час.','meta'));
    let row=element('div','','actions');
    if(chatActive){
      row.append(button('⚡ Продлить на 1 час',()=>action(async()=>{
        await call('/settings/consent',{enabled:true,confirms_data_processing:true});
        await show();
        status.textContent='Разрешение для чата продлено на 1 час.';
      }),'primary'));
      row.append(button('Отозвать',()=>action(async()=>{
        if(!confirm('Отозвать все разрешения Groq, включая учебные материалы?'))return;
        await call('/settings/consent',{enabled:false,confirms_data_processing:false});
        await show();
        status.textContent='Разрешение отозвано.';
      })));
    }else{
      row.append(button('Разрешить чат на 1 час',()=>action(async()=>{
        await call('/settings/consent',{enabled:true,confirms_data_processing:true});
        await show();
        status.textContent='Разрешение сохранено на один час.';
      }),'primary'));
    }
    c.append(row);
    studyConsent(cfg);
    voiceConsent(cfg);
    voiceReplySettings(cfg);
    webSearchConsent(cfg);
    youtubeMetadataConsent(cfg);
    pageReadConsent(cfg);
    c=base('Напоминания о повторении');
    const remind=!!cfg.reminder.enabled;
    c.append(element('div',remind?'Включены · после '+cfg.reminder.reminder_time+' ('+cfg.reminder.timezone+')':'Выключены · после включения: 09:00, тихие часы 22:00–08:00 ('+cfg.timezone+')','meta'));
    row=element('div','','actions');
    row.append(button(remind?'Выключить':'Включить',()=>action(async()=>{
      if(!confirm(remind?'Выключить напоминания?':'Включить ежедневные напоминания в этом чате?'))return;
      await call('/settings/reminder',{enabled:!remind,expected_version:cfg.reminder.version});
      await show();
    }),'primary'));
    c.append(row);
    showSources(cfg);
    await showBusinessSettings();
  }catch(e){
    if(ticket===navVersion)status.textContent=e.message;
  }
  return;
}
if(view==='proposals'){await showProposals(ticket,selectedProposalId);return}
if(view==='messages'){await showSourceMessages();return}
if(view==='drafts'){await showMessages(ticket);return}
if(view==='cards'){await showCards(ticket);return}
const items=state[view]||[];if(!items.length)status.textContent=view==='tasks'?'Задач пока нет':'Здесь пока пусто.';
if(view==='tasks'&&state.tasks_hidden)status.textContent='Некоторые задачи скрыты: доступ к их источникам недоступен.';
if(view==='tasks'&&state.pending_proposals_count>0){
  let banner=base('⚡ Новые задания из сообщений');
  banner.className='card feed-proposal-card';
  const pHeader=element('div','','card-tag-row');
  pHeader.append(element('span','⚡ Требует подтверждения','feed-tag tag-proposal'),element('span',state.pending_proposals_count+' предлож.','duration-tag'));
  banner.prepend(pHeader);
  banner.append(element('div','Бот выделил учебные задачи из вашего чата. Подтвердите их, чтобы включить в учебный план.','feed-proposal-desc'));
  let pRow=element('div','','actions');
  pRow.append(button('⚡ Проверить и принять ('+state.pending_proposals_count+')',()=>action(async()=>{view='proposals';navigationEpoch++;await show()}),'primary'));
  banner.append(pRow);
}
if(view==='tasks'&&!items.length&&!state.tasks_hidden&&!state.pending_proposals_count){
  let hero=base('С чего начать');hero.classList.add('welcome');hero.append(element('div','Три простых шага для старта:','meta'));
  let steps=element('ol','','welcome-steps');
  steps.append(element('li','Выбери удобное время для учёбы.'));
  steps.append(element('li','Добавь задачу ниже или отправь её боту.'));
  steps.append(element('li','Открой план и начни заниматься.'));
  hero.append(steps);let heroActions=element('div','','actions');
  heroActions.append(button('Настроить учебное время',()=>action(async()=>{view='schedule';await show()}),'primary'));
  hero.append(heroActions);
}
for(const item of items){let c=base(item.title||item.prompt||'');if(view==='tasks'){
  const tagRow=element('div','','card-tag-row');
  const sub=item.subject||'Общее';
  let subClass='general';
  if(/физик/i.test(sub))subClass='physics';
  else if(/матем|алгебр|геом/i.test(sub))subClass='math';
  tagRow.append(element('span',sub,'subject-tag '+subClass));
  tagRow.append(element('span',`${item.minutes} мин`,'duration-tag'));
  tagRow.append(element('span',item.status==='completed'?'✓ Выполнена':'В плане',item.status==='completed'?'status-tag done':'status-tag active'));
  c.prepend(tagRow);
  const metaRow=element('div','','task-meta-row');
  const dlStr=new Date(item.deadline).toLocaleString('ru-RU',{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',timeZone:state.timezone});
  metaRow.append(element('span','📅 Срок: '+dlStr,'task-deadline-badge'));
  if(item.not_before){
    const nbStr=new Date(item.not_before).toLocaleString('ru-RU',{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',timeZone:state.timezone});
    metaRow.append(element('span','⏳ Не ранее: '+nbStr,'task-deadline-badge'));
  }
  c.append(metaRow);
  studyPanel(c,item);studyPackPanel(c,item);taskCorrectionPanel(c,item,ticket);let row=element('div','','actions');appendClearPostponement(row,item);appendTaskCancellation(row,item);if(item.status==='completed'){row.append(button('Вернуть в план',()=>action(async()=>{if(!confirm('Вернуть задачу в план?'))return;await taskActionWithRetry('restore',item);await refresh()})))}else{row.append(button('✓ Завершить',()=>action(async()=>{if(!confirm('Отметить задачу выполненной?'))return;await taskActionWithRetry('complete',item);await refresh()}),'primary'));let edit=element('details','','edit');edit.append(element('summary','Перенести начало'));let form=element('div','','form'),label=element('label','Начать не раньше, с часовым поясом, например 2026-11-10T18:00:00+05:00'),input=document.createElement('input');label.append(input);form.append(label,element('div','Оставшееся время должно помещаться до срока задачи.','meta'),button('Перенести',()=>action(async()=>{if(!input.value.trim()){status.textContent='Укажите время с часовым поясом.';return}if(!confirm('Перенести начало этой задачи?'))return;await taskActionWithRetry('postpone',item,{not_before:input.value.trim()});await refresh()}),'primary'));edit.append(form);c.append(edit)}c.append(row)}else if(view==='events'){c.append(element('div',new Date(item.start_at*1000).toLocaleString('ru-RU',{timeZone:item.timezone}),'meta'))}}if(view==='tasks'){
  let c=base('Новая задача'),form=element('div','','form');c.append(element('div','Добавь задание вручную — оно появится в твоём списке.','meta'));
  function field(label,type='text'){let box=element('label',label),input=document.createElement('input');input.type=type;box.append(input);form.append(box);return input}
  const title=field('Название задачи'),subject=field('Предмет');subject.value='Общее';
  const minutes=field('Длительность в минутах (5–480)','number');minutes.min='5';minutes.max='480';minutes.value='45';
  const deadline=field('Срок сдачи ('+state.timezone+')','datetime-local');const today=new Intl.DateTimeFormat('en-CA',{timeZone:state.timezone,year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date());const part=name=>Number(today.find(x=>x.type===name).value);const tomorrow=new Date(Date.UTC(part('year'),part('month')-1,part('day')+1));deadline.value=tomorrow.toISOString().slice(0,10)+'T18:00';
  form.append(button('Добавить задачу',()=>action(async()=>{
    if(!title.value.trim()){status.textContent='Укажите название задачи.';return}
    const m=Number(minutes.value);if(!Number.isInteger(m)||m<5||m>480){status.textContent='Укажите от 5 до 480 минут.';return}
    if(!deadline.value){status.textContent='Укажите срок сдачи.';return}
    await createTaskWithRetry({title:title.value.trim(),subject:subject.value.trim()||'Общее',duration_minutes:m,deadline:deadline.value},state.revision);
    title.value='';await refresh();status.textContent='Задача добавлена.';
  }),'primary'));c.append(form);
}
if(view==='tasks'){cancelledTasksPanel(ticket);let row=element('div','','actions');if(page>0)row.append(button('← Назад',()=>action(async()=>{page--;await refresh()})));if(state.has_next)row.append(button('Дальше →',()=>action(async()=>{page++;await refresh()})));content.append(row)}}
document.addEventListener('visibilitychange',()=>{if(document.hidden){pauseHiddenStudyTimer();documentQuestionEpoch++;document.querySelectorAll('.document-answer').forEach(node=>node.replaceChildren());document.querySelectorAll('.source-manual-input').forEach(node=>{node.value=''})}});
function applyTheme(){document.documentElement.dataset.theme=tg?.colorScheme==='dark'?'dark':'light'}applyTheme();tg?.onEvent?.('themeChanged',applyTheme);document.querySelector('#reload').onclick=()=>{if(tg?.initData)action(refresh)};
let pollTimer=null;
async function checkUpdates(){
  if(document.hidden||busy||!tg?.initData)return;
  const active=document.activeElement;
  if(active&&['INPUT','TEXTAREA','SELECT'].includes(active.tagName))return;
  if(content.querySelector('details[open]')&&view!=='tasks')return;
  try{
    const oldRev=state?.revision,oldProps=state?.pending_proposals_count;
    const fresh=await call('/data',{page});
    const changed=fresh.revision!==oldRev||fresh.pending_proposals_count!==oldProps;
    state=fresh;
    updateProposalBadge();
    if(changed&&(view==='tasks'||view==='proposals'||view==='plan')){
      await show();
    }
  }catch{}
}
window.addEventListener('focus',()=>{if(!busy&&tg?.initData)action(refresh)});
if(!pollTimer){pollTimer=setInterval(checkUpdates,7000)}
function closeSidebar(){const sb=document.querySelector('#sidebar'),bd=document.querySelector('#sidebar-backdrop');if(sb){sb.classList.remove('open');sb.setAttribute('aria-hidden','true')}if(bd){bd.classList.remove('open');bd.setAttribute('aria-hidden','true')}}
function openSidebar(){const sb=document.querySelector('#sidebar'),bd=document.querySelector('#sidebar-backdrop');if(sb){sb.classList.add('open');sb.setAttribute('aria-hidden','false')}if(bd){bd.classList.add('open');bd.setAttribute('aria-hidden','false')}}
document.querySelector('#sidebar-open')?.addEventListener('click',openSidebar);
document.querySelector('#sidebar-close')?.addEventListener('click',closeSidebar);
document.querySelector('#sidebar-backdrop')?.addEventListener('click',closeSidebar);
document.addEventListener('keydown',e=>{if(e.key==='Escape')closeSidebar()});
document.querySelectorAll('[data-view]').forEach(b=>b.onclick=()=>{if(!tg?.initData)return;closeSidebar();selectedProposalId=null;view=b.dataset.view;const moreNav=document.querySelector('#more-nav');if(moreNav)moreNav.open=false;navigationEpoch++;const ticket=++navVersion;show(ticket).catch(e=>{if(ticket===navVersion)status.textContent=e.message})});if(!tg?.initData){status.textContent='Откройте приложение из личного чата с ботом.'}else{tg.ready();tg.expand();action(refresh)}
</script></body></html>"""
    return template.replace("NONCE", nonce)
