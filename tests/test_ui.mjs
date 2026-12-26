import {createServer, request} from "node:http";
import {createRequire} from "node:module";
import {join} from "node:path";
import {execFileSync} from "node:child_process";
import {mkdir, readFile, readdir, rename, writeFile} from "node:fs/promises";
import assert from "node:assert/strict";

const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || "playwright");
const [port, root, host, hostPort, python, mcpDir] = process.argv.slice(2);

const hostUrl = "http://127.0.0.1:" + hostPort;
const mcp = hostUrl+"/mcp";
const index = await readFile(join(host, "index.html"));
const hostServer = createServer((req,res) => {
    if (req.url === "/mcp") {
        // Forward to the isolated server without enabling cross-origin calls in production.
        const upstream = request({
            hostname: "127.0.0.1", port, path: "/mcp", method: req.method,
            headers: {...req.headers, host: "127.0.0.1:"+port}
        }, incoming => {
            res.writeHead(incoming.statusCode, incoming.headers);
            incoming.pipe(res);
        });
        upstream.on("error", () => res.destroy());
        res.on("close", () => upstream.destroy());
        req.pipe(upstream);
    }
    else if (req.url === "/api/servers") res.writeHead(200, {"Content-Type":"application/json"}).end(JSON.stringify([mcp]));
    else if (req.url === "/index.html") res.writeHead(200, {"Content-Type":"text/html"}).end(index);
    else res.writeHead(404).end();
});
await new Promise((resolve, reject) => hostServer.once("error", reject).listen(+hostPort,"127.0.0.1",resolve));
hostServer.unref();
const browser = await chromium.launch({executablePath: process.env.CHROME_PATH,
  args: process.env.STUDIO_TEST_NO_GPU ? ["--disable-gpu"] : []});
const page = await browser.newPage({viewport: {width: 1390, height: 940}});
const errors = [];
const testValue = 'dummy-value-for-browser-form';
const savedForms = [];
page.on("request", req => {
    if(req.url()!==mcp || req.method()!=="POST") return;
    if (req.postData()?.includes(testValue)) errors.push("plain value in MCP traffic");
    const msg=req.postDataJSON();
    if (msg.params?.name === "studio_credential_save") savedForms.push(Object.keys(msg.params.arguments).sort());
    if(msg.method==="tools/call" && !/^studio_(workbench_open|service_list|credential_begin|credential_save|project_get|project_list|review_list|plan_get|reference_preview|artifact_preview|card_preview|editable_preview)$/.test(msg.params.name))
      errors.push("unexpected UI tool: "+msg.params.name);
});
const thumbnailRequests = [];
let slowThumbnails = 0, activePreviews = 0, maxPreviews = 0;
page.on("console", m => {if(m.type()==="error") errors.push(m.text())});
page.on("requestfailed", req => errors.push(req.url() + " " + req.failure()?.errorText));
page.on("pageerror", e => errors.push(e.message));
page.setDefaultTimeout(8000);

// Load the official host and its sandbox from disk in this isolated context.
// Permit traffic only to the isolated localhost services.
await page.route("**/*", async route => {
    const url = new URL(route.request().url());
    if (url.origin === hostUrl) {
        let rpc;
        try { rpc = route.request().postDataJSON(); } catch {}
        if (rpc?.method === "tools/call" && rpc.params?.name === "studio_card_preview") {
            thumbnailRequests.push(rpc.params.arguments);
            ++activePreviews;
            maxPreviews = Math.max(maxPreviews, activePreviews);
            if (slowThumbnails) await new Promise(resolve=>setTimeout(resolve,slowThumbnails));
            try { return await route.fulfill({response:await route.fetch()}); }
            finally {--activePreviews;}
        }
        return route.continue();
    }
    if (url.hostname === "localhost" && url.pathname === "/sandbox.html") {
        return route.fulfill({path: join(host, "sandbox.html"), headers: {
            "Content-Security-Policy": "default-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline' 'unsafe-eval' blob: data:; img-src 'self' data: blob:; connect-src 'self'; frame-src 'none'; object-src 'none'; base-uri 'none'"
        }});
    }
    return route.abort();
});

