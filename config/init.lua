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
end

local bin = (os.getenv('HOME') or '') .. '/.config/rex/bin/'
local py = '/usr/bin/python3'
local brew = io.open('/opt/homebrew/bin/python3', 'r')
if brew then brew:close(); py = '/opt/homebrew/bin/python3' end
if runtime then py = runtime.python end
local card = bin .. 'tools/card.py'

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

if enabled('usage') then
  rex.action{
    name='usage_tab', title='Usage · Pin Sidebar Tab',
    run=function(ctx)
      check_origin(ctx)
      local view = assert(rex.session.view{})
      for _, w in ipairs(view.windows or {}) do
        for _, layer in ipairs(w.layers or {}) do
          if layer.kind == 'tiled' then
            for _, b in ipairs(layer.blocks or {}) do
              if b.label == 'Usage' then
                return assert(rex.session.focus_window{window_id=w.window_id})
              end
            end
          end
        end
      end
      local command = ctx.server
        and {'/bin/sh', '-c', 'exec python3 "$HOME/.config/rex/bin/rex-usage-card.py" --tab'}
        or {py, bin .. 'rex-usage-card.py', '--tab'}
      return assert(rex.session.new_window{
        label='⚡ Usage',
        layout=rex.layout.block{
          flavor='com.superlogical.terminal.shell', label='Usage',
          options={shell='none', command=command},
        },
      })
    end,
  }
end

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
