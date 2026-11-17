/* 知识编辑器 DOM 行为检查：模拟接口与网络时序，不启动服务或浏览器。
 * NODE_PATH 指向系统临时目录中的 jsdom；不能替代真实后台与患者页面走查。
 */
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");
const { JSDOM } = require("jsdom");
const web = path.join(__dirname,"..","pathway_generator","web");
const clone = (value) => JSON.parse(JSON.stringify(value));
const source = {sourceId:"source-1",title:"General information source",publisherDisplay:"Publisher",url:"https://example.org/information",sourceLanguage:"en",jurisdiction:"FI"};
function entry(id="article-a") {return {explanationId:id,title:`Title ${id}`,body:"General short explanation.",status:"active",version:"1.0",audiences:["patient","caregiver"],sourceIds:[source.sourceId],evidence:[{sourceId:source.sourceId,quote:"Evidence",claimSupport:"General explanation"}],contentBlocks:[{blockId:`${id}-text`,type:"text",text:"For the patient.",audiences:["patient"],sourceIds:[source.sourceId]},{blockId:`${id}-video`,type:"video",title:"Caregiver video",url:"https://www.youtube.com/watch?v=abcdefghijk",summary:"Short video explanation.",transcript:"Full spoken transcript.",language:"en",audiences:["caregiver"],sourceIds:[source.sourceId]}],matching:{activityTypes:["care"],placement:"activity",priority:50,statuses:[]}};}
function deferred(){let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return{promise,resolve,reject};}
async function until(predicate){for(let n=0;n<100;n++){if(predicate())return;await new Promise((resolve)=>setImmediate(resolve));}assert.fail("The expected editor state was not reached.");}
function runtime({write=null,initialEntry=null}={}){
  const dom = new JSDOM(fs.readFileSync(path.join(web,"knowledge.html"),"utf8"),{url:"http://localhost/knowledge",runScripts:"outside-only",pretendToBeVisual:true});
  const {window}=dom, context=dom.getInternalVMContext(), requests=[], errors=[], timers=new Map();let nextTimer=1000;
  const server={entries:{"article-a":initialEntry ? clone(initialEntry) : entry(),"article-b":entry("article-b")},published:{"article-a":initialEntry ? clone(initialEntry) : entry(),"article-b":entry("article-b")},revisions:{"article-a":0,"article-b":0}};
  window.matchMedia=()=>({matches:false,addEventListener(){},removeEventListener(){}});window.scrollTo=()=>{};window.HTMLElement.prototype.scrollIntoView=()=>{};
  const realTimeout=window.setTimeout.bind(window),realClear=window.clearTimeout.bind(window);
  window.setTimeout=(callback,delay,...args)=>{if(delay===1000){const id=++nextTimer;timers.set(id,callback);return id;}return realTimeout(callback,delay,...args);};
  window.clearTimeout=(id)=>{if(!timers.delete(id))realClear(id);};
  window.HTMLDialogElement.prototype.showModal=function(){this.open=true;};window.HTMLDialogElement.prototype.close=function(value){if(value!==undefined)this.returnValue=value;this.open=false;this.dispatchEvent(new window.Event("close"));};
  window.addEventListener("error",(event)=>errors.push(event.error || event.message));
  function detail(id){return{entry:clone(server.entries[id]),sources:[source],kind:"explanation",revision:server.revisions[id],dirty:server.revisions[id]>0,base:clone(server.published[id]),published_entry:clone(server.published[id]),published_sources:[source],published_version:"1.0",published_revision:`published-${id}`,base_published_revision:`published-${id}`,status:"active"};}
  window.fetch=async(url,options={})=>{
    const request={url:String(url),method:options.method || "GET",body:typeof options.body === "string" ? JSON.parse(options.body) : options.body};requests.push(request);let payload;
    if(request.method!=="GET"){
      if(write) payload=await write(request,server,detail);
      if(payload===undefined && request.method==="PUT"){const id=request.url.split("/").pop();server.entries[id]=clone(request.body.entry);server.revisions[id]++;payload=detail(id);}
      if(payload===undefined && request.url.endsWith("/preview")) payload={issues:[],matches:[{patient_name:"Demo",track_id:"care",activity_id:"step",track:"Care",step:"Nurse review"}],added_matches:[],removed_matches:[],changes:[]};
      if(payload===undefined)throw new Error(`Unexpected write ${request.url}`);
    } else if(request.url.endsWith("/concepts"))payload={concepts:[]};
    else if(request.url.endsWith("/sources"))payload={sources:[source]};
    else if(request.url.endsWith("/entries"))payload={entries:Object.keys(server.entries).map((id)=>({id,title:server.entries[id].title,kind:"explanation",audiences:["patient"],status:server.revisions[id] ? "draft changes" : "active",dirty:server.revisions[id]>0}))};
    else payload=detail(decodeURIComponent(request.url.split("/").pop()));
    return{ok:true,status:200,json:async()=>clone(payload)};
  };
  ["ui/format.js","patient-ui.js","knowledge-admin.js"].forEach((file)=>vm.runInContext(fs.readFileSync(path.join(web,file),"utf8"),context,{filename:file}));
  const $=(selector)=>window.document.querySelector(selector);
  const input=(selector,value)=>{const field=$(selector);field.value=value;field.dispatchEvent(new window.Event("input",{bubbles:true}));return field;};
  return{window,server,requests,errors,$,input,ready:()=>until(() => $("#editor-title").textContent === "Title article-a" && $("#knowledge-form").getAttribute("aria-busy")==="false"),autoSave:async()=>{const callbacks=[...timers.values()];timers.clear();await Promise.all(callbacks.map((callback)=>callback()));},close:()=>window.close()};
}

