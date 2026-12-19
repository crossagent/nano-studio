// Only render capabilities supplied by the server. Never infer them from state labels.
function renderActions(card, task, project, { add, click, change }) {
  const actions = task.availableActions || [];
  const remote = actions.filter((a) => !a.localOnly);
  const local = actions.filter((a) => a.localOnly);
  const buttons = add(card, 'div', null, 'row');
  for (const action of remote) {
    const note = action.requiresNote ? add(buttons, 'input') : null;
    if (note) note.setAttribute('aria-label', action.label + '说明');
    click(buttons, action.label, () => {
      if (note && !note.value.trim()) throw Error('请填写操作说明');
      return change(action.id, task.id, note ? { note: note.value.trim() } : {});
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
          "' " +
          task.step +
          " '" +
          task.id +
          "' " +
          action.id,
      );
    }
  }
}
