"""The Mini App explains and explicitly confirms the external search grant."""

import json
import shutil
import subprocess
import unittest

from app.miniapp_shell import render

NODE = shutil.which("node")
HARNESS = r"""
const assert=require('node:assert/strict');
const {source}=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
class Element {constructor(tag,text=''){this.tag=tag;this.textContent=text;this.children=[]}append(...nodes){this.children.push(...nodes)}}
(async()=>{
 const calls=[],root=new Element('main');let ok=false;
 const base=title=>{const e=new Element('section',title);root.append(e);return e};
 const element=(tag,text)=>new Element(tag,text);
 const button=(label,fn)=>{const e=new Element('button',label);e.onclick=fn;return e};
 const action=fn=>fn(),show=async()=>{},call=async(path,data)=>calls.push({path,data}),confirm=()=>ok;
 const run=new Function('base','element','button','action','call','show','confirm','return '+source)(base,element,button,action,call,show,confirm);
 run({grants:{}});const card=root.children[0];
 assert(card.children[0].textContent.includes('Brave'));
 await card.children[1].onclick();assert.equal(calls.length,0);
 ok=true;await card.children[1].onclick();
 assert.deepEqual(calls,[{path:'/settings/web-search-consent',data:{enabled:true,confirms_data_processing:true}}]);
 process.stdout.write('ok');
})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class WebSearchUI(unittest.TestCase):
    def test_consent_is_explicit(self):
        html = render("synthetic")
        source = html.split("function webSearchConsent(cfg){", 1)[1].split(
            "\nfunction voiceReplySettings(", 1
        )[0]
        result = subprocess.run(
            [NODE, "-e", HARNESS],
            input=json.dumps({"source": "function webSearchConsent(cfg){" + source}),
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "ok")
