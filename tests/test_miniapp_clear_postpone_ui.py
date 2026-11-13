"""Only scheduled postponed tasks offer an explicit clear action."""

import json
import shutil
import subprocess
import unittest

from app.miniapp_shell import render

NODE = shutil.which("node")
HARNESS = r"""
const assert=require('node:assert/strict');const source=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
(async()=>{let approved=false,refreshes=0,calls=[];const state={revision:8},status={textContent:''},row={buttons:[],append(x){this.buttons.push(x)}};
const button=(text,fn)=>({text,onclick:fn}),action=fn=>fn(),confirm=()=>approved,id=()=> 'request-1',refresh=async()=>{refreshes++},call=async(path,body)=>{calls.push({path,body})};
const api=new Function('state','status','button','action','confirm','id','refresh','call',source+';return {appendClearPostponement}')(state,status,button,action,confirm,id,refresh,call);
api.appendClearPostponement(row,{id:'a',status:'scheduled',not_before:null});api.appendClearPostponement(row,{id:'b',status:'completed',not_before:'2030-01-01'});assert.equal(row.buttons.length,0);
api.appendClearPostponement(row,{id:'a',status:'scheduled',not_before:'2030-01-01'});assert.equal(row.buttons.length,1);await row.buttons[0].onclick();assert.equal(calls.length,0);
approved=true;await row.buttons[0].onclick();assert.deepEqual(calls[0],{path:'/task/clear-postpone',body:{task_id:'a',expected_revision:8,request_id:'request-1'}});assert.equal(refreshes,1);process.stdout.write('ok');
})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class MiniClearPostponeUI(unittest.TestCase):
    def test_confirmation_and_scheduled_state(self):
        html = render("synthetic")
        self.assertIn("appendClearPostponement(row,item)", html)
        source = (
            "const pendingTaskActions=new Map();"
            + html.split("const pendingTaskActions=new Map();", 1)[1].split(
                "\nfunction taskCorrectionPanel(", 1
            )[0]
            + "\nfunction appendClearPostponement("
            + html.split("function appendClearPostponement(", 1)[1].split(
                "\nfunction planHorizonPanel(", 1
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
