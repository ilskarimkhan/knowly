"""Local inbox renders untrusted text and dismisses only the selected snapshot."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

NODE = shutil.which("node")
HARNESS = r"""
const assert = require('node:assert/strict');
const vm = require('node:vm');
const source = JSON.parse(require('node:fs').readFileSync(0,'utf8')).source;
class Element {
  constructor(tag){this.tag=tag;this.children=[];this.textContent='';this.hidden=false;this.parent=null;}
  append(...items){for(const item of items){item.parent=this;this.children.push(item)}}
  replaceChildren(...items){this.children=[];this.append(...items)}
  addEventListener(){}
  querySelectorAll(q){const cls=q.slice(1);return this.children.flatMap(x=>[...(x.className===cls?[x]:[]),...x.querySelectorAll(q)])}
  remove(){this.parent.children=this.parent.children.filter(x=>x!==this)}
  getContext(){return {clearRect(){}}}
}
const nodes = new Map();
global.document = {
  getElementById(id){if(!nodes.has(id))nodes.set(id,new Element('div'));return nodes.get(id)},
  createElement(tag){return new Element(tag)},
  createTextNode(value){const n=new Element('text');n.textContent=value;return n},
  addEventListener(){}
};
let ready, calls=[], exists=true;
global.window = {
  addEventListener(name,callback){if(name==='knowlyready')ready=callback},
  knowly:{request:async(path,options)=>{
    calls.push({path,options});
    const body=path.endsWith('/status')?{state:'ready',monitoring:true}:
      path.endsWith('/events/index')?{buffer_id:'a'.repeat(32),items:exists?[{sequence:7,topic:'study',chat_id:'123',truncated:false}]:[],dropped:0}:
      path.endsWith('/events/preview')?{item:{sequence:7,text:'<img src=x onerror=alert(1)>',truncated:false}}:
      path.endsWith('/events/dismiss')?(exists=false,{removed:true}):{};
    return {ok:true,status:200,json:async()=>body};
  }}
};
global.confirm=()=>true;
vm.runInThisContext(source);
(async()=>{
  await ready();
  await document.getElementById('personal-events-button').onclick();
  const target=document.getElementById('personal-events');
  assert.equal(target.children.length,1);
  const item=target.children[0];
  assert.equal(item.children[3].textContent,'');
  assert.equal(item.children[1].textContent,'Открыть');
  await item.children[1].onclick();
  assert(item.children[3].textContent.includes('<img src=x onerror=alert(1)>'));
  const preview=calls.find(c=>c.path.endsWith('/events/preview'));
  assert.deepEqual(JSON.parse(preview.options.body),{buffer_id:'a'.repeat(32),sequence:7});
  await item.children[1].onclick();
  assert.equal(item.children[3].textContent,'');
  assert.equal(item.children[2].textContent,'Убрать из буфера');
  await item.children[2].onclick();
  assert.equal(target.children[0].textContent,'Буфер пуст.');
  const request=calls.find(c=>c.path.endsWith('/events/dismiss'));
  assert.equal(request.options.method,'POST');
  assert.deepEqual(JSON.parse(request.options.body),{buffer_id:'a'.repeat(32),sequence:7});
  assert(document.getElementById('personal-status').textContent.includes('Локальный буфер'));
  process.stdout.write('ok');
})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class PersonalInboxUI(unittest.TestCase):
    def test_render_and_dismiss_one_event(self):
        source = Path("app/desktop_assets/personal.js").read_text(encoding="utf-8")
        result = subprocess.run(
            [NODE, "-e", HARNESS],
            input=json.dumps({"source": source}, ensure_ascii=False),
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "ok")
