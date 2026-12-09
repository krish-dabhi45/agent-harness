'use strict';
// Answers the Python service's language requests with VS Code's installed providers (in-memory documents, so unsaved
// edits are included). Wire positions: 1-based line, 1-based character in Unicode code points; VS Code: 0-based UTF-16.
const path=require('node:path');
const MAX=200;
function cpToUtf16(text,cp){return Array.from(text).slice(0,cp).join('').length;}
function utf16ToCp(text,units){return Array.from(text.slice(0,units)).length;}
function within(root,p){const r=path.relative(root,p);return r&&!r.startsWith('..')&&!path.isAbsolute(r)?r.split(path.sep).join('/'):null;}
async function language(vscode,root,req){
  const rel=String(req.path||'');
  const abs=path.resolve(root,rel);
  if(within(root,abs)!==rel) throw new Error('path outside the workspace');
  const uri=vscode.Uri.file(abs);
  const doc=await vscode.workspace.openTextDocument(uri);
  const docs=new Map([[uri.toString(),doc]]);
  const lineText=async(u,line)=>{let d=docs.get(u.toString());if(!d){d=await vscode.workspace.openTextDocument(u);docs.set(u.toString(),d);}return line<d.lineCount?d.lineAt(line).text:'';};
  const out=async(u,p)=>{const r=u.scheme==='file'&&within(root,u.fsPath);if(!r) return {external:path.basename(u.fsPath||String(u)),line:p.line+1};return {path:r,line:p.line+1,character:utf16ToCp(await lineText(u,p.line),p.character)+1};};
  let pos;
  if(['definition','references','hover'].includes(req.action)){
    if(!(Number.isInteger(req.line)&&req.line>=1&&req.line<=doc.lineCount&&Number.isInteger(req.character)&&req.character>=1)) throw new Error('position outside the document');
    pos=new vscode.Position(req.line-1,cpToUtf16(doc.lineAt(req.line-1).text,req.character-1));
  }
  let results;
  if(req.action==='definition'||req.action==='references'){
    const raw=await vscode.commands.executeCommand(req.action==='definition'?'vscode.executeDefinitionProvider':'vscode.executeReferenceProvider',uri,pos)||[];
    results=[];
    for(const l of raw.slice(0,MAX)) results.push(await out(l.uri||l.targetUri,(l.range||l.targetSelectionRange||l.targetRange).start));
  }else if(req.action==='symbols'){
    const raw=await vscode.commands.executeCommand('vscode.executeDocumentSymbolProvider',uri)||[];
    results=[];
    const walk=async(items,container)=>{for(const s of items){if(results.length>=MAX) return;const o=await out(uri,(s.selectionRange||(s.location&&s.location.range)||s.range).start);
      results.push({name:s.name,kind:vscode.SymbolKind[s.kind]??s.kind,line:o.line,character:o.character,container:container||s.containerName||null});if(s.children) await walk(s.children,s.name);}};
    await walk(raw,null);
  }else if(req.action==='hover'){
    const raw=await vscode.commands.executeCommand('vscode.executeHoverProvider',uri,pos)||[];
    results={text:raw.flatMap(h=>h.contents).map(c=>typeof c==='string'?c:(c&&c.value)||'').join('\n').slice(0,8000)};
  }else if(req.action==='diagnostics'){
    results=[];
    for(const d of vscode.languages.getDiagnostics(uri).slice(0,MAX)){const o=await out(uri,d.range.start);
      results.push({line:o.line,character:o.character,severity:['error','warning','information','hint'][d.severity]||'unknown',message:String(d.message).slice(0,2000),source:d.source||null,code:d.code&&typeof d.code==='object'?d.code.value:(d.code??null)});}
  }else throw new Error('unsupported action');
  // Seen in a real host: VS Code's TypeScript extension computes diagnostics only for files shown in an editor.
  const shown=((vscode.window&&vscode.window.visibleTextEditors)||[]).some(e=>e.document.uri.toString()===uri.toString());
  const note=req.action==='diagnostics'&&!shown?'file is not shown in an editor; VS Code language extensions often report diagnostics only for visible files, so an empty list is not proof of no errors':undefined;
  return {version:doc.version,dirty:doc.isDirty,results,...(note?{note}:{})};
}
module.exports={language,cpToUtf16,utf16ToCp,within};
