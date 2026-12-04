// Headless, read-only DSH runs only. Native --add-dir grants writes, not a read boundary.
import { realpathSync, statSync } from 'node:fs'
import path from 'node:path'

export const name = 'roundtable-read-scope'
export const inject = ['tools', 'workingDirectory']

const fileTools = new Set(['read', 'read_image', 'grep', 'glob'])
const webTools = new Set(['web_search', 'web_fetch'])
const visibleTools = [...fileTools, ...webTools, 'working_directory', 'todo_write']
const outside = '圆桌只读模式只能读取本轮工作区、成员项目和明确选定的文件或目录。'

function within(target, root) {
  const relative = path.relative(root.path, target)
  return relative === '' || (root.directory && relative !== '..'
    && !relative.startsWith('..' + path.sep) && !path.isAbsolute(relative))
}

export function apply(ctx, config) {
  if (!Array.isArray(config.roots) || !config.roots.length) throw new Error('缺少圆桌只读文件范围')
  const roots = config.roots.map(root => {
    if (typeof root !== 'string' || !path.isAbsolute(root)) throw new Error('圆桌只读路径无效')
    const actual = realpathSync.native(root)
    if (path.relative(root, actual) !== '') throw new Error('圆桌只读路径已经改变')
    const info = statSync(actual)
    if (!info.isDirectory() && !info.isFile()) throw new Error('圆桌只读路径不是文件或目录')
    return {path: actual, directory: info.isDirectory()}
  })

  ctx.tools.guard(({name, arguments: args, agent}) => {
    if (name === 'web_search' || name === 'todo_write') return
    if (name === 'web_fetch') {
      try {
        if (['http:', 'https:'].includes(new URL(args.url).protocol)) return
      } catch {}
      return '圆桌只读网页工具只允许 HTTP(S) 网页。'
    }
    if (!fileTools.has(name) && name !== 'working_directory') {
      return '圆桌只读模式无法限定此工具的文件范围。请使用 read、read_image、glob、grep 或网页工具。'
    }
    try {
      const cwd = ctx.workingDirectory.get(agent.session)
      if (!path.isAbsolute(cwd)) return outside
      let requested
      if (name === 'working_directory') {
        if (args.cd !== undefined) return '圆桌只读模式使用固定的工作目录；其他已选路径请用绝对路径读取。'
        requested = '.'
      } else if (name === 'glob' || name === 'grep') {
        requested = args.path ?? '.'
      } else {
        requested = args.file_path
      }
      if (typeof requested !== 'string' || !requested.trim() || /^~(?:$|[/\\])/.test(requested)) return outside
      // Reject device paths, drive-relative names and alternate data streams before consulting the filesystem.
      if (process.platform === 'win32' && (/^[/\\]{2}[?.][/\\]/.test(requested)
          || /^[a-z]:(?![/\\])/i.test(requested) || requested.replace(/^[a-z]:[/\\]/i, '').includes(':'))) return outside
      const absolute = path.resolve(cwd, requested)
      if (!roots.some(root => within(absolute, root))) return outside
      // POSIX resolves ".." physically after symlinks. DSH uses native drive resolution on Windows.
      let physical = absolute
      if (process.platform !== 'win32') physical = path.isAbsolute(requested) ? requested : cwd + '/' + requested
      const target = realpathSync.native(physical)
      const root = roots.find(root => within(target, root))
      if (!root) return outside
      const info = statSync(target)
      if (!info.isFile() && !(root.directory && info.isDirectory())) return outside
      // Stock grep/glob use fixed rg argv, --no-config and no --follow. An explicit search
      // root (including a junction) is checked above before native recursion starts.
    } catch (err) {
      if (err.code === 'ENOENT' || err.code === 'ENOTDIR') return '圆桌在本轮可读范围内找不到这个文件或目录。'
      return outside
    }
  })
  ctx.on('agent/created', ({agent}) => {
    // A guard also covers scoped or later-registered tools that a discovery mask cannot hide.
    const allow = visibleTools.filter(tool => ctx.tools.get(tool))
    agent.ctx.tools.restrict({allow})
  })
  ctx.provide('roundtableReadScope', true)
}
