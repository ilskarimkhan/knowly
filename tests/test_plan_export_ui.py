"""Mini App export requires a user action and does not download in a hidden view."""

import json
import shutil
import subprocess
import unittest

from app.miniapp_shell import render

NODE = shutil.which("node")
HARNESS = r"""
const assert=require('node:assert/strict');
const source=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
(async()=>{
 let approved=false,calls=[],clicks=0,revoked=0,mime='text/calendar; charset=utf-8';
 const status={textContent:''},location={pathname:'/mini/synthetic'},tg={initData:'signed-data'};
 const document={hidden:false,body:{append:()=>{}},createElement:()=>({click:()=>clicks++,remove:()=>{}})};
 const URL={createObjectURL:()=> 'blob:private',revokeObjectURL:()=>revoked++};
 const fetch=async(path,opts)=>{calls.push({path,opts});return {ok:true,headers:{get:()=>mime},blob:async()=>({})}};
 const confirm=()=>approved,setTimeout=fn=>fn();
 const api=new Function('status','location','tg','document','URL','fetch','confirm','setTimeout',
  'let navVersion=7;'+source+';return {downloadPlan,navigate:()=>navVersion++}')(
   status,location,tg,document,URL,fetch,confirm,setTimeout);
 await api.downloadPlan(7);assert.equal(calls.length,0,'no export without confirmation');
 approved=true;document.hidden=true;await api.downloadPlan(7);assert.equal(clicks,0,'hidden view cannot download');
 document.hidden=false;await api.downloadPlan(7);assert.equal(clicks,1);assert.equal(revoked,1);
 assert.equal(calls.at(-1).path,'/mini/synthetic/plan/export.ics');
 assert.deepEqual(JSON.parse(calls.at(-1).opts.body),{init_data:'signed-data'});
 assert.equal(calls.at(-1).opts.cache,'no-store');
 mime='text/html';await assert.rejects(api.downloadPlan(7));assert.equal(clicks,1);
 mime='text/calendar';api.navigate();await api.downloadPlan(7);assert.equal(clicks,1,'navigation cancels download');
 process.stdout.write('ok');
})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class PlanExportUI(unittest.TestCase):
    def test_download_flow(self):
        html = render("synthetic")
        self.assertIn("Скачать календарь", html)
        source = (
            "async function downloadPlan(ticket){"
            + html.split("async function downloadPlan(ticket){", 1)[1].split(
                "\nasync function show(", 1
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