const app = page.frameLocator("iframe").frameLocator("iframe");
const button = name => app.getByRole("button", {name, exact: true});
const clickStable = async locator => {
    // The official host adjusts both iframe heights after each view change.
    await page.locator("iframe").evaluate(async frame => {
        let stable = 0, last;
        for (let i = 0; i < 60 && stable < 5; i++) {
            await new Promise(requestAnimationFrame);
            const rect = frame.getBoundingClientRect();
            const value = [rect.y, rect.height, window.scrollY].join();
            stable = value === last ? stable + 1 : 0;
            last = value;
        }
    });
    await locator.click();
    await app.locator("body:not([aria-busy])").waitFor();
};
const click = name => clickStable(button(name));
const see = text => app.getByText(text, {exact: true}).first().waitFor();
const project = name => app.locator("section").filter({has: app.getByRole("heading", {name, exact: true})});
const open = async name => {
    await project(name).getByRole("button", {name: /打开工作台/}).press("Enter");
    await app.getByRole("navigation",{name:"项目导航"}).waitFor();
};
// Test producer uses the isolated MCP server directly. The only browser write permitted is the encrypted test form.
let sequence=0, currentProject, currentTask, validationId;
async function produce(name,args) {
  const response=await fetch(mcp,{method:"POST",
    headers:{"Content-Type":"application/json",Accept:"application/json, text/event-stream"},
    body:JSON.stringify({jsonrpc:"2.0",id:++sequence,method:"tools/call",params:{name,arguments:args}})});
  const {result,error}=await response.json();
  assert(!error && !result.isError,JSON.stringify(error || result.content));
  return result.structuredContent ?? JSON.parse(result.content[0].text);
}
const create=async(name,template,folder,optional=false)=>{
  await produce("studio_project_init",{name,template,root:join(root,folder).replaceAll("\\","/"),
    enabled:optional?["packaging"]:[],description:"独立测试 "+name});
};
const action=(suffix,params={})=>produce("studio_task_"+suffix,{project:currentProject,task_id:currentTask,...params});
const validateAndApprove=async(outcome="pass")=>{
  const results = Object.fromEntries((await action("get")).criteria.filter(c=>c.reviewer!=="human").map(({id, text}) => [
    id, {outcome, reason: `Fixture ${id} (${text}): ${outcome}`, evidence: ["Evidence/check.png"]},
  ]));
  validationId=(await action("validate",{decision:outcome,results,note:"Fixture evidence"})).validation.id;
  if(outcome==="pass") await action("review",{decision:"approve",validation_id:validationId,note:"Approved fixture"});
  await click("刷新");
};
const publish=async()=>{await action("publish",{validation_id:validationId});await click("刷新");};

