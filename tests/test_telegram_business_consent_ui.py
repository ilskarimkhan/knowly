"""The preview requires an explicit checkbox before recording consent."""

import json
import shutil
import subprocess
import unittest

from app.miniapp_shell import render

NODE = shutil.which("node")
HARNESS = r"""
const assert=require('node:assert/strict');
const input=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
class Element {constructor(tag){this.tag=tag;this.children=[];this.textContent='';this.value=tag==='select'?'24':'';this.checked=false} append(...items){this.children.push(...items)} replaceChildren(...items){this.children=items}}
function element(tag,text){const e=new Element(tag);e.textContent=text||'';return e}
function all(node){return [node,...node.children.flatMap(all)]}
(async()=>{
 const root=new Element('main'),calls=[],status={textContent:''};let approved=false;
 const document={createElement:tag=>new Element(tag)};
 const base=title=>{let e=element('section',title);root.append(e);return e};
 const button=(label,fn)=>{let e=element('button',label);e.onclick=fn;return e};
 const call=async(path,data)=>{calls.push({path,data});if(path==='/telegram-business')return {configured:true,status:'configured_not_monitoring',version:3,rules:[],consent_preview_available:true};if(path==='/telegram-business/collection-consent')return {status:'not_granted',version:0};if(path==='/telegram-business/collection-consent/grant')return {status:'recorded',collection_enabled:false};throw Error(path)};
 const action=async fn=>await fn();
 const show=new Function('document','base','element','button','call','action','confirm','show','status','return '+input.source)(document,base,element,button,call,action,()=>approved,()=>{},status);
 await show();let nodes=all(root),ack=nodes.find(e=>e.tag==='input'),save=nodes.find(e=>e.textContent==='Сохранить предварительное согласие');
 assert(ack&&save);await save.onclick();assert.equal(calls.length,2);
 ack.checked=true;await save.onclick();assert.equal(calls.length,2);
 approved=true;await save.onclick();assert.equal(calls.length,3);
 assert.deepEqual(calls[2].data,{expected_binding_version:3,expected_version:0,duration_hours:24,retention_hours:24,acknowledges_scope:true,acknowledges_not_active:true});
 process.stdout.write('ok');
})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class BusinessConsentUI(unittest.TestCase):
    def test_consent_requires_checkbox_and_confirmation(self):
        html = render("synthetic")
        source = html.split("async function showBusinessSettings(){", 1)[1].split(
            "\nasync function showMessages(", 1
        )[0]
        result = subprocess.run(
            [NODE, "-e", HARNESS],
            input=json.dumps({"source": "async function showBusinessSettings(){" + source}),
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "ok")
