import { $ } from '/shared/net.js'
import { instanceKey, names, resolveLayout } from '/shared/widgets.js'
import { action, notice, replaceIfCurrent } from './common.js'

export function inspector(stage, edited) {
  let layouts = {}
  const items = () => stage.snapshot().items
  const current = () =>
    items().find((w) => instanceKey(w) === $('instance').value)
  function select(key) {
    $('instance').value = key
    const w = current()
    $('properties').hidden = !w
    $('duplicate').disabled = !w || w.kind === 'music' || items().length >= 64
    $('front').disabled = !w || items().at(-1) === w
    $('back').disabled = !w || items()[0] === w
    if (!w) return
    $('opacity').value = Math.round((w.opacity ?? 1) * 100)
    $('widgetLabel').parentElement.hidden = !['music', 'chat'].includes(w.kind)
    $('widgetLabel').value = w.label || ''
  }
  let last = ''
  function refresh() {
    const list = items().map(instanceKey).join(',')
    if (list !== last) {
      last = list
      const key = $('instance').value
      $('instance').replaceChildren(
        ...items().map(
          (w) =>
            new Option(
              `${names[w.kind] || w.kind} · ${w.instance || 1}`,
              instanceKey(w),
            ),
        ),
      )
      if (items().some((w) => instanceKey(w) === key)) $('instance').value = key
    }
    select($('instance').value)
  }
  function render(key) {
    stage.render(stage.snapshot())
    edited()
    if (key) select(key)
  }
  $('instance').onchange = refresh
  $('opacity').oninput = () => {
    const w = current()
    w.opacity = +$('opacity').value / 100
    $('stage').querySelector(
      `[data-instance="${instanceKey(w)}"]`,
    ).style.opacity = w.opacity
    edited()
  }
  $('widgetLabel').onchange = () => {
    current().label = $('widgetLabel').value.trim()
    render()
  }
  $('duplicate').onclick = () => {
    const copy = { ...current(), instance: 2 }
    while (items().some((w) => instanceKey(w) === instanceKey(copy)))
      copy.instance++
    if (copy.instance > 64) return notice('没有可用的组件编号', true)
    copy.x = copy.x > 0.88 ? copy.x - 0.09 : copy.x + 0.09
    copy.y = copy.y > 0.8 ? copy.y - 0.14 : copy.y + 0.14
    items().push(copy)
    render(instanceKey(copy))
  }
  for (const key of ['front', 'back'])
    $(key).onclick = () => {
      const w = current()
      items().splice(items().indexOf(w), 1)
      items()[key === 'front' ? 'push' : 'unshift'](w)
      render(instanceKey(w))
    }
  function scenes(value) {
    layouts = value
    $('sceneList').replaceChildren(
      ...Object.keys(layouts).map((n) => new Option(n, n)),
    )
    $('loadScene').disabled = $('deleteScene').disabled =
      !Object.keys(layouts).length
  }
  async function saveScenes(next) {
    try {
      const saved = await replaceIfCurrent(
        'scenes',
        { layouts },
        { layouts: next },
      )
      scenes(saved.layouts)
    } catch (error) {
      if (!error.current) throw error
      scenes(error.current.layouts)
      throw Error(
        '场景库刚刚有变动，已更新列表。请核对后重试，画布修改已保留。',
      )
    }
  }
  $('storeScene').onclick = action(async () => {
    const name = $('sceneName').value.trim()
    if (!name) throw Error('请填写场景名称')
    if (Object.hasOwn(layouts, name) && !confirm(`覆盖「${name}」？`)) return
    await saveScenes({ ...layouts, [name]: stage.snapshot() })
    $('sceneList').value = name
    notice('场景已保存')
  })
  $('loadScene').onclick = () => {
    if (!$('save').disabled && !confirm('载入场景将替换未发布的修改，继续吗？'))
      return
    const layout = resolveLayout(structuredClone(layouts[$('sceneList').value]))
    stage.render(layout)
    $('theme').value = layout.theme
    edited()
  }
  $('deleteScene').onclick = action(async () => {
    const name = $('sceneList').value
    if (!confirm(`删除场景「${name}」？`)) return
    const next = { ...layouts }
    delete next[name]
    await saveScenes(next)
  })
  return { refresh, select, scenes }
}
