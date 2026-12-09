'use strict';
const {spawn} = require('node:child_process');
const {createInterface} = require('node:readline');
class Bridge {
  constructor(python, root, stateDir, onMessage, onExit, onError) {
    this.child = spawn(python, ['-m','agent_harness.ide','--workspace',root,'--state-dir',stateDir], {cwd:stateDir, shell:false, env:process.env, stdio:['pipe','pipe','pipe']});
    this.closed = false;
    this.seq = 0;
    this.child.stdin.on('error', onError);
    this.child.on('error', onError);
    this.child.on('exit',(code,signal)=>{this.closed=true;onExit(code,signal);});
    this.child.stderr.on('data',()=>{}); // Drain, do not echo possibly sensitive SDK diagnostics.
    this.reader=createInterface({input:this.child.stdout, crlfDelay:Infinity});
    this.reader.on('line',line=>{try {onMessage(JSON.parse(line));} catch {onError(new Error('Invalid agent protocol message'));}});
  }
  send(op, data={}) {
    if(this.closed || !this.child.stdin.writable) throw new Error('Agent process is closed');
    const id=++this.seq;
    this.child.stdin.write(JSON.stringify({...data,id,op})+'\n');
    return id;
  }
  close(){ if(!this.closed) this.child.stdin.end(); }
}
module.exports={Bridge};
