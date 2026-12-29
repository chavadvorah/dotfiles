-- Reloads PATH from the system and user settings when cmd starts. Explorer
-- drops the whole user PATH once both together pass about 4095 characters,
-- and cmd inherits that. Same order as Update-Path in the PowerShell profile:
-- folders only this session has, then system, then user.

local REG = '"' .. (os.getenv("SystemRoot") or "C:\\Windows") .. '\\System32\\reg.exe"'
local SYSTEM = [[HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Environment]]
local USER = [[HKCU\Environment]]

local function saved_path(key)
    local pipe = io.popen('"' .. REG .. ' query "' .. key .. '" /v Path 2>nul"')
    if not pipe then return end
    local text = pipe:read("*a")
    pipe:close()
    local value = text:match("REG_[%w_]*SZ%s+([^\r\n]+)")
    return value and os.expandenv(value)
end

local function entries(value)
    local list = {}
    for folder in (value or ""):gmatch("[^;]+") do
        table.insert(list, folder)
    end
    return list
end

local system, user = saved_path(SYSTEM), saved_path(USER)
if system and user then  -- (a failed read leaves PATH alone)
    local saved, known = entries(system .. ";" .. user), {}
    for _, folder in ipairs(saved) do known[folder:lower()] = true end

    local result, seen = {}, {}
    local function add(folder)
        local key = folder:lower()
        if not seen[key] then
            seen[key] = true
            table.insert(result, folder)
        end
    end
    for _, folder in ipairs(entries(os.getenv("PATH"))) do
        if not known[folder:lower()] then add(folder) end
    end
    for _, folder in ipairs(saved) do add(folder) end
    os.setenv("PATH", table.concat(result, ";"))
end
