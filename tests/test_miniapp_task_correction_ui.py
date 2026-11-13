"""Task editing opens fresh data and saves only confirmed changes."""

import json
import shutil
import subprocess
import unittest

from app.miniapp_shell import render

NODE = shutil.which("node")
HARNESS = r"""
const assert=require('node:assert/strict');const source=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
(async()=>{
let approved=false,calls=[],refreshes=0,navVersion=3,documentQuestionEpoch=0;const status={textContent:''},document={hidden:false,createElement:()=>node('input')};
function node(tag,text=''){return {tag,text,value:'',children:[],append(...x){this.children.push(...x)},replaceChildren(...x){this.children=x}}}
const element=(tag,text)=>node(tag,text),button=(text,onclick)=>({text,onclick}),action=fn=>fn(),confirm=()=>approved,refresh=async()=>{refreshes++};
const call=async(path,body)=>{calls.push({path,body});return {id:'a',title:'Старая',subject:'Общее',minutes:30,deadline:'2030-01-01T00:00:00+00:00',revision:7}};
const state={timezone:'Asia/Qyzylorda'};const api=new Function('state','document','status','element','button','action','confirm','refresh','call','getNav','getEpoch','return (function(){let navVersion=getNav(),documentQuestionEpoch=getEpoch();'+source+';return {taskCorrectionPanel}})()')(state,document,status,element,button,action,confirm,refresh,call,()=>navVersion,()=>documentQuestionEpoch);
const card=node('div');api.taskCorrectionPanel(card,{id:'a'},3);await card.children[0].onclick();assert.equal(calls.length,1);
const form=card.children[1].children[0],title=form.children[0].children[0],save=form.children[5];await save.onclick();assert.equal(calls.length,1);
title.value='Новая';await save.onclick();assert.equal(calls.length,1);approved=true;await save.onclick();assert.deepEqual(calls[1],{path:'/task/correct',body:{task_id:'a',expected_revision:7,title:'Новая'}});assert.equal(refreshes,1);
document.hidden=true;await card.children[0].onclick();assert.equal(card.children[1].children.length,0);process.stdout.write('ok');
})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class MiniTaskCorrectionUI(unittest.TestCase):
    def test_edit_confirmation_and_hidden_guard(self):
        html = render("synthetic")
        self.assertIn("taskCorrectionPanel(c,item,ticket)", html)
        source = (
            "function taskCorrectionPanel("
            + html.split("function taskCorrectionPanel(", 1)[1].split(
                "\nfunction appendClearPostponement(", 1
            )[0]
        )
        result = subprocess.run(
            [NODE, "-e", HARNESS],
            input=json.dumps(source),
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "ok")
