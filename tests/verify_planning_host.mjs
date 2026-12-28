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
  for (const label of ["fixture","Plan v2","Review <img src=x> safely","需人工确认","通过"]) await see(label);
  const checkpoint = view.locator(".checkpoint").first();
  assert.equal(await view.locator(".checkpoint[aria-expanded=true]").count(),0);
  for (const text of ["Current goal","Keep the original scale.","Only quads."]) {
    assert.equal(await view.getByText(text,{exact:true}).isVisible(),false);
  }
  assert.match(await checkpoint.textContent(),/通过/);
  assert.equal(await view.locator("img").count(),0);
  await checkpoint.press("Enter");
  await see("Current goal");
  await see("目标");
  for (const label of ["制作标准","Keep the original scale.","验收标准","Only quads."]) await see(label);
  for (const label of ["制作能力 · modeling · 等级 3","验收能力 · visual · 等级 2"]) assert.equal(await view.getByText(label,{exact:true}).isVisible(),false);
  await view.getByRole("link",{name:"T-1 · 通过 · success"}).click();
  await see("Model the cube");
  await see("人工复核通过");
  await see("交付 · demo / Exports/Cube.obj @ "+"b".repeat(40));
  await see("通过 · Only quads. · Checked geometry");
  const tab = name => view.getByRole("button",{name,exact:true}).click();
  await see("任务清单 · 12 / 12");
  await tab("下一页");
  assert.equal(await view.locator(".task-record").count(),2);
  await view.getByLabel("任务状态").selectOption("fail");
  await see("任务清单 · 11 / 12");
  await see("1 / 2");
  await view.getByRole("searchbox").fill("prior-9");
  await see("任务清单 · 1 / 12");
  await see("prior-9");
  await tab("重置筛选");
  await tab("项目进度");
  await see("Current goal");
  await tab("在清单中筛选");
  assert.equal(await view.getByLabel("Checkpoint",{exact:true}).inputValue(),"geometry");
  assert.equal(await view.getByLabel("Plan",{exact:true}).inputValue(),"main");
  await tab("项目进度");
  await see("Design <svg onload=bad()>");
  await view.locator(".threads summary").click();
  await see("native / example / ref-1 · 讨论");
  await see("尚未启动计划");
  const flow = view.locator(".plan").nth(1);
  assert.equal(await flow.locator(".checkpoint").count(),4);
  assert.deepEqual(await flow.locator(".checkpoint strong").allTextContents(),["geometry","left","right","merge"]);
  await flow.locator(".edges path[d]").first().waitFor({state:"attached"});
  assert.equal(await flow.locator(".edges path[d]").count(),4);
  await flow.locator(".checkpoint").last().click();
  assert.deepEqual(await flow.locator(".dependencies button").allTextContents(),["left","right"]);
  await flow.getByRole("button",{name:"right",exact:true}).click();
  await see("Right goal");
  await flow.locator(".checkpoint").first().click();
  await see("制作标准缺失，补齐前不可开工");
  await see("已通过 1 / 1");
  assert.equal(await view.locator("svg:not(.edges),svg [onload],svg[onload]").count(),0);
  await tab("Working Agent");
  await see("Dot");
  await see("Codex on Home");
  assert.equal(await view.getByText("Codex on Mac",{exact:true}).count(),0);
  await see("Preferred");
  await tab("Validation Agent");
  await see("Codex on Mac");
  await see("Codex on xicel-laptop");
  await tab("Project Settings");
  await see("demo");
  await tab("Projects");
  await tab("fixture");
  await see("已通过 1 / 1");
  assert.deepEqual(calls, ["studio_workbench_open","studio_workbench_open"]);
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
  await readPage.getByRole("heading",{name:"fixture",exact:true}).waitFor();
  await readPage.getByText("Activity · design",{exact:true}).waitFor();
  await readPage.getByText("Plan v2",{exact:true}).first().waitFor();
  assert.equal(await readPage.locator(".checkpoint[aria-expanded=true]").count(),0);
  await readPage.locator(".checkpoint").first().click();
  await readPage.getByText("Only quads.",{exact:true}).first().waitFor();
  await readPage.getByRole("link",{name:"T-1 · 通过 · success"}).click();
  assert.equal(await readPage.locator("article:target").count(),1);
  await readPage.getByText("人工复核通过",{exact:true}).waitFor();
  assert.equal(await readPage.locator("svg:not(.edges),svg [onload],svg[onload],img").count(),0);
  assert.doesNotMatch(await readPage.content(),/ref-1|NOT_IN_APP|laptop-review/);
  assert.equal(await readPage.evaluate(()=>document.body.scrollWidth<=innerWidth),true);
  await readPage.getByRole("button",{name:"Projects",exact:true}).click();
  await readPage.getByRole("button",{name:"fixture",exact:true}).click();
  await readPage.getByRole("heading",{name:"fixture",exact:true}).waitFor();
  console.log("PASS authenticated mobile project view · task jump · history · no threads");
  assert.deepEqual(errors, []);
  console.log("PASS official Host · isolated read-only planning view · two plan versions · human review");
} finally {
  await browser.close();
  hostServer.close();
}
