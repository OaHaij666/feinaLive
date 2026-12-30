import { optionsFor } from './provider-options.js'
import { $, el } from '/shared/net.js'
import { api, put, choice, fill, notice, action } from './common.js'
import { setupRehearsal } from './rehearsal.js'
export const moods = {
  neutral: '自然',
  happy: '开心',
  shy: '害羞',
  thinking: '沉思',
  confused: '疑惑',
  surprised: '惊讶',
}
function routeForm(kind, saved, options, voices, changed) {
  const form = el('form', 'panel stack')
  form.id = kind
  form.append(
    el(
      'h2',
      '',
      { text: '语言模型', voice: '语音合成', embedding: '向量模型' }[kind],
    ),
  )
  function field(label, type = 'input') {
    const node = el(type, '')
    const wrap = el('label', '', label)
    wrap.append(node)
    form.append(wrap)
    return node
  }
  const provider = field('服务商', 'select')
  provider.id = kind + 'Provider'
  fill(
    provider,
    Object.fromEntries(Object.entries(options).map(([id, p]) => [id, p.name])),
  )
  const url = field('服务地址'),
    model = field('模型 ID'),
    voice = field('音色 ID'),
    system = field('系统音色', 'select'),
    key = field('API 密钥')
  key.type = 'password'
  key.autocomplete = 'new-password'
  system.add(new Option('跟随系统', ''))
  for (const name of voices) system.add(new Option(name, name))
  const vector = kind === 'embedding'
  const dimensions = vector ? field('向量维度（可选）') : null
  if (dimensions) {
    dimensions.type = 'number'
    dimensions.min = 1
    dimensions.max = 8192
  }
  const advanced = vector
    ? {
        load(_, value) {
          dimensions.value = value.dimensions ?? ''
        },
        save() {
          return { dimensions: dimensions.value ? +dimensions.value : null }
        },
      }
    : optionsFor(form, kind, voice, options)
  const hint = el('p', '')
  form.append(hint, el('button', 'main', '保存配置'))
  $('routes').append(form)
  function load() {
    const o = options[provider.value],
      v = saved.provider === provider.value ? saved : o
    url.value = v.url
    model.parentElement.firstChild.textContent =
      o.protocol === 'doubao' ? '资源 ID' : '模型 ID'
    model.placeholder = o.model_hint
    model.value = v.model
    voice.value = v.voice
    system.value = v.voice
    key.value = ''
    key.placeholder = v.has_key
      ? '已保存，留空保持不变'
      : o.needs_key
        ? '保存在系统凭据库'
        : '可选'
    url.parentElement.hidden = key.parentElement.hidden = !o.url
    model.parentElement.hidden = !o.model && !o.model_hint
    if (dimensions) dimensions.parentElement.hidden = o.protocol === 'none'
    voice.parentElement.hidden = !o.voice
    system.parentElement.hidden = provider.value !== 'sapi'
    advanced.load(provider.value, v)
    hint.textContent =
      o.protocol === 'none'
        ? vector
          ? '向量生成未启用。'
          : '未启用时仍可手动输入文本送播。'
        : o.url
          ? `协议 ${o.protocol} · ${o.capabilities.length ? o.capabilities.join('、') + '，以实际模型支持为准。' : ''}调用时会向该服务发送内容。`
          : o.capabilities.join(' · ') || '仅用于校准声音和口型'
  }
  provider.onchange = load
  provider.value = saved.provider
  load()
  form.onsubmit = action(async () => {
    const record = {
      ...advanced.save(),
      provider: provider.value,
      url: url.value,
      model: model.value,
      voice: provider.value === 'sapi' ? system.value : voice.value,
    }
    if (key.value) record.secret = key.value
    const next = await put(kind, record)
    if (key.value) next.has_key = true
    else if (saved.provider === next.provider && saved.url === next.url)
      next.has_key = saved.has_key
    else next.has_key = (await api('settings')).current[kind].has_key
    if (['provider', 'url', 'model'].some((k) => next[k] !== saved[k]))
      changed?.()
    saved = next
    load()
    notice('服务配置已保存')
  })
  if (vector) {
    const input = field('向量测试文本', 'textarea')
    const button = el('button', 'flat', '测试向量生成')
    const result = el('p', '')
    result.setAttribute('role', 'status')
    button.type = 'button'
    form.append(button, result)
    button.onclick = action(async () => {
      if (
        provider.value !== saved.provider ||
        url.value.trim() !== saved.url ||
        model.value.trim() !== saved.model ||
        (dimensions.value ? +dimensions.value : null) !== saved.dimensions ||
        key.value
      )
        throw Error('请先保存向量模型配置')
      result.textContent = ''
      const texts = input.value
        .split('\n')
        .map((line) => line.trim())
        .filter(Boolean)
      const batch = await api('embeddings', { texts })
      result.textContent = `生成 ${batch.vectors.length} 条向量，每条 ${batch.dimensions} 维`
    })
  }
  return () => {
    if (
      provider.value !== saved.provider ||
      url.value.trim() !== saved.url ||
      model.value.trim() !== saved.model ||
      key.value
    )
      throw Error('请先保存模型配置，再进行生成测试')
    return { provider: saved.provider, url: saved.url, model: saved.model }
  }
}
export function showMcpApplication(status) {
  $('mcpApplication').textContent =
    {
      applied: '已应用保存的连接配置',
      failed: '配置已保存，应用失败，请检查服务后重试',
      pending: '等待应用已保存的连接配置',
      offline: '配置已保存，启用 MCP 后应用',
    }[status?.state] ?? ''
}

