import {createServer, request} from "node:http";
import {createRequire} from "node:module";
import {join} from "node:path";
import {execFileSync} from "node:child_process";
import {mkdir, readFile, readdir, writeFile} from "node:fs/promises";
import assert from "node:assert/strict";

const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || "playwright");
const [port, root, host, hostPort] = process.argv.slice(2);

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
const browser = await chromium.launch({executablePath: process.env.CHROME_PATH});
const page = await browser.newPage({viewport: {width: 1390, height: 940}});
const errors = [];
const sampleKey = "host-only-dummy-credential";
let encryptedUploads = 0;
page.on("request", req => {
    const body = req.postData() || "";
    if (body.includes(sampleKey)) errors.push("plaintext in request");
    if (body.includes("studio_credential_save") && body.includes("ciphertext")) encryptedUploads++;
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
const click = async name => {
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
    await button(name).click();
    await app.locator("body:not([aria-busy])").waitFor();
};
const see = text => app.getByText(text, {exact: true}).first().waitFor();
const project = name => app.locator("section").filter({has: app.getByRole("heading", {name, exact: true})});
const open = async name => {
    await project(name).getByRole("button", {name: /打开工作台/}).click();
    await app.getByRole("navigation",{name:"项目导航"}).waitFor();
};
const create = async (name, template, folder, optional = false) => {
    await app.getByPlaceholder("项目名称").fill(name);
    const description = "独立测试 " + name;
    const directory = join(root, folder, name);
    await app.getByPlaceholder(/项目简介/).fill(description);
    await app.getByLabel("项目根目录").selectOption(join(root, folder).replaceAll("\\", "/"));
    assert.equal(await app.getByLabel("流程").inputValue(), folder === "films" ? "video" : "metahuman");
    await app.getByLabel("流程").selectOption(template);
    if (optional) {
        const box = app.getByRole("checkbox");
        await box.press("Space");
        assert(await box.isChecked());
    }
    await click("创建项目");
    await see(name);
    const metadata = JSON.parse(await readFile(join(directory, "project.json"), "utf8"));
    assert.equal(metadata.description, description);
    assert.equal(metadata.name, name);
    assert.equal(metadata.pipeline, template);
    assert.deepEqual(metadata.enabled, optional ? ["packaging"] : []);
    assert(!(await readdir(directory)).includes("pipeline.json"));
};
const task = async (issue, scope = {}) => {
    for (const [name, value] of Object.entries(scope)) await app.getByLabel(name,{exact:true}).fill(value);
    await app.locator("textarea").fill(issue);
    await click("发起人工任务");
    await see(issue);
};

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
  assert.deepEqual(await nav.getByRole("button").allTextContents(),["参考","流程","任务","产物"]);
  assert.equal(await nav.locator("[aria-current='page']").textContent(),"任务");
  assert.equal(await app.locator("aside").count(),0);
};
const folderFor=async(p,issue)=>{
  const d=join(p,"Pipeline");
  for(const id of (await readdir(d)).filter(id=>id.startsWith("T-"))){
    const f=join(d,id),record=JSON.parse(await readFile(join(f,"task.json"),"utf8"));
    if(record.issue===issue)return f;
  }
  throw Error("Missing task "+issue);
};
const buildOutput=async(folder,kind,files,img)=>{
  await mkdir(join(folder,"Output",kind),{recursive:true});
  for(const [name,b] of Object.entries(files))await writeFile(join(folder,"Output",kind,name),b);
  await writeFile(join(folder,"Evidence","check.png"),img);
};
const newTask=async(step,issue,scope={})=>{
  await click("＋ 新建任务");
  if(step!==1)await app.getByLabel("新建任务交付或目标").selectOption(String(step));
  await task(issue,scope);
};
const card=(title)=>app.locator("button.gallery-card").filter({has:app.getByText(title,{exact:true})});
const taskOpen=title=>app.getByRole("button",{name:"打开任务："+title,exact:true});
const table=(kind)=>app.getByRole("table",{name:kind+"列表",exact:true});
const headings=(kind)=>table(kind).getByRole("columnheader").allTextContents();
try {
    await page.goto(hostUrl+"/index.html");
    await page.locator("select").nth(1).selectOption("studio_workbench_open");
    await page.getByRole("button", {name: "Call Tool"}).click();
    await see("ui-fixture");
    assert.equal(await button("打开工作台 →").count(), 1, "Fixture must be isolated");
    await click("设置");
    await click("接入点");
    await click("＋ 新增接入点");
    await app.getByLabel(/唯一标识/).fill("cloud");
    await app.getByLabel("接入点名称").fill("Cloud");
    await app.getByLabel(/Base URL/).fill("https://example.org");
    await click("保存");
    await see("Cloud");
    await click("编辑定义");
    await app.getByLabel(/Base URL/).fill("https://example.org/v1");
    await click("保存");
    await see("https://example.org/v1");
    await click("凭证");
    await click("＋ 新增凭证");
    await app.getByLabel(/唯一标识/).fill("test-key");
    await app.getByLabel("凭证名称").fill("Test key");
    await click("保存");
    for (const action of ["录入 API Key", "更换 API Key"]) {
        await click(action);
        await app.getByLabel("密钥授权地址").selectOption("cloud");
        const key = app.getByPlaceholder("粘贴 API Key");
        assert.equal(await key.getAttribute("type"), "password");
        await key.fill(sampleKey + encryptedUploads);
        await click(encryptedUploads ? "确认替换并授权" : "加密保存并授权");
        await see("已配置 · 管理员");
        await see("授权地址 · https://example.org/v1");
    }
    assert.equal(encryptedUploads, 2);
    await click("移除");
    await click("确认删除凭证和密文");
    await see("暂无凭证。");
    await click("接入点");
    await click("移除");
    await click("确认移除定义");
    await see("暂无接入点。");
    await click("← 返回项目列表");
    assert.deepEqual(errors, []);
    console.log("PASS Host endpoint CRUD, encrypted credential entry, rotation and removal");
    await create("Demo","metahuman","people");
    await create("Film","video","films");
    await create("Optional","metahuman","films",true);
    await open("Optional");
    await initialMain();
    await click("流程");
    assert.equal(await app.locator("section[data-asset]").count(),3);
    await app.locator('details[data-goal="outfit_fit"] summary').click();
    await see("服装 · outfit");
    await see("所需证据 · 肩带侧面特写和皮肤距离记录");
    await app.locator('details[data-goal="outfit_fit"]').getByText("核验此目标").click();
    await see("选择核验目标。只需提交证据，无需导出文件。");
    assert.equal(await app.locator('input[value="outfit_fit"]').isChecked(),true);
    assert.equal(await app.locator('input[value="rig"]').isChecked(),false);
    const prerequisite=app.getByText(/上游尚未发布/);
    assert.equal(await prerequisite.isVisible(),false);
    await app.locator('input[value="skin"]').check();
    assert.equal(await prerequisite.isVisible(),true);
    await app.locator('input[value="skin"]').uncheck();
    await task("Check garment fit");
    await see("将核验材料放入 Evidence。目标核验不产生交付文件。");
    const assessment=await folderFor(join(root,"films","Optional"),"Check garment fit");
    const record=JSON.parse(await readFile(join(assessment,"task.json"),"utf8"));
    assert.deepEqual(record.targetGoalIds,["outfit_fit"]);
    assert.equal(record.deliverableId,null);
    assert.deepEqual(record.inputs,{});
    console.log("PASS component goal selection and independent task without unrelated inputs");
    await click("任务");
    assert.equal(await app.getByLabel("任务目标",{exact:true}).locator("option").count(),9);
    await click("切换项目");
    const nano=join(root,"films","Film");
    const refFolder=join(nano,"References");
    await mkdir(refFolder);
    await writeFile(join(refFolder,"brief.txt"),"Fixture brief for Nano Studio");
    const thumbPng=await page.evaluate(()=>{
      const c=document.createElement("canvas");c.width=960;c.height=540;
      const ctx=c.getContext("2d");ctx.fillStyle="#3377bb";ctx.fillRect(20,10,910,520);
      ctx.fillStyle="#f8ac32";ctx.fillRect(100,70,190,150);return c.toDataURL().split(",")[1];
    });
    await writeFile(join(refFolder,"large.png"),Buffer.from(thumbPng,"base64"));
    await writeFile(join(refFolder,"head.glb"),glbFixture());
    const items=[{id:"R-brief",title:"Fixture reference",path:"References/brief.txt"},
      {id:"R-photo", title:"Preview photograph",path:"References/large.png"},
      {id:"R-model", title:"Preview model",path:"References/head.glb"},
      {id:"R-missing", title:"Unavailable source",path:"References/missing.png"}];
    if(process.env.STUDIO_PREVIEW_FFMPEG){
      execFileSync(process.env.STUDIO_PREVIEW_FFMPEG,["-nostdin","-v","error","-f","lavfi","-i",
        "color=c=green:s=320x180:d=0.300","-c:v","libx264","-pix_fmt","yuv420p",join(refFolder,"clip.mp4")]);
      items.push({id:"R-video",title:"Preview video",path:"References/clip.mp4"});
    }
    await writeFile(join(refFolder,"index.json"),JSON.stringify({version:1,items}));
    await open("Film");
    await initialMain();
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
    await click("＋ 新建任务");
    const refBox=app.getByLabel("Fixture reference");
    await refBox.press("Space");
    assert(await refBox.isChecked());
    await task("UI review");
    await app.locator('[data-view="editor"]').waitFor();
    const validateAndApprove = async (outcome="pass") => {
      assert.equal(await button("通过最终验收").count(),0);
      await app.getByLabel("Validation 总结").fill("Checked the frozen fixture");
      const results=app.getByLabel(/ 结果$/);
      assert(await results.count()>0);
      for(let i=0;i<await results.count();i++) {
        const id=(await results.nth(i).getAttribute("aria-label")).split(" ")[0];
        await results.nth(i).selectOption(outcome);
        await app.getByLabel(id+" 理由",{exact:true}).fill("Verified");
        await app.getByLabel(id+" 冻结证据",{exact:true}).selectOption("Evidence/check.png");
      }
      if(outcome === "fail") return click("核验失败并退回");
      await click("核验通过");
      await app.getByLabel("通过最终验收说明").fill("Approved fixture");
      await click("通过最终验收");
    };
    await click("提交验收");
    assert.match(await app.locator("#status").innerText(), /证据|交付/);
    const folder = await folderFor(nano,"UI review");
    assert.equal(await readFile(join(folder,"Inputs","References","R-brief","brief.txt"),"utf8"),"Fixture brief for Nano Studio");
    const img64=await page.evaluate(()=>{
      const c=document.createElement("canvas");c.width=480;c.height=360;
      const ctx=c.getContext("2d");ctx.fillStyle="#3377bb";ctx.fillRect(20,10,430,330);
      ctx.fillStyle="#f8ac32";ctx.fillRect(100,70,90,150);return c.toDataURL().split(",")[1];
    });
    const img=Buffer.from(img64,"base64");
    await buildOutput(folder,"markdown_doc",{"outline.md":"v1"},img);
    await writeFile(join(folder,"Source","editable.md"),"source");
    await click("提交验收");
    await validateAndApprove("fail");
    await writeFile(join(folder,"Output","markdown_doc","outline.md"),"v2");
    await click("重新提交");
    await app.locator("summary").getByText("Evidence/check.png", {exact: true}).click();
    await click("查看图片");
    await app.locator("img").evaluate(img=>img.decode());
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
    await click("发布交付结果");
    await click("产物");
    await click("列表");
    assert.deepEqual(await headings("产物"),["名称","产物标识","类型","发布时间","状态","操作"]);
    const artifactRow=table("产物").getByRole("row").filter({has:app.getByText("UI review",{exact:true})});
    assert.match(await artifactRow.locator("td[data-column=id] code").textContent(),/^T-[0-9a-f]{16} \/ markdown_doc$/);
    assert.match(await artifactRow.locator("td[data-column=published] time").getAttribute("datetime"),/\+00:00$/);
    await artifactRow.getByRole("button",{name:/打开产物：/}).click();
    assert.equal(await button("提交验收").count(),0);
    await app.locator('[data-view="artifact"]').waitFor();
    await click("阅读文稿"); await see("v2");
    await click("← 返回产物");
    await click("画廊");
    console.log("PASS flat default navigation, references, scoped task actions, freeze, review, publish and independent Artifact reader");

    await click("任务");
    await newTask(2,"UI downstream",{"幕":"act01","场":"scene01","镜表 ID":"fixture","镜表版本":"v001"});
    await click("提取对应范围的发布输入到 Inputs");
    const downstream=await folderFor(nano,"UI downstream");
    assert.equal(await readFile(join(downstream,"Inputs",folder.split(/[\\/]/).pop(),"markdown_doc","outline.md"),"utf8"),"v2");
    await click("切换项目"); await open("Demo");
    await initialMain();
    const people=join(root,"people","Demo");
    await newTask(1,"Isolated image pair");
    await buildOutput(await folderFor(people,"Isolated image pair"),"turnaround_pair",{"bald.png":img,"hair.png":img},img);
    await click("提交验收");await validateAndApprove();await click("发布交付结果");
    await click("产物"); await card("双版三视图对照").click();
    const image=app.locator(".artifact-zoom-surface img"); await image.evaluate(i=>i.decode());
    const size=()=>image.evaluate(i=>i.getBoundingClientRect().width);
    const fit=await size(); await click("放大"); assert(await size()>fit);
    await click("适应窗口"); assert.equal(await size(),fit);
    await click("全屏"); await button("退出全屏").waitFor(); await click("退出全屏");
    const downloadFallback="当前宿主不支持下载，请使用 Nano Studio 本机产物导出。";
    await see(downloadFallback);
    assert.equal(await button("下载原文件").count(),0);
    assert.equal(await image.getAttribute("src"),"data:image/png;base64,"+img64);
    await app.getByLabel("选择交付文件").selectOption("1");
    await image.evaluate(i=>i.decode());
    assert.equal(await image.getAttribute("alt"),"hair.png");
    await see("对照此交付物的两张图");
    console.log("PASS isolated published paired artifact image chooser, zoom, fit, fullscreen exact preview and honest download fallback");

    await click("任务");
    await newTask(2,"Isolated static GLB");
    const bytes=glbFixture();
    await click("提取并锁定发布输入到 Inputs");
    await buildOutput(await folderFor(people,"Isolated static GLB"),"mesh_bundle",{"head.glb":bytes,"manifest.obj":"v 0 0 0"},img);
    await click("提交验收"); await validateAndApprove();
    await click("产物");
    assert.equal(await card("3D 网格与贴图包").count(),0);
    await click("任务");await taskOpen("Isolated static GLB").click();await click("发布交付结果");
    await click("产物");await card("3D 网格与贴图包").click();
    const canvas=app.locator("canvas");
    await button("重置视角").waitFor();
    const img0=await canvas.screenshot();
    await canvas.press("ArrowRight");
    const img1=await canvas.screenshot();
    assert(!img0.equals(img1),"orbit must repaint the geometry");
    await click("放大模型");
    const img2=await canvas.screenshot();
    assert(!img1.equals(img2),"zoom must repaint the geometry");
    await click("重置视角");
    assert(img0.equals(await canvas.screenshot()),"reset restores initial geometry view");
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
    assert.deepEqual(await taskNames(),["Isolated image pair"]);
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
    await initialMain();
    assert.deepEqual(errors,[]);
    console.log("PASS 390px official Host and project isolation in Chrome", browser.version());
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
