-- Run from the repo root with luajit tests/task-names.lua or rex do --all tests/task-names.lua.
-- Fake sessions, timers and files. The LuaJIT fallback snapshots tables in memory.
local function copy(value)
  if type(value) ~= 'table' then return value end
  local result = {}
  for k, v in pairs(value) do result[k] = copy(v) end
  return result
end
local json = rex and rex.json or {encode=copy, decode=copy}
local files, events, timers, reads, writes = {}, {}, {}, 0, 0
local views, statuses, execs, requests, histories = 0, 0, 0, 0, 0
local cache = '/fake/.cache/rex-tools/'
local sid, wid = "session:1", "window:12345678"
local default = "Window 12345678"
local function pane(id, label, app, title)
  return { block_id = "block:" .. id, label = label, creator_name = "com.superlogical.terminal", flavor = "com.superlogical.terminal.shell",
           app = app, title = title, state = "working", pid = 123 }
end
local a = pane("aaaaaaaa", "shell", "codex", "⠧ 修复登录 | repo")
local b = pane("bbbbbbbb", "手工 CR", "claude-code", "✳ 审查代码")
local blocks = { a, b }
local win = { window_id = wid, label = default, layers = {{kind = "tiled", blocks = blocks}} }
local view = { windows = {win}, active_window_id = wid }
local now, lookups = 1234, 0
local function call(method, arg)
  if method == "session.list" then return {sessions = {{session_id = sid}}} end
  if method == "session.view" then views = views + 1 return copy(view) end
  if method == "session.set_window_label" then
    for _, window in ipairs(view.windows) do
      if window.window_id == arg.window_id then window.label = arg.label == "" and default or arg.label end
    end
    writes = writes + 1
    return {revision = writes}
  end
  local panes = {}
  for _, window in ipairs(view.windows) do
    for _, layer in ipairs(window.layers) do
      for _, p in ipairs(layer.blocks) do table.insert(panes, p) end
    end
  end
  for _, p in ipairs(panes) do
    if p.block_id == arg.block_id then
      if method == "session.set_block_label" then
        p.label = arg.label
        writes = writes + 1
        return {revision = writes}
      end
      if arg.method == "program_status" then
        statuses = statuses + 1
        return {records = {{state = p.state, app = p.app, updated_at = p.updated, owner = {pid = p.agent_pid or 123, name=p.owner}}}}
      end
      if arg.method == 'list_dir' then
        assert(arg.args.path == '~/.cache/rex-tools/titles-v1/' .. p.block_id:sub(7))
        assert(arg.args.limit == 2 and arg.args.prefix == 'v1~' and arg.args.files)
        lookups = lookups + 1
        return {entries=p.marker and {{file=true, name=p.marker}} or {}}
      end
      if arg.method == "title" then
        reads = reads + 1
        return {title = p.title, owner = {pid = p.pid, name=p.owner}}
      end
    end
  end
  error("unexpected call: " .. method)
end
local function flush()
  local queue = timers
  timers = {}
  for _, timer in ipairs(queue) do if not timer.cancelled then timer.run() end end
end
local function start(clean, shared)
  events, timers = {}, {}
  local stub = {
    args = {clean = clean, shared_seen = shared, history = shared}, call = call, json = json,
    exec = function() execs = execs + 1 return {code=1} end,
    on = function(name, cb) events[name] = cb end,
    after = function(_, cb)
      local timer = {run = cb, cancel = function(self) self.cancelled = true end}
      table.insert(timers, timer)
      return timer
    end,
  }
  local fs = {open = function(path, mode)
    if mode == 'r' and not files[path] then return nil end
    if mode == 'w' then files[path] = '' end
    if path == cache .. 'seen.request' then requests = requests + 1 end
    return {read = function() return files[path] end, close = function() return true end,
            write = function(_, content) files[path] = content return true end}
  end}
  local function rename(src, dst)
    if dst == cache .. 'events-local.json' then histories = histories + 1 end
    files[dst], files[src] = files[src], nil
    return true
  end
  local env = setmetatable({rex=stub, io=fs, os={getenv=function() return "/fake" end,
                            time=function() return now end, remove=function(path) files[path]=nil end,
                            rename=rename}}, {__index=_G})
  setfenv(assert(loadfile("plugins/status-badges/status-badges.lua")), env)()
  flush()
