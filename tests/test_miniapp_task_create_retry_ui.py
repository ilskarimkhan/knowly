"""A lost create response is retried with the same request and revision."""

import json
import shutil
import subprocess
import unittest

from app.miniapp_shell import render

NODE = shutil.which("node")
HARNESS = r"""
const assert=require('node:assert/strict');const source=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
(async()=>{let ids=0,fail=true,calls=[];const id=()=>String(++ids),call=async(path,body)=>{calls.push({path,body});if(fail){fail=false;throw Error('network')}return {id:'task'}};
const api=new Function('id','call',source+';return {createTaskWithRetry}')(id,call);const fields={title:'Физика',subject:'Общее',duration_minutes:30,deadline:'2030-01-01'};
await assert.rejects(api.createTaskWithRetry(fields,5));await assert.rejects(api.createTaskWithRetry({...fields,title:'Другое'},6));assert.equal(calls.length,1);
await api.createTaskWithRetry(fields,6);assert.equal(ids,1);assert.deepEqual(calls[0],calls[1]);assert.equal(calls[1].body.expected_revision,5);
await api.createTaskWithRetry({...fields,title:'Следующая'},7);assert.equal(ids,2);process.stdout.write('ok');
})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class MiniTaskCreateRetryUI(unittest.TestCase):
    def test_retry_keeps_payload_and_request_id(self):
        html = render("synthetic")
        source = (
            "let pendingTaskCreate=null;"
            + html.split("let pendingTaskCreate=null;", 1)[1].split("\nasync function call(", 1)[0]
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
