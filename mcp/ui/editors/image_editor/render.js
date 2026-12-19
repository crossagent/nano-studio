function render(container, ctx, { shell }) {
  shell([ctx.props.supportsLayers ? '支持图层' : '', ctx.props.mode ? '模式: ' + ctx.props.mode : '']);
}
