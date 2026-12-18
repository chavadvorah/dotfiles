local M = {}

--- Returns a greeting for name.
---@param name string
---@return string
function M.greet(name)
    return "Hello, " .. name .. "!"
end

return M
