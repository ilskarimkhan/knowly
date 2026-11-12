"""Manual source proposal requires review and keeps retries idempotent."""

import json
import shutil
import subprocess
import unittest

from app.miniapp_shell import render

NODE = shutil.which("node")
HARNESS = r"""
const assert=require('node:assert/strict');
const source=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
class E{constructor(tag,text=''){this.tag=tag;this.textContent=text;this.children=[];this.value='';this.checked=false}
 append(...nodes){this.children.push(...nodes)} replaceChildren(...nodes){this.children=nodes}}
const all=node=>[node,...node.children.flatMap(all)];
(async()=>{
 const content=new E('main'),status={textContent:''},state={timezone:'UTC'},calls=[];let approved=false,failOnce=true,shows=0,ids=0;
 const document={hidden:false,createElement:tag=>new E(tag),createTextNode:text=>new E('text',text)};
 const element=(tag,text)=>new E(tag,text),button=(text,fn)=>{const e=element('button',text);e.onclick=fn;return e};
 const base=title=>{const e=element('section',title);content.append(e);return e},action=fn=>fn(),confirm=()=>approved,show=async()=>{shows++};
 const id=()=>{ids++;return '00000000000000000000000000000001'};
 const call=async(path,body)=>{calls.push({path,body});
  if(path==='/source-messages')return {items:[{id:'message',channel_id:'-456',occurred_at:'2030-01-01T12:00:00Z'}],channels:['-456']};
  if(path==='/source-message')return {text:'Сдать алгебру в пятницу',review_token:'a'.repeat(64)};
  if(path==='/source-message/proposal'){if(failOnce){failOnce=false;throw Error('network')}return {proposal_id:'proposal-1',status:'pending',reused:true}}
  if(path==='/proposals')return {items:[]};throw Error(path)};
 const api=new Function('content','status','state','document','element','button','base','action','confirm','show','call','id',
  'let navVersion=0,documentQuestionEpoch=0,navigationEpoch=0,view="documents",selectedProposalId=null;'+source+';return {showSourceMessages,showProposals,state:()=>({view,selectedProposalId,navVersion})}')(
   content,status,state,document,element,button,base,action,confirm,show,call,id);
 await api.showSourceMessages();const card=content.children[1],find=label=>{const e=all(card).find(n=>n.tag==='button'&&n.textContent===label);assert(e,label);return e};
 await find('Подготовить предложение').onclick();assert.equal(calls.length,1,'must open message');
 await find('Открыть сообщение').onclick();
 const title=all(card).find(n=>n.tag==='input'&&n.maxLength===300),quote=all(card).find(n=>n.tag==='textarea'&&n.maxLength===1000),rights=all(card).filter(n=>n.tag==='input'&&n.type==='checkbox').at(-1);
 title.value='Сдать алгебру';quote.value='алгебру в пятницу';await find('Подготовить предложение').onclick();assert.equal(calls.length,2,'rights required');
 rights.checked=true;await find('Подготовить предложение').onclick();assert.equal(calls.length,2,'confirmation required');approved=true;
 try{await find('Подготовить предложение').onclick();assert.fail('network should fail')}catch(e){assert.equal(e.message,'network')}
 await find('Подготовить предложение').onclick();assert.equal(ids,1,'retry must reuse request ID');
 assert.deepEqual(calls.at(-1),{path:'/source-message/proposal',body:{message_id:'message',review_token:'a'.repeat(64),request_id:'00000000000000000000000000000001',title:'Сдать алгебру',quote:'алгебру в пятницу',confirms_rights:true}});
 assert.equal(api.state().view,'proposals');assert.equal(api.state().selectedProposalId,'proposal-1');assert.equal(shows,1);
 content.replaceChildren();await api.showProposals(api.state().navVersion,api.state().selectedProposalId);assert.deepEqual(calls.at(-1),{path:'/proposals',body:{proposal_id:'proposal-1'}});
 const allProposals=all(content).find(n=>n.tag==='button'&&n.textContent==='Все предложения');assert(allProposals);await allProposals.onclick();assert.equal(api.state().selectedProposalId,null);
 process.stdout.write('ok');
})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class SourceMessageProposalUI(unittest.TestCase):
    def test_source_to_targeted_proposal_and_retry(self):
        html = render("synthetic")
        source = (
            "async function showSourceMessages(){"
            + html.split("async function showSourceMessages(){", 1)[1].split(
                "\nasync function showDocument(", 1
            )[0]
        )
        source += (
            "\nasync function showProposals("
            + html.split("async function showProposals(", 1)[1].split("\nlet cardPage=", 1)[0]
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