test("automatic save keeps focus, selection and edits made while saving",async()=>{
  const pending=deferred();let first=true;
  const r=runtime({write:async(request,server,detail)=>{if(request.method==="PUT" && first){first=false;await pending.promise;server.entries["article-a"]=clone(request.body.entry);server.revisions["article-a"]++;return detail("article-a");}}});
  try{await r.ready();const field=r.input('[name="body"]',"First edit");field.focus();field.setSelectionRange(3,3);const saving=r.autoSave();await until(()=>r.requests.some((request)=>request.method==="PUT"));r.input('[name="body"]',"Newer edit while waiting");field.setSelectionRange(5,5);pending.resolve();await saving;
    assert.equal(r.$('[name="body"]'),field);assert.equal(r.window.document.activeElement,field);assert.equal(field.selectionStart,5);assert.equal(field.value,"Newer edit while waiting");assert.match(r.$("#save-state").textContent,/newer changes/i);
    await r.autoSave();assert.equal(r.server.entries["article-a"].body,"Newer edit while waiting");assert.equal(r.$("#save-entry").disabled,true);assert.deepEqual(r.errors,[]);
  }finally{r.close();}
});

test("switching articles waits for the saving session without copying its content",async()=>{
  const pending=deferred();const r=runtime({write:async(request,server,detail)=>{if(request.method==="PUT"){await pending.promise;server.entries["article-a"]=clone(request.body.entry);server.revisions["article-a"]++;return detail("article-a");}}});
  try{await r.ready();r.input('[name="body"]',"Saved only to article A");const saving=r.autoSave();await until(()=>r.requests.some((request)=>request.method==="PUT"));r.$('[data-entry-id="article-b"]').click();pending.resolve();await saving;await until(()=>r.$("#editor-title").textContent === "Title article-b");
    assert.equal(r.$('[name="body"]').value,"General short explanation.");assert.equal(r.server.entries["article-a"].body,"Saved only to article A");assert.equal(r.server.entries["article-b"].body,"General short explanation.");assert.deepEqual(r.errors,[]);
  }finally{r.close();}
});

