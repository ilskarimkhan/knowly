"""Caption upload asks for rights before posting from Mini App."""

import json
import shutil
import subprocess
import unittest

from app.miniapp_shell import render

NODE = shutil.which("node")
HARNESS = r"""
const assert=require('node:assert/strict');
const {source}=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
class E {constructor(tag,text=''){this.tag=tag;this.textContent=text;this.children=[];this.hidden=false;this.checked=false;this.files=[]}append(...x){this.children.push(...x)}}
function all(n){return [n,...n.children.flatMap(all)]}
(async()=>{
 const root=new E('root'),status={textContent:''},calls=[];
 const document={createElement:t=>new E(t),createTextNode:t=>new E('#text',t)};
 const base=t=>{const n=new E('section',t);root.append(n);return n};
 const element=(t,text)=>new E(t,text),button=(text,fn)=>{const n=new E('button',text);n.onclick=fn;return n};
 class FormData {constructor(){this.values={}}append(k,v){this.values[k]=v}}
 const call=async()=>({items:[],has_next:false}),action=fn=>fn(),show=async()=>{},tg={initData:'signed'},location={pathname:'/mini/test'};
 const fetch=async(path,opts)=>{calls.push({path,data:opts.body.values});return {ok:true,json:async()=>({coverage:'complete'})}};
 const run=new Function('document','base','element','button','action','call','show','status','tg','location','fetch','FormData','content','navVersion','documentPage','return '+source)(document,base,element,button,action,call,show,status,tg,location,fetch,FormData,root,1,0);
 await run(1);let nodes=all(root),picker=nodes.find(x=>x.type==='file'),checkbox=nodes.find(x=>x.type==='checkbox'),upload=nodes.find(x=>x.tag==='button'&&x.textContent==='Загрузить');
 picker.files=[{name:'lesson.VTT',size:120}];picker.onchange();assert.equal(checkbox.checked,false);
 await upload.onclick();assert.equal(calls.length,0);assert(status.textContent.includes('право'));
 checkbox.checked=true;await upload.onclick();assert.equal(calls.length,1);assert.equal(calls[0].data.confirmed_caption_rights,'true');
 process.stdout.write('ok');
})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class CaptionUI(unittest.TestCase):
    def test_user_must_confirm_before_caption_upload(self):
        html = render("synthetic")
        source = html.split("async function showDocuments(ticket){", 1)[1].split(
            "\nasync function showDocument(", 1
        )[0]
        result = subprocess.run(
            [NODE, "-e", HARNESS],
            input=json.dumps({"source": "async function showDocuments(ticket){" + source}),
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "ok")
