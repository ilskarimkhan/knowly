"""Opening Business settings does not fetch or display message content."""

import json
import shutil
import subprocess
import unittest

from app.miniapp_shell import render

NODE = shutil.which("node")
HARNESS = r"""
const assert=require('node:assert/strict');
const input=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
class Element {constructor(tag){this.tag=tag;this.children=[];this.textContent=''} append(...items){this.children.push(...items)} replaceChildren(...items){this.children=items}}
function element(tag,text){const e=new Element(tag);e.textContent=text||'';return e}
function all(node){return [node,...node.children.flatMap(all)]}
(async()=>{
 const root=new Element('main'),calls=[];
 const base=title=>{let e=element('section',title);root.append(e);return e};
 const button=(label,fn)=>{let e=element('button',label);e.onclick=fn;return e};
 const call=async(path,data)=>{calls.push({path,data});if(path==='/telegram-business')return {configured:true,status:'configured_not_monitoring',version:3,rules:[],review_available:true};if(path==='/telegram-business/inbox')return {version:3,items:[{id:'m1',chat_id:'123',topic:'study',occurred_at:'date'}],has_more:false};if(path==='/telegram-business/message')return {text:'<script>private text</script>'};throw Error(path)};
 const action=async fn=>await fn();
 const show=new Function('base','element','button','call','action','confirm','show','status','return '+input.source)(base,element,button,call,action,()=>false,()=>{},{});
 await show();assert.deepEqual(calls.map(x=>x.path),['/telegram-business']);
 await all(root).find(e=>e.textContent==='Показать полученные сообщения').onclick();
 assert.deepEqual(calls.map(x=>x.path),['/telegram-business','/telegram-business/inbox']);
 assert(!all(root).some(e=>e.textContent.includes('private text')));
 await all(root).find(e=>e.textContent==='Показать текст').onclick();
 assert.deepEqual(calls[2].data,{message_id:'m1',expected_version:3});
 assert(all(root).some(e=>e.textContent==='<script>private text</script>'));
 process.stdout.write('ok');
})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class BusinessInboxUI(unittest.TestCase):
    def test_content_is_requested_only_on_selection(self):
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
