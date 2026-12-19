import {createServer, request} from "node:http";
import {createRequire} from "node:module";
import {join} from "node:path";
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
page.on("console", m => {if(m.type()==="error") errors.push(m.text())});
page.on("requestfailed", req => errors.push(req.url() + " " + req.failure()?.errorText));
page.on("pageerror", e => errors.push(e.message));
page.setDefaultTimeout(8000);

// Load the official host and its sandbox from disk in this isolated context.
// Permit traffic only to the isolated localhost services.
await page.route("**/*", async route => {
    const url = new URL(route.request().url());
    if (url.origin === hostUrl) return route.continue();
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
    await app.locator("aside").waitFor();
};
const create = async (name, template, prefix, optional = false) => {
    await app.getByPlaceholder("项目名称").fill(name);
    const description = "独立测试 " + prefix + name;
    await app.getByPlaceholder(/项目简介/).fill(description);
    await app.getByLabel("项目根目录").selectOption(prefix);
    assert.equal(await app.getByLabel("流程").inputValue(), prefix ? "nano" : "metahuman");
    await app.getByLabel("流程").selectOption(template);
    if (optional) {
        const box = app.getByRole("checkbox");
        await box.press("Space");
        assert(await box.isChecked());
    }
    await click("创建项目");
    await see(prefix + name);
    const directory = join(root, prefix ? "films" : "people", name);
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
try {
    await page.goto(hostUrl+"/index.html");
    await page.locator("select").nth(1).selectOption("studio_workbench_open");
    await page.getByRole("button", {name: "Call Tool"}).click();
    await see("ui-fixture");
    assert.equal(await button("打开工作台 →").count(), 1, "Fixture must be isolated");
    await create("Demo", "metahuman", "");
    await create("Demo", "nano", "nano/");
    await create("Optional", "metahuman", "nano/", true);
    await open("nano/Optional");
    assert.equal(await app.locator("aside button").count(), 9);
    await click("← 切换项目");
    await open("Demo");
    await see("双版三视图");
    assert.equal(await app.locator("aside button").count(), 8);
    await click("← 切换项目");
    const refFolder=join(root,"films","Demo","References");
    await mkdir(refFolder);
    await writeFile(join(refFolder,"brief.txt"),"Fixture brief for Studio");
    await writeFile(join(refFolder,"index.json"),JSON.stringify({version:1,items:[{id:"R-brief",title:"Fixture reference",path:"References/brief.txt"}]}));
    await open("nano/Demo");
    await click("查阅");
    await click("参考");
    await see("Fixture reference");
    await click("预览参考");
    await see("Fixture brief for Studio");
    await click("工作台");
    await see("故事大纲");
    assert.equal(await app.locator("aside button").count(), 15);
    console.log("PASS sole project.json, metadata, project switch and independent pipeline binding");

    await click("编辑");
    await app.getByLabel("Fixture reference").check();
    await task("UI review");
    await click("提交验收");
    assert.match(await app.locator("#status").innerText(), /证据|交付/);
    const pipeline = join(root, "films", "Demo", "Pipeline");
    const ids = (await readdir(pipeline)).filter(id => id.startsWith("T-"));
    assert.equal(ids.length, 1);
    const folder = join(pipeline, ids[0]);
    assert.equal(await readFile(join(folder,"Inputs","References","R-brief","brief.txt"),"utf8"),"Fixture brief for Studio");
    await mkdir(join(folder, "Output", "markdown_doc"));
    await writeFile(join(folder, "Output", "markdown_doc", "outline.md"), "v1");
    await writeFile(join(folder, "Source", "editable.md"), "source");
    await writeFile(join(folder, "Evidence", "check.png"), Buffer.from(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIW2NgYGBgAAAABQABXvMqOgAAAABJRU5ErkJggg==", "base64"));
    await click("提交验收");
    await click("退回");
    await writeFile(join(folder, "Output", "markdown_doc", "outline.md"), "v2");
    await click("重新提交");
    await app.getByText("Evidence/check.png", {exact: true}).click();
    await click("查看图片");
    await app.locator("img").waitFor();
    await app.locator("img").evaluate(img => img.decode());
    await click("通过验收");
    await click("查阅");
    await click("产物");
    await app.getByText(/暂无已发布版本/).waitFor();
    await click("工作台");
    await click("发布交付结果");
    assert.equal(await app.locator("#status").innerText(), "");
    await app.locator("article b").filter({hasText:"已发布"}).waitFor();
    await click("查阅");
    await click("产物");
    await see("Output/markdown_doc/outline.md");
    console.log("PASS evidence gate, rejection, resubmission, image preview, approval and separate publish");

    await click("工作台");
    await app.locator("aside button").nth(1).click();
    await task("UI downstream", {"幕":"act01","场":"scene01","镜表 ID":"fixture","镜表版本":"v001"});
    await click("提取对应范围的发布输入到 Inputs");
    const downstream = (await readdir(pipeline)).find(id => id.startsWith("T-") && id !== ids[0]);
    assert.equal(await readFile(join(pipeline, downstream, "Inputs", ids[0], "markdown_doc", "outline.md"), "utf8"), "v2");
    await click("← 切换项目");
    await open("Demo");
    await click("查阅");
    await click("产物");
    await app.getByText(/暂无已发布版本/).waitFor();
    // Resize only the outer host frame. The app runs its own mobile styles.
    await page.addStyleTag({content: "iframe {width: 390px !important;max-width: 390px !important}"});
    await click("← 切换项目");
    const checkWidth = async () => {
        const [width, content] = await app.locator("html").evaluate(
            el => [el.clientWidth, el.scrollWidth]);
        assert(width <= 390 && width > 0, "host frame resized to side panel");
        assert(content <= width + 1, "horizontal overflow: " + content + "px in " + width + "px");
    };
    await checkWidth();
    await open("nano/Demo");
    await click("编辑");
    await see("UI review");
    await checkWidth();
    console.log("PASS 390px side panel and published task after reopening");
    assert.deepEqual(errors, []);
    console.log("PASS downstream input extraction and project isolation in Chrome", browser.version());
} catch (e) {
    console.error(errors);
    for (const frame of page.frames()) {
        console.error(frame.url(), (await frame.locator("body").innerText({timeout: 1000}).catch(() => "")).slice(-450));
    }
    throw e;
} finally {
    hostServer.close();
    hostServer.closeAllConnections();
    await browser.close();
}
