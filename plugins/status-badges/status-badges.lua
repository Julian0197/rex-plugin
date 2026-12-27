-- Rex Task Names and Tab Status Badges
-- Keeps Rex's native Host/Workspace sidebar tree intact and prepends a live
-- status Emoji on the left of each Tab's label (so long titles never clip it):
--   🔴 error   |   🟠 blocked (needs input/approval)   |   ⏳ working   |   ✅ unread done
-- When you click into a completed (✅) tab, its ✅ clears immediately.
--
-- Usage:
--   rex do --all ~/.config/rex/status-badges.lua            -- run watcher
--   rex do --all ~/.config/rex/status-badges.lua clean=true -- restore managed labels and exit

local HOME = assert(os.getenv("HOME"))
local READ_SEEN_BIN = HOME .. "/.config/rex/bin/rex-read-seen.py"
local CACHE = HOME .. "/.cache/rex-tools/"
local SHARED_SEEN = rex.args and (rex.args.shared_seen == true or rex.args.shared_seen == "true")
local HOST_SLUG = (rex.args and rex.args.host and tostring(rex.args.host):gsub("[^%w%-_]", "_")) or "local"
local STATE_FILE = HOME .. "/.config/rex/.status-badges-labels-" .. HOST_SLUG

local BADGES = {
  error   = "🔴",
  blocked = "🟠",
  working = "⏳",
  done    = "✅",
}

local APP_DISPLAY_NAMES = {
  ["antigravity"] = "Antigravity",
  ["claude-code"] = "Claude Code",
  ["claude"]      = "Claude Code",
  ["codex"]       = "Codex",
  ["opencode"]    = "OpenCode",
  ["pi"]          = "Pi",
}

local PRIORITY = {
  error   = 4,
  blocked = 3,
  working = 2,
  done    = 1,
}

-- State
local sessions = {}          -- [sid] = { label, active_window_id = wid, windows = { [wid] = win_meta }, window_order = { wid, ... } }
local session_order = {}     -- ordered list of known session IDs
local block_to_win = {}      -- [bid] = { session_id = sid, window_id = wid }
local block_records = {}     -- [bid] = { label, { state, app, owner, ts }, ... }
local seen_ts = {}           -- [bid] = max seen unix timestamp (seconds)
local managed = {} -- [block/window ID] = { label, original, primary? }
local last_focused_session = nil
local poll_timer = nil
local pending_sync = {}      -- [sid] = { timer, changed = { [bid] = true } }
local pending_done_timers = {} -- [bid] = timer
local pending_forget_wins = {} -- [wid] = timer
local pending_forget_blocks = {} -- [bid] = timer
local inventory_file = CACHE .. 'panes-' .. HOST_SLUG .. '.json'
local inventory_timer

local function track_session(sid)
  for _, existing in ipairs(session_order) do
    if existing == sid then return end
  end
  table.insert(session_order, sid)
end

local function untrack_session(sid)
  for i = #session_order, 1, -1 do
    if session_order[i] == sid then table.remove(session_order, i) end
  end
end

local function schedule_inventory_write()
  if not (rex.args and rex.args.history) then return end
  if inventory_timer then return end
  inventory_timer = rex.after(0.15, function()
    inventory_timer = nil
    local out_sessions = {}
    for _, sid in ipairs(session_order) do
      local s = sessions[sid]
      if s then
        local out_wins = {}
        for _, wid in ipairs(s.window_order or {}) do
          local w = s.windows[wid]
          if w then
            table.insert(out_wins, {
              id = wid,
              label = w.current_label or "",
              blocks = w.blocks or {},
            })
          end
        end
        table.insert(out_sessions, {
          id = sid,
          label = s.label or "",
          windows = out_wins,
        })
      end
    end
    local f = io.open(inventory_file .. '.tmp', 'w')
    if not f then return end
    local ok = f:write(rex.json.encode({ts = os.time(), sessions = out_sessions}))
    if f:close() and ok then os.rename(inventory_file .. '.tmp', inventory_file) end
  end)
end

-- ---------------------------------------------------------------------------
-- Helpers
-- ---------------------------------------------------------------------------

local function trim(s)
  if type(s) ~= "string" then return "" end
  return (s:gsub("^%s+", ""):gsub("%s+$", ""))
end

