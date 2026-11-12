"""Mini App distinguishes OCR text from unread page content."""

import json
import shutil
import subprocess
import unittest

from app.miniapp_shell import render

NODE = shutil.which("node")
HARNESS = r"""
const assert=require('node:assert/strict');
const {source}=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
class Element{constructor(tag,text=''){this.tag=tag;this.textContent=text;this.children=[]}append(...nodes){this.children.push(...nodes)}replaceChildren(...nodes){this.children=nodes}}
const all=n=>[n,...n.children.flatMap(all)];
(async()=>{
 const status={textContent:''},content=new Element('main');
 const element=(tag,text)=>new Element(tag,text),button=(text,fn)=>{const b=element('button',text);b.onclick=fn;return b};
 const base=title=>{const e=element('section',title);content.append(e);return e},action=fn=>fn(),show=()=>{};
 let preview={partial:true,fidelity:'ocr_text',engine:'tesseract-local-mixed',pages:[
  {title:'Page 1',coverage:{warnings:['pdf_image_content','pdf_ocr_unverified']},blocks:[{type:'paragraph',text:'<source text>'}]},
  {title:'Page 2',coverage:{warnings:['pdf_page_no_text']},blocks:[{type:'paragraph',text:''}]},
  {title:'Page 3',coverage:{warnings:[]},blocks:[{type:'paragraph',text:'Native'}]}
 ]};const call=async()=>({name:'Synthetic',preview});
 const run=new Function('status','content','element','button','base','action','show','call','let navVersion=1;return '+source)(status,content,element,button,base,action,show,call);
 await run('synthetic');assert.equal(status.textContent,'В документе есть непрочитанные части.');
 assert(all(content).some(x=>x.textContent.includes('распознан автоматически')));
 assert(all(content).some(x=>x.textContent==='<source text>'));
 all(content).find(x=>x.tag==='button'&&x.textContent==='→').onclick();
 assert(all(content).some(x=>x.textContent.includes('может быть не прочитана')));
 assert(!all(content).some(x=>x.textContent.includes('распознан автоматически')));
 all(content).find(x=>x.tag==='button'&&x.textContent==='→').onclick();
 assert(!all(content).some(x=>x.textContent.includes('распознан автоматически')));
 assert(!all(content).some(x=>x.textContent.includes('может быть не прочитана')));
 preview={partial:false,fidelity:'ocr_text',engine:'tesseract-local',pages:[{title:'Page 1',blocks:[{type:'paragraph',text:'OCR text'}]}]};
 await run('synthetic');assert(all(content).some(x=>x.textContent.includes('распознан автоматически')));
 process.stdout.write('ok');
})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class MixedPdfOCRUI(unittest.TestCase):
    def test_per_page_ocr_and_unread_warnings(self):
        html = render("synthetic")
        source = html.split("async function showDocument(ident){", 1)[1].split(
            "\nasync function showCalendars(", 1
        )[0]
        result = subprocess.run(
            [NODE, "-e", HARNESS],
            input=json.dumps({"source": "async function showDocument(ident){" + source}),
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "ok")
