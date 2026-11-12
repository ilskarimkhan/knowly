"""Cloud audio consent is separate and requires user confirmation."""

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
  for(const enabled of [false,true]){
    const calls=[],root=new Element('main');let approved=false;
    const base=title=>{let e=new Element('section',title);root.append(e);return e};
    const element=(tag,text)=>new Element(tag,text);
    const button=(label,fn)=>{let e=new Element('button',label);e.onclick=fn;return e};
    const call=async(path,data)=>calls.push({path,data});
    const action=fn=>fn(),show=async()=>{};
    const run=new Function('base','element','button','action','confirm','call','show','return '+source)(base,element,button,action,()=>approved,call,show);
    run({grants:enabled?{voice_stt:123}:{}});
    let btn=root.children[0].children.find(x=>x.tag==='button');
    await btn.onclick();assert.equal(calls.length,0);
    approved=true;await btn.onclick();assert.deepEqual(calls,[{path:'/settings/voice-consent',data:{enabled:!enabled,confirms_data_processing:!enabled}}]);
  }
  process.stdout.write('ok');
})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class TelegramVoiceUI(unittest.TestCase):
    def test_cloud_voice_toggle_requires_confirmation(self):
        html = render("synthetic")
        source = html.split("function voiceConsent(cfg){", 1)[1].split(
            "\nfunction studyConsent(", 1
        )[0]
        result = subprocess.run(
            [NODE, "-e", HARNESS],
            input=json.dumps({"source": "function voiceConsent(cfg){" + source}),
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "ok")