local function is_default_window_label(wid, label)
  if type(wid) ~= "string" or type(label) ~= "string" then return false end
  if #wid < 8 then return false end
  return label == ("Window " .. wid:sub(-8))
end

local function parse_iso_ts(s)
  if type(s) ~= "string" then return 0 end
  local y, m, d, H, M, S, frac, tz =
    s:match("^(%d%d%d%d)%-(%d%d)%-(%d%d)[T ](%d%d):(%d%d):(%d%d)(%.?%d*)(.*)$")
  if not y then return 0 end
  y, m, d, H, M, S = tonumber(y), tonumber(m), tonumber(d), tonumber(H), tonumber(M), tonumber(S)
  local sub = (frac and frac ~= "") and tonumber("0" .. frac) or 0
  if m <= 2 then y = y - 1 end
  local era = math.floor(y / 400)
  local yoe = y - era * 400
  local doy = math.floor((153 * (m + (m > 2 and -3 or 9)) + 2) / 5) + d - 1
  local doe = yoe * 365 + math.floor(yoe / 4) - math.floor(yoe / 100) + doy
  local days = era * 146097 + doe - 719468
  local ts = days * 86400 + H * 3600 + M * 60 + S + sub
  if tz and tz ~= "" and tz ~= "Z" and tz ~= "z" then
    local sign, tzh, tzm = tz:match("^([+-])(%d%d):?(%d%d)$")
    if sign then
      local off = tonumber(tzh) * 3600 + tonumber(tzm) * 60
      if sign == "+" then ts = ts - off else ts = ts + off end
    end
  end
  return ts
end

local function truncate_utf8(s, max_bytes)
  if #s <= max_bytes then return s end
  local i = max_bytes
  while i > 0 do
    local b = s:byte(i)
    -- UTF-8 continuation bytes are 10xxxxxx (0x80..0xBF)
    if b < 0x80 or b >= 0xC0 then
      -- If this starts a multi-byte char that would overflow, step back 1
      local len = 1
      if b >= 0xF0 then len = 4
      elseif b >= 0xE0 then len = 3
      elseif b >= 0xC0 then len = 2 end
      if i + len - 1 <= max_bytes then
        return s:sub(1, i + len - 1)
      else
        return s:sub(1, i - 1)
      end
    end
    i = i - 1
  end
  return ""
end

-- Only claim a label while it exactly matches our last successful write.
local function load_state()
  local f = io.open(STATE_FILE, "r")
  if not f then return end
  local ok, data = pcall(rex.json.decode, f:read("*a"))
  f:close()
  if ok and type(data) == "table" then managed = data end
end

local function save_state()
  local tmp = STATE_FILE .. ".tmp"
  local f = assert(io.open(tmp, "w"))
  assert(f:write(rex.json.encode(managed)))
  assert(f:close())
  assert(os.rename(tmp, STATE_FILE))
end

local function remember(id, entry)
  if managed[id] == entry then return end
  managed[id] = entry
  save_state()
end

local function leading_badge(s)
  if type(s) ~= "string" then return nil end
  for _, badge in pairs(BADGES) do
    local prefix = badge .. " "
    if #s > #prefix and s:sub(1, #prefix) == prefix then
      return prefix
    end
  end
  return nil
end