end
local function queue_status(p, ev)
  events["terminal.program_status_changed"]({session_id=sid,block_id=p.block_id}, ev or {})
end
local function status(p)
  queue_status(p)
  flush()
end
local function sync()
  events.session_view_changed({session_id=sid},{})
  flush()
end
local function eq(actual, expected)
  assert(actual == expected, tostring(actual) .. " != " .. tostring(expected))
end
start()
eq(a.label, "修复登录")
eq(b.label, "手工 CR")
eq(win.label, "⏳ 修复登录")
local old_reads, old_writes = reads, writes
sync()
eq(reads, old_reads)
a.title = "⠧ 修复登录 | repo"
status(a)
eq(writes, old_writes)
a.state, b.state = "idle", "idle"
status(b)
status(a)
eq(win.label, "修复登录")
a.title = "新任务 | repo"
start()
eq(a.label, "新任务")
eq(win.label, "新任务")
a.label, win.label = "手动分屏", "手动窗口 ✅"
a.title = "不能覆盖 | repo"
status(a) -- user rename before the debounced view refresh
sync()
start()
eq(a.label, "手动分屏")
eq(win.label, "手动窗口 ✅")
a.label, win.label = "Block aaaaaaaa", default
sync()
eq(a.label, "不能覆盖")
eq(win.label, "不能覆盖")
a.pid, a.title = 999, "run --token secret"
status(a)
eq(a.label, "不能覆盖")
b.label = "Block bbbbbbbb"
sync()
eq(b.label, "审查代码")
eq(win.label, "不能覆盖")
table.remove(blocks, 1)
sync()
eq(win.label, "审查代码")
b.label = "自定义"
start(true)
eq(b.label, "自定义")
eq(win.label, default)
-- Unsupported agents and shell-owned command lines stay untouched.
b.label, b.app, b.title = "shell", "antigravity", "run --token secret"
start()
eq(b.label, "shell")
eq(win.label, default)
b.app, b.pid = "codex", 999
status(b)
eq(b.label, "shell")
b.pid, b.title = 123, "⠴ Codex | repo"
status(b)
eq(b.label, "shell")
b.title, b.state = "第二项 | repo", "blocked"
status(b)
eq(b.label, "第二项")
eq(win.label, "🟠 第二项")
b.state = "done"
status(b)
eq(win.label, "✅ 第二项")
win.label = "手输"
events.active_window_changed({session_id=sid}, {window_id=wid})
eq(win.label, "手输")
sync()
b.label = "shell"
sync()
start()
eq(b.label, "shell")
eq(win.label, "✅ 手输")
b.state = "idle"
status(b)
eq(win.label, "手输")
b.label = "Block bbbbbbbb"
sync()
eq(b.label, "第二项")
start(true)
eq(b.label, "")
eq(win.label, "手输")
print("PASS task names, badges, manual edits, restart, reset, split, cleanup")

-- Supervised workers are idle until an unread completion needs a receipt.
assert(execs > 0, 'standalone watcher did not use the legacy receipt reader')
local old_execs = execs
blocks[2], a.state, a.label, a.pid = a, 'idle', 'shell', 123
a.title, b.label, win.label = 'First | repo', 'shell', default
start(false, true)
eq(requests, 0)
local initial_views, initial_statuses, initial_reads = views, statuses, reads
for _, state in ipairs({'working', 'blocked', 'error', 'error', 'done'}) do
  a.state = state
  queue_status(a, {record={state=state}})
  events.session_view_changed({session_id=sid}, {})
