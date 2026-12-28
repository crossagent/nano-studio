// The official MCP Apps Host runs in a disposable headless browser profile.
// The test-only reverse proxy injects its throwaway credential outside the browser.
import {createServer, request} from "node:http";
import {createRequire} from "node:module";
import {join} from "node:path";
import {readFile} from "node:fs/promises";
import assert from "node:assert/strict";

const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || "playwright");
const [port, host] = process.argv.slice(2);
const token = process.env.STUDIO_MCP_TOKEN;
delete process.env.STUDIO_MCP_TOKEN;
const password = process.env.STUDIO_VIEW_TOKEN;
delete process.env.STUDIO_VIEW_TOKEN;
const index = await readFile(join(host, "index.html"));
const hostServer = createServer((req, res) => {
  if (req.headers.host !== new URL(origin).host ||
      (req.headers.origin && req.headers.origin !== origin)) return res.writeHead(403).end();
  if (req.url === "/index.html") return res.writeHead(200, {"Content-Type":"text/html"}).end(index);
  if (req.url === "/api/servers")
    return res.writeHead(200, {"Content-Type":"application/json"}).end(JSON.stringify([origin+"/mcp"]));
  if (req.url !== "/mcp") return res.writeHead(404).end();
  const headers = {...req.headers, host:"127.0.0.1:"+port, authorization:"Bearer "+token};
  delete headers.origin;
  delete headers.referer;
  const upstream = request({hostname:"127.0.0.1", port, path:"/mcp", method:req.method, headers}, incoming => {
    res.writeHead(incoming.statusCode, incoming.headers);
    incoming.pipe(res);
  });
  upstream.on("error", () => res.destroy());
  res.on("close", () => upstream.destroy());
  req.pipe(upstream);
});
await new Promise((resolve,reject) => hostServer.once("error",reject).listen(0,"127.0.0.1",resolve));
const origin = "http://127.0.0.1:"+hostServer.address().port;
hostServer.unref();
const browser = await chromium.launch({executablePath:process.env.CHROME_PATH,
  timeout:35000, args:["--disable-gpu"]});
