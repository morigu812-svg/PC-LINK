'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const source=fs.readFileSync(require('node:path').join(__dirname,'../web/app.js'),'utf8');
const block=source.slice(source.indexOf('class RawFrameAssembler{'),source.indexOf('function rawCanvas(){'));
const context=vm.createContext({ArrayBuffer,Uint8Array});
vm.runInContext(block+';this.Assembler=RawFrameAssembler;',context);
test('RGB bytes remain unchanged across chunks',()=>{
  const a=new context.Assembler();
  a.begin({width:2,height:1,bytes:6});
  assert.equal(a.append(Uint8Array.from([1,2,3]).buffer),null);
  const frame=a.append(Uint8Array.from([4,5,6]).buffer);
  assert.deepEqual([...frame.pixels],[1,2,3,4,5,6]);
});
test('invalid dimensions and frame overruns are rejected',()=>{
  const a=new context.Assembler();
  assert.throws(()=>a.begin({width:4096,height:4096,bytes:4096*4096*3}));
  a.begin({width:1,height:1,bytes:3});
  assert.throws(()=>a.append(Uint8Array.from([1,2,3,4]).buffer));
});