end
b.state, b.title = 'working', 'Final | repo'
for i = 1, 30 do queue_status(b, {state=b.state}) end
eq(views, initial_views)
a.label, win.label = 'Manual pane', 'Manual tab'
flush()
eq(views, initial_views + 1)
eq(statuses, initial_statuses + 2)
eq(reads, initial_reads + 1)
eq(a.label, 'Manual pane')
eq(b.label, 'Final')
eq(win.label, '⏳ Manual tab')
eq(histories, 1)
local rows = json.decode(files[cache .. 'events-local.json'])
eq(#rows, 5)
for i, state in ipairs({'working', 'blocked', 'error', 'done', 'working'}) do
  eq(rows[i].state, state)
  eq(rows[i].bid, i == 5 and b.block_id or a.block_id)
  eq(rows[i].ts, 1234)
end
eq(requests, 1)
files[cache .. 'seen.tsv'] = 'FOCUSED\t' .. sid .. '\nRECEIPT\t' .. a.block_id .. '\t1.000000\n'
flush()
eq(requests, 1)
-- Payload-free events still retain transient states, including across restarts.
start(false, true)
initial_views = views
b.state = 'error'
queue_status(b)
b.state = 'blocked'
queue_status(b)
flush()
eq(views, initial_views + 1)
rows = json.decode(files[cache .. 'events-local.json'])
eq(#rows, 7)
eq(rows[6].state, 'error')
eq(rows[7].state, 'blocked')
eq(win.label, '🟠 Manual tab')
-- Focus during the coalescing window must consume the pending completion.
b.state, b.updated = 'done', '1970-01-01T00:00:10Z'
queue_status(b, {state='done'})
events.active_window_changed({session_id=sid}, {window_id=wid})
flush()
eq(win.label, 'Manual tab')
-- During grace an updated snapshot clears the badge without clobbering a rename.
b.updated = '1970-01-01T00:00:20Z'
status(b)
eq(win.label, 'Manual tab')
win.label = 'Edited during grace'
files[cache .. 'seen.tsv'] = 'FOCUSED\t' .. sid .. '\nRECEIPT\t' .. b.block_id .. '\t20.000000\n'
local prior_requests = requests
flush()
flush()
eq(win.label, 'Edited during grace')
eq(requests, prior_requests)
eq(execs, old_execs)
-- An old focus from disk cannot dismiss a task when polling first resumes.
files[cache .. 'seen.tsv'] = 'FOCUSED\tprevious\nRECEIPT\t' .. a.block_id .. '\t1.000000\n'
b.updated = '1970-01-01T00:00:30Z'
start(false, true)
eq(win.label, '✅ Edited during grace')
files[cache .. 'seen.tsv'] = 'FOCUSED\t' .. sid .. '\n'
flush()
eq(win.label, '✅ Edited during grace')
files[cache .. 'seen.tsv'] = 'FOCUSED\tother\n'
flush()
files[cache .. 'seen.tsv'] = 'FOCUSED\t' .. sid .. '\n'
flush()
eq(win.label, 'Edited during grace')
eq(execs, old_execs)
-- The final history write must survive cancellation of the session timer.
initial_views = views
queue_status(b, {state='working'})
events.session_destroyed({session_id=sid}, {})
flush()
eq(views, initial_views)
rows = json.decode(files[cache .. 'events-local.json'])
eq(rows[#rows].state, 'working')
print('PASS shared receipts, bursts, intermediate history, rename and focus races')

eq(lookups, 0)
files['/fake/.local/share/rex-smart-titles/rex-title.py'] = 'installed'
local function submit(p, topic, name, key)
  p.owner = 'agent'
  p.marker = table.concat({'v1', key or '1234567890abcdef', '123', p.app, p.owner, now, topic, name}, '~')
end
local c = pane('cccccccc', 'shell', 'claude-code', 'Native C')
local d = pane('dddddddd', 'shell', 'codex', 'Native D')
local other = {window_id='window:87654321', label='Window 87654321', layers={{kind='tiled', blocks={c}}}}
view.windows[2] = other
blocks[1], blocks[2] = a, b
win.layers[2] = {kind='floating', blocks={d}}
a.label, b.label, win.label = 'shell', 'shell', default
a.app, b.app, a.state, b.state = 'codex', 'claude-code', 'working', 'idle'
submit(a, '登录', '修复登录超时')
submit(b, '支付', '支付接口回归测试')
submit(c, '部署', '部署服务')
submit(d, '浮层', '不应使用')
start(false, true)
eq(lookups, 3)
eq(a.label, '修复登录超时')
eq(b.label, '支付接口回归测试')
eq(d.label, 'shell')
eq(win.label, '⏳ 登录 · 支付')
eq(other.label, '⏳ 部署服务')
old_writes = writes
sync()
eq(lookups, 3)
eq(writes, old_writes)
start(false, true)
eq(writes, old_writes)
submit(a, '测试', '回归测试')
status(a)
eq(a.label, '修复登录超时')
submit(a, '支付', '修复支付超时')
now = now + 301
flush()
flush()
eq(a.label, '修复支付超时')
eq(win.label, '⏳ 支付')
submit(a, '重构', '重构支付模块', 'abcdabcdabcdabcd')
a.state = 'blocked'
status(a)
eq(win.label, '🟠 重构 · 支付')
other.layers[1].blocks[2] = table.remove(blocks, 2)
sync()
eq(other.label, '⏳ 部署 · 支付')
eq(win.label, '🟠 重构支付模块')
a.agent_pid, a.pid, a.title, a.state = 555, 555, '原生名称 | repo', 'error'
status(a)
eq(a.label, '原生名称')
eq(win.label, '🔴 原生名称')
a.agent_pid, a.pid = 123, 123
for _, invalid in ipairs({'bad\nname', 'badge ✅', string.rep('长', 33), 'http://example.org'}) do
  submit(a, '无效', invalid)
  status(a)
  eq(a.label, '原生名称')
end
submit(a, '旧任务', '过期标题')
now = now + 86401
status(a)
eq(a.label, '原生名称')
a.label, win.label = '手动 Pane', '手动 Tab'
submit(a, '新任务', '不覆盖手动名称')
status(a)
start(false, true)
eq(a.label, '手动 Pane')
eq(win.label, '🔴 手动 Tab')
-- Antigravity panes update from verified smart-title markers too.
local agy = pane('eeeeeeee', 'shell', 'antigravity', 'agy --dangerously-skip-permissions')
local agy_win = {window_id='window:eeeeeeee', label='Window eeeeeeee', layers={{kind='tiled', blocks={agy}}}}
view.windows[3] = agy_win
submit(agy, '权限', '配置远端权限')
start(false, true)
eq(agy.label, '配置远端权限')
eq(agy_win.label, '⏳ 配置远端权限')
print('PASS smart titles, owner, cooldown, new conversation, tab moves, manual labels and invalid markers')

-- Regression: cross-session tab moves, empty session.view (windows == nil), and renames keeping trailing badge
do
  local s1, s2 = "session:move-1", "session:move-2"
  local mblk = {block_id="block:22222222", label="shell", creator_name="com.superlogical.terminal"}
  local mwin = {window_id="window:22222222", label="插件", layers={{kind="tiled", blocks={mblk}}}}
  local sviews = {
    [s1] = {windows={mwin}, active_window_id=mwin.window_id},
    [s2] = {windows={}, active_window_id=nil},
  }
  local mstate, mupdated = "done", "1970-01-01T00:01:00Z"
  local mfiles, mevents, mtimers = {}, {}, {}
  local mcache = '/fake2/.cache/rex-tools/'
  local return_empty_view = false
  local function mflush()
    local q = mtimers
    mtimers = {}
    table.sort(q, function(x, y) return x.delay < y.delay end)
    for _, t in ipairs(q) do if not t.cancelled then t.run() end end
  end
  local function mcall(method, arg)
    if method == "session.list" then
      return {sessions={{session_id=s1}, {session_id=s2}}}
    end
    if method == "session.view" then
      if return_empty_view and arg.session_id == s2 then return {} end
      return copy(sviews[arg.session_id])
    end
    if method == "session.set_window_label" then
      for _, sv in pairs(sviews) do
        for _, w in ipairs(sv.windows or {}) do
          if w.window_id == arg.window_id then w.label = arg.label end
        end
      end
      return {revision=1}
    end
    if method == "block.method" and arg.method == "program_status" then
      return {records={{state=mstate, app="antigravity", updated_at=mupdated}}}
    end
    return {}
  end
  local mstub = {
    args={shared_seen=true, history=false}, call=mcall, json=json,
    exec=function() return {code=1} end,
    on=function(name, cb) mevents[name] = cb end,
    after=function(delay, cb)
      local t = {delay=delay or 0, run=cb, cancel=function(self) self.cancelled = true end}
      table.insert(mtimers, t)
      return t
    end,
  }
  local mfs = {open=function(path, mode)
    if mode == 'r' and not mfiles[path] then return nil end
    if mode == 'w' then mfiles[path] = '' end
    return {read=function() return mfiles[path] end, close=function() return true end,
            write=function(_, c) mfiles[path] = c return true end}
  end}
  local menv = setmetatable({rex=mstub, io=mfs, os={getenv=function() return "/fake2" end,
    time=function() return 100 end, remove=function(p) mfiles[p]=nil end,
    rename=function(a, b) mfiles[b], mfiles[a] = mfiles[a], nil return true end}}, {__index=_G})
  setfenv(assert(loadfile("plugins/status-badges/status-badges.lua")), menv)()
  mflush()
  eq(mwin.label, "✅ 插件")

  -- 1. Move badged window from s1 to s2; receipt arriving later must clear the badge.
  sviews[s1].windows, sviews[s1].active_window_id = {}, nil
  sviews[s2].windows, sviews[s2].active_window_id = {mwin}, mwin.window_id
  mevents.window_closed({session_id=s1}, {window_id=mwin.window_id})
  mevents.window_created({session_id=s2}, {window_id=mwin.window_id})
  mflush()
  mfiles[mcache .. 'seen.tsv'] = 'FOCUSED\t' .. s2 .. '\nRECEIPT\t' .. mblk.block_id .. '\t60.000000\n'
  mflush()
  eq(mwin.label, "插件")

  -- 2. Empty session.view (windows == nil) on non-fresh apply_window_badge must not throw.
  mstate, mupdated = "done", "1970-01-01T00:02:00Z"
  mevents["terminal.program_status_changed"]({session_id=s2, block_id=mblk.block_id}, {state="done"})
  mflush()
  mflush()
  eq(mwin.label, "✅ 插件")
  return_empty_view = true
  mfiles[mcache .. 'seen.tsv'] = 'FOCUSED\t' .. s2 .. '\nRECEIPT\t' .. mblk.block_id .. '\t120.000000\n'
  mflush()
  return_empty_view = false
  mfiles[mcache .. 'seen.tsv'] = 'FOCUSED\t' .. s2 .. '\nRECEIPT\t' .. mblk.block_id .. '\t121.000000\n'
  mflush()
  eq(mwin.label, "插件")

  -- 3. Renaming a badged tab while keeping the leading badge strips the badge when idle.
  mstate, mupdated = "done", "1970-01-01T00:03:00Z"
  mevents["terminal.program_status_changed"]({session_id=s2, block_id=mblk.block_id}, {state="done"})
  mflush()
  mflush()
  eq(mwin.label, "✅ 插件")
  mwin.label = "✅ 新插件"
  mevents.session_view_changed({session_id=s2}, {})
  mflush()
  eq(mwin.label, "✅ 新插件")
  mstate = "idle"
  mevents["terminal.program_status_changed"]({session_id=s2, block_id=mblk.block_id}, {state="idle"})
  mflush()
  eq(mwin.label, "新插件")
  print("PASS cross-session move, nil session.view windows, and rename keeping leading badge")
end

-- Regression: leading badges never stack across concurrent watchers or missing state files
do
  local function run_case(fn)
    local sid2 = "session:stack"
    local blk = {block_id="block:33333333", label="shell", creator_name="com.superlogical.terminal"}
    local swin = {window_id="window:33333333", label="终端", layers={{kind="tiled", blocks={blk}}}}
    local sview = {windows={swin}, active_window_id=swin.window_id}
    local state, updated = "working", "1970-01-01T00:01:00Z"
    local sfiles, sevents, stimers = {}, {}, {}
    local swrites = 0
    local function sflush()
      local q = stimers
      stimers = {}
      table.sort(q, function(x, y) return x.delay < y.delay end)
      for _, t in ipairs(q) do if not t.cancelled then t.run() end end
    end
    local function scall(method, arg)
      if method == "session.list" then return {sessions={{session_id=sid2}}} end
      if method == "session.view" then return copy(sview) end
      if method == "session.set_window_label" then
        swin.label = arg.label
        swrites = swrites + 1
        return {revision=swrites}
      end
      if method == "block.method" and arg.method == "program_status" then
        return {records={{state=state, app="antigravity", updated_at=updated}}}
      end
      return {}
    end
    local function boot()
      sevents, stimers = {}, {}
      local sstub = {
        args={shared_seen=true, history=false}, call=scall, json=json,
        exec=function() return {code=1} end,
        on=function(name, cb) sevents[name] = cb end,
        after=function(delay, cb)
          local t = {delay=delay or 0, run=cb, cancel=function(self) self.cancelled = true end}
          table.insert(stimers, t)
          return t
        end,
      }
      local sfs = {open=function(path, mode)
        if mode == 'r' and not sfiles[path] then return nil end
        if mode == 'w' then sfiles[path] = '' end
        return {read=function() return sfiles[path] end, close=function() return true end,
                write=function(_, c) sfiles[path] = c return true end}
      end}
      local senv = setmetatable({rex=sstub, io=sfs, os={getenv=function() return "/fake3" end,
        time=function() return 100 end, remove=function(p) sfiles[p]=nil end,
        rename=function(a, b) sfiles[b], sfiles[a] = sfiles[a], nil return true end}}, {__index=_G})
      setfenv(assert(loadfile("plugins/status-badges/status-badges.lua")), senv)()
      sflush()
    end
    local function set_state(new_state, new_updated)
      state = new_state
      if new_updated then updated = new_updated end
      sevents["terminal.program_status_changed"]({session_id=sid2, block_id=blk.block_id}, {state=new_state})
      sflush()
    end
    local function sync_view()
      sevents.session_view_changed({session_id=sid2}, {})
      sflush()
    end
    fn({
      win = swin, boot = boot, set_state = set_state, sync_view = sync_view,
      get_writes = function() return swrites end,
      set_state_var = function(s, u) state = s; if u then updated = u end end,
    })
  end

  -- 1. Fresh watcher seeing "⏳ 终端" while working adopts original "终端" and clears on idle.
  run_case(function(c)
    c.win.label = "⏳ 终端"
    c.set_state_var("working")
    c.boot()
    eq(c.win.label, "⏳ 终端")
    c.set_state("idle")
    eq(c.win.label, "终端")
  end)

  -- 2. Fresh watcher seeing "⏳ 终端" while done replaces cleanly with "✅ 终端".
  run_case(function(c)
    c.win.label = "⏳ 终端"
    c.set_state_var("done", "1970-01-01T00:02:00Z")
    c.boot()
    eq(c.win.label, "✅ 终端")
  end)

  -- 3. Polluted >123-byte stacked label collapses in one write to "✅ 终端" and restores "终端" on idle.
  run_case(function(c)
    local polluted = string.rep("✅ ", 29) .. "⏳ 终端"
    assert(#polluted == 126, "expected 126 bytes, got " .. #polluted)
    c.win.label = polluted
    c.set_state_var("done", "1970-01-01T00:03:00Z")
    c.boot()
    eq(c.win.label, "✅ 终端")
    eq(c.get_writes(), 1)
    c.set_state("idle")
    eq(c.win.label, "终端")
  end)

  -- 4. Active managed window rewritten externally to "✅ 终端" preserves "终端" without stacking.
  run_case(function(c)
    c.set_state_var("working")
    c.boot()
    eq(c.win.label, "⏳ 终端")
    c.win.label = "✅ 终端"
    c.sync_view()
    eq(c.win.label, "⏳ 终端")
    c.set_state("idle")
    eq(c.win.label, "终端")
  end)

  -- 5. Idle manual window with leading badge and empty managed state stays untouched.
  run_case(function(c)
    c.win.label = "✅ 手动"
    c.set_state_var("idle")
    c.boot()
    eq(c.win.label, "✅ 手动")
    eq(c.get_writes(), 0)
  end)

  print("PASS non-stacking leading badges and self-healing polluted labels")
end

-- Regression: starred tab preserves ⭐ across status transitions and writes panes-<slug>.json
do
  local sid3 = "session:star"
  local blk = {block_id="block:44444444", label="shell", creator_name="com.superlogical.terminal"}
  local swin = {window_id="window:44444444", label="⏳ ⭐ MCPAPP 网关", layers={{kind="tiled", blocks={blk}}}}
  local sview = {label="工作区", windows={swin}, active_window_id=swin.window_id}
  local state, updated = "working", "1970-01-01T00:01:00Z"
  local sfiles, sevents, stimers = {}, {}, {}
  local function sflush()
    local q = stimers
    stimers = {}
    table.sort(q, function(x, y) return x.delay < y.delay end)
    for _, t in ipairs(q) do if not t.cancelled then t.run() end end
  end
  local function scall(method, arg)
    if method == "session.list" then return {sessions={{session_id=sid3, label="工作区"}}} end
    if method == "session.view" then return copy(sview) end
    if method == "session.set_window_label" then
      swin.label = arg.label
      return {revision=1}
    end
    if method == "block.method" and arg.method == "program_status" then
      return {records={{state=state, app="antigravity", updated_at=updated}}}
    end
    return {}
  end
  local sstub = {
    args={shared_seen=true, history=true}, call=scall, json=json,
    exec=function() return {code=1} end,
    on=function(name, cb) sevents[name] = cb end,
    after=function(delay, cb)
      local t = {delay=delay or 0, run=cb, cancel=function(self) self.cancelled = true end}
      table.insert(stimers, t)
      return t
    end,
  }
  local sfs = {open=function(path, mode)
    if mode == 'r' and not sfiles[path] then return nil end
    if mode == 'w' then sfiles[path] = '' end
    return {read=function() return sfiles[path] end, close=function() return true end,
            write=function(_, c) sfiles[path] = c return true end}
  end}
  local senv = setmetatable({rex=sstub, io=sfs, os={getenv=function() return "/fake4" end,
    time=function() return 200 end, remove=function(p) sfiles[p]=nil end,
    rename=function(a, b) sfiles[b], sfiles[a] = sfiles[a], nil return true end}}, {__index=_G})
  setfenv(assert(loadfile("plugins/status-badges/status-badges.lua")), senv)()
  sflush()
  sflush()
  eq(swin.label, "⏳ ⭐ MCPAPP 网关")
  local inv = sfiles['/fake4/.cache/rex-tools/panes-local.json']
  assert(type(inv) == 'table', 'expected panes-local.json snapshot')
  eq(inv.ts, 200)
  eq(inv.sessions[1].id, sid3)
  eq(inv.sessions[1].label, "工作区")
  eq(inv.sessions[1].windows[1].label, "⏳ ⭐ MCPAPP 网关")
  eq(inv.sessions[1].windows[1].blocks[1].id, blk.block_id)

  state, updated = "done", "1970-01-01T00:02:00Z"
  sevents["terminal.program_status_changed"]({session_id=sid3, block_id=blk.block_id}, {state="done"})
  sflush()
  sflush()
  eq(swin.label, "✅ ⭐ MCPAPP 网关")

  state = "idle"
  sevents["terminal.program_status_changed"]({session_id=sid3, block_id=blk.block_id}, {state="idle"})
  sflush()
  sflush()
  eq(swin.label, "⭐ MCPAPP 网关")
  eq(sfiles['/fake4/.cache/rex-tools/panes-local.json'].sessions[1].windows[1].label, "⭐ MCPAPP 网关")
  print("PASS starred tab preserves ⭐ and writes panes-local.json snapshot")
end