test("media summary, transcript and audiences stay separate in real patient preview and saving",async()=>{
  const r=runtime();try{await r.ready();r.$('[data-section="content"]').click();const video='[data-block-id="article-a-video"]';
    assert.equal(r.$(`${video} [data-field="summary"]`).value,"Short video explanation.");assert.equal(r.$(`${video} [data-field="transcript"]`).value,"Full spoken transcript.");
    r.input(`${video} [data-field="summary"]`,"Updated short summary.");r.$("#preview-toggle").click();r.$("#preview-audience").value="caregiver";r.$("#preview-audience").dispatchEvent(new r.window.Event("change"));
    assert.match(r.$("#preview-knowledge").textContent,/Updated short summary/);assert.match(r.$("#preview-knowledge").textContent,/Full spoken transcript/);assert.doesNotMatch(r.$("#preview-knowledge").textContent,/For the patient/);
    r.$('[data-viewport="mobile"]').click();assert.equal(r.$("#patient-preview").classList.contains("preview-mobile"),true);assert.match(r.$("#preview-size-note").textContent,/actual 390 px/);
    r.$(`${video} [data-audience="caregiver"]`).click();assert.match(r.$("#preview-knowledge").textContent,/No content is available for this audience/);await r.autoSave();
    const block=r.server.entries["article-a"].contentBlocks.find((item)=>item.type==="video");assert.equal(block.summary,"Updated short summary.");assert.equal(block.transcript,"Full spoken transcript.");assert.deepEqual(block.audiences,[]);assert.deepEqual(r.errors,[]);
  }finally{r.close();}
});

test("publishing locks editing until confirmation and cancel restores all controls",async()=>{
  const r=runtime();try{await r.ready();r.input('[name="body"]',"Reviewed draft explanation.");await r.autoSave();r.$("#publish-entry").click();await until(()=>r.$("#knowledge-decision").open);
    assert.match(r.$("#decision-copy").textContent,/1 currently published care steps/);assert.equal(r.$('[name="body"]').disabled,true);assert.equal(r.$("#save-entry").disabled,true);
    [...r.window.document.querySelectorAll("#decision-actions button")].find((button)=>button.textContent==="Keep as draft").click();await until(()=>!r.$('[name="body"]').disabled);
    assert.equal(r.$('[data-entry-id="article-b"]').disabled,false);assert.equal(r.$("#publish-entry").disabled,false);assert.equal(r.requests.filter((request)=>request.url.endsWith("/publish")).length,0);assert.deepEqual(r.errors,[]);
  }finally{r.close();}
});

test("upload completion follows the stable block after moving it",async()=>{
  const pending=deferred();const r=runtime({write:async(request)=>{if(request.url.endsWith("/media"))return await pending.promise;}});
  try{await r.ready();r.$('[data-section="content"]').click();r.$("#block-type").value="image";r.$("#add-block").click();const image=r.$("#content-blocks details:last-child"),id=image.dataset.blockId,file=image.querySelector('[type="file"]');Object.defineProperty(file,"files",{value:[new r.window.File(["image"],"diagram.png",{type:"image/png"})]});file.dispatchEvent(new r.window.Event("change"));await until(()=>r.requests.some((request)=>request.url.endsWith("/media")));image.querySelector('[data-action="up"]').click();pending.resolve({url:"/knowledge-media/diagram.png",media_type:"image/png"});await until(()=>r.$(`[data-block-id="${id}"] [data-field="url"]`).value==="/knowledge-media/diagram.png");await r.autoSave();
    const blocks=r.server.entries["article-a"].contentBlocks;assert.equal(blocks.find((block)=>block.blockId===id).url,"/knowledge-media/diagram.png");assert.equal(blocks.find((block)=>block.type==="video").url,"https://www.youtube.com/watch?v=abcdefghijk");assert.deepEqual(r.errors,[]);
  }finally{r.close();}
});

