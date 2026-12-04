// 圆桌：借 DeepSeek Harness 自己的账号插件查一次账户余额，打印一行 JSON 后退出。
// 登录凭据只在 DeepSeek Harness 自己的进程里使用，圆桌拿到的只有余额数字。
// 用法：见 agents.py 的 DeepSeekAgent.balance()（作为 --patch 插入的插件）。

export const name = 'roundtable-balance'
export const inject = ['deepseekAccount']

function emit(obj) {
  process.stdout.write(JSON.stringify(Object.assign({ type: 'roundtable-balance' }, obj)) + '\n')
}

export function apply(ctx) {
  let done = false
  const finish = (obj) => {
    if (done) return
    done = true
    emit(obj)
    setTimeout(() => process.exit(0), 50)
  }
  setTimeout(() => finish({ error: 'timeout' }), 25000)
  Promise.resolve().then(async () => {
    const state = await ctx.deepseekAccount.getState()
    if (!state || state.status !== 'credential-stored') return finish({ signedIn: false })
    const r = await ctx.deepseekAccount.getBalance({ version: '1.0.0', locale: 'zh-CN', timezoneOffsetSeconds: -new Date().getTimezoneOffset() * 60 })
    finish({ signedIn: true, balance: r, links: state.links })
  }).catch((e) => finish({ error: String((e && e.message) || e).slice(0, 300) }))
}
