'use strict';
const $ = id => document.getElementById(id);
async function api(url, data) {
  const r = await fetch(url, {method: data === undefined ? 'GET' : 'POST', headers: {'Content-Type':'application/json'}, body: data === undefined ? undefined : JSON.stringify(data)});
  const j = await r.json(); if (!r.ok || j.ok === false) throw new Error(j.error || 'Request failed'); return j;
}
function status(id, msg) { if ($(id)) $(id).textContent = msg; }
function renderAccounts(accounts, selected) {
  const s = $('accountSelect'); s.replaceChildren();
  const empty = document.createElement('option'); empty.value=''; empty.textContent=accounts.length?'Choose account':'No connected accounts'; s.append(empty);
  accounts.forEach(name => { const o=document.createElement('option'); o.value=name; o.textContent='@'+name; s.append(o); });
  s.value = selected || '';
  status('accountStatus', selected ? '@'+selected : 'Not connected');
}
function renderLogs(logs) { const box=$('liveLogs'); box.replaceChildren(); if(!logs.length){box.textContent='Waiting for activity...';return;} logs.forEach(x=>{const p=document.createElement('p');p.textContent=`[${x.time}] ${x.message}`;box.append(p);}); box.scrollTop=box.scrollHeight; }
function getMessages(){return $('messages').value.split(/[\n,]/).map(x=>x.trim()).filter(Boolean);}
function preview(){const m=getMessages();$('messagePreview').textContent=m.length?m.map((x,i)=>`${i+1}. ${x}`).join('\n'):'Enter messages to preview.';$('sendBatchPreview').textContent=m.slice(0,5).map((x,i)=>`${i+1}. ${x}`).join('\n')||'Enter messages to prepare a batch.';}
async function login(){const sid=$('sessionId').value.trim();if(!sid)return status('loginStatus','Enter a session ID.');$('loginBtn').disabled=true;try{const r=await api('/api/login',{sessionid:sid});$('sessionId').value='';status('loginStatus',`Connected @${r.account}.`);await refresh();}catch(e){status('loginStatus',e.message);}finally{$('loginBtn').disabled=false;}}
async function logout(){try{await api('/api/logout',{account:$('accountSelect').value});status('loginStatus','Account disconnected.');await refresh();}catch(e){status('loginStatus',e.message);}}
async function saveGroups(){try{const r=await api('/api/config',{thread_ids:$('threadIds').value,locked_names:$('lockedNames').value,interval:Number($('interval').value)});status('groupStatus',`${r.count} group(s) saved. IDs and names are paired by position.`);return true;}catch(e){status('groupStatus',e.message);return false;}}
async function savePlanner(){try{const r=await api('/api/planner',{messages:$('messages').value,message_type:$('messageType').value,min_delay:Number($('minDelay').value),max_delay:Number($('maxDelay').value)});status('plannerStatus',`${r.count} message template(s) saved.`);}catch(e){status('plannerStatus',e.message);}}
async function start(){if(!await saveGroups())return;try{await api('/api/start',{});status('monitorStatus','ON');await refresh();}catch(e){status('monitorStatus',e.message);}}
async function stop(){try{await api('/api/stop',{});status('monitorStatus','OFF');await refresh();}catch(e){status('monitorStatus',e.message);}}
let loadedAccountConfig = Symbol('not-loaded');
async function refresh(){
  try {
    const [s,c] = await Promise.all([api('/api/state'), api('/api/config')]);
    renderAccounts(s.accounts || [], s.active_account);
    status('monitorStatus', s.monitor_running ? 'ON' : 'OFF');
    const accountKey = s.active_account || '';
    // Only replace editable fields when the selected account changes, not on every poll.
    if (loadedAccountConfig !== accountKey) {
      $('interval').value = c.interval || 15;
      $('threadIds').value = (c.groups || []).map(g => g.thread_id).join(', ');
      $('lockedNames').value = (c.groups || []).map(g => g.locked_name).join(', ');
      const p = c.planner || {};
      $('messages').value = (p.messages || []).join('\n');
      $('messageType').value = p.message_type || 'sequential';
      $('minDelay').value = p.min_delay || 6;
      $('maxDelay').value = p.max_delay || 7;
      loadedAccountConfig = accountKey;
      preview();
    }
    const names = Object.entries(s.current_names || {});
    $('currentNames').textContent = names.length ? names.map(([id,n]) => `${id}: ${n}`).join('\n') : '—';
    renderLogs(s.logs || []);
  } catch(e) { console.error(e); }
}

async function selectAccount(){try{await api('/api/account/select',{account:$('accountSelect').value});status('loginStatus','Active account switched.');await refresh();}catch(e){status('loginStatus',e.message);}}
async function copyMessages(){try{await navigator.clipboard.writeText(getMessages().join('\n'));status('plannerStatus','Copied message templates.');}catch(e){status('plannerStatus','Clipboard permission unavailable.');}}
async function clearLogs(){await api('/api/logs/clear',{});renderLogs([]);}
document.addEventListener('DOMContentLoaded',()=>{
 $('loginBtn').addEventListener('click',login);$('logoutBtn').addEventListener('click',logout);$('accountSelect').addEventListener('change',selectAccount);
 $('saveConfigBtn').addEventListener('click',saveGroups);$('startBtn').addEventListener('click',start);$('stopBtn').addEventListener('click',stop);
 $('savePlannerBtn').addEventListener('click',savePlanner);$('previewBtn').addEventListener('click',preview);$('copyBtn').addEventListener('click',copyMessages);$('messages').addEventListener('input',preview);$('clearLogsBtn').addEventListener('click',clearLogs);
 refresh();setInterval(refresh,3000);
});
