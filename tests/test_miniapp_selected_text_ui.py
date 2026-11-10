"""A user-submitted text is sent only after an explicit action and rights confirmation."""

import json
import shutil
import subprocess
import unittest

from app.miniapp_shell import render

NODE = shutil.which("node")
HARNESS = r"""
const assert=require('node:assert/strict');
const input=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
class Element {
  constructor(tag){this.tag=tag;this.children=[];this.textContent='';this.value='';this.checked=false;this.files=[]}
  append(...items){this.children.push(...items)}
  replaceChildren(...items){this.children=[...items]}
}
class MockForm {constructor(){this.values={}} append(k,v){this.values[k]=v}}
class MockFile {constructor(parts,name,options){this.parts=parts;this.name=name;this.type=options.type}}
const document={createElement:tag=>new Element(tag),createTextNode:text=>element('text',text)};
function element(tag,value){const n=new Element(tag);n.textContent=value||'';return n}
function all(root){return [root,...root.children.flatMap(all)]}
async function scenario(failExtract,failUpload=false){
  const content=new Element('main'), status={textContent:''}, calls=[], requests=new Map();
  let approved=false;
  const base=title=>{const e=element('section');e.append(element('h2',title));content.append(e);return e};
  const button=(label,fn)=>{const e=element('button',label);e.onclick=fn;return e};
  const call=async(path,data)=>{calls.push({path,data});if(path==='/documents')return {items:[],has_next:false};if(failExtract)throw Error('denied');return {proposal_id:'p1'}};
  const fetch=async(path,options)=>{calls.push({path,options});if(failUpload)throw Error('network');return {ok:true,json:async()=>({id:'doc-1'})}};
  const action=async fn=>await fn(), show=async()=>{}, confirm=()=>approved;
  const make=new Function('document','content','status','base','element','button','call','fetch','FormData','File','location','tg','action','show','confirm','extractRequests','id','navVersion','documentPage','view','navigationEpoch','return '+input.source);
  const showDocuments=make(document,content,status,base,element,button,call,fetch,MockForm,MockFile,{pathname:'/mini/bot'},{initData:'signed'},action,show,confirm,requests,()=> 'req-1',1,0,'documents',0);
  await showDocuments(1);
  const nodes=all(content), inputNode=nodes.find(n=>n.tag==='textarea'), checkbox=all(content.children.find(section=>all(section).includes(inputNode))).find(n=>n.tag==='input'&&n.type==='checkbox'), send=nodes.find(n=>n.tag==='button'&&n.textContent==='Передать агенту');
  assert(inputNode&&checkbox&&send);inputNode.value='Сделать задачу 1';
  await send.onclick();assert.equal(calls.filter(c=>c.options).length,0);
  checkbox.checked=true;await send.onclick();assert.equal(calls.filter(c=>c.options).length,0);
  approved=true;inputNode.value='x'.repeat(20001);await send.onclick();assert.equal(calls.filter(c=>c.options).length,0);
  inputNode.value='Сделать задачу 1';await send.onclick();
  const uploads=calls.filter(c=>c.options);assert.equal(uploads.length,1);
  const form=uploads[0].options.body.values;
  assert.equal(form.index_document,'false');assert.equal(form.file.parts[0],'Сделать задачу 1');
  assert.equal(form.init_data,'signed');
  if(failUpload){assert.equal(calls.filter(c=>c.path==='/document/extract').length,0);assert.equal(inputNode.value,'Сделать задачу 1');assert(status.textContent.includes('Проверьте материалы'));return}
  const extract=calls.filter(c=>c.path==='/document/extract');assert.equal(extract.length,1);
  assert.equal(extract[0].data.document_id,'doc-1');assert.equal(extract[0].data.request_id,'req-1');
  assert.equal(inputNode.value,'');assert.equal(checkbox.checked,false);
  if(failExtract)assert(status.textContent.includes('Текст сохранён'));
  else assert(status.textContent.includes('Проверьте найденные задания'));
}
(async()=>{await scenario(false);await scenario(true);await scenario(false,true);process.stdout.write('ok')})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class SelectedTextUI(unittest.TestCase):
    def test_explicit_submit_and_saved_text_on_inference_failure(self):
        html = render("synthetic")
        source = html.split("async function showDocuments(ticket){", 1)[1].split(
            "\nasync function showDocument(", 1
        )[0]
        source = "async function showDocuments(ticket){" + source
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