function glbFixture(){
  const pts=[-.9,-.7,.5,.8,-.7,.5,.1,.9,.45,.25,-.1,-.9];
  const faces=[0,1,2,0,3,1,1,3,2,2,3,0];
  const bin=Buffer.alloc(72);
  pts.forEach((x,i)=>bin.writeFloatLE(x,4*i));
  faces.forEach((x,i)=>bin.writeUInt16LE(x,48+2*i));
  const mesh={asset:{version:"2.0"},scene:0,scenes:[{nodes:[0]}],nodes:[{mesh:0,translation:[1,0,0]}],
    meshes:[{primitives:[{attributes:{POSITION:0},indices:1}]}],buffers:[{byteLength:bin.length}],
    bufferViews:[{buffer:0,byteLength:48},{buffer:0,byteOffset:48,byteLength:24}],
    accessors:[{bufferView:0,count:4,componentType:5126,type:"VEC3"},{bufferView:1,count:12,componentType:5123,type:"SCALAR"}]};
  let json=Buffer.from(JSON.stringify(mesh));
  if(json.length%4)json=Buffer.concat([json,Buffer.alloc(4-json.length%4,32)]);
  const header=Buffer.alloc(20), bh=Buffer.alloc(8);
  header.write("glTF");header.writeUInt32LE(2,4);
  header.writeUInt32LE(28+json.length+bin.length,8);
  header.writeUInt32LE(json.length,12);header.write("JSON",16);
  bh.writeUInt32LE(bin.length);bh.writeUInt32LE(0x004e4942,4);
  return Buffer.concat([header,json,bh,bin]);
}
const initialMain = async()=>{
  const nav=app.getByRole("navigation",{name:"项目导航"});
  assert.deepEqual(await nav.getByRole("button").allTextContents(),["参考","进度","任务","产物"]);
  assert.equal(await nav.locator("[aria-current='page']").textContent(),"进度");
  assert.equal(await app.locator("aside").count(),0);
};
const folderFor=async(p,issue)=>{
  const {tasks}=JSON.parse(await readFile(join(p,"project.json"),"utf8"));
  const task=tasks.find(t=>t.issue===issue);
  if(task) return join(p,"Tasks",task.id);
  throw Error("Missing task "+issue);
};
const buildOutput=async(folder,kind,files,img)=>{
  await mkdir(join(folder,"Output",kind),{recursive:true});
  for(const [name,b] of Object.entries(files))await writeFile(join(folder,"Output",kind,name),b);
  await writeFile(join(folder,"Evidence","check.png"),img);
};
const newTask=async(step,issue,extra={})=>{
  currentProject=await app.locator('.studio-project strong').innerText();
  const db=await produce("studio_project_get",{project:currentProject});
  currentTask=(await produce("studio_task_create",{project:currentProject,target_id:db.targets[step-1].id,issue,...extra})).id;
  await click("刷新");
  await taskOpen(issue).click();
  await see(issue);
};
const card=(title)=>app.locator("button.gallery-card").filter({has:app.getByText(title,{exact:true})});
const taskOpen=title=>app.getByRole("button",{name:"打开任务："+title,exact:true});
const table=(kind)=>app.getByRole("table",{name:kind+"列表",exact:true});
const headings=(kind)=>table(kind).getByRole("columnheader").allTextContents();
try {
    await page.goto(hostUrl+"/index.html");
    await page.locator("select").nth(1).selectOption("studio_workbench_open");
    if (process.env.STUDIO_REVIEW_ONLY) {
        await page.getByRole("button",{name:"Call Tool"}).click();
        await see("ui-fixture");
        const template = await produce("studio_pipeline_get",{pipeline:"video",source:true});
        const films=join(root,"films").replaceAll(String.fromCharCode(92),"/");
        await produce("studio_project_init",{name:"ReviewFilm",root:films,plan:template});
        const plan = await produce("studio_plan_get",{project:"ReviewFilm"});
        assert.equal(plan.revision,1);
        const reviewProject=join(root,"films","ReviewFilm");
        const p1Git=JSON.parse(execFileSync("git",["show",plan.planCommit+":Plan.json"],{cwd:reviewProject,encoding:"utf8"}));
        assert.equal(p1Git.revision,1);
        await mkdir(join(reviewProject,"Source"));
        await writeFile(join(reviewProject,"Source","outline.md"),"Base A");
        await produce("studio_source_register",{project:"ReviewFilm",asset_type_id:"outline",file_id:"story",path:"Source/outline.md"});
        const task=await produce("studio_task_create",{project:"ReviewFilm",target_id:"outline",issue:"Review evidence fixture",file_id:"story"});
        assert(!task.planCommit);
        const base=task.gitCommit;
        await writeFile(join(reviewProject,"Source","outline.md"),"Different current bytes");
        plan.definition.assetTypes[0].checkpoints[0].validation.criteria[0].criteria="P2 review criterion";
        const p2=await produce("studio_plan_revise",{project:"ReviewFilm",expected_revision:1,plan:plan.definition,enabled:[]});
        assert.notEqual(p2.planCommit,plan.planCommit);
        const folder=await folderFor(reviewProject,"Review evidence fixture");
        await mkdir(join(folder,"Output","markdown_doc"));
        await writeFile(join(folder,"Output","markdown_doc","outline.md"),"# Review evidence fixture");
        await writeFile(join(folder,"Evidence","outline.md"),"Actual frozen review evidence");
        const summary=await produce("studio_task_get",{project:"ReviewFilm",task_id:task.id});
        const results=Object.fromEntries(summary.criteria.map(c=>[c.id,{outcome:"pass",reason:"Fixture check "+c.id,evidence:["Evidence/outline.md"]}]));
        const valid=await produce("studio_task_validate",{project:"ReviewFilm",task_id:task.id,decision:"pass",note:"Fixture review",results});
        assert.equal(valid.validation.planCommit,p2.planCommit);
        assert.deepEqual(valid.validation.checkpointIds,["outline_ready"]);
        assert.equal(valid.gitCommit,base);
        await click("全局审核");
        await see("Review evidence fixture");
        assert.equal(thumbnailRequests.length,0);
        if (process.env.STUDIO_REVIEW_SCREENSHOT_DIR)
            await project("Review evidence fixture").screenshot({path:join(process.env.STUDIO_REVIEW_SCREENSHOT_DIR,"NanoStudio-PlanGit-Review-Queue.png")});
        await app.getByRole("button",{name:"打开任务审核 →"}).press("Enter");
        await app.getByRole("button",{name:"← 返回全局审核"}).waitFor();
        await app.locator('[data-view="review"]').waitFor();
        assert.equal(await app.locator('[data-view="editor"]').count(),0);
        assert.equal(await app.getByText("可编辑的源文件与工具",{exact:true}).count(),0);
        const evidence=app.locator("summary").filter({hasText:"Evidence/outline.md"});
        await evidence.press("Enter");
        await see("Actual frozen review evidence");
        await click("← 返回全局审核");

        // P3 removes the P2 checkpoint and delivery while the P2 validation
        // awaits review. Current Plan and prior review must stay independent.
        const p3=JSON.parse(JSON.stringify(p2.definition).replaceAll('"outline_ready"','"outline_p3"'));
        p3.assetTypes[0].checkpoints[0].validation.criteria[0].criteria="P3 updated criterion";
        p3.deliverables=p3.deliverables.filter(d=>d.deliverableId!=="outline");
        const revised=await produce("studio_plan_revise",{project:"ReviewFilm",expected_revision:2,plan:p3,enabled:[]});
        assert.equal(revised.revision,3);
        const after=await produce("studio_task_get",{project:"ReviewFilm",task_id:task.id});
        assert.equal(after.validation.id,valid.validation.id);
        assert.equal(after.validation.planCommit,p2.planCommit);
        assert.equal(after.gitCommit,base);
        assert(after.planOrphaned && after.stateActions.some(a=>a.id==="approve"));
        assert(after.criteria.some(c=>c.text==="P2 review criterion"));
        const oldPlan=await produce("studio_plan_get",{project:"ReviewFilm",plan_commit:p2.planCommit});
        assert.equal(oldPlan.definition.assetTypes[0].checkpoints[0].checkpointId,"outline_ready");
        await click("刷新审核列表");
        await see("旧检查点已移出当前 Plan，继续按提交的 Plan 终审。");
        await app.getByRole("button",{name:"打开任务审核 →"}).press("Enter");
        const boundPlan=app.locator("summary").filter({hasText:/验收 Plan ·/});
        await boundPlan.press("Enter");
        await see("outline_ready · 剧情因果与场次目标");
        if (process.env.STUDIO_REVIEW_SCREENSHOT_DIR)
            await app.locator("details[open]").filter({has:boundPlan}).screenshot({path:join(process.env.STUDIO_REVIEW_SCREENSHOT_DIR,"NanoStudio-PlanGit-P2-Checkpoint.png")});
        await produce("studio_task_review",{project:"ReviewFilm",task_id:task.id,decision:"approve",validation_id:valid.validation.id,note:"P2 fixture approval"});
        const published=await produce("studio_task_publish",{project:"ReviewFilm",task_id:task.id,validation_id:valid.validation.id});
        assert.equal(published.gitCommit,base);
        assert.equal(published.validation.planCommit,p2.planCommit);
        assert.equal(execFileSync("git",["show",base+":Source/outline.md"],{cwd:reviewProject,encoding:"utf8"}),"Base A");
        assert.equal((await produce("studio_artifact_preview",{project:"ReviewFilm",task_id:task.id,path:"Evidence/outline.md"})).text,"Actual frozen review evidence");
        await click("← 返回全局审核");
        await see("当前类别没有待办。");

        // Extract -> explicit existing template write -> new Project from
        // actual saved P3 definition in the temporary catalog.
        const proposal=await produce("studio_plan_extract_pipeline",{project:"ReviewFilm",expected_revision:3});
        assert.equal(proposal.saved,false);
        await produce("studio_pipeline_update",{pipeline:"video",template:proposal.pipeline});
        await produce("studio_project_init",{name:"FromPlan",root:films,template:"video"});
        const fromPlan=await produce("studio_plan_get",{project:"FromPlan"});
        assert.equal(fromPlan.definition.assetTypes[0].checkpoints[0].validation.criteria[0].criteria,"P3 updated criterion");
        assert(!fromPlan.definition.deliverables.some(d=>d.deliverableId==="outline"));
        // Recorded failed attempt and retry bind independent Plan versions.
        const failed=await produce("studio_task_create",{project:"FromPlan",target_id:"type:outline",target_goal_ids:["outline_p3"],issue:"Failed Plan attempt"});
        const failFolder=await folderFor(join(root,"films","FromPlan"),"Failed Plan attempt");
        await writeFile(join(failFolder,"Evidence","outline.md"),"Failed evidence");
        const failSummary=await produce("studio_task_get",{project:"FromPlan",task_id:failed.id});
        const failResults=Object.fromEntries(failSummary.criteria.map(c=>[c.id,{outcome:"fail",reason:"Fixture failed "+c.id,evidence:["Evidence/outline.md"]}]));
        const first=await produce("studio_task_validate",{project:"FromPlan",task_id:failed.id,decision:"fail",note:"First attempt",results:failResults});
        assert.equal(first.validation.planCommit,fromPlan.planCommit);
        fromPlan.definition.assetTypes[0].checkpoints[0].validation.criteria[0].criteria="New retry criterion";
        const retryPlan=await produce("studio_plan_revise",{project:"FromPlan",expected_revision:1,plan:fromPlan.definition,enabled:[]});
        const retry=await produce("studio_task_validate",{project:"FromPlan",task_id:failed.id,decision:"fail",note:"Second attempt",results:failResults});
        assert.equal(retry.validation.planCommit,retryPlan.planCommit);
        assert.deepEqual(retry.validation_history,[first.validation]);

        await click("项目列表");
        await open("ReviewFilm");
        await click("任务");
        await taskOpen("Review evidence fixture").press("Enter");
        await see("Review evidence fixture");
        const archivedEvidence=app.locator("summary").filter({hasText:"Evidence/outline.md"});
        await archivedEvidence.press("Enter");
        await see("Actual frozen review evidence");
        if (process.env.STUDIO_REVIEW_SCREENSHOT_DIR)
            await app.locator("details[open]").filter({has:archivedEvidence}).screenshot({path:join(process.env.STUDIO_REVIEW_SCREENSHOT_DIR,"NanoStudio-PlanGit-Archived-Evidence.png")});
        assert.deepEqual(errors,[]);
        console.log("PASS actual MCP App P1 Base A / P2 submission / P3 retired checkpoint, bound review and publication; Git Plan history, fail/retry, explicit template save");
    } else {
    if (process.platform === "win32") {
        await produce("studio_service_manage", {action:"credential", key:"form-key", data:{name:"Test key",kind:"dpapi"}});
        await produce("studio_service_manage", {action:"endpoint", key:"form-api",
          data:{name:"Test API",kind:"api",address:"https://example.org",credential:"form-key"}});
        const input = page.getByRole("textbox", {name:"Input"});
        await input.fill(JSON.stringify({credential_form:{credential:"form-key", endpoint:"form-api"}}));
        await page.getByRole("button", {name: "Call Tool"}).click();
        await see("授权 API Key");
        await see("https://example.org");
        const password = app.getByLabel("API Key", {exact:true});
        await password.fill(testValue);
        await click("加密保存并授权");
        await see("已加密保存，尚未向服务商验证密钥。");
        assert.deepEqual(savedForms, [["ciphertext","iv","ticket","wrapped"]]);
        const catalog = await produce("studio_service_list",{});
        assert.equal(catalog.credentials["form-key"].configured,true);
        assert.ok(!JSON.stringify(catalog).includes(testValue));
        assert.ok(!errors.length,errors.join(", "));
        await click("← 返回项目列表");
        console.log("PASS targeted credential form, encrypted MCP traffic and saved status");
    } else {
        await page.getByRole("button", {name: "Call Tool"}).click();
    }
    await see("ui-fixture");
    assert.equal(await button("打开工作台 →").count(), 1, "Fixture must be isolated");
    assert.equal(await button("设置").count(),0);
    assert.equal(await button("创建项目").count(),0);
    await create("Demo","metahuman","people");
    await produce("studio_service_bind",{project:"Demo",slot:"preview_image_source",service_key:"local-image"});
    await create("Film","video","films");
    await create("Optional","metahuman","films",true);
    await click("刷新项目列表");
    await click("全局审核");
    await see("全局审核");
    await click("项目列表");
    await open("Optional");
    await initialMain();
    await click("交付标准");
    await see("Optional · 交付标准");
    await click("进度");
    await see("工程进度");
    await see("尚未开始 · 0 个任务");
    // Compare the entire visible graph to the authoritative selected Plan:
    // a new checkpoint must appear; omissions, duplicates and extra nodes fail.
    const optionalPlan = await produce("studio_project_get", {project:"Optional"});
    const expectedGraphKeys = [
      ...optionalPlan.assetTypes.flatMap(asset => [asset,...asset.components].flatMap(group =>
        group.checkpoints.map(cp => asset.assetTypeId + ":" + cp.checkpointId))),
      ...optionalPlan.deliverables.map(d => "delivery:" + d.deliverableId)
    ].sort();
    const actualGraphKeys = await app.locator(".flow-node").evaluateAll(nodes =>
      nodes.map(node => node.dataset.key).sort());
    assert.deepEqual(actualGraphKeys, expectedGraphKeys, "Every selected Plan checkpoint and delivery must have exactly one graph node");
    await app.locator('button[data-key="character:facial_trace"]').press("Enter");
    const links = app.locator('.flow-info .flow-links:visible');
    await links.getByRole("button",{name:/空间对齐与变换烘焙达标/}).click();
    await app.locator('button[data-key="aligned_model:alignment"][aria-pressed="true"]').waitFor();
    await links.getByRole("button",{name:/面部特征标定完成/}).click();
    await app.locator('button[data-key="character:facial_trace"][aria-pressed="true"]').waitFor();
    assert.match(await app.locator('button[data-key="turnaround:likeness"]').innerText(), /未开始/);
    assert.match(await app.locator('button[data-key="delivery:views"]').innerText(), /等待前置条件/);
    await app.locator('button[data-key="character:outfit_fit"]').press("Enter");
    await see("服装 · outfit");
    await see("核验事实 · 肩带侧面特写和皮肤距离记录");
    assert.equal(await app.getByText(/核验此目标|创建交付任务|标记需复核/).count(),0);
    await click("任务");
    assert.equal(await button("＋ 新建任务").count(),0);
    await click("切换项目");
    const nano=join(root,"films","Film");
    await produce("studio_service_bind",{project:"Film",slot:"preview_markdown_source",service_key:"local-text"});
    const refFolder=join(nano,"References");
    await mkdir(refFolder);
    await produce("studio_reference_register", {project:"Film", reference_id:"R-brief",
      title:"Fixture reference", target_name:"brief.txt", content:"Fixture brief for Nano Studio"});
    const thumbPng=await page.evaluate(()=>{
      const c=document.createElement("canvas");c.width=960;c.height=540;
      const ctx=c.getContext("2d");ctx.fillStyle="#3377bb";ctx.fillRect(20,10,910,520);
      ctx.fillStyle="#f8ac32";ctx.fillRect(100,70,190,150);return c.toDataURL().split(",")[1];
    });
    await writeFile(join(refFolder,"large.png"),Buffer.from(thumbPng,"base64"));
    await writeFile(join(refFolder,"head.glb"),glbFixture());
    await writeFile(join(refFolder,"missing.png"),Buffer.from(thumbPng,"base64"));
    const items=[{id:"R-photo", title:"Preview photograph",path:"References/large.png"},
      {id:"R-model", title:"Preview model",path:"References/head.glb"},
      {id:"R-missing", title:"Unavailable source",path:"References/missing.png"}];
    if(process.env.STUDIO_PREVIEW_FFMPEG){
      execFileSync(process.env.STUDIO_PREVIEW_FFMPEG,["-nostdin","-v","error","-f","lavfi","-i",
        "color=c=green:s=320x180:d=0.300","-c:v","libx264","-pix_fmt","yuv420p",join(refFolder,"clip.mp4")]);
      items.push({id:"R-video",title:"Preview video",path:"References/clip.mp4"});
    }
    for (const {id,title,path} of items)
      await produce("studio_reference_register", {project:"Film",reference_id:id,title,path});
    await rename(join(refFolder,"missing.png"),join(refFolder,"moved.png"));
    await open("Film");
    await initialMain();
    await click("任务");
    assert.equal(await app.getByLabel("任务目标",{exact:true}).locator("option").count(),30);
    slowThumbnails = 5000;
    const galleryStart=performance.now();
    await click("参考");
    await see("Fixture reference");
    const shellMs=performance.now()-galleryStart;
    assert.equal(await app.locator('[data-collection="reference"]').getAttribute("data-mode"),"gallery");
    assert.equal(await app.locator('.card-preview-ready').count(),0,
      "collection visible before delayed network thumbnails");
    // Hold thumbnail HTTP traffic while visiting a live Detail and switching projects.
    const until = async predicate => {
      const deadline=Date.now()+7000;
      while (!predicate()) {if(Date.now()>deadline)throw Error("thumbnail wait timed out");
        await new Promise(ok=>setTimeout(ok,25));}
    };
    await until(()=>activePreviews>0);
    assert.equal(await app.locator("body").getAttribute("aria-busy"),null);
    await app.locator("article").filter({has:app.getByText("Fixture reference",{exact:true})}).getByRole("button",{name:"打开参考"}).click();
    await see("Fixture brief for Nano Studio");
    assert(activePreviews>0,"reference detail works before held background response");
    await click("← 返回参考");
    await app.getByText("Preview model",{exact:true}).scrollIntoViewIfNeeded();
    await click("列表");
    await click("任务");
    await click("切换项目");
    await open("Demo");
    assert(activePreviews>0,"tabs/project switch work while thumbnail responses are held");
    await until(()=>activePreviews===0);
    assert.equal(await app.locator(".card-preview-ready").count(),0,"late previews never land in another project");
    slowThumbnails = 400;
    await click("切换项目"); await open("Film"); await click("参考");
    await click("画廊");
    const modelCard=app.locator("article").filter({has:app.getByText("Preview model",{exact:true})});
    const modelButton=modelCard.getByRole("button",{name:"打开参考"});
    const y=()=>modelButton.evaluate(el=>el.getBoundingClientRect().y + window.scrollY);
    const beforeThumb=await y();
    await app.getByAltText("参考 · 模型线框").waitFor();
    assert(Math.abs((await y())-beforeThumb)<=1,"thumbnail may not move its card action");
    if (process.env.STUDIO_PREVIEW_FFMPEG) {
      await app.getByAltText("参考 · 图像缩略图").waitFor();
      // In a short host viewport, this card may not load until scrolled into view.
      await app.getByText("Preview video",{exact:true}).scrollIntoViewIfNeeded();
      await app.getByAltText("参考 · 视频首帧").waitFor();
    }
    const thumbs=await app.locator('.card-preview-ready img').evaluateAll(imgs=>imgs.map(i=>i.src.length));
    assert(thumbs.length >= (process.env.STUDIO_PREVIEW_FFMPEG ? 3 : 1));
    assert(thumbs.every(n=>n<=32800));
    assert(maxPreviews<=2,"preview concurrency: "+maxPreviews);
    const warmed=thumbnailRequests.length;
    await click("列表");
    assert.equal(await app.locator('[data-collection="reference"]').getAttribute("data-mode"),"list");
    assert.equal(await app.locator('.card-preview').count(),0);
    await click("任务"); await click("参考");
    assert.equal(await app.locator('[data-collection="reference"]').getAttribute("data-mode"),"list");
    assert.equal(thumbnailRequests.length,warmed);
    console.log("PASS collection no blocking thumbnails, 2-concurrency, List zero, mode persistence; shell "+Math.round(shellMs)+" ms, max data URI "+Math.max(...thumbs));
    slowThumbnails = 0;
    assert.equal(await app.locator('[data-collection="reference"] pre, [data-view="reference"]').count(),0);
    assert.deepEqual(await headings("参考"),["名称","参考 ID","类型","来源","文件更新","操作"]);
    assert.equal(await table("参考").locator("td[data-column=id] code").first().textContent(),"R-brief");
    assert.match(await table("参考").locator("td[data-column=updated] time").first().getAttribute("datetime"),/\+00:00$/);
    await table("参考").getByRole("button",{name:"按参考 ID排序",exact:true}).click();
    assert.equal(await table("参考").locator('th[data-column=id]').getAttribute("aria-sort"),"ascending");
    const dateSort=table("参考").getByRole("button",{name:"按文件更新排序",exact:true});
    const missingLast=()=>table("参考").locator("tbody tr:last-child td[data-column=id]").textContent();
    await dateSort.click(); assert.equal(await missingLast(),"R-missing");
    await dateSort.click(); assert.equal(await missingLast(),"R-missing");
    await app.getByRole("button",{name:"打开参考：Fixture reference",exact:true}).press("Enter");
    await app.locator('[data-view="reference"]').waitFor();
    await see("Fixture brief for Nano Studio");
    assert.equal(await app.locator('[data-collection="reference"], [data-view="editor"], [data-view="artifact"]').count(),0);
    await click("← 返回参考");
    await app.locator('[data-collection="reference"]').waitFor();
    await click("任务");
    await newTask(1,"UI review",{reference_ids:["R-brief"]});
    const thumbsBeforeReview = thumbnailRequests.length;
    await click("全局审核");
    const row = app.locator("section").filter({has:app.getByRole("heading",{name:"UI review",exact:true})});
    await row.getByRole("button",{name:"打开任务审核 →"}).click();
    await see("UI review");
    await app.getByRole("button",{name:"← 返回全局审核"}).waitFor();
    assert.equal(thumbnailRequests.length,thumbsBeforeReview,"Review list and task entry do not fetch cards");

    assert.equal(await button("提交验收").count(),0);
    const folder = await folderFor(nano,"UI review");
    assert.equal(await readFile(join(folder,"Inputs","References","R-brief","brief.txt"),"utf8"),"Fixture brief for Nano Studio");
    const img64=await page.evaluate(()=>{
      const c=document.createElement("canvas");c.width=480;c.height=360;
      const ctx=c.getContext("2d");ctx.fillStyle="#3377bb";ctx.fillRect(20,10,430,330);
      ctx.fillStyle="#f8ac32";ctx.fillRect(100,70,90,150);return c.toDataURL().split(",")[1];
    });
    const img=Buffer.from(img64,"base64");
    await buildOutput(folder,"markdown_doc",{"outline.md":"v1"},img);
    await writeFile(join(folder,"Source","editable.md"),"# 编辑预览\n\n**第一幕**");
    await click("刷新");
    await app.locator(".preview-inline-box .markdown-body strong",{hasText:"第一幕"}).waitFor();
    await click("独立预览");
    await app.locator('[data-view="preview"] .markdown-body h1',{hasText:"编辑预览"}).waitFor();
    await click("← 返回任务");
    await validateAndApprove("fail");
    const manuscript = "## 场次\n\n|镜号|内容|\n|---|---|\n|01|**对白**|\n\n<img src=x onerror=alert(1)>\n\n![示意图](https://example.invalid/a.png)";
    await writeFile(join(folder,"Output","markdown_doc","outline.md"),manuscript);
    await click("刷新");
    const proof = app.locator("details").filter({has: app.locator("summary", {hasText: /^Evidence\/check\.png$/})});
    await clickStable(proof.locator("summary"));
    await clickStable(proof.getByRole("button", {name: "查看图片", exact: true}));
    await proof.locator("img").evaluate(img=>img.decode());
    await validateAndApprove();
    await click("产物");
    await app.getByText(/暂无已发布版本/).waitFor();
    await click("任务");
    assert.deepEqual(await headings("任务"),["任务 ID","任务名称","任务记录更新","状态","操作"]);
    const taskRow=table("任务").getByRole("row").filter({has:app.getByText("UI review",{exact:true})});
    assert.match(await taskRow.locator("td[data-column=id] code").textContent(),/^T-[0-9a-f]{16}$/);
    assert.match(await taskRow.locator("td[data-column=updated] time").getAttribute("datetime"),/\+00:00$/);
    assert.equal(await taskRow.locator("td[data-column=state]").textContent(),"已通过");
    await taskOpen("UI review").click();
    await publish();
    await click("产物");
    await click("列表");
    assert.deepEqual(await headings("产物"),["名称","产物标识","类型","发布时间","状态","操作"]);
    const artifactRow=table("产物").getByRole("row").filter({has:app.getByText("UI review",{exact:true})});
    assert.match(await artifactRow.locator("td[data-column=id] code").textContent(),/^T-[0-9a-f]{16} \/ markdown_doc$/);
    assert.match(await artifactRow.locator("td[data-column=published] time").getAttribute("datetime"),/\+00:00$/);
    await clickStable(artifactRow.getByRole("button",{name:/打开产物：/}));
    assert.equal(await button("提交验收").count(),0);
    await app.locator('[data-view="artifact"]').waitFor();
    const article=app.locator('[data-view="artifact"] .markdown-body');
    await article.locator("h2",{hasText:"场次"}).waitFor();
    await article.locator("td strong",{hasText:"对白"}).waitFor();
    assert.equal(await article.locator("img,script").count(),0);
    assert.equal(await button("阅读文稿").count(),0);
    await click("← 返回产物");
    await click("画廊");
    console.log("PASS read-only task and artifact reports after MCP validation, review and publication");

    await click("任务");
    await newTask(2,"UI downstream",{input_task_ids:[folder.split(/[\\/]/).pop()]});
    await action("pull_inputs");
    const downstream=await folderFor(nano,"UI downstream");
    assert.equal(await readFile(join(downstream,"Inputs",folder.split(/[\\/]/).pop(),"markdown_doc","outline.md"),"utf8"),manuscript);
    await click("切换项目"); await open("Demo");
    await initialMain();
    await click("任务");
    const people=join(root,"people","Demo");
    await newTask(1,"Isolated turnaround sheet");
    const sheetDir = await folderFor(people,"Isolated turnaround sheet");
    await buildOutput(sheetDir,"turnaround_sheet",{"Turnaround.png":img},img);
    for (const [name,view_id] of [["Turnaround.png","turnaround_overlay"]]) {
      for (const dir of ["Source","Evidence"]) await writeFile(join(sheetDir,dir,name),img);
      await produce("studio_editable_preview",{project:currentProject,task_id:currentTask,
        checkpoint_id:"likeness",view_id});
    }
    execFileSync(python,[join(mcpDir,"..","tests","review_fixture.py"),currentProject,currentTask],
      {env:{...process.env,STUDIO_CONFIG:join(root,"config.json")}});
    await validateAndApprove();await publish();
    await click("进度");
    await app.locator('button[data-key="delivery:views"]').press("Enter");
    await app.getByRole("button",{name:/查看相关产物.*v1/}).click();
    await app.locator('[data-view="artifact"]').waitFor();
    await click("← 返回进度");
    await app.locator('button[data-key="delivery:views"][aria-pressed="true"]').waitFor();
    await click("产物"); await card("完整造型三视图").click();
    const image=app.locator(".artifact-zoom-surface img"); await image.evaluate(i=>i.decode());
    const size=()=>image.evaluate(i=>i.getBoundingClientRect().width);
    const fit=await size(); await click("放大"); assert(await size()>fit);
    await click("适应窗口"); assert.equal(await size(),fit);
    await click("全屏"); await button("退出全屏").waitFor(); await click("退出全屏");
    const downloadFallback="当前宿主不支持下载，请使用 Nano Studio 本机产物导出。";
    await see(downloadFallback);
    assert.equal(await button("下载原文件").count(),0);
    assert.equal(await image.getAttribute("src"),"data:image/png;base64,"+img64);
    assert.equal(await app.getByLabel("选择交付文件").count(),0);
    assert.equal(await image.getAttribute("alt"),"Turnaround.png");
    console.log("PASS single published turnaround sheet, zoom, fit, fullscreen and download fallback");

    await click("任务");
    await newTask(2,"Isolated static GLB",{input_task_ids:[(await folderFor(people,"Isolated turnaround sheet")).split(/[\\/]/).pop()]});
    const bytes=glbFixture();
    await action("pull_inputs");
    const staticFolder = await folderFor(people,"Isolated static GLB");
    await buildOutput(staticFolder,"mesh_bundle",{"head.glb":bytes,"manifest.obj":"v 0 0 0"},img);
    // Current MetaHuman rules require real readable retained image bytes for
    // each declared artifact view. Populate the synthetic fixture explicitly;
    // do not skip the real validation gate.
    const staticTask = await action("get");
    const requiredImages = new Set();
    for (const cp of staticTask.checkpoints) for (const view of staticTask.checkpointGuidance[cp.checkpointId].evidenceViews) {
      const binding = view.artifactPreview;
      if (!binding?.requiredOnPass) continue;
      assert.equal(binding.layout,"file","Static GLB fixture only supports required file image views");
      for (const name of [binding.params.filename,binding.params.compareFilename].filter(Boolean)) {
        assert.match(name,/\.png$/i,"Required fixture must be a PNG image");
        const path = join(staticFolder,"Evidence",binding.evidenceFolder||"",name);
        await mkdir(join(staticFolder,"Evidence",binding.evidenceFolder||""),{recursive:true});
        await writeFile(path,img);
        requiredImages.add(path);
      }
    }
    assert(requiredImages.size >= 2,"Alignment fixture must retain front/side evidence");
    await validateAndApprove();
    await click("产物");
    assert.equal(await card("3D 网格与贴图包").count(),0);
    await click("任务");await taskOpen("Isolated static GLB").click();await publish();
    await click("产物");await card("3D 网格与贴图包").click();
    const canvas=app.locator("canvas");
    await button("重置视角").waitFor();
    // Host resizes the iframe after mount and Chrome composites WebGL
    // asynchronously. Compare settled frames, preserving byte equality.
    async function stableGeometry() {
      let before=await canvas.screenshot();
      for(let frame=0; frame<12; frame++){
        const after=await canvas.screenshot();
        if(before.equals(after))return after;
        before=after;
      }
      throw Error("geometry view did not settle");
    }
    const img0=await stableGeometry();
    await canvas.press("ArrowRight");
    const img1=await stableGeometry();
    assert(!img0.equals(img1),"orbit must repaint the geometry");
    await click("放大模型");
    const img2=await stableGeometry();
    assert(!img1.equals(img2),"zoom must repaint the geometry");
    await click("重置视角");
    assert(img0.equals(await stableGeometry()),"reset restores initial geometry view");
    await see(downloadFallback);
    await app.getByLabel("选择交付文件").selectOption("1");
    await see("此文件需用原生工具打开，Nano Studio 不提供交互预览。");
    assert.equal(await app.getByText(downloadFallback,{exact:true}).count(),0);
    console.log("PASS genuinely published isolated GLB raster, orbit, zoom, reset and native fallback");

    await click("任务");
    assert.deepEqual(await headings("任务"),["任务 ID","任务名称","任务记录更新","状态","操作"]);
    assert.equal(await table("任务").locator("[data-column=checkpoint]").count(),0);
    const stageFilter=app.getByLabel("任务目标",{exact:true});
    assert.equal(await stageFilter.inputValue(),"");
    const taskRequestCount=()=>thumbnailRequests.filter(item=>item.category==="task").length;
    const listPreviewBefore=taskRequestCount();
    const taskNames=()=>table("任务").locator("tbody td[data-column=title]").allTextContents();
    assert.equal((await taskNames()).length,2);
    await stageFilter.selectOption("1");
    assert.deepEqual(await taskNames(),["Isolated turnaround sheet"]);
    await stageFilter.selectOption("2");
    assert.deepEqual(await taskNames(),["Isolated static GLB"]);
    await stageFilter.selectOption("");
    assert.equal((await taskNames()).length,2);
    assert.equal(taskRequestCount(),listPreviewBefore);
    const titleWidth=await table("任务").locator("th[data-column=title]").evaluate(th=>th.offsetWidth/th.closest("table").offsetWidth);
    assert(titleWidth>.36,"freed stage width is allocated to task names");
    if (process.env.STUDIO_LIST_SCREENSHOT)
      await table("任务").screenshot({path:process.env.STUDIO_LIST_SCREENSHOT});
    console.log("PASS stage works only as a task filter, task width is reallocated, List requests no media");
    // Resize only the outer Host; its child workspace supplies its own mobile styles.
    await page.addStyleTag({content:"iframe {width:390px!important;max-width:390px!important}"});
    await click("任务");
    const [width,content]=await app.locator("html").evaluate(el=>[el.clientWidth,el.scrollWidth]);
    assert(width<=390&&width>0);
    assert(content<=width+1,"horizontal overflow: "+content+" in "+width);
    const tableWidths=await app.locator('[data-collection="task"]').evaluate(el=>[el.clientWidth,el.scrollWidth]);
    assert(tableWidths[1]>tableWidths[0],"table, not page, holds the horizontal overflow");
    await click("进度");
    await initialMain();
    assert.deepEqual(errors,[]);
    console.log("PASS 390px official Host and project isolation in Chrome", browser.version());
    }
} catch(e) {
    console.error(errors);
    for(const frame of page.frames())
      console.error(frame.url(),(await frame.locator("body").innerText({timeout:1000}).catch(()=> "")).slice(-900));
    throw e;
} finally {
    hostServer.close();
    hostServer.closeAllConnections();
    await browser.close();
}