test("a failed save keeps input and retries with the same revision and publication token",async()=>{
  let fail=true;const r=runtime({write:async(request)=>{if(request.method==="PUT" && fail){fail=false;throw new Error("Simulated network interruption");}}});
  try{await r.ready();const field=r.input('[name="body"]',"Keep this explanation after failure.");field.focus();await r.autoSave();assert.match(r.$("#form-error").textContent,/changes are preserved/);assert.equal(field.value,"Keep this explanation after failure.");assert.equal(r.$("#save-entry").disabled,false);
    r.$("#save-entry").click();await until(()=>r.$("#save-entry").disabled && r.$("#save-state").textContent.includes("saved"));const writes=r.requests.filter((request)=>request.method==="PUT");assert.equal(writes.length,2);assert.equal(writes[0].body.base_revision,writes[1].body.base_revision);assert.equal(writes[0].body.base_published_revision,"published-article-a");assert.equal(writes[1].body.entry.body,field.value);assert.deepEqual(r.errors,[]);
  }finally{r.close();}
});

test("publication uses the confirmed revision, restores enabled controls and shows current published copy",async()=>{
  const r=runtime({write:async(request,server,detail)=>{if(request.url.endsWith("/publish")){assert.equal(request.body.base_revision,server.revisions["article-a"]);assert.equal(request.body.base_published_revision,"published-article-a");server.published["article-a"]=clone(server.entries["article-a"]);server.revisions["article-a"]=0;return{snapshot_id:"publication-2"};}}});
  try{await r.ready();r.input('[name="body"]',"The confirmed new explanation.");await r.autoSave();r.$("#publish-entry").click();await until(()=>r.$("#knowledge-decision").open);[...r.window.document.querySelectorAll("#decision-actions button")].find((button)=>button.textContent==="Publish for patients").click();await until(()=>r.$("#publication-badge").textContent==="Published" && !r.$('[name="body"]').disabled);
    assert.equal(r.$("#publish-entry").disabled,true);assert.equal(r.$("#save-entry").disabled,true);assert.equal(r.$('[data-entry-id="article-b"]').disabled,false);assert.equal(r.$("#retire-entry").disabled,false);r.$("#preview-toggle").click();r.$("#preview-content-version").value="published";r.$("#preview-content-version").dispatchEvent(new r.window.Event("change"));assert.match(r.$("#preview-version").textContent,/Published version/);assert.deepEqual(r.errors,[]);
  }finally{r.close();}
});

test("late placement preview cannot overwrite another selected article",async()=>{
  const pending=deferred();const r=runtime({write:async(request)=>{if(request.url.endsWith("/preview"))return pending.promise;}});
  try{await r.ready();r.$('[data-section="rules"]').click();r.$("#run-match-preview").click();await until(()=>r.requests.some((request)=>request.url.endsWith("/preview")));r.$('[data-entry-id="article-b"]').click();await until(()=>r.$("#editor-title").textContent === "Title article-b");pending.resolve({issues:[],matches:[{patient_name:"Wrong late patient",step:"Old step"}],changes:[]});await new Promise((resolve)=>setImmediate(resolve));assert.doesNotMatch(r.$("#matching-results").textContent,/Wrong late patient/);assert.deepEqual(r.errors,[]);
  }finally{r.close();}
});

test("a newly created draft keeps its assigned ID when typing continues during the first save",async()=>{
  const pending=deferred();const r=runtime({write:async(request,server,detail)=>{if(request.method==="POST" && request.url.endsWith("/entries")){await pending.promise;server.entries["new-article"]={...clone(request.body.entry),explanationId:"new-article"};server.published["new-article"]=null;server.revisions["new-article"]=1;return{...detail("new-article"),published_entry:null,status:"draft"};}if(request.method==="PUT" && request.url.endsWith("new-article")){assert.equal(request.body.entry.explanationId,"new-article");server.entries["new-article"]=clone(request.body.entry);server.revisions["new-article"]++;return{...detail("new-article"),published_entry:null,status:"draft"};}}});
  try{await r.ready();r.$("#new-entry").click();await until(()=>r.$("#editor-title").textContent==="New article");r.input('[name="title"]',"New article title");const saving=r.autoSave();await until(()=>r.requests.some((request)=>request.method==="POST" && request.url.endsWith("/entries")));r.input('[name="body"]',"Typed while first save was running.");pending.resolve();await saving;await r.autoSave();assert.equal(r.server.entries["new-article"].body,"Typed while first save was running.");assert.equal(r.server.entries["new-article"].explanationId,"new-article");assert.deepEqual(r.errors,[]);
  }finally{r.close();}
});

