import { el } from '/shared/net.js'

export function optionsFor(form, kind, voice) {
  const box = el('details', 'options')
  const checks = new Map()
  const stack = el('div', 'stack')
  box.append(
    el('summary', '', kind === 'text' ? '模型能力' : '播报与常用音色'),
    stack,
  )
  form.append(box)
  function toggle(key, title) {
    const input = el('input', '')
    input.type = 'checkbox'
    input.id = 'option_' + key
    checks.set(key, input)
    const label = el('label', 'line', title)
    label.prepend(input)
    stack.append(label)
  }
  if (kind === 'text') {
    stack.append(
      el('p', '', '按所选模型的实际能力勾选，关闭后会在请求前阻止使用。'),
    )
    for (const [key, name] of Object.entries({
      stream: '流式回复',
      vision: '图片输入',
      structured: 'JSON 结构化输出',
      tools: '工具提议和结果回传',
    }))
      toggle(key, name)
    return {
      load(provider, v) {
        box.hidden = provider === 'disabled'
        for (const [key, input] of checks)
          input.checked = !v.disabled_features?.includes(key)
      },
      save() {
        return {
          disabled_features: [...checks]
            .filter(([, e]) => !e.checked)
            .map(([k]) => k),
        }
      },
    }
  }
  toggle('prefetch', '提前合成下一句')
  toggle('streaming', '边合成边播放')
  stack.append(
    el('p', '', '只影响正式送播。提前合成可能对随后移除的播报产生费用。'),
  )
  const favorites = el('textarea', '')
  favorites.rows = 3
  favorites.id = 'favorites'
  favorites.placeholder = '每行填写一个音色 ID'
  const label = el('label', '', '常用音色')
  label.append(favorites)
  stack.append(label)
  const list = el('datalist', '')
  list.id = 'voiceChoices'
  voice.setAttribute('list', list.id)
  form.append(list)
  const choices = () => [
    ...new Set(
      favorites.value
        .split('\n')
        .map((x) => x.trim())
        .filter(Boolean),
    ),
  ]
  favorites.oninput = () =>
    list.replaceChildren(...choices().map((x) => new Option(x, x)))
  return {
    load(provider, v) {
      const stream = checks.get('streaming')
      stream.disabled = !['compatible', 'openai', 'eleven', 'doubao'].includes(
        provider,
      )
      stream.checked = !stream.disabled && !!v.streaming
      checks.get('prefetch').checked = !!v.prefetch
      label.hidden = voice.parentElement.hidden
      favorites.value = (v.favorites || []).join('\n')
      favorites.oninput()
    },
    save() {
      return {
        prefetch: checks.get('prefetch').checked,
        streaming: checks.get('streaming').checked,
        favorites: choices(),
      }
    },
  }
}
