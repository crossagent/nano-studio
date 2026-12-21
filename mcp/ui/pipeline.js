// Read-only projections. Quality status and dependency resolution belong to core.
const statusNames = {unknown:'待核验', passed:'通过', failed:'未通过', stale:'需复核'};

function renderPipeline() {
  add(B,'h1','生产目标');
  add(B,'p',db.pipeline + ' · ' + db.assets.length + ' 类资产 · ' + db.deliverables.length + ' 项交付','muted');
  for (const role of db.assets) {
    const panel=add(B,'section',undefined,'detail-panel');
    panel.dataset.asset=role.assetTypeId;
    const head=add(panel,'header');
    add(head,'strong',role.title);
    add(head,'code',role.assetTypeId);
    click(head,'查看相关任务',()=>{
      taskFilterProject=project;
      taskFilter='';
      assetFilter=role.assetTypeId;
      showPage('tasks');
    });
    const parts=new Map(role.contract.components.map(c=>[c.componentId,c.title]));
    const sections=[role,...role.components];
    const checks=new Map(sections.flatMap(s=>s.checks.map(c=>[c.checkId,c])));
    const goals=new Map(sections.flatMap(s=>s.goals.map(g=>[g.goalId,g.title])));
    const inputs=new Map(sections.flatMap(s=>s.inputs.map(i=>[i.inputId,i.deliverableId])));
    const names=ids=>ids.map(id=>goals.get(id)).join('、');
    const capabilities=add(panel,'details');
    add(capabilities,'summary','原生资源与服务能力');
    for (const {adapterId} of role.contract.nativeResources) {
      const type=editableTypes()[adapterId];
      add(capabilities,'p',type.label+' · '+type.extensions.join(' / '));
      for(const slot of [...type.serviceSlots,type.previewSlot])
        add(capabilities,'div',slot.title+' · '+slot.id+' · '+(db.services[slot.id] || '未绑定'),'muted');
    }
    for (const section of sections) {
      const group=add(panel,'article');
      const component=section.componentId;
      add(group,'strong',component ? parts.get(component) + ' · '+component : '资产整体');
      for (const input of section.inputs)
        add(group,'div','输入 '+input.inputId+' ← '+input.deliverableId,'muted');
      for(const goal of section.goals) {
        const details=add(group,'details');
        details.dataset.goal=goal.goalId;
        const instances=Object.values(role.instances);
        const summary=add(details,'summary',goal.title+' · '+goal.checkIds.length+' 项检查');
        if(instances.length===1) add(summary,'span',statusNames[instances[0].goalStatuses[goal.goalId].status],'badge');
        add(details,'code',goal.goalId);
        if(goal.requiredGoalIds.length) add(details,'p','前置目标 · '+names(goal.requiredGoalIds));
        if(goal.inputIds.length) add(details,'p','依赖交付 · '+goal.inputIds.map(id=>inputs.get(id)).join('、'));
        for(const instance of instances) {
          const status=instance.goalStatuses[goal.goalId];
          add(details,'p',instance.assetId+' · '+statusNames[status.status]+
            (status.blockedByGoalIds.length?' · 等待 '+names(status.blockedByGoalIds):''));
          if (instance.tasks?.length) {
            const inv=add(details,'details');
            add(inv,'summary','标记需复核 · '+instance.assetId);
            const reason=add(inv,'input');
            reason.setAttribute('aria-label',goal.goalId+' 失效原因');
            reason.placeholder='填写需要复核的原因';
            click(inv,'确认标记失效',async()=>{
              if(!reason.value.trim()) throw Error('请填写失效原因');
              await tool('studio_asset_invalidate',{
                project,asset_id:instance.assetId,check_ids:goal.checkIds,reason:reason.value.trim(),
              });
              await load();
            });
          }
        }
        for(const id of goal.checkIds) {
          const check=checks.get(id);
          add(details,'p',id+' · '+check.criteria);
          for(const req of check.evidenceRequirements) add(details,'div','所需证据 · '+req,'muted');
          for(const instance of instances) {
            const result=instance.checkResults[id];
            if(result) click(details,instance.assetId+' · '+statusNames[result.status]+' · '+result.reason,
              ()=>{page='tasks';detail={id:result.taskId};draw();});
          }
        }
        click(details,'核验此目标',()=>{
          step=db.targets.findIndex(n=>!n.deliverableId && n.assetTypeId===role.assetTypeId)+1;
          page='tasks';detail={create:true,goalId:goal.goalId};draft='';draw();
        });
      }
    }
    add(panel,'h3','交付要求');
    for(const d of db.deliverables.filter(d=>d.assetTypeId===role.assetTypeId)) {
      const row=add(panel,'article');
      add(row,'strong',d.title+' · '+d.deliverableId);
      add(row,'p','必要目标 · '+names(d.requiredGoalIds));
      add(row,'p','导出 · '+d.exportIds.join(' / ')+' · '+(d.finalReviewer==='human'?'人工终审':'Agent 终审'));
      click(row,'创建交付任务',()=>{
        step=db.targets.findIndex(n=>n.deliverableId===d.deliverableId)+1;
        page='tasks';detail={create:true};draft='';draw();
      });
    }
  }
}
