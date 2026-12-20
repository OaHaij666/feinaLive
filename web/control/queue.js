import { $, el } from '/shared/net.js'
import { action, api } from './common.js'

export function showQueue({ items, preparing, ready, error }) {
  $('upcoming').hidden = !items.length && !preparing
  $('speechError').hidden = !error
  $('speechError').textContent = error
  const title = preparing ? '合成中' : ready ? '下一句已就绪' : '待播'
  $('pendingLabel').textContent = items.length
    ? `${title} · ${items.length} 条排队`
    : title
  $('pending').replaceChildren(
    ...items.map((item) => {
      const row = el('li', 'line')
      const remove = el('button', 'flat', '移除')
      remove.onclick = action(() => api('queue/' + item.id, null, 'DELETE'))
      remove.setAttribute('aria-label', '移除播报 ' + item.text)
      row.classList.toggle('preparing', item.id === preparing)
      row.append(el('span', 'grow', item.text), remove)
      return row
    }),
  )
}
