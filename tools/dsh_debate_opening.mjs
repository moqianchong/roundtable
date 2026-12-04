// 仅由圆桌的辩论首答 headless 进程加载。每个模型步骤可以包含一批工具调用。
export const name = 'roundtable-debate-opening'
export const inject = ['headlessStartup']

export function apply(ctx, { budgetSeconds }) {
  if (!Number.isFinite(budgetSeconds) || budgetSeconds < 0) {
    throw new TypeError('budgetSeconds must be a non-negative duration')
  }
  const deadline = performance.now() + budgetSeconds * 1000
  let owner, turn, timer, restoreTools, removeReminder
  let steps = 0, started = false

  function wrapUp() {
    if (turn === undefined || restoreTools) return
    restoreTools = owner.ctx.tools.restrict({ allow: [] })
    removeReminder = owner.ctx.systemPrompt.context({
      name: 'roundtable-debate-opening-wrap-up', order: 1000, required: true,
      text: '本次首轮查证已结束。请依据已有材料直接给出本轮最终答复，保留尚未核实的事项，并遵循原任务的输出格式。'
    })
  }

  function finish() {
    clearTimeout(timer)
    turn = undefined
    removeReminder?.()
    restoreTools?.()
    removeReminder = restoreTools = undefined
  }

  ctx.on('agent/created', ({ agent }) => {
    const requested = ctx.headlessStartup.sessionId
    if (!owner && agent.session.header.origin !== 'subagent' && (!requested || agent.id === requested)) {
      owner = agent
    }
  })
  ctx.on('session/event', (session, event) => {
    if (!owner || session !== owner.session) return
    if (event.type === 'turn/start' && !started) {
      started = true
      turn = event.data.turn
      const remaining = deadline - performance.now()
      if (remaining <= 0) wrapUp()
      else {
        timer = setTimeout(wrapUp, remaining)
        timer.unref()
      }
    } else if ((event.type === 'step/end' || event.type === 'turn/end') && event.data.turn === turn) {
      if (event.type === 'turn/end') finish()
      // DSH 在 pre-step 之前已取得工具快照。上一批工具结算后收起，下一步才会看到空列表。
      else if (++steps >= 3 || performance.now() >= deadline) wrapUp()
    }
  })
  ctx.on('dispose', finish)
}
