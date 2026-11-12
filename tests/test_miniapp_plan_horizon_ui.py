"""The load overview is explicit, non-persistent and ignores stale responses."""

import json
import shutil
import subprocess
import unittest

from app.miniapp_shell import render

NODE = shutil.which("node")
HARNESS = r"""
const assert=require('node:assert/strict');const source=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
class E{constructor(tag,text=''){this.tag=tag;this.textContent=text;this.children=[];this.value=''}append(...nodes){this.children.push(...nodes)}replaceChildren(...nodes){this.children=nodes}}
const all=node=>[node,...node.children.flatMap(all)];
(async()=>{
 const content=new E('main'),status={textContent:''},calls=[];let hold=false,resolveCall;
 const document={hidden:false,createElement:tag=>new E(tag)},element=(tag,text)=>new E(tag,text),button=(label,fn)=>{const e=element('button',label);e.onclick=fn;return e},base=title=>{const e=element('section',title);content.append(e);return e},action=fn=>fn();
 const data={timezone:'Asia/Qyzylorda',horizon_metrics:{start_date:'2030-01-01',end_date:'2030-01-07',total_study_minutes:60},days:[{plan_date:'2030-01-01',scheduled_minutes:60,free_minutes:30,pacing_over_limit:true}],deadline_alerts:[{title:'<b>Алгебра</b>',deficit_minutes:30,deadline:'2030-01-07T13:00:00Z'}],deadline_alerts_truncated:true};
 const call=async(path,body)=>{calls.push({path,body});return hold?await new Promise(resolve=>{resolveCall=()=>resolve(data)}):data};
 const api=new Function('content','status','document','element','button','base','action','call',
  'let navVersion=1,documentQuestionEpoch=0;'+source+';return {planHorizonPanel,hide:()=>{document.hidden=true;documentQuestionEpoch++},unhide:()=>{document.hidden=false}}')(
   content,status,document,element,button,base,action,call);
 api.planHorizonPanel(1);assert.equal(calls.length,0);const card=content.children[0],period=all(card).find(n=>n.tag==='select'),limit=all(card).find(n=>n.tag==='input'),submit=all(card).find(n=>n.tag==='button');
 limit.value='10';await submit.onclick();assert.equal(calls.length,0);assert(status.textContent.includes('30 до 720'));
 limit.value='60';period.value='14';hold=true;const pending=submit.onclick();api.hide();resolveCall();await pending;assert(!all(card).some(n=>n.textContent==='<b>Алгебра</b>'));
 api.unhide();hold=false;await submit.onclick();assert.deepEqual(calls.at(-1),{path:'/plan/horizon',body:{days:14,max_daily_minutes:60}});
 assert(all(card).some(n=>n.textContent.includes('сохранённые занятия превышают пробный предел')));assert(all(card).some(n=>n.textContent.includes('<b>Алгебра</b>')));assert(all(card).some(n=>n.textContent.includes('первые 20')));
 limit.value='';await submit.onclick();assert.equal(calls.at(-1).body.max_daily_minutes,null);process.stdout.write('ok');
})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class MiniPlanHorizonUI(unittest.TestCase):
    def test_preview_cap_alert_and_stale_response(self):
        html = render("synthetic")
        self.assertIn("planHorizonPanel(ticket);const exportCard", html)
        source = (
            "function planHorizonPanel("
            + html.split("function planHorizonPanel(", 1)[1].split(
                "\nasync function downloadPlan(", 1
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
