(function(){
'use strict';
const root=document.documentElement;
const sidebar=document.getElementById('sidebar');
const menuButton=document.getElementById('menuButton');
const routes=['overview','configuration','tasks','task-detail','history'];
const HEALTH_TIMEOUT_MS=10000;
let theme=root.dataset.theme;
let healthRequest=0;
let lastHealthyAt=null;
const healthBadge=document.getElementById('healthBadge');
const healthMessage=document.getElementById('healthMessage');
const healthTime=document.getElementById('healthTime');

function setTheme(value){
  theme=value;
  root.dataset.theme=value;
  try{localStorage.setItem('harness-ui-theme',value)}catch(error){}
  const button=document.getElementById('themeButton');
  button.textContent=value==='light'?'Dark theme':'Light theme';
  button.setAttribute('aria-label','Switch to '+(value==='light'?'dark':'light')+' theme');
}
function route(){
  const requested=(location.hash||'#overview').slice(1);
  const active=routes.includes(requested)?requested:'overview';
  routes.forEach(name=>document.getElementById('page-'+name).classList.toggle('active',name===active));
  document.querySelectorAll('[data-route]').forEach(link=>{
    if(link.dataset.route===active)link.setAttribute('aria-current','page');
    else link.removeAttribute('aria-current');
  });
  document.getElementById('breadcrumb').textContent='Workspace / '+active.replace('-',' ').replace(/\b\w/g,char=>char.toUpperCase());
  closeMenu(false);
  window.scrollTo(0,0);
}
function closeMenu(returnFocus){
  sidebar.classList.remove('open');
  menuButton.setAttribute('aria-expanded','false');
  menuButton.setAttribute('aria-label','Open navigation');
  if(returnFocus)menuButton.focus();
}
function formatTime(date){return new Intl.DateTimeFormat(undefined,{hour:'numeric',minute:'2-digit',second:'2-digit'}).format(date)}
function setHealthState(kind,message,date){
  healthBadge.className='status '+kind;
  healthBadge.textContent=kind==='connected'?'Responding':kind==='unavailable'?'Unavailable':'Unknown';
  healthMessage.textContent=message;
  if(date)healthTime.textContent=formatTime(date);
}
async function refreshHealth(){
  const request=++healthRequest;
  const started=new Date();
  const controller=new AbortController();
  const timeout=window.setTimeout(()=>controller.abort(),HEALTH_TIMEOUT_MS);
  const button=document.getElementById('refreshHealth');
  button.disabled=true;
  button.textContent='Checking...';
  try{
    const response=await fetch('/health',{method:'GET',headers:{Accept:'application/json'},cache:'no-store',signal:controller.signal});
    if(!response.ok)throw new Error('The health endpoint returned HTTP '+response.status+'.');
    const data=await response.json();
    if(request!==healthRequest)return;
    if(data.status!=='ok'||data.service!=='agent-harness-control-plane')throw new Error('The health response did not match the Control Plane contract.');
    lastHealthyAt=started;
    setHealthState('connected','The local web service responded. This confirms process liveness only, not Runtime availability.',started);
  }catch(error){
    if(request!==healthRequest)return;
    const detail=(controller.signal.aborted?'The health request timed out after 10 seconds':error instanceof Error?error.message:'The health request failed.').replace(/[.]$/,'');
    if(lastHealthyAt){
      healthBadge.className='status unknown';
      healthBadge.textContent='Stale';
      healthMessage.textContent='The latest check failed ('+detail+'). Showing the last successful process health observation; Runtime status remains unknown.';
      healthTime.textContent=formatTime(lastHealthyAt)+' (last successful check)';
    }else{
      setHealthState('unknown','Health could not be confirmed: '+detail+' Runtime status remains unknown.',started);
    }
  }finally{
    window.clearTimeout(timeout);
    if(request===healthRequest){button.disabled=false;button.textContent='Refresh status'}
  }
}
function initDraft(){
  const input=document.getElementById('instructionDraft');
  const preview=document.getElementById('draftPreview');
  const state=document.getElementById('draftState');
  function render(saved){
    const text=input.value;
    preview.textContent=text||'No local draft text.';
    state.textContent=text?(saved?'Saved in this browser only':'Unsaved local edits'):'No local draft';
  }
  try{input.value=localStorage.getItem('harness-ui-instruction-draft')||''}catch(error){}
  render(true);
  input.addEventListener('input',()=>{
    render(false);
    try{localStorage.setItem('harness-ui-instruction-draft',input.value);render(true)}catch(error){state.textContent='Draft stays in this page; browser storage is unavailable'}
  });
  document.getElementById('clearDraft').addEventListener('click',()=>{
    input.value='';
    try{localStorage.removeItem('harness-ui-instruction-draft')}catch(error){}
    render(true);
    input.focus();
  });
}

document.getElementById('themeButton').textContent=theme==='light'?'Dark theme':'Light theme';
document.getElementById('themeButton').setAttribute('aria-label','Switch to '+(theme==='light'?'dark':'light')+' theme');
document.getElementById('themeButton').addEventListener('click',()=>setTheme(theme==='light'?'dark':'light'));
menuButton.addEventListener('click',()=>{
  const open=sidebar.classList.toggle('open');
  menuButton.setAttribute('aria-expanded',String(open));
  menuButton.setAttribute('aria-label',open?'Close navigation':'Open navigation');
});
document.addEventListener('keydown',event=>{if(event.key==='Escape'&&sidebar.classList.contains('open'))closeMenu(true)});
if(!location.hash)history.replaceState(null,'','#overview');
window.addEventListener('hashchange',route);
document.querySelectorAll('[data-route]').forEach(link=>link.addEventListener('click',()=>closeMenu(false)));
route();
initDraft();
document.getElementById('refreshHealth').addEventListener('click',refreshHealth);
refreshHealth();
})();
