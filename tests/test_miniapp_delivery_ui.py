"""Redacted receipts remain useful without rendering message contents."""

import json
import shutil
import subprocess
import unittest

from app.miniapp_shell import render

NODE = shutil.which("node")
HARNESS = r"""
const assert=require('node:assert/strict');
const input=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
class Element {constructor(tag){this.tag=tag;this.children=[];this.textContent='';this.value=''}append(...x){this.children.push(...x)}replaceChildren(...x){this.children=x}}
const document={createElement:tag=>new Element(tag)};
const element=(tag,text)=>{let e=new Element(tag);e.textContent=text||'';return e};
function all(root){return [root,...root.children.flatMap(all)]}
const content=new Element('main'),status={textContent:''},calls=[];
const base=title=>{const e=new Element('section');e.append(element('h2',title));content.append(e);return e};
const button=(label,fn)=>{const e=element('button',label);e.onclick=fn;return e};
const drafts=[
 {id:'one',status:'pending',delivery_state:'awaiting_confirmation',content_redacted:true},
 {id:'two',status:'applied',delivery_state:'queued',content_redacted:true},
 {id:'three',status:'applied',delivery_state:'accepted_by_provider',content_redacted:true},
 {id:'four',status:'applied',delivery_state:'unknown',content_redacted:true},
 {id:'five',status:'pending',delivery_state:'expired',content:{channel_id:'77',text:'visible'},digest:'d'},
];
const call=async(path,data)=>{calls.push({path,data});if(path==='/message-drafts')return {items:drafts,channels:['77']};return {}};
const action=async fn=>await fn(),show=async()=>{},confirm=()=>true;
const make=new Function('document','content','status','base','element','button','call','action','show','confirm','id','navVersion','return '+input.source);
const showMessages=make(document,content,status,base,element,button,call,action,show,confirm,()=> 'id',1);
(async()=>{
 await showMessages(1);
 const cards=content.children.slice(1),texts=cards.map(c=>all(c).map(x=>x.textContent).join('|'));
 assert.equal(cards.length,5);
 assert(texts[0].includes('Содержимое скрыто')&&texts[0].includes('Ожидает подтверждения'));
 assert(texts[1].includes('В очереди на отправку'));
 assert(texts[2].includes('Провайдер принял отправку; прочтение не подтверждено'));
 assert(texts[3].includes('Результат неизвестен — проверьте чат перед повтором'));
 assert(texts[4].includes('Срок подтверждения истёк'));
 assert(!cards.some(c=>all(c).some(x=>x.textContent==='Подтвердить отправку')));
 const cancel=all(cards[1]).find(x=>x.tag==='button'&&x.textContent==='Отменить');assert(cancel);await cancel.onclick();
 assert(calls.some(x=>x.path==='/message-draft/cancel'&&x.data.draft_id==='two'));
 process.stdout.write('ok');
})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class MiniAppDeliveryUI(unittest.TestCase):
    def test_redacted_receipts_and_expired_confirmation(self):
        html = render("synthetic")
        source = html.split("async function showMessages(ticket){", 1)[1].split(
            "\nasync function showProposals(", 1
        )[0]
        result = subprocess.run(
            [NODE, "-e", HARNESS],
            input=json.dumps(
                {"source": "async function showMessages(ticket){" + source}, ensure_ascii=False
            ),
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "ok")
