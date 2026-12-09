'use strict';
const api=acquireVsCodeApi();
const $=id=>document.getElementById(id);
let models={},connected=false,busy=false;
function controls(){ $('loadModels').disabled=!connected;$('start').disabled=!connected||busy;$('cancel').disabled=!connected||!busy;$('resume').disabled=!connected||busy;$('inspect').disabled=!connected; }
function append(text){const p=$('trace');p.textContent=(p.textContent+text).slice(-120000);p.scrollTop=p.scrollHeight;}
function submit(op){api.postMessage({op,provider:$('provider').value,model:$('model').value.trim(),task:$('task').value,image:$('image').value.trim(),write:$('write').checked,web:$('web').checked,execution:$('execution').value,docker:$('docker').value.trim(),verify:$('verify').value.trim(),pause:$('pause').value,run_id:$('rid').value.trim()});}
$('start').onclick=()=>submit('start');$('resume').onclick=()=>submit('resume');$('cancel').onclick=()=>api.postMessage({op:'cancel'});$('inspect').onclick=()=>api.postMessage({op:'inspect',run_id:$('rid').value.trim()});
$('provider').onchange=()=>{$('model').value=models[$('provider').value]||'';$('models').replaceChildren();};
$('loadModels').onclick=()=>api.postMessage({op:'models',provider:$('provider').value});
window.addEventListener('message',({data:m})=>{
  if(m.event==='ready'){connected=true;$('connection').textContent='Connected';}
  else if(m.event==='config'){models=m.models;$('model').value=models[$('provider').value]||'';}
  else if(m.event==='busy'){busy=m.value;}
  else if(m.event==='fatal'){connected=false;$('connection').textContent='Disconnected';append('\n'+m.error+'\n');}
  else if(m.event==='error'||(m.event==='reply'&&!m.ok)){append('\nError: '+m.error+'\n');}
  else if(m.event==='reply'&&m.models){const list=$('models');list.replaceChildren(...m.models.map(x=>{const o=document.createElement('option');o.value=x.id;return o;}));append('\n'+m.models.length+' models at '+m.endpoint.base_url+'\n');}
  else if(m.event==='reply'&&m.run_id){$('rid').value=m.run_id;append('\nRun '+m.run_id+(m.context?' — context '+m.context.window+' tokens ('+m.context.source+')':'')+'\n');}
  else if(m.event==='run_event'){append(m.kind==='text'?m.data:'\n['+m.kind+'] '+JSON.stringify(m.data)+'\n');}
  else if(m.event==='finished'){append('\nFinished: '+m.status+' — '+m.reason+'\n');}
  else if(m.event==='reply'&&m.summary){append('\n'+JSON.stringify(m,null,2)+'\n');}
  controls();
});
controls();api.postMessage({op:'ready'});
