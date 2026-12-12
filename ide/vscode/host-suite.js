'use strict';
// Runs INSIDE a real VS Code extension host (launched by tests/test_index.py::test_real_vscode_extension_host_uses_vscode_language_providers). Uses VS Code's built-in TypeScript providers,
// the real Python service over bridge.js and language.js; the webview panel and its modal authorize dialog are not driven.
const vscode=require('vscode');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {Bridge}=require('./bridge');
const {language}=require('./language');
const ask=(root,req)=>language(vscode,root,{op:'language',...req});
async function eventually(fn,ms=60000){const end=Date.now()+ms;let last;
  while(Date.now()<end){try{const r=await fn();if(r) return r;}catch(e){last=e;}await new Promise(r=>setTimeout(r,250));}
  throw last||new Error('timed out');}
async function run(){
  const out={vscode:vscode.version,checks:{}};const root=vscode.workspace.workspaceFolders[0].uri.fsPath;
  try{
    // 1. Definition from a line with astral characters: wire positions are code points, VS Code's are UTF-16.
    // TypeScript answers in-file only (partial mode) until its project has loaded: wait for the cross-file answer.
    const def=await eventually(async()=>{const r=await ask(root,{action:'definition',path:'app.ts',line:2,character:17});return r.results.some(x=>x.path==='lib.ts')&&r;});
    assert.deepEqual(def.results,[{path:'lib.ts',line:1,character:17}]);out.checks.definition_utf16=def.results;
    const refs=await ask(root,{action:'references',path:'lib.ts',line:1,character:17});
    out.checks.references=refs.results;
    assert.deepEqual(new Set(refs.results.map(r=>`${r.path}:${r.line}:${r.character}`)),new Set(['lib.ts:1:17','app.ts:1:10','app.ts:2:17']));
    // 2. Unsaved editor change is visible to the providers, and reported dirty with the editor version.
    const doc=await vscode.workspace.openTextDocument(path.join(root,'app.ts'));await vscode.window.showTextDocument(doc);
    const edit=new vscode.WorkspaceEdit();edit.insert(doc.uri,new vscode.Position(doc.lineCount,0),'\nexport function unsavedOnly() {}\n');
    assert.ok(await vscode.workspace.applyEdit(edit));
    const syms=await eventually(async()=>{const r=await ask(root,{action:'symbols',path:'app.ts'});return r.results.some(s=>s.name==='unsavedOnly')&&r;});
    assert.equal(syms.dirty,true);out.checks.unsaved_symbols={version:syms.version,dirty:syms.dirty,names:syms.results.map(s=>s.name)};
    const hidden=await ask(root,{action:'diagnostics',path:'bad.ts'});
    assert.match(hidden.note,/not shown in an editor/);out.checks.diagnostics_hidden_file={count:hidden.results.length,note:hidden.note};
    await vscode.window.showTextDocument(await vscode.workspace.openTextDocument(path.join(root,'bad.ts')),{preview:false,viewColumn:vscode.ViewColumn.Beside});
    const diags=await eventually(async()=>{const r=await ask(root,{action:'diagnostics',path:'bad.ts'});return r.results.length&&r;});
    out.checks.diagnostics=diags.results.map(d=>({line:d.line,severity:d.severity,source:d.source}));
    assert.equal(diags.results[0].severity,'error');
    await vscode.window.showTextDocument(doc);await vscode.commands.executeCommand('workbench.action.files.revert');
    // 3. Agent run through the real service: the scripted (MOCK) model calls code_intel; the service asks this host.
    process.env.AGENT_HARNESS_FIXTURE_PROVIDER='1';
    const state=fs.mkdtempSync(path.join(process.env.HOST_TMP,'state-'));
    const seen=[];let bridge;
    const finished=await new Promise((resolve,reject)=>{
      const timer=setTimeout(()=>reject(new Error('agent run timed out')),60000);
      bridge=new Bridge(process.env.PYTHON,root,state,m=>{
        if(m.event==='ide_request'){seen.push({action:m.action,path:m.path,line:m.line,character:m.character});
          ask(root,m).then(r=>bridge.send('ide_response',{request:m.id,ok:true,result:r}),e=>bridge.send('ide_response',{request:m.id,ok:false,error:String(e.message||e)}));return;}
        if(m.event==='reply'&&m.id===1) bridge.send('start',{provider:'fixture',model:process.env.FIXTURE,task:'find greet',mode:'inspect'});
        if(m.event==='reply'&&m.ok===false){clearTimeout(timer);reject(new Error(m.error));}
        if(m.event==='finished'){clearTimeout(timer);resolve(m);}
      },code=>{},e=>{clearTimeout(timer);reject(e);});
      bridge.send('hello',{capabilities:['language','documents','fs_events']});
    });
    bridge.close();
    out.checks.agent_run={status:finished.status,run_id:finished.run_id,state_dir:state,ide_requests:seen};
    assert.equal(finished.status,'unverified');  // final status of a run with no verification commandassert.equal(seen.length,1);
    out.ok=true;
  }catch(e){out.ok=false;out.error=String(e&&e.stack||e);}
  fs.writeFileSync(process.env.HOST_RESULT,JSON.stringify(out,null,1));
  if(!out.ok) throw new Error(out.error);
}
module.exports={run};
