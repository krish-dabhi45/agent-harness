'use strict';
// Node tests for the extension's bridge and language translation. Each former file keeps its own block scope.
{ // bridge (real Node -> Python service transport)
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const os=require('node:os');
const path=require('node:path');
const {Bridge}=require('./bridge');
test('Node bridge exchanges real JSON messages with Python service',async()=>{
  const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'harness-bridge-'));
  const repo=path.join(tmp,'repo');const state=path.join(tmp,'state');fs.mkdirSync(repo);fs.mkdirSync(state);
  process.env.PYTHONPATH=path.resolve(__dirname,'../../src');
  delete process.env.OPENAI_API_KEY;
  let b;
  try{
    await new Promise((resolve,reject)=>{
      const timer=setTimeout(()=>reject(new Error('bridge timeout')),8000);
      b=new Bridge(process.env.PYTHON||'python',repo,state,m=>{
        try{
          if(m.id===1){assert.equal(m.protocol,1);b.send('start',{task:'test',provider:'openai',model:'fixture'});}
          if(m.id===2){assert.equal(m.ok,false);assert.match(m.error,/OPENAI_API_KEY/);b.close();}
        }catch(e){clearTimeout(timer);reject(e);}
      },(code)=>{clearTimeout(timer);if(code===0&&b.seq===2)resolve();else reject(new Error('unexpected exit '+code));},e=>{clearTimeout(timer);reject(e);});
      b.send('hello');
    });
  }finally{if(b&&!b.closed)b.close();fs.rmSync(tmp,{recursive:true,force:true});}
});
}
{ // language (MOCK VS Code API)
// MOCK test: a minimal fake of the VS Code API checks request/result translation (positions, encodings, shapes).
// It does not prove behaviour inside a real VS Code extension host.
const test=require('node:test');
const assert=require('node:assert');
const path=require('node:path');
const {language,cpToUtf16,utf16ToCp}=require('./language');
const root=path.resolve('/ws');  // native: D:\\ws on Windows
const W=(...p)=>path.join(root,...p);
class Position{constructor(line,character){this.line=line;this.character=character;}}
const Uri={file:p=>({fsPath:p,scheme:'file',toString(){return 'file://'+p;}})};
const files={[W('a.ts')]:['const s = "😀";','greet(s);','function greet(x: string) {}'],[W('lib','b.ts')]:['export const 😀x = 1; export function far() {}']};
function fake(calls){
  return {Position,Uri,SymbolKind:{11:'Function',12:'Variable'},
    workspace:{openTextDocument:async u=>{const lines=files[u.fsPath];if(!lines) throw new Error('missing '+u.fsPath);return {lineCount:lines.length,lineAt:i=>({text:lines[i]}),version:5,isDirty:true};}},
    commands:{executeCommand:async(name,uri,pos)=>{calls.push([name,uri.fsPath,pos&&[pos.line,pos.character]]);
      if(name==='vscode.executeDefinitionProvider') return [{targetUri:Uri.file(W('lib','b.ts')),targetSelectionRange:{start:new Position(0,37)}},{uri:Uri.file('/usr/lib/lib.d.ts'),range:{start:new Position(9,0)}}];
      if(name==='vscode.executeReferenceProvider') return [{uri:Uri.file(W('a.ts')),range:{start:new Position(1,0)}}];
      if(name==='vscode.executeDocumentSymbolProvider') return [{name:'greet',kind:11,selectionRange:{start:new Position(2,9)},children:[{name:'x',kind:12,selectionRange:{start:new Position(2,15)}}]}];
      if(name==='vscode.executeHoverProvider') return [{contents:[{value:'function greet(x: string): void'},'plain']}];}},
    languages:{getDiagnostics:()=>[{range:{start:new Position(0,13)},severity:0,message:'bad',source:'ts',code:{value:2322}}]}};
}
test('code point <-> UTF-16 conversion around astral characters',()=>{
  const t='const s = "😀"; x';
  assert.strictEqual(cpToUtf16(t,t.length),t.length);
  assert.strictEqual(cpToUtf16(t,Array.from(t).indexOf('x')),t.indexOf('x'));
  assert.strictEqual(utf16ToCp(t,t.indexOf('x')),Array.from(t).indexOf('x'));
});
test('requests map to VS Code providers and results back to workspace positions',async()=>{
  const calls=[];const vscode=fake(calls);
  const def=await language(vscode,root,{action:'definition',path:'a.ts',line:2,character:1});
  assert.deepStrictEqual(calls[0],['vscode.executeDefinitionProvider',W('a.ts'),[1,0]]);
  assert.deepStrictEqual(def,{version:5,dirty:true,results:[{path:'lib/b.ts',line:1,character:37},{external:'lib.d.ts',line:10}]});
  const refs=await language(vscode,root,{action:'references',path:'a.ts',line:3,character:10});
  assert.deepStrictEqual(refs.results,[{path:'a.ts',line:2,character:1}]);
  const sym=await language(vscode,root,{action:'symbols',path:'a.ts'});
  assert.deepStrictEqual(sym.results.map(s=>[s.name,s.kind,s.container]),[['greet','Function',null],['x','Variable','greet']]);
  const hover=await language(vscode,root,{action:'hover',path:'a.ts',line:3,character:10});
  assert.strictEqual(hover.results.text,'function greet(x: string): void\nplain');
  const diag=await language(vscode,root,{action:'diagnostics',path:'a.ts'});
  assert.deepStrictEqual(diag.results,[{line:1,character:13,severity:'error',message:'bad',source:'ts',code:2322}]);
});
test('paths outside the workspace and positions outside the document are refused',async()=>{
  const vscode=fake([]);
  await assert.rejects(language(vscode,root,{action:'symbols',path:'../etc/passwd'}),/outside the workspace/);
  await assert.rejects(language(vscode,root,{action:'definition',path:'a.ts',line:99,character:1}),/outside the document/);
});
}