test("source-link preview reuses the patient component and does not invent article text",async()=>{
  const r=runtime();try{await r.ready();r.$("#new-link-entry").click();await until(()=>r.$("#editor-title").textContent==="New source link");r.input('[name="title"]',"Original publisher information");r.$('[data-section="sources"]').click();r.$("#source-library-select").value="source-1";r.$("#link-source").click();r.$("#preview-toggle").click();
    const link=r.$("#preview-knowledge .knowledge-link");assert.ok(link);assert.equal(link.href,"https://example.org/information");assert.match(link.textContent,/Original publisher information/);assert.match(link.textContent,/English · Opens in a new tab/);assert.equal(r.$('[name="body"]').closest("label").hidden,true);assert.equal(r.$('[aria-labelledby="audience-heading"]').hidden,true);assert.equal(r.$("#preview-audience").disabled,true);assert.equal(r.$("#preview-knowledge .patient-knowledge"),null);assert.deepEqual(r.errors,[]);
  }finally{r.close();}
});


test("an untouched published MRI article previews exact content without default-field changes",async()=>{
  const catalog=JSON.parse(fs.readFileSync(path.join(__dirname,"..","data","knowledge","patient-explanations-v1.json"),"utf8"));
  const original={...catalog.entries.find((item)=>item.explanationId === "explanation-mri"),explanationId:"article-a",title:"Title article-a"};
  assert.equal(Object.hasOwn(original,"language"),false);assert.equal(Object.hasOwn(original,"displayLanguage"),false);assert.equal(Object.hasOwn(original.matching,"statuses"),false);
  const r=runtime({initialEntry:original});
  try{await r.ready();r.$('[data-section="rules"]').click();r.$("#run-match-preview").click();await until(()=>r.requests.some((request)=>request.url.endsWith("/preview")));
    const untouched=r.requests.find((request)=>request.url.endsWith("/preview")).body.entry;assert.deepEqual(untouched,original);assert.equal(r.$("#publish-entry").disabled,true);
    r.$('[data-section="overview"]').click();r.input('[name="title"]',"A genuinely edited MRI title");r.$('[data-section="rules"]').click();r.$("#run-match-preview").click();await until(()=>r.requests.filter((request)=>request.url.endsWith("/preview")).length===2);
    const changed=r.requests.filter((request)=>request.url.endsWith("/preview"))[1].body.entry;assert.deepEqual(changed,{...original,title:"A genuinely edited MRI title"});assert.deepEqual(r.errors,[]);
  }finally{r.close();}
});

test("unedited optional defaults, hidden rule values and nonsequential block order are preserved",async()=>{
  const original=entry();delete original.language;delete original.displayLanguage;delete original.audiences;delete original.matching.placement;delete original.matching.priority;
  original.matching.statuses=["confirmed"];original.matching.activityTypes=["encounter","care"];original.contentBlocks[0].displayOrder=10;original.contentBlocks[1].displayOrder=20;
  const r=runtime({initialEntry:original});try{await r.ready();r.$('[data-section="rules"]').click();r.$("#run-match-preview").click();await until(()=>r.requests.some((request)=>request.url.endsWith("/preview")));assert.deepEqual(r.requests.find((request)=>request.url.endsWith("/preview")).body.entry,original);
    const active=r.$('[name="statuses"][value="active"]');active.click();r.$("#run-match-preview").click();await until(()=>r.requests.filter((request)=>request.url.endsWith("/preview")).length===2);const changed=r.requests.filter((request)=>request.url.endsWith("/preview"))[1].body.entry;assert.deepEqual(changed.matching.statuses,["confirmed","active"]);assert.deepEqual(changed.matching.activityTypes,["encounter","care"]);assert.equal(changed.contentBlocks[0].displayOrder,10);assert.deepEqual(r.errors,[]);
  }finally{r.close();}
});