export function setup(config, go) {
  const { current, presets, voices } = config
  const rehearsal = setupRehearsal(() => target())
  const target = routeForm(
    'text',
    current.text,
    presets.text,
    voices,
    rehearsal.reset,
  )
  routeForm('voice', current.voice, presets.voice, voices)
  routeForm('embedding', current.embedding, presets.embedding, [])
  for (const k of ['name', 'prompt']) $(k).value = current.profile[k]
  $('profile').onclick = action(async () => {
    await put('profile', { name: $('name').value, prompt: $('prompt').value })
    notice('角色已保存')
  })
  $('transfer').onclick = () => {
    if ($('answer').textContent.length > 800)
      return notice('回复超过单次送播的 800 字上限，请分段使用', true)
    $('script').value = $('answer').textContent
    $('script').dispatchEvent(new Event('input'))
    go('studio')
  }
  showMcpApplication(config.application?.mcp)
  $('mcp').value = Object.entries(current.mcp.servers)
    .map((pair) => pair.join(' '))
    .join('\n')
  $('applyMcp').onclick = action(async () => {
    const servers = Object.create(null)
    for (const line of $('mcp').value.trim().split('\n')) {
      if (!line.trim()) continue
      const [name, url, extra] = line.trim().split(/\s+/)
      if (!url || extra || name in servers)
        throw Error('每行填写唯一名称和服务地址')
      servers[name] = url
    }
    try {
      await put('mcp', { servers })
    } catch (error) {
      if (error.application) showMcpApplication(error.application)
      throw error
    }
    showMcpApplication((await api('settings')).application?.mcp)
    notice('连接配置已保存')
  })
  fill($('mood'), moods)
  fill($('rest'), moods)
  for (const [k, v] of Object.entries(current.avatar))
    $(k)[k === 'blink' ? 'checked' : 'value'] = v
  $('appearance').onsubmit = action(async () => {
    await put('avatar', {
      fps: +$('fps').value,
      scale: +$('scale').value,
      driver: $('driver').value,
      rest: $('rest').value,
      blink: $('blink').checked,
    })
    notice('已更新数字人')
  })
  const mood = choice($('emotions'), moods),
    gesture = choice($('gestures'), {
      none: '无动作',
      nod: '点头',
      shake: '摇头',
      tilt: '歪头',
      wink: '眨单眼',
    })
  $('perform').onclick = action(async () =>
    api('perform', {
      mood: mood(),
      gesture: gesture(),
      intensity: +$('intensity').value,
      duration: +$('duration').value,
    }),
  )
  $('reset').onclick = action(async () => api('invoke/avatar.reset', {}))
  for (const slider of document.querySelectorAll('#sound input[type=range]')) {
    const label = slider.closest('label')
    label.classList.add('meter')
    const update = () => {
      const ratio = (+slider.value - slider.min) / (slider.max - slider.min)
      const value = Math.round(+slider.value * 100) + '%'
      label.dataset.reading = value
      slider.setAttribute('aria-valuetext', value)
      slider.style.setProperty('--fill', ratio * 100 + '%')
    }
    slider.addEventListener('input', update)
    update()
  }
  for (const button of document.querySelectorAll('[data-copy]')) {
    button.onclick = action(async () => {
      const input = $(button.dataset.copy)
      if (!input.value) throw Error('正在获取地址，请稍后重试')
      try {
        await navigator.clipboard.writeText(input.value)
        notice('浏览器源地址已复制')
      } catch {
        input.select()
        notice('已选中地址，请手动复制')
      }
    })
  }
  $('volume').onchange = action(async () =>
    api('control', { action: 'volume', volume: +$('volume').value }),
  )
}
