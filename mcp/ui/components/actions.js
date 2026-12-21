// Only render capabilities supplied by the server. Never infer them from state labels.
function renderActions(card, task, project, { add, click, change }) {
  const actions = task.availableActions || [];
  const remote = actions.filter((a) => !a.localOnly);
  const local = actions.filter((a) => a.localOnly);
  const buttons = add(card, 'div', null, 'row');
  const validations = remote.filter((a) => a.id.startsWith('validate_'));
  if (task.staleCheckIds?.length)
    add(card,'p','本次提交的证据已失效 · '+task.staleCheckIds.join('、'),'muted');
  const prereqSnapshot = task.submission?.prerequisiteGoals || task.candidateValidation?.prerequisiteGoals;
  if (prereqSnapshot && Object.keys(prereqSnapshot).length) {
    const labels = { unknown: '待核验', passed: '通过', failed: '未通过', stale: '需复核' };
    const entries = Object.entries(prereqSnapshot);
    const reused = entries.filter(([, v]) => v.status === 'passed').map(([k]) => k);
    const risks = entries
      .filter(([, v]) => v.status !== 'passed')
      .map(([k, v]) => k + '(' + (labels[v.status] || v.status) + ')');
    if (reused.length)
      add(card, 'p', '复用已通过的前置目标 · ' + reused.join('、'), 'muted');
    if (risks.length)
      add(card, 'p', '前置目标风险（不阻断，由终审确认）· ' + risks.join('、'), 'accent');
  }
  if (task.validation) {
    add(card,'p','本次 Validation：' + (task.validation.outcome === 'pass' ? '已通过' : '未通过'));
    add(card,'p',task.validation.note,'muted');
  }
  if (validations.length && task.candidateValidation) {
    const candidate = task.candidateValidation;
    const section = add(card,'fieldset');
    add(section,'legend','Validation · 本次冻结的标准和证据');
    const fields = candidate.criteria.map((criterion) => {
      const row = add(section,'div');
      add(row,'p',criterion.id + ' · ' + criterion.text);
      add(row,'small','所需证据 · ' + criterion.evidence);
      const result = add(row,'select');
      result.setAttribute('aria-label',criterion.id + ' 结果');
      for (const [value,title] of [['','选择结论'],['pass','通过'],['fail','失败']])
        add(result,'option',title).value = value;
      const reason = add(row,'input');
      reason.setAttribute('aria-label',criterion.id + ' 理由');
      const evidence = add(row,'select');
      evidence.setAttribute('aria-label',criterion.id + ' 冻结证据');
      add(evidence,'option','选择冻结证据').value = '';
      for (const file of candidate.files.filter((f) => f.path.startsWith('Evidence/')))
        add(evidence,'option',file.path).value = file.path;
      return {id:criterion.id,result,reason,evidence};
    });
    const note = add(section,'input');
    note.setAttribute('aria-label','Validation 总结');
    for (const action of validations) click(section, action.label, () => {
      if (!note.value.trim() || fields.some((f) => !f.result.value || !f.reason.value.trim() || !f.evidence.value))
        throw Error('请填写总结并逐条选择结果、理由和冻结证据。');
      return change(action.id, task.id, {
        submission_id:candidate.id, note:note.value.trim(),
        results:Object.fromEntries(fields.map((f) => [f.id,{outcome:f.result.value, reason:f.reason.value.trim(), evidence:[f.evidence.value]}])),
      });
    }).disabled = action.disabled;
  }
  for (const action of remote.filter((a) => !a.id.startsWith('validate_'))) {
    const note = action.requiresNote ? add(buttons, 'input') : null;
    if (note) note.setAttribute('aria-label', action.label + '说明');
    click(buttons, action.label, () => {
      if (note && !note.value.trim()) throw Error('请填写操作说明');
      const submission = task.submission || task.candidateValidation;
      return change(action.id, task.id, {
        ...(note ? { note: note.value.trim() } : {}),
        ...(submission ? { submission_id: submission.id } : {}),
      });
    }).disabled = action.disabled;
  }
  if (local.length) {
    add(card, 'p', '需要本机人工审核。先查看冻结产物与证据，再由操作员在本机终端记录决定。', 'muted');
    const safeProject = project.replaceAll("'", "''");
    for (const action of local) {
      add(card, 'small', action.label);
      add(
        card,
        'code',
        ".venv/Scripts/python.exe -B mcp/review_local.py '" +
          safeProject +
          "' '" +
          task.id +
          "' " +
          action.id,
      );
    }
  }
}
