-- Couchly's part of the WezTerm setup. Load it from ~/.config/wezterm/wezterm.lua (or
-- ~/.wezterm.lua), anywhere above `return config`:
--
--   dofile("/path/to/couchly/mac/couchly.lua")
--
-- It gives each project's window its own background color, and lets `couchly open` bring
-- one exact window to the front.
local wezterm = require("wezterm")

-- Couchly.app picks the colors and writes them here, folder -> "#rrggbb" (worktrees included).
local tints_file = wezterm.home_dir .. "/Library/Application Support/Couchly/window-colors.json"
wezterm.add_to_config_reload_watch_list(tints_file)
local tints = {}
local f = io.open(tints_file)
if f then
  local ok, parsed = pcall(wezterm.json_parse, f:read("a"))
  f:close()
  if ok and type(parsed) == "table" then
    tints = parsed
  end
end

-- The color of the project the pane is in: the deepest listed folder that is the pane's
-- folder or one above it. nil outside any project.
local function tint_for(pane)
  local cwd = pane:get_current_working_dir()
  local dir = cwd and cwd.file_path
  if not dir then
    return nil
  end
  local best, best_len = nil, 0
  for path, color in pairs(tints) do
    if #path > best_len and (dir == path or dir:sub(1, #path + 1) == path .. "/") then
      best, best_len = color, #path
    end
  end
  return best
end

-- update-status fires for every window, new ones included. Setting an override reloads that
-- window's config, so skip it once the tint is in place.
wezterm.on("update-status", function(window, pane)
  local tint = tint_for(pane)
  local overrides = window:get_config_overrides() or {}
  if (overrides.colors and overrides.colors.background) == tint then
    return
  end
  overrides.colors = tint and { background = tint } or nil
  window:set_config_overrides(overrides)
end)

-- `couchly open` sets this variable on a pane to ask for its window. Only WezTerm itself can
-- raise one exact window.
wezterm.on("user-var-changed", function(window, pane, name, _)
  if name == "couchly_focus" then
    pane:activate()
    window:focus()
  end
end)