try {
  const page = await browser.newPage({viewport:{width:1200,height:900}});
  const errors = [], calls = [];
  page.on("pageerror", error => errors.push(error.message));
  page.setDefaultTimeout(15000);
  await page.route("**/*", async route => {
    const req = route.request();
    const url = new URL(req.url());
    if (url.origin === origin) {
      if (url.pathname === "/mcp" && req.method() === "POST") {
        const rpc = req.postDataJSON();
        if (rpc.method === "tools/call") {
          calls.push(rpc.params.name);
          if (rpc.params.name !== "studio_workbench_open") return route.abort();
        }
        if (rpc.method === "tools/call") {
          const response = await route.fetch();
          const text = await response.text();
          if (text.includes(token) || text.includes("NOT_IN_APP")) errors.push("private data exposed");
          return route.fulfill({response});
        }
      }
      return route.continue();
    }
    if (url.hostname === "localhost" && url.pathname === "/sandbox.html") {
      return route.fulfill({path:join(host,"sandbox.html"), headers:{
        "Content-Security-Policy":"default-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline' 'unsafe-eval' blob: data:; connect-src 'none'; object-src 'none'; base-uri 'none'"
      }});
    }
    errors.push("unexpected browser request");
    return route.abort();
  });
  await page.goto(origin+"/index.html");
  await page.locator("select").nth(1).selectOption("studio_workbench_open");
  await page.getByRole("textbox",{name:"Input"}).fill(JSON.stringify({project:"fixture"}));
  await page.getByRole("button",{name:"Call Tool"}).click();
  const view = page.frameLocator("iframe").frameLocator("iframe");
  const see = async text => view.getByText(text,{exact:true}).first().waitFor();
  const click = async text => view.getByRole("button",{name:text,exact:true}).first().click();
  const tab = async text => view.locator("nav").getByRole("button",{name:text,exact:true}).click();
  const at = async name => view.locator("main[data-page="+name+"]").waitFor();
  await at("project");
  await view.locator(".page-goal").waitFor();
  assert.equal(await view.locator(".page-goal").innerText(),"Review <img src=x> safely");
  assert.equal(await view.locator(".checkpoint").count(),0);
  await click("check"); await at("activity"); await see("尚无 Plan；Activity 可以独立存在。");
  await tab("活动"); await click("design"); await see("native / example / ref-1");
  await click("z-history"); await at("plan");
  const flow = view.locator(".plan");
  assert.equal(await flow.locator(".checkpoint").count(),4);
  assert.deepEqual(await flow.locator(".checkpoint strong").allTextContents(),["geometry","left","right","merge"]);
  await flow.locator(".edges path[d]").first().waitFor({state:"attached"});
  assert.equal(await flow.locator(".edges path[d]").count(),4);
  await flow.locator(".checkpoint").last().click();
  assert.deepEqual(await flow.locator(".dependencies button").allTextContents(),["left","right"]);
  await flow.getByRole("button",{name:"right",exact:true}).click(); await see("Right goal");
  await flow.locator(".checkpoint").first().click(); await see("制作标准缺失，补齐前不可开工");
  await click("关联任务"); await at("task");
  assert.equal(await view.getByLabel("Plan",{exact:true}).inputValue(),"z-history");
  await see("任务清单 · 0 / 12");
  await tab("计划"); await click("main"); await at("plan");
  const checkpoint = view.locator(".checkpoint").first();
  assert.equal(await view.locator(".checkpoint[aria-expanded=true]").count(),0);
  assert.match(await checkpoint.textContent(),/通过/);
  await see("已通过 1 / 1");
  await checkpoint.press("Enter");
  for (const label of ["Current goal","制作标准","Keep the original scale.","验收标准","Only quads."]) await see(label);
  assert.equal(await view.getByText(/制作能力 ·|验收能力 ·/).count(),0);
  await view.getByRole("link",{name:"T-1 · 通过 · success"}).click(); await at("task");
  for(const label of ["Model the cube","人工复核通过","交付 · demo / Exports/Cube.obj @ "+"b".repeat(40),"通过 · Only quads. · Checked geometry"])await see(label);
  await see("任务清单 · 12 / 12"); await click("下一页");
  assert.equal(await view.locator(".task-record").count(),2);
  for (const [state, label] of Object.entries({working:"制作中 · 受阻", validating:"验收中", success:"通过", cancelled:"已取消 · 清理异常", fail:"失败"})) {
    await view.getByLabel("任务状态").selectOption(state);
    assert.equal(await view.locator(".task-record .state").first().textContent(), label);
    if (state === "working" || state === "cancelled") {
      await view.locator(".task-record summary").first().click();
      if (state === "working") await see("当前阻塞 · Waiting for source <img src=x>");
      else for (const text of ["结案时清理异常 · Keep private file","Unexpected file","/fixture/retained"]) await see(text);
    }
  }
  await see("任务清单 · 8 / 12");
  await view.getByRole("searchbox").fill("prior-9"); await see("任务清单 · 1 / 12"); await see("prior-9");
  await click("重置筛选"); await tab("计划"); await click("main"); await view.locator(".checkpoint").first().click(); await click("在清单中筛选");
  assert.equal(await view.getByLabel("Checkpoint",{exact:true}).inputValue(),"geometry");
  assert.equal(await view.getByLabel("Plan",{exact:true}).inputValue(),"main");
  assert.equal(await view.locator("svg:not(.edges),svg [onload],svg[onload],img").count(),0);
  await tab("Working Tools"); await see("Dot"); await see("Codex on Home");
  assert.equal(await view.getByText("Codex on Mac",{exact:true}).count(),0);
  await see("Preferred"); await tab("Validation Tools"); await see("Codex on Mac"); await see("Codex on xicel-laptop"); await tab("Project Settings"); await see("demo");
  await tab("活动");
  await tab("切换项目");
  await view.getByRole("heading",{name:"选择项目",exact:true}).waitFor();
  await view.locator(".entity-list").getByRole("button",{name:"fixture",exact:true}).click();
  await view.locator(".entity-view").getByRole("heading",{name:"check",exact:true}).waitFor();
  await tab("项目"); await at("project");
  assert.deepEqual(calls, ["studio_workbench_open","studio_workbench_open","studio_workbench_open"]);
  const viewer = "http://127.0.0.1:"+port;
  const readPage = await browser.newPage({viewport:{width:390,height:844},
    httpCredentials:{username:"studio",password,origin:viewer}});
  readPage.on("pageerror", error => errors.push(error.message));
  readPage.setDefaultTimeout(15000);
  await readPage.route("**/*",route => {
    if(route.request().url() === viewer+"/workbench" && route.request().method() === "GET")return route.continue();
    errors.push("unexpected viewer request");
    return route.abort();
  });
  const response = await readPage.goto(viewer+"/workbench");
  assert.equal(response.status(),200);
  const mobileClick = name=>readPage.getByRole("button",{name,exact:true}).first().click();
  const mobileSee = text=>readPage.getByText(text,{exact:true}).first().waitFor();
  await readPage.getByRole("heading",{name:"fixture",exact:true}).waitFor();
  await mobileClick("check"); await mobileSee("尚无 Plan；Activity 可以独立存在。");
  await mobileClick("活动"); await mobileClick("design"); await mobileSee("此视图不提供会话引用。");
  await mobileClick("main"); await readPage.locator(".checkpoint").first().click(); await mobileSee("Only quads.");
  await readPage.getByRole("link",{name:"T-1 · 通过 · success"}).click(); await mobileSee("人工复核通过");
  assert.equal(await readPage.locator("svg:not(.edges),svg [onload],svg[onload],img").count(),0);
  assert.doesNotMatch(await readPage.content(),/ref-1|NOT_IN_APP|laptop-review/);
  assert.equal(await readPage.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  await mobileClick("项目");
  await readPage.getByRole("heading",{name:"fixture",exact:true}).waitFor();
  console.log("PASS authenticated mobile four pages · task jump · history · no threads");
  assert.deepEqual(errors, []);
  console.log("PASS official Host · isolated read-only planning view · two plan versions · human review");
} finally {
  await browser.close();
  hostServer.close();
}
