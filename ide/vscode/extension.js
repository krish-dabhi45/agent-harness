'use strict';
const vscode=require('vscode');
const fs=require('node:fs');
const crypto=require('node:crypto');
const path=require('node:path');
const {Bridge}=require('./bridge');
const {language,within}=require('./language');
let current;
function activate(context){
  context.subscriptions.push(vscode.commands.registerCommand('agentHarness.open',async()=>{
    if(!vscode.workspace.isTrusted) return vscode.window.showErrorMessage('Trust this workspace before starting the agent.');
    const folders=vscode.workspace.workspaceFolders||[];
    if(folders.length!==1||folders[0].uri.scheme!=='file') return vscode.window.showErrorMessage('Open one local workspace folder.');
    if(current){current.reveal();return;}
    const root=folders[0].uri.fsPath;
    const conf=vscode.workspace.getConfiguration('agentHarness');
    const state=context.globalStorageUri.fsPath;fs.mkdirSync(state,{recursive:true,mode:0o700});
    const panel=vscode.window.createWebviewPanel('agentHarness','Agent Harness',vscode.ViewColumn.Beside,{enableScripts:true,retainContextWhenHidden:true,localResourceRoots:[vscode.Uri.joinPath(context.extensionUri,'media')]});
    current=panel;
    const nonce=crypto.randomBytes(18).toString('base64');
    const resource=n=>panel.webview.asWebviewUri(vscode.Uri.joinPath(context.extensionUri,'media',n));
    panel.webview.html=`<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src ${panel.webview.cspSource}; script-src 'nonce-${nonce}';"><link rel="stylesheet" href="${resource('style.css')}"></head><body><h1>Agent Harness <small>0.2</small></h1><p id="connection" role="status">Connecting…</p><label>Provider<select id="provider"><option>openai</option><option>anthropic</option></select></label><label>Model ID<input id="model" list="models" placeholder="Exact API model ID"><datalist id="models"></datalist></label><div class="buttons"><button id="loadModels">Load models from endpoint</button></div><label>Task<textarea id="task" rows="6" placeholder="Describe the task and acceptance criteria"></textarea></label><label>Image path (optional, workspace-relative)<input id="image"></label><label><input type="checkbox" id="write"> Allow workspace edits</label><label><input type="checkbox" id="web"> Enable web search and fetch (Exa, Parallel)</label><label>Execution<select id="execution"><option value="disabled">Disabled (default)</option><option value="sandbox">Sandbox — bubblewrap, no network (recommended)</option><option value="docker">Docker (requires local image)</option><option value="trusted-local">Trusted local — NOT sandboxed</option></select></label><label>Docker image<input id="docker"></label><label>Verification argv (JSON array)<input id="verify" placeholder='["python", "-m", "pytest"]'></label><label>Pause after turns (optional)<input type="number" id="pause" min="1" max="20"></label><div class="buttons"><button id="start" disabled>Run</button><button id="cancel" disabled>Cancel</button></div><label>Run ID<input id="rid"></label><div class="buttons"><button id="inspect">Inspect</button><button id="resume">Resume paused</button></div><h2>Execution trace</h2><pre id="trace" aria-live="polite"></pre><script nonce="${nonce}" src="${resource('panel.js')}"></script></body></html>`;
    let disposed=false, bridge;
    const post=m=>{if(!disposed) panel.webview.postMessage(m);};
    let busy=false, awaiting=new Map();
    function send(op,data){const id=bridge.send(op,data);awaiting.set(id,op);return id;}
    const receive=m=>{
      // Service -> extension host requests (language providers); answered here, never shown to the webview.
      if(m.event==='ide_request'){
        const answer=(ok,x)=>{try{bridge.send('ide_response',ok?{request:m.id,ok,result:x}:{request:m.id,ok,error:String(x&&x.message||x).slice(0,300)});}catch{}};
        if(m.op!=='language') answer(false,'unsupported request'); else language(vscode,root,m).then(r=>answer(true,r),e=>answer(false,e));
        return;
      }
      if(m.event==='reply'){
        const op=awaiting.get(m.id);awaiting.delete(m.id);
        if((op==='start'||op==='resume')&&!m.ok) busy=false;
        if(op==='hello'&&m.ok) post({event:'ready'});
      }
      if(m.event==='finished') busy=false;
      post(m);post({event:'busy',value:busy});
    };
    const onError=()=>post({event:'fatal',error:'Python agent process error. Check interpreter setting and package installation.'});
    panel.webview.onDidReceiveMessage(async m=>{
      try{
        if(!m||typeof m.op!=='string') return;
        if(m.op==='ready'){
          post({event:'config',models:{openai:conf.get('openaiModel'),anthropic:conf.get('anthropicModel')}});
          if(!bridge){bridge=new Bridge(conf.get('python'),root,state,receive,(c,s)=>{busy=false;post({event:'fatal',error:`Agent exited (${c??s}). Reopen panel to restart.`});},onError);send('hello',{capabilities:['language','documents','fs_events']});watch();}return;
        }
        if(!bridge) throw new Error('Agent not ready');
        if(m.op==='cancel'){send('cancel',{});return;}
        if(m.op==='inspect'){send('inspect',{run_id:String(m.run_id||'')});return;}
        if(m.op==='models'){send('models',{provider:m.provider==='anthropic'?'anthropic':'openai',refresh:true});return;}
        if(!['start','resume'].includes(m.op)||busy) return;
        if(!vscode.workspace.isTrusted) throw new Error('Workspace is not trusted');
        if(vscode.workspace.textDocuments.some(d=>d.isDirty&&d.uri.scheme==='file'&&d.uri.fsPath.startsWith(root+path.sep))) throw new Error('Save workspace files before running.');
        const data={provider:m.provider,model:m.model,task:m.task,images:m.image?[m.image]:[],allow_write:m.write===true,web_search:m.web===true,execution:m.execution,docker_image:m.docker||null,run_id:m.run_id};
        const ls=conf.get('languageServer');if(ls&&typeof ls==='object'&&Array.isArray(ls.command)) data.language_server=ls;
        if(m.op==='resume'){delete data.images;delete data.task;}
        else if(m.verify) data.verify=JSON.parse(m.verify);
        if(m.pause) data.pause_after_turns=Number(m.pause);
        busy=true;post({event:'busy',value:true});
        const choice=await vscode.window.showWarningMessage(`Send relevant workspace content to ${data.provider}? ${data.web_search?'Web search queries and URLs to fetch will be sent to Exa and Parallel (anonymous). ':''}${data.allow_write?'Agent may change files. ':''}${data.execution==='trusted-local'?'Commands run with FULL host user permissions. ':data.execution==='docker'?'Commands use configured Docker image. ':data.execution==='sandbox'?'Commands run in the bubblewrap sandbox (workspace writable, no network). ':''}`,{modal:true},'Authorize run');
        if(choice!=='Authorize run'||disposed){busy=false;post({event:'busy',value:false});return;}
        data.confirm_execution=data.execution!=='disabled';send(m.op,data);
      }catch(e){busy=false;post({event:'error',error:String(e.message||e)});post({event:'busy',value:false});}
    });
    // Editor document versions/unsaved state and file events for the service (debounced notifications, no replies).
    const subs=[];
    function watch(){
      const notify=(op,data)=>{try{if(bridge&&!bridge.closed) bridge.send(op,data);}catch{}};
      const docs=new Map(),closed=new Set();let docTimer,fsTimer;const fsPaths=new Set();
      const queueDoc=(d,isClosed)=>{if(d.uri.scheme!=='file'||!within(root,d.uri.fsPath)) return;const p=d.uri.fsPath;
        if(isClosed){docs.delete(p);closed.add(p);}else{closed.delete(p);docs.set(p,{path:p,version:d.version,dirty:d.isDirty});}
        clearTimeout(docTimer);docTimer=setTimeout(()=>{notify('documents',{docs:[...docs.values()],closed:[...closed]});docs.clear();closed.clear();},150);};
      const queueFs=u=>{if(u.scheme!=='file') return;fsPaths.add(u.fsPath);clearTimeout(fsTimer);fsTimer=setTimeout(()=>{notify('fs_changed',{paths:[...fsPaths]});fsPaths.clear();},100);};
      const w=vscode.workspace.createFileSystemWatcher(new vscode.RelativePattern(root,'**/*'));
      subs.push(w,w.onDidCreate(queueFs),w.onDidChange(queueFs),w.onDidDelete(queueFs),
        vscode.workspace.onDidOpenTextDocument(d=>queueDoc(d)),vscode.workspace.onDidChangeTextDocument(e=>queueDoc(e.document)),
        vscode.workspace.onDidSaveTextDocument(d=>queueDoc(d)),vscode.workspace.onDidCloseTextDocument(d=>queueDoc(d,true)));
      vscode.workspace.textDocuments.forEach(d=>queueDoc(d));
    }
    panel.onDidDispose(()=>{disposed=true;current=undefined;subs.forEach(x=>x.dispose());if(bridge)bridge.close();});
  }));
}
function deactivate(){if(current)current.dispose();}
module.exports={activate,deactivate};
