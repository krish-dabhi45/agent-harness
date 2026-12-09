'use strict';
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
