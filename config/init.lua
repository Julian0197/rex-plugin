-- The installer sets runtime here. Direct v1 links keep their existing bindings.
local runtime = nil -- managed runtime
local function enabled(name)
  return not runtime or runtime.enabled[name]
end
local function check_origin(ctx)
  if ctx.server and runtime and not runtime.trusted[ctx.server] then
    error('Host not trusted. Configure it with rex-plugin before using remote plugins.')
  end
end

local bin = (os.getenv('HOME') or '') .. '/.config/rex/bin/'
local py = '/usr/bin/python3'
local brew = io.open('/opt/homebrew/bin/python3', 'r')
if brew then brew:close(); py = '/opt/homebrew/bin/python3' end
if runtime then py = runtime.python end
local card = bin .. 'tools/card.py'

if enabled('keymap') then
  -- 切换深/浅色外观
  rex.bind("shift+cmd+l", "client.appearance.switch_mode", { mode = "toggle" })

  -- Vim 风格分屏。Rex 原生 Cmd+D 右分屏、Shift+Cmd+D 下分屏、Shift+Cmd+Enter 放大/还原。
  for key, direction in pairs({h="left", j="down", k="up", l="right"}) do
    rex.bind("alt+cmd+" .. key, "pane.focus." .. direction)
    rex.bind("alt+shift+cmd+" .. key, "pane.move." .. direction)
    rex.bind("resize/" .. key, "pane.resize", {direction=direction, amount=5})
  end
  rex.bind("alt+cmd+r", "client.mode.enter", {name="resize"})
  rex.bind("resize/=", "pane.balance")
  rex.bind("resize/enter", "client.mode.exit")
  rex.bind("shift+cmd+m", "pane.move_to_tab")
  rex.bind("alt+shift+cmd+t", "pane.move_to_new_tab")
  rex.bind("shift+cmd+f", "client.sidebar.filter.focus")
  rex.bind("alt+shift+cmd+c", "session.collapse_others")

  local STAR = "⭐ "
  local STATUS_BADGES = {"🔴 ", "🟠 ", "⏳ ", "✅ "}
  local function split_status_prefix(s)
    local prefix = ""
    local body = s or ""
    while true do
      local matched = false
      for _, p in ipairs(STATUS_BADGES) do
        if body:sub(1, #p) == p then
          prefix = prefix .. p
          body = body:sub(#p + 1)
          matched = true
          break
        end
      end
      if not matched then return prefix, body end
    end
  end
  local function is_starred(lbl)
    local _, body = split_status_prefix(lbl or "")
    return body:sub(1, #STAR) == STAR
  end

  rex.action{
    name = 'star_tab', title = 'Star · Toggle Tab Star',
    run = function(ctx)
      local view = assert(rex.session.view{})
      local wins = view.windows or {}
      local wid = view.active_window_id
      if ctx and ctx.block_id then
        for _, w in ipairs(wins) do
          for _, l in ipairs(w.layers or {}) do
            for _, b in ipairs(l.blocks or {}) do
              if b.block_id == ctx.block_id then wid = w.window_id end
            end
          end
        end
      end
      local win, idx
      for i, w in ipairs(wins) do
        if w.window_id == wid then win, idx = w, i break end
      end
      if not win then return end
      local prefix, body = split_status_prefix(win.label or "")
      if body:sub(1, #STAR) == STAR then
        local new_label = prefix .. body:sub(#STAR + 1)
        assert(rex.session.set_window_label{ window_id = wid, label = new_label })
        local has_later_star = false
        for i = idx + 1, #wins do
          if is_starred(wins[i].label) then has_later_star = true break end
        end
        if has_later_star then
          local target
          for _, w in ipairs(wins) do
            if w.window_id ~= wid and not is_starred(w.label) then target = w break end
          end
          if target then
            local next_win = wins[idx + 1]
            if not next_win or next_win.window_id ~= target.window_id then
              assert(rex.session.move_window{ window_id = wid, before_window_id = target.window_id })
            end
          else
            assert(rex.session.move_window{ window_id = wid })
          end
        end
      else
        local base = body ~= "" and body or ("Window " .. wid:sub(-8))
        local new_label = prefix .. STAR .. base
        assert(rex.session.set_window_label{ window_id = wid, label = new_label })
        for i, w in ipairs(wins) do
          if w.window_id ~= wid and not is_starred(w.label) then
            if i < idx then
              assert(rex.session.move_window{ window_id = wid, before_window_id = w.window_id })
            end
            break
          end
        end
      end
    end,
  }
  rex.bind('shift+cmd+s', 'star_tab')

  rex.action{
    name = 'jump_pane', title = 'Jump · Search tabs & panes…',
    run = function()
      local r = assert(rex.exec({py, bin .. 'tools/jump.py', 'list'}, {timeout = 8}))
      if not r.ok then error('Jump could not list tabs and panes.') end
      local entries = rex.json.decode(r.stdout) or {}
      local items = {}
      for i, entry in ipairs(entries) do
        items[i] = {id = tostring(i), title = entry.title, subtitle = entry.subtitle, detail = entry.detail}
      end
      if #items == 0 then items[1] = {id = 'empty', title = 'No tabs or panes found'} end
      local choice = rex.ui.pick{
        title = 'Jump · Tabs & Panes',
        placeholder = 'Search ⭐, host, session, tab or pane…',
        items = items,
      }
      if not choice or choice == 'empty' then return end
      local entry = entries[tonumber(choice)]
      if not entry then return end
      if entry.block_id then
        pcall(rex.exec, {py, bin .. 'tools/jump.py', 'focus', entry.host, entry.session_id, entry.block_id}, {timeout = 4})
      end
      assert(rex.client.queue('session.select', {
        session_id = entry.session_id,
        window_id = entry.window_id,
      }))
    end,
  }
  rex.bind('shift+cmd+j', 'jump_pane')
end

-- The Mac client can be looking at a different tab from the server's active window.
local function context(ctx, name)
  local view = assert(rex.session.view{})
  for _, w in ipairs(view.windows or {}) do
    local here, popup
    for _, layer in ipairs(w.layers or {}) do
      for _, b in ipairs(layer.blocks or {}) do
        if b.block_id == ctx.block_id then here = true end
        if layer.kind ~= 'tiled' and (b.label == name or
            (name == 'Diagram' and type(b.label) == 'string' and b.label:match('^Diagram'))) then
          popup = {layer=layer.layer_id, block=b.block_id}
        end
      end
    end
    if here then return w.window_id, popup end
  end
  return view.active_window_id
end

local function close_card(popup)
  assert(rex.session.close_layer{layer_id=popup.layer})
end

-- Give a remote terminal a first frame while the live Mac connection opens.
-- Explicit display fields only. Never send Komari IDs, URLs or credentials.
local function vitals_preview(origin)
  local f = io.open(os.getenv('HOME') .. '/.cache/rex-tools/vitals.json', 'r')
  if not f then return end
  local bytes = f:read(32768)
  f:close()
  local data = rex.json.decode(bytes)
  local age = os.time() - data.updated_at
  if age < -1 or age >= 86400 or #data.nodes == 0 then return end
  local rows = {}
  for i, node in ipairs(data.nodes) do
    local row = {name=node.name, online=node.online}
    for _, key in ipairs({'time','cpu','ram','ram_total','disk','disk_total','net_in','net_out','uptime'}) do
      if type(node[key]) == 'number' then row[key] = node[key] end
    end
    rows[i] = row
  end
  return {REX_VITALS_PREVIEW=rex.json.encode({origin=origin, updated_at=data.updated_at, nodes=rows})}
end

local function toggle(ctx, name, mode)
  check_origin(ctx)
  local wid, popup = context(ctx, name)
  if popup then return close_card(popup) end
  local command = {py, bin .. 'rex-usage-card.py'}
  local env
  -- Rex for Mac evaluates its config on the Mac. The layer itself belongs
  -- to the active session, whose $HOME and Python can be different.
  if ctx.server then
    if mode == 'usage' then
      command = {'/bin/sh', '-c', 'exec python3 "$HOME/.config/rex/bin/rex-usage-card.py"'}
    else
      local id = assert(rex.exec({'/usr/bin/uuidgen'})).stdout:match('[%x%-]+')
      assert(rex.exec.start({py, card, 'serve', mode, ctx.server, ctx.session_id, id}, {detach=true}))
      if mode == 'vitals' then
        local ok, preview = pcall(vitals_preview, ctx.server)
        if ok then env = preview end
      end
      command = {'/bin/sh', '-c', 'exec python3 "$HOME/.config/rex/bin/tools/card.py" "$@"', 'rex-card', mode, id}
    end
  elseif mode ~= 'usage' then
    command = {py, card, mode}
  end
  local bounds = mode == 'usage' and {0.18,0.07,0.64,0.86} or {0.15,0.20,0.70,0.60}
  return assert(rex.session.new_layer{
    window_id=wid, bounds=bounds, focus=true, layout=rex.layout.block{
      flavor='com.superlogical.terminal.shell', label=name,
      options={shell='none', command=command, env=env},
    },
  })
end

local function bind_card(key, action, name, mode)
  if not enabled(mode) then return end
  rex.action{name=action, title=name .. ' (Toggle)', run=function(ctx) return toggle(ctx, name, mode) end}
  rex.bind('shift+cmd+' .. key, action)
end
bind_card('u', 'usage_card', 'Usage', 'usage')
bind_card('i', 'vitals_card', 'Vitals', 'vitals')

if enabled('lens') then
  rex.action{
    name='rex_lens', title='Lens · Open a reference…',
    run=function(ctx)
      check_origin(ctx)
      local script = bin .. 'tools/host.py'
      local origin = ctx.server or 'This Mac'
      local bid = assert(ctx.block_id, 'Focus a terminal first')
      local r = assert(rex.exec({py, script, 'scan', origin, bid}, {timeout=12}))
      if not r.ok then error('Lens could not read this terminal. Check the host and tool installation.') end
      local matches = rex.json.decode(r.stdout)
      local items = {}
      for i, entry in ipairs(matches) do
        local hint = entry.detail
        if entry.kind == 'logid' or entry.kind == 'custom' then
          hint = hint .. (entry.url and ' · Open' or ' · Copy')
        end
        items[i] = {id=tostring(i), title=entry.label, subtitle=hint, detail=entry.kind, icon=entry.icon}
      end
      if #items == 0 then items[1] = {id='empty', title='No references in recent output'} end
      local choice = rex.ui.pick{title='Lens · ' .. origin, placeholder='Filter links, commits and IDs', items=items}
      if not choice or choice == 'empty' then return end
      local selected = rex.json.encode(matches[tonumber(choice)])
      local action = assert(rex.exec({py, script, 'select', origin, ctx.session_id, bid}, {stdin=selected, timeout=15}))
      if not action.ok then error('Lens could not open this item. Check the source pane and connection.') end
    end,
  }
  rex.bind('shift+cmd+x', 'rex_lens')
end

if enabled('diagram') then
  rex.action{
    name='diagram_viewer', title='Diagram · Preview clipboard or last diagram (Toggle)',
    run=function(ctx)
      check_origin(ctx)
      local wid, popup = context(ctx, 'Diagram')
      if popup then return close_card(popup) end
      local command = {py, bin .. 'rex-diagram.py', '--viewer'}
      local has_block = type(ctx.block_id) == 'string' and ctx.block_id:match('^block:[%x%-]+$') ~= nil
      if ctx.server then
        if has_block then
          command = {'/bin/sh', '-c', 'exec python3 "$HOME/.config/rex/bin/rex-diagram.py" --viewer --source-block "$1"', 'rex-diagram', ctx.block_id}
        else
          command = {'/bin/sh', '-c', 'exec python3 "$HOME/.config/rex/bin/rex-diagram.py" --viewer'}
        end
      elseif has_block then
        table.insert(command, '--source-block')
        table.insert(command, ctx.block_id)
      end
      return assert(rex.session.new_layer{
        window_id=wid, bounds={0.08, 0.06, 0.84, 0.88}, focus=true, layout=rex.layout.block{
          flavor='com.superlogical.terminal.shell', label='Diagram',
          options={shell='none', command=command},
        },
      })
    end,
  }
  rex.bind('alt+cmd+g', 'diagram_viewer')
end

-- Optional unmanaged local/community plugins (e.g. rex-agent-resume, leaf).
local local_lua = (os.getenv('HOME') or '') .. '/.config/rex/local.lua'
local lf = io.open(local_lua, 'r')
if lf then lf:close(); dofile(local_lua) end
