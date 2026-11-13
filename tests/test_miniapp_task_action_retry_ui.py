"""Task actions reuse the original id and revision after a lost response."""

import json
import shutil
import subprocess
import unittest

from app.miniapp_shell import render

NODE = shutil.which("node")
HARNESS = r"""
const assert=require('node:assert/strict'),source=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
(async()=>{let calls=[],fail=true,count=0;const state={revision:4},id=()=>String(++count),call=async(path,body)=>{calls.push({path,body});if(fail){fail=false;throw Error('network')}return {status:'applied'}};
const api=new Function('state','id','call',source+';return {taskActionWithRetry}')(state,id,call);const task={id:'t'};
await assert.rejects(api.taskActionWithRetry('postpone',task,{not_before:'2030-01-01T00:00Z'}));state.revision=7;
await assert.rejects(api.taskActionWithRetry('postpone',task,{not_before:'2031-01-01T00:00Z'}));assert.equal(calls.length,1);
await api.taskActionWithRetry('postpone',task,{not_before:'2030-01-01T00:00Z'});assert.deepEqual(calls[0],calls[1]);assert.equal(calls[1].body.expected_revision,4);
await api.taskActionWithRetry('complete',task);assert.equal(calls[2].body.expected_revision,7);assert.equal(count,2);process.stdout.write('ok');
})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class MiniTaskActionRetryUI(unittest.TestCase):
    def test_retry_keeps_request_and_rejects_changed_fields(self):
        html = render("synthetic")
        source = (
            "const pendingTaskActions=new Map();"
            + html.split("const pendingTaskActions=new Map();", 1)[1].split(
                "\nfunction taskCorrectionPanel(", 1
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
