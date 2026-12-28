function taskList(panel, records, filter) {
  const tasks = records.slice().reverse();
  const filters = add(panel,"div",undefined,"filters");
  const search = add(filters,"input");
  search.type = "search";
  search.placeholder = "搜索任务 ID、目标或检查点";
  search.setAttribute("aria-label","搜索任务");
  const reset = button(filters,"重置筛选",()=>{ clear(); update(); });
  reset.className = "reset";

  function select(label,choices) {
    const field = add(filters,"label",label);
    const control = add(field,"select");
    control.setAttribute("aria-label",label);
    control.add(new Option("全部",""));
    for (const [value,text] of choices) control.add(new Option(text,value));
    return control;
  }
  function choices(key) {
    const values = [...new Set(tasks.map(t=>t[key]))];
    if (filter?.[key] && !values.includes(filter[key])) values.push(filter[key]);
    return values.map(value=>[value,value]);
  }
  const state = select("任务状态",choices("state").map(([s])=>[s,stateLabels[s] || s]));
  const activity = select("Activity",choices("activity"));
  const plan = select("Plan",choices("planId"));
  const checkpoint = select("Checkpoint",choices("checkpoint"));

  const controls = add(panel,"div",undefined,"list-controls");
  const count = add(controls,"strong");
  count.setAttribute("role","status");
  const limit = add(controls,"select");
  limit.setAttribute("aria-label","每页任务数");
  for (const size of [10,20,50]) limit.add(new Option("每页 "+size+" 条",size));
  const list = add(panel,"section",undefined,"records");
  const footer = add(panel,"div",undefined,"pagination");
  const prev = button(footer,"上一页",()=>move(-1));
  const page = add(footer,"span");
  const next = button(footer,"下一页",()=>move(1));
  let index = 0;

  function clear() {
    for (const field of [search,state,activity,plan,checkpoint]) field.value = "";
  }
  function move(offset) {
    index += offset;
    draw();
    controls.scrollIntoView({block:"nearest"});
  }
  function update() {
    index = 0;
    draw();
  }
  function draw() {
    const q = search.value.trim().toLowerCase();
    const matches = tasks.filter(t =>
      (!state.value || t.state === state.value) &&
      (!activity.value || t.activity === activity.value) &&
      (!plan.value || t.planId === plan.value) &&
      (!checkpoint.value || t.checkpoint === checkpoint.value) &&
      (!q || [t.id,t.goal,t.activity,t.planId,t.checkpoint].some(value=>value.toLowerCase().includes(q))));
    count.textContent = "任务清单 · "+matches.length+" / "+tasks.length;
    const size = Number(limit.value);
    const pages = Math.ceil(matches.length / size);
    list.replaceChildren();
    if (!matches.length) add(list,"p",tasks.length ? "没有符合筛选条件的任务" : "该项目暂无任务","no-tasks");
    for (const task of matches.slice(index*size,(index+1)*size)) taskRecord(list,task);
    footer.hidden = pages <= 1;
    page.textContent = (index+1)+" / "+pages;
    prev.disabled = index === 0;
    next.disabled = index+1 >= pages;
  }
  search.addEventListener("input",update);
  for (const control of [state,activity,plan,checkpoint,limit]) control.addEventListener("change",update);
  draw();

  return function locate(target) {
    clear();
    if (target.id) {
      const at = tasks.findIndex(t=>t.id === target.id);
      index = Math.max(0,Math.floor(at / Number(limit.value)));
      draw();
      const record = document.getElementById(target.id);
      if (record) {
        record.querySelector("details").open = true;
        record.querySelector("summary").focus({preventScroll:true});
        record.scrollIntoView({block:"nearest"});
      }
    } else {
      plan.value = target.planId || "";
      checkpoint.value = target.checkpoint || "";
      update();
      filters.scrollIntoView({block:"nearest"});
    }
  };
}

function taskRecord(tasks,task) {
  const record=add(tasks,"article",undefined,"task-record");
  record.id=task.id;
  const box=add(record,"details");
  const title=add(box,"summary");
  add(title,"strong",task.id);
  statusBadge(title,task);
  add(title,"small",task.planId+" / "+task.checkpoint);
  if(!task.aligned)add(title,"small","历史标准","history");

  add(box,"p",task.goal);
  add(box,"small",[task.activity,task.planId,task.checkpoint,"Plan v"+task.workVersion].join(" / "));
  if(!task.aligned)add(box,"small",task.state==="working"?"标准已变，需重新对齐":"历史标准");
  if(task.reason)add(box,"p",task.reason);
  if(task.meta?.block)add(box,"p","当前阻塞 · "+task.meta.block);
  const cleanup = task.meta?.cleanupException;
  if(cleanup){
    add(box,"p","结案时清理异常 · "+cleanup.reason);
    add(box,"p",cleanup.error);
    for(const location of cleanup.locations)add(box,"p",location);
  }
  const bindings=add(box,"details");
  if(task.files.artifacts)bindings.open=true;
  add(bindings,"summary","实际文件与版本");
  if(task.files.source)add(bindings,"p","源文件 · "+formatFile(task.files.source));
  for(const [slot,f] of Object.entries(task.files.artifacts??{}))add(bindings,"p","Artifact · "+slot+" · "+formatFile(f));
  for(const [key,name] of [["inputs","输入"],["references","验收参考"],["outputs","交付目标"],["bases","基线"]])
    for(const [slot,f] of Object.entries(task.files[key]??{}))add(bindings,"p",name+" · "+slot+" · "+formatFile(f));
  if(task.submission){
    const delivery=add(box,"article");
    row(delivery,"提交","Plan v"+task.submission.planVersion);
    if(task.submission.source)add(delivery,"p","已保存 · "+formatFile(task.submission.source));
    for(const ref of task.submission.outputs)add(delivery,"p","交付 · "+formatFile(ref));
    add(delivery,"small",task.submission.submitted);
    if(!task.aligned){
      add(delivery,"h3","提交时的验收标准");
      const list=add(delivery,"ol");
      for(const criterion of task.submission.criteria)add(list,"li",criterion);
    }
  }
  if(task.validation){
    const review=add(box,"article");
    row(review,"验收",task.validation.reviewed);
    for(const d of task.validation.decisions)add(review,"p",[d.passed?"通过":"未通过",d.criterion,d.reason].join(" · "));
    for(const [label,items] of [["检查文件",task.validation.observations],["验收产物",task.validation.artifacts]]){
      for(const file of items)add(review,"small",label+" · "+formatFile(file.ref)+" · SHA-256 "+file.sha256+" · "+file.bytes+" bytes");
    }
    if(task.approved!==undefined)add(review,"p",task.approved?"人工复核通过":"人工复核未通过");
  }
}
