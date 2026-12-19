function render(container, ctx, { shell }) {
  shell([ctx.props.dcc ? 'DCC: ' + ctx.props.dcc : '']);
}