local function strip_leading_badges(s)
  if type(s) ~= "string" then return s end
  while true do
    local prefix = leading_badge(s)
    if not prefix then return s end
    s = s:sub(#prefix + 1)
  end
end

local function trailing_badge(s)
  if type(s) ~= "string" then return nil end
  for _, badge in pairs(BADGES) do
    local suffix = " " .. badge
    if #s > #suffix and s:sub(-#suffix) == suffix then
      return suffix
    end
  end
  return nil
end

local function original_label(id, label)
  local saved = managed[id]
  if saved and saved.label == label then return saved.original end
  if saved then
    if leading_badge(saved.label) and not leading_badge(saved.original)
        and leading_badge(label) then
      local stripped = strip_leading_badges(label)
      remember(id, {
        label = label,
        original = stripped,
        primary = saved.primary,
        summary = saved.summary,
      })
      return stripped
    end
    local suffix = trailing_badge(saved.label)
    if suffix and not trailing_badge(saved.original)
        and #label > #suffix and label:sub(-#suffix) == suffix then
      local stripped = label:sub(1, #label - #suffix)
      remember(id, {
        label = label,
        original = stripped,
        primary = saved.primary,
        summary = saved.summary,
      })
      return stripped
    end
    remember(id, nil)
  end
  return label
end

local function request_seen()
  if not SHARED_SEEN then return end
  -- All workers signal the same mailbox. The supervisor consumes it before export.
  local f = io.open(CACHE .. "seen.request", "w")
  if f then f:close() end
end

local function read_rex_prefs()
  local text
  if SHARED_SEEN then
    local f = io.open(CACHE .. "seen.tsv", "r")
    if f then text = f:read("*a") f:close() end
  else
    -- Standalone `rex do` and v1 supervisors have no shared poller.
    local r = rex.exec({ READ_SEEN_BIN }, { timeout = 3 })
    if r and r.code == 0 then text = r.stdout end
  end
  local focused = nil
  local receipts = {}
  for line in (text or ""):gmatch("[^\r\n]+") do
    local kind, a, b = line:match("^([^\t]+)\t([^\t]+)\t?(.*)$")
    if kind == "FOCUSED" then
      focused = a
    elseif kind == "RECEIPT" and a and b then
      local ts = tonumber(b)
      if ts then receipts[a] = ts end
    end
  end
  return focused, receipts
end

local function merge_receipts(receipts)
  local changed_blocks = {}
  for bid, ts in pairs(receipts) do
    if not seen_ts[bid] or ts > seen_ts[bid] then
      seen_ts[bid] = ts
      changed_blocks[bid] = true
    end
  end
  return changed_blocks
end

local function is_done_seen(bid, rec_ts)
  local s = seen_ts[bid]
  if not s then return false end
  -- Allow 1.0s slack for plist ms rounding vs RFC3339 ns timestamps
  return s >= (rec_ts - 1.0)
end

local function normalize_records(raw_records)
  local out = {}
  for _, rec in ipairs(raw_records or {}) do
    if type(rec) == "table" and rec.state then
      table.insert(out, {
        state = rec.state,
        app = rec.effective_app or rec.app or "",
        owner = rec.owner,
        ts = parse_iso_ts(rec.updated_at),
      })
    end
  end
  return out
end

local function fetch_block_status(sid, bid)
  local res = rex.call("block.method", {
    session_id = sid,
    block_id = bid,
    method = "program_status",
    args = {},
  })
  return normalize_records(res and res.records)
end

-- Only opt-in installations look up markers. The Lua process runs on the Mac,
-- so use the pane's server for this bounded lookup, including on remote hosts.
local helper = io.open(HOME .. '/.local/share/rex-smart-titles/rex-title.py', 'r')
local smart_enabled = helper ~= nil
if helper then helper:close() end
local title_timers = {}
local schedule_session_sync

local function safe_name(text, limit)
  if not text or #text > math.min(96, limit * 4) or text:find('[%c/\\~@=:]') or text:find('^%s')
      or text:find('%s$') or text:find('%d%d%d%d%d%d%d') then return false end
  for _, badge in pairs(BADGES) do if text:find(badge, 1, true) then return false end end
  local _, count = text:gsub('[^\128-\191]', '')
  return count >= 2 and count <= limit
end

local function smart_title(sid, bid)
  local id = bid:match('^block:([%x%-]+)$')
  if not smart_enabled or not id or #id > 40 then return end
  for _, rec in ipairs(block_records[bid]) do
    if rec.owner and rec.owner.pid and (rec.app == 'codex' or rec.app == 'claude-code' or rec.app == 'claude' or rec.app == 'antigravity') then
      local result = rex.call('block.method', {
        session_id=sid, block_id=bid, method='list_dir',
        args={path='~/.cache/rex-tools/titles-v1/' .. id, files=true, prefix='v1~', limit=2},
      })
      if not result then
        -- A transient server failure must not undo a valid summary.
        local old = managed[bid] and managed[bid].summary
        if old and old.pid == rec.owner.pid and old.owner == rec.owner.name then
          return managed[bid].label, old
        end
        return
      end
      local entries = result.entries
      if not entries or result.truncated or #entries ~= 1 then return end
      local entry = entries[1]
      if not entry.file or entry.symlink or type(entry.name) ~= 'string' then return end
      local key, pid, app, owner, ts, topic, title = entry.name:match(
        '^v1~(%x+)~(%d+)~([%a%-]+)~([^~]+)~(%d+)~([^~]+)~([^~]+)$')
      if not key or #key ~= 16 or tonumber(pid) ~= rec.owner.pid or app ~= rec.app
          or owner ~= rec.owner.name or math.abs(os.time() - tonumber(ts)) > 86400
          or not safe_name(topic, 12) or not safe_name(title, 32) then return end
      return title, {key=key, pid=rec.owner.pid, owner=owner, topic=topic, at=os.time()}
    end
  end
end

local function cancel_title(bid)
  if title_timers[bid] then title_timers[bid]:cancel() title_timers[bid] = nil end
end

-- Coalesce rapid goal changes. Re-read both the live label and the newest
-- marker when due, even if the pane moved to another tab in the meantime.
local function pane_summary(sid, bid, label)
  local title, summary = smart_title(sid, bid)
  local old = managed[bid] and managed[bid].summary
  if summary and old and old.key == summary.key and old.pid == summary.pid and old.owner == summary.owner then
    local wait = old.at + 300 - os.time()
    if title == label and old.topic == summary.topic then
      cancel_title(bid)
      return label, old
    elseif wait > 0 and wait <= 300 then
      if not title_timers[bid] then
        title_timers[bid] = rex.after(wait, function()
          title_timers[bid] = nil
          local loc = block_to_win[bid]
          if loc then
            local changed = schedule_session_sync(loc.session_id)
            changed[bid] = changed[bid] or 'title'
          end
        end)
      end
      return label, old
    end
  end
  cancel_title(bid)
  return title, summary
end

-- Read once per status transition. Shell titles can contain command lines.
local function task_title(sid, bid)
  local result
  for _, rec in ipairs(block_records[bid] or {}) do
    if rec.owner and rec.owner.pid and (rec.app == "codex" or rec.app == "claude-code" or rec.app == "claude") then
      result = result or rex.call("block.method", {
        session_id = sid, block_id = bid, method = "title", args = {},
      })
      if result and result.owner and result.owner.pid == rec.owner.pid
          and result.owner.name == rec.owner.name then
        local title = trim(result.title)
        if rec.app == "codex" then
          -- Braille spinner and trailing workspace name.
          title = title:gsub("^\226[\160-\163][\128-\191]%s*", ""):gsub(" | [^|]+$", "")
        else
          title = title:gsub("^✳%s*", ""):gsub("^✻%s*", ""):gsub("^✶%s*", "")
        end
        title = trim(truncate_utf8(title, 96))
        if title ~= "" and not title:find("%c") and not APP_DISPLAY_NAMES[title:lower()]
            and title ~= "Claude Code" then return title end
      end
    end
  end
end

local function update_pane(sid, blk, refresh)
  local bid, label = blk.block_id, blk.label
  local original = original_label(bid, label)
  -- A deliberate rename back to "shell" also counts as a manual edit.
  if label == "shell" and block_records[bid].label and block_records[bid].label ~= label then
    remember(bid, {label = label, original = label, manual = true})
  end
  if managed[bid] and managed[bid].manual then return label end
  if original == "Block " .. bid:sub(-8) then original = "" end
  if original ~= "" and original ~= "shell" then return label end
  if refresh or block_records[bid].label ~= label then
    local title, summary = pane_summary(sid, bid, label)
    local old = managed[bid] and managed[bid].summary
    title = title or task_title(sid, bid)
    -- Keep the last completed task until another program takes over.
    local reset = not title and old and #block_records[bid] > 0
    if reset then title = original end
    if title and (title ~= label or old ~= summary) then
      local result = title == label or rex.call("session.set_block_label", {
        session_id = sid, block_id = bid, label = title,
      })
      if result then
        if reset then
          blk.label = original
          remember(bid, nil)
          return nil
        end
        remember(bid, {label = title, original = original, summary = summary})
        return title
      end
    end
  end
  return managed[bid] and label or nil
end

local function summarize_tab(tasks, primary)
  local topics, used, smart = {}, {}, false
  for _, task in ipairs(tasks) do
    local topic = task.topic or trim(truncate_utf8(task.name, 32))
    smart = smart or task.topic ~= nil
    if not used[topic:lower()] then
      used[topic:lower()] = true
      table.insert(topics, topic)
    end
  end
  if not smart then return primary end
  if #tasks == 1 then return tasks[1].name end
  local base = table.concat(topics, ' · ', 1, math.min(2, #topics))
  return #topics > 2 and (base .. ' +' .. (#topics - 2)) or base
end

local function derive_unnamed_base(sid, win)
  -- Prefer a clean app name from the window's active status record
  for _, bid in ipairs(win.block_ids) do
    for _, rec in ipairs(block_records[bid] or {}) do
      if rec.app and rec.app ~= "" then
        local nice = APP_DISPLAY_NAMES[rec.app:lower()] or rec.app
        return nice
      end
    end
  end
  -- Fallback to terminal title or foreground process
  local bid = win.block_ids[1]
  if bid then
    local proc = rex.call("block.method", {
      session_id = sid,
      block_id = bid,
      method = "process",
      args = {},
    })
    if proc and proc.foreground and proc.foreground.name then
      local n = proc.foreground.name
      return APP_DISPLAY_NAMES[n:lower()] or n
    end
  end
  return "Terminal"
end

local function compute_window_state(win)
  local best_state = nil
  local best_prio = 0
  for _, bid in ipairs(win.block_ids) do
    for _, rec in ipairs(block_records[bid] or {}) do
      local st = rec.state
      if st == "done" then
        if not is_done_seen(bid, rec.ts) and (not pending_done_timers[bid]) then
          if PRIORITY.done > best_prio then
            best_prio = PRIORITY.done
            best_state = "done"
          end
        end
      elseif PRIORITY[st] and PRIORITY[st] > best_prio then
        best_prio = PRIORITY[st]
        best_state = st
      end
    end
  end
  return best_state
end

local function apply_window_badge(sid, wid, fresh)
  local s = sessions[sid]
  if not s then return end
  local win = s.windows[wid]
  if not win then return end

  local state = compute_window_state(win)
  local emoji = state and BADGES[state] or nil

  local base = win.base_label or win.task or (emoji and derive_unnamed_base(sid, win)) or ""
  local clean_base = emoji and strip_leading_badges(base) or base
  -- Never truncate a user label to make room for a badge.
  local target = emoji and #clean_base <= 123 and (emoji .. " " .. clean_base) or clean_base
  local expected = target == "" and ("Window " .. wid:sub(-8)) or target
  local original = win.base_label and (emoji and strip_leading_badges(win.base_label) or win.base_label) or ""
  if win.current_label == expected then
    if emoji and clean_base ~= base and target ~= original then
      remember(wid, {
        label = target, original = original, primary = win.primary,
      })
    end
    return
  end

  -- Read receipts and delayed done timers can race a manual tab rename.
  if not fresh then
    local view = rex.call("session.view", {session_id = sid})
    if not view then return end
    for _, w in ipairs(view.windows or {}) do
      if w.window_id == wid and w.label ~= win.current_label then return end
    end
  end

  local result = rex.call("session.set_window_label", {
    session_id = sid, window_id = wid, label = target,
  })
  if result then
    win.current_label = expected
    remember(wid, target ~= original and {
      label = target, original = original, primary = win.primary,
    } or nil)
    schedule_inventory_write()
  end
end

local function mark_window_done_seen(sid, wid)
  local s = sessions[sid]
  if not s then return false end
  local win = s.windows[wid]
  if not win then return false end
  local changed = false
  for _, bid in ipairs(win.block_ids) do
    if pending_done_timers[bid] then
      pending_done_timers[bid]:cancel()
      pending_done_timers[bid] = nil
    end
    for _, rec in ipairs(block_records[bid] or {}) do
      if rec.state == "done" and not is_done_seen(bid, rec.ts) then
        seen_ts[bid] = math.max(seen_ts[bid] or 0, rec.ts + 1.0)
        changed = true
      end
    end
  end
  if changed then
    apply_window_badge(sid, wid)
  end
  return changed
end

local function has_unread_done()
  for _, s in pairs(sessions) do
    for _, win in pairs(s.windows) do
      for _, bid in ipairs(win.block_ids) do
        for _, rec in ipairs(block_records[bid] or {}) do
          if rec.state == "done" and not is_done_seen(bid, rec.ts) then
            return true
          end
        end
      end
    end
  end
  return false
end

-- After an idle period the disk snapshot can be arbitrarily old. The first
-- poll establishes a baseline, so a stale focus alone cannot dismiss new work.
local poll_focus
local function refresh_receipts()
  local focused, receipts = read_rex_prefs()
  local changed_blocks = merge_receipts(receipts)

  -- Refresh any window whose block got a new receipt
  local touched_wins = {}
  for bid in pairs(changed_blocks) do
    local loc = block_to_win[bid]
    if loc then
      touched_wins[loc.session_id .. "|" .. loc.window_id] = loc
    end
  end
  for _, loc in pairs(touched_wins) do
    apply_window_badge(loc.session_id, loc.window_id)
  end

  -- Detect cross-session focus switch (e.g. clicking into a 1-tab session)
  if focused then
    local previous = poll_focus
    if not SHARED_SEEN then previous = last_focused_session end
    last_focused_session, poll_focus = focused, focused
    local s = sessions[focused]
    if previous and previous ~= focused and s and s.active_window_id then
      mark_window_done_seen(focused, s.active_window_id)
    end
  end
end

local function schedule_seen_poll()
  if poll_timer then return end
  if not has_unread_done() then poll_focus = nil return end
  request_seen()
  poll_timer = rex.after(0.7, function()
    poll_timer = nil
    if not has_unread_done() then poll_focus = nil return end
    refresh_receipts()
    schedule_seen_poll()
  end)
end

local function delay_active_done(sid, wid, bid)
  if last_focused_session ~= sid then return end
  for _, rec in ipairs(block_records[bid] or {}) do
    if rec.state == "done" and not is_done_seen(bid, rec.ts) then
      -- Give Rex time to write its receipt before showing a completion badge.
      pending_done_timers[bid] = rex.after(0.45, function()
        pending_done_timers[bid] = nil
        refresh_receipts()
        apply_window_badge(sid, wid)
      end)
      return
    end
  end
end

-- ---------------------------------------------------------------------------
-- Session / Window Sync
-- ---------------------------------------------------------------------------

local function sync_session(sid, fetch_statuses, changed)
  local view = rex.call("session.view", { session_id = sid })
  if not view then
    local attached = rex.call("session.attach", { session_id = sid })
    if not attached or not attached.view then return end
    view = attached.view
  end

  local prev_wins = sessions[sid] and sessions[sid].windows or {}
  local windows = {}
  local window_order = {}
  for bid, loc in pairs(block_to_win) do
    if loc.session_id == sid then block_to_win[bid] = nil end
  end

  for _, w in ipairs(view.windows or {}) do
    local wid, raw = w.window_id, w.label or ""
    table.insert(window_order, wid)
    if pending_forget_wins[wid] then
      pending_forget_wins[wid]:cancel()
      pending_forget_wins[wid] = nil
    end
    local base = original_label(wid, raw)
    local prev = prev_wins[wid] or managed[wid]
    local win = {current_label = raw, block_ids = {}, blocks = {}}
    local tasks = {}
    windows[wid] = win
    if not is_default_window_label(wid, raw) and base ~= "" then win.base_label = base end

    for _, layer in ipairs(w.layers or {}) do
      for _, blk in ipairs(layer.blocks or {}) do
        local bid = blk.block_id
        if pending_forget_blocks[bid] then
          pending_forget_blocks[bid]:cancel()
          pending_forget_blocks[bid] = nil
        end
        table.insert(win.block_ids, bid)
        block_to_win[bid] = {session_id = sid, window_id = wid}
        local update = changed and changed[bid]
        local refresh = fetch_statuses or not block_records[bid] or update
        if refresh then
          local records = type(update) == 'table' and update or fetch_block_status(sid, bid)
          records.label = block_records[bid] and block_records[bid].label
          block_records[bid] = records
          if update and update ~= 'title' and wid == view.active_window_id then delay_active_done(sid, wid, bid) end
        end
        if layer.kind == "tiled" and blk.creator_name == "com.superlogical.terminal" then
          local name = update_pane(sid, blk, refresh)
          block_records[bid].label = name or blk.label
          if name and (not win.primary or (prev and prev.primary == bid)) then
            win.primary, win.task = bid, name
          end
          local entry = managed[bid]
          if name and entry and not entry.manual and (entry.summary or #block_records[bid] > 0) then
            table.insert(tasks, {name=name, topic=entry.summary and entry.summary.topic})
          end
        end
        table.insert(win.blocks, {
          id = bid,
          label = block_records[bid].label or blk.label or "",
          kind = layer.kind or "tiled",
        })
      end
    end
    win.task = summarize_tab(tasks, win.task)
  end

  sessions[sid] = {
    label = view.label or "",
    active_window_id = view.active_window_id,
    windows = windows,
    window_order = window_order,
  }
  track_session(sid)
  for wid in pairs(windows) do apply_window_badge(sid, wid, true) end
  schedule_inventory_write()
  return true
end

local function clean_all_labels()
  local sl = rex.call("session.list", {})
  if not sl or not sl.sessions then return end
  for _, s in ipairs(sl.sessions) do
    local sid = s.session_id
    local view = rex.call("session.view", { session_id = sid })
    if not view then
      local attached = rex.call("session.attach", { session_id = sid })
      view = attached and attached.view or nil
    end
    if view then
      for _, w in ipairs(view.windows or {}) do
        local saved = managed[w.window_id]
        if saved and saved.label == w.label then
          rex.call("session.set_window_label", {
            session_id = sid, window_id = w.window_id, label = saved.original,
          })
        end
        for _, layer in ipairs(w.layers or {}) do
          for _, blk in ipairs(layer.blocks or {}) do
            saved = managed[blk.block_id]
            if saved and not saved.manual and saved.label == blk.label then
              rex.call("session.set_block_label", {
                session_id = sid, block_id = blk.block_id, label = saved.original,
              })
            end
          end
        end
      end
    end
  end
  os.remove(STATE_FILE)
end

-- ---------------------------------------------------------------------------
-- Clean Mode Entry
-- ---------------------------------------------------------------------------

load_state()
if rex.args and (rex.args.clean == true or rex.args.clean == "true") then
  clean_all_labels()
  print("status-badges: restored managed tab and pane labels.")
  return
end

-- ---------------------------------------------------------------------------
-- Event Handlers
-- ---------------------------------------------------------------------------

-- One writer per host. Capture transitions in event order, then publish one
-- bounded history snapshot per burst, even if the session closes before sync.
local history_file = CACHE .. 'events-' .. HOST_SLUG .. '.json'
local history, history_timer
local function record_activity(bid, state)
  if not PRIORITY[state] then return end
  if not history then
    history = {}
    local input = io.open(history_file, 'r')
    if input then
      local ok, saved = pcall(rex.json.decode, input:read('*a'))
      input:close()
      if ok and type(saved) == 'table' then history = saved end
    end
  end
  for i = #history, 1, -1 do
    if history[i].bid == bid then
      if history[i].state == state then return end
      break
    end
  end
  local now = os.time()
  while #history >= 256 or (#history > 0 and history[1].ts < now - 86400) do table.remove(history, 1) end
  table.insert(history, {bid=bid, state=state, ts=now})
  if history_timer then return end
  history_timer = rex.after(0.15, function()
    history_timer = nil
    local out = io.open(history_file .. '.tmp', 'w')
    if not out then return end
    local written = out:write(rex.json.encode(history))
    if out:close() and written then os.rename(history_file .. '.tmp', history_file) end
  end)
end

local function flush_session(sid)
  local batch = pending_sync[sid]
  pending_sync[sid] = nil
  -- Always read labels at flush time, after any intervening manual rename.
  sync_session(sid, false, batch.changed)
  schedule_seen_poll()
end

schedule_session_sync = function(sid)
  if not pending_sync[sid] then
    -- A fixed window bounds latency even during a continuous stream of events.
    pending_sync[sid] = {changed = {}, timer = rex.after(0.15, function() flush_session(sid) end)}
  end
  return pending_sync[sid].changed
end

local function status_changed(ctx, ev)
  local sid, bid = ctx.session_id, ctx.block_id
  if not sid or not bid then return end
  if pending_done_timers[bid] then
    pending_done_timers[bid]:cancel()
    pending_done_timers[bid] = nil
  end
  local changed = schedule_session_sync(sid)
  changed[bid] = true
  if rex.args and rex.args.history then
    local rec = ev and (ev.record or ev.status or (ev.records and ev.records[1]) or ev)
    local state = type(rec) == 'table' and rec.state
    if not state then
      -- Older Rex versions only signal a change. Snapshot it before the next
      -- event and reuse the final result instead of fetching it again at flush.
      changed[bid] = fetch_block_status(sid, bid)
      state = changed[bid][1] and changed[bid][1].state
    end
    pcall(record_activity, bid, state)
  end
end

rex.on("terminal.program_status_changed", status_changed)
rex.on("terminal.program_status_removed", function(ctx) status_changed(ctx) end)

rex.on("active_window_changed", function(ctx, ev)
  local sid = ctx.session_id
  local wid = ev.window_id
  if not sid or not wid then return end
  last_focused_session = sid
  if pending_sync[sid] then
    -- A click can arrive between a completion and the scheduled label update.
    pending_sync[sid].timer:cancel()
    flush_session(sid)
  end
  local s = sessions[sid]
  if not s then
    sync_session(sid, true)
    s = sessions[sid]
  end
  if s then
    s.active_window_id = wid
    mark_window_done_seen(sid, wid)
  end
end)

rex.on("window_created", function(ctx, ev)
  if ctx.session_id then schedule_session_sync(ctx.session_id) end
end)

local function schedule_forget_window(wid)
  if not wid or not managed[wid] then return end
  if pending_forget_wins[wid] then pending_forget_wins[wid]:cancel() end
  pending_forget_wins[wid] = rex.after(0.5, function()
    pending_forget_wins[wid] = nil
    for _, s in pairs(sessions) do
      if s.windows and s.windows[wid] then return end
    end
    if managed[wid] then remember(wid, nil) end
  end)
end

local function schedule_forget_block(bid)
  if not bid or not managed[bid] then return end
  if pending_forget_blocks[bid] then pending_forget_blocks[bid]:cancel() end
  pending_forget_blocks[bid] = rex.after(0.5, function()
    pending_forget_blocks[bid] = nil
    if block_to_win[bid] then return end
    if managed[bid] then remember(bid, nil) end
  end)
end

rex.on("window_closed", function(ctx, ev)
  if ev.window_id then schedule_forget_window(ev.window_id) end
  if ctx.session_id then schedule_session_sync(ctx.session_id) end
end)

rex.on("block_created", function(ctx, ev)
  if ctx.session_id then schedule_session_sync(ctx.session_id) end
end)

rex.on("block_closed", function(ctx, ev)
  if ev.block_id then
    local bid = ev.block_id
    if not block_to_win[bid] or block_to_win[bid].session_id == ctx.session_id then
      cancel_title(bid)
      if pending_done_timers[bid] then
        pending_done_timers[bid]:cancel()
        pending_done_timers[bid] = nil
      end
      block_records[bid] = nil
      block_to_win[bid] = nil
    end
    schedule_forget_block(bid)
  end
  if ctx.session_id then schedule_session_sync(ctx.session_id) end
end)

rex.on("session_view_changed", function(ctx, ev)
  if ctx.session_id then schedule_session_sync(ctx.session_id) end
end)

rex.on("session_created", function(ctx, ev)
  local sid = ev.session and ev.session.session_id or ctx.session_id
  if sid then schedule_session_sync(sid) end
end)

rex.on("session_destroyed", function(ctx, ev)
  local sid = ev.session_id or ctx.session_id
  if sid then
    if pending_sync[sid] then pending_sync[sid].timer:cancel() pending_sync[sid] = nil end
    local old_wins = sessions[sid] and sessions[sid].windows or {}
    sessions[sid] = nil
    untrack_session(sid)
    schedule_inventory_write()
    for wid in pairs(old_wins) do schedule_forget_window(wid) end
    for bid, loc in pairs(block_to_win) do
      if loc.session_id == sid then
        cancel_title(bid)
        block_to_win[bid], block_records[bid] = nil, nil
        schedule_forget_block(bid)
      end
    end
  end
end)

-- Initial bootstrap after `rex do --all` finishes attaching to all sessions
rex.after(0.2, function()
  local focused, receipts = read_rex_prefs()
  last_focused_session = focused
  merge_receipts(receipts)

  local sl = rex.call("session.list", {})
  if sl and sl.sessions then
    for _, s in ipairs(sl.sessions) do
      sync_session(s.session_id, true)
    end
  end
  if has_unread_done() then
    schedule_seen_poll()
  end
end)
