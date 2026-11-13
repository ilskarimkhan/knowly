"""Cancellation needs confirmation and supports retry and immediate undo."""

import json
import shutil
import subprocess
import unittest

from app.miniapp_shell import render

NODE = shutil.which("node")
HARNESS = r"""
const assert=require('node:assert/strict'),source=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
(async()=>{
let approved=false,fail=true,refreshes=0,calls=[];const state={revision:9},status={textContent:'',buttons:[],append(x){this.buttons.push(x)}},row={buttons:[],append(x){this.buttons.push(x)}};
const button=(text,onclick)=>({text,onclick}),action=fn=>fn(),confirm=()=>approved,id=()=> 'same-id',refresh=async()=>{refreshes++};
const call=async(path,body)=>{calls.push({path,body});if(path==='/task/cancel'&&fail){fail=false;throw Error('network')}if(path==='/task/cancel')return {status:'applied',undo_available:true,action_id:'receipt',after_revision:10};return {status:'undone'}};
const api=new Function('state','status','button','action','confirm','id','refresh','call',source+';return {appendTaskCancellation}')(state,status,button,action,confirm,id,refresh,call);
api.appendTaskCancellation(row,{id:'a',status:'completed'});assert.equal(row.buttons.length,0);api.appendTaskCancellation(row,{id:'a',status:'scheduled'});await row.buttons[0].onclick();assert.equal(calls.length,0);
approved=true;await assert.rejects(row.buttons[0].onclick());state.revision=10;await row.buttons[0].onclick();assert.deepEqual(calls[0],calls[1]);assert.equal(calls[1].body.expected_revision,9);assert.equal(refreshes,1);
await status.buttons[0].onclick();assert.deepEqual(calls[2],{path:'/task/undo',body:{action_id:'receipt',expected_revision:10}});assert.equal(refreshes,2);process.stdout.write('ok');
})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class MiniCancelUndoUI(unittest.TestCase):
    def test_cancellation_retry_and_undo(self):
        html = render("synthetic")
        self.assertIn("cancelledTasksPanel(ticket)", html)
        source = (
            "const pendingTaskCancellations=new Map();\nfunction appendTaskCancellation("
            + html.split("function appendTaskCancellation(", 1)[1].split(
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


LIST_HARNESS = r"""
const assert=require('node:assert/strict'),source=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
(async()=>{let calls=[],approved=true,refreshes=0;const state={timezone:'UTC'},status={textContent:''},document={hidden:false};let navVersion=2,documentQuestionEpoch=0;
function node(text=''){return {text,children:[],append(...xs){this.children.push(...xs)},replaceChildren(...xs){this.children=xs}}}
let card;const base=()=>card=node(),element=(tag,text)=>node(text),button=(text,onclick)=>({text,onclick}),action=fn=>fn(),confirm=()=>approved,id=()=> 'restore-id',refresh=async()=>{refreshes++};
const call=async(path,body)=>{calls.push({path,body});if(path==='/task/cancelled')return {items:[{id:'a',title:'Задача',deadline:'2030-01-01T00:00:00Z',revision:12}],has_next:false};return {}};
const api=new Function('state','status','document','navVersion','documentQuestionEpoch','base','element','button','action','confirm','id','refresh','call',source+';return {cancelledTasksPanel}')(state,status,document,navVersion,documentQuestionEpoch,base,element,button,action,confirm,id,refresh,call);
api.cancelledTasksPanel(2);await card.children[1].onclick();assert.equal(card.children[2].children[0].children[0].text.includes('Задача'),true);await card.children[2].children[0].children[1].onclick();assert.deepEqual(calls[1],{path:'/task/restore',body:{task_id:'a',expected_revision:12,request_id:'restore-id'}});assert.equal(refreshes,1);process.stdout.write('ok');
})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class MiniCancelledListUI(unittest.TestCase):
    def test_open_and_restore(self):
        html = render("synthetic")
        source = (
            "const pendingTaskActions=new Map();"
            + html.split("const pendingTaskActions=new Map();", 1)[1].split(
                "\nfunction taskCorrectionPanel(", 1
            )[0]
            + "\nfunction cancelledTasksPanel("
            + html.split("function cancelledTasksPanel(", 1)[1].split(
                "\nfunction appendTaskCancellation(", 1
            )[0]
        )
        result = subprocess.run(
            [NODE, "-e", LIST_HARNESS],
            input=json.dumps(source),
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "ok")
