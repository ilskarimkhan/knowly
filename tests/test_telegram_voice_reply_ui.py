"""Mini App saves explicit per-bot voice mode, language and speech speed."""

import json
import shutil
import subprocess
import unittest

from app.miniapp_shell import render

NODE = shutil.which("node")
HARNESS = r"""
const assert=require('node:assert/strict');
const {source}=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
class Element {constructor(tag,text=''){this.tag=tag;this.textContent=text;this.children=[];this.value=''}append(...nodes){this.children.push(...nodes)}}
function all(n){return [n,...n.children.flatMap(all)]}
(async()=>{
 const calls=[],root=new Element('main'),status={textContent:''};
 const document={createElement:tag=>new Element(tag)};
 const base=title=>{const e=new Element('section',title);root.append(e);return e};
 const element=(tag,text)=>new Element(tag,text);
 const button=(label,fn)=>{const e=new Element('button',label);e.onclick=fn;return e};
 const action=fn=>fn(),show=async()=>{},call=async(path,data)=>calls.push({path,data});
 const run=new Function('document','base','element','button','action','call','show','status','return '+source)(document,base,element,button,action,call,show,status);
 run({voice_reply:{mode:'voice',language:'kk',variant:'f3',speed:200,version:4}});
 const nodes=all(root),controls=nodes.filter(n=>n.tag==='select');
 assert.deepEqual(controls.map(c=>c.value),['voice','kk','f3','200']);
 assert(controls[3].children.some(x=>x.value==='200'));
 controls[0].value='always';controls[1].value='ru';controls[2].value='default';controls[3].value='175';
 await nodes.find(n=>n.tag==='button').onclick();
 assert.deepEqual(calls,[{path:'/settings/voice-reply',data:{mode:'always',language:'ru',variant:'default',speed:175,expected_version:4}}]);
 process.stdout.write('ok');
})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class VoiceReplyUI(unittest.TestCase):
    def test_voice_settings_preserve_values_and_send_version(self):
        html = render("synthetic")
        source = html.split("function voiceReplySettings(cfg){", 1)[1].split(
            "\nfunction studyConsent(", 1
        )[0]
        result = subprocess.run(
            [NODE, "-e", HARNESS],
            input=json.dumps({"source": "function voiceReplySettings(cfg){" + source}),
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "ok")
