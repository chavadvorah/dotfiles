-- ===========================================================================
-- -- init.lua  —  %LOCALAPPDATA%\nvim\init.lua
-- ===========================================================================

-- ─── Named Variables ────────────────────────────────────────────────────────
local sidebar_width_on  = 113 -- empirically determined (nu + rnu + signcolumn=yes)
local sidebar_width_off = 119 -- empirically determined (nonu + nornu + signcolumn=no)

-- ─── Bootstrap lazy.nvim ────────────────────────────────────────────────────
local lazypath          = vim.fn.stdpath("data") .. "/lazy/lazy.nvim"
if not vim.loop.fs_stat(lazypath) then
    vim.fn.system({
        "git", "clone", "--filter=blob:none",
        "https://github.com/folke/lazy.nvim.git",
        "--branch=stable", lazypath,
    })
end
vim.opt.rtp:prepend(lazypath)

-- Leader must be set before plugins load
vim.g.mapleader = " "

-- ─── Plugins ────────────────────────────────────────────────────────────────
require("lazy").setup({

    -- ── Appearance ────────────────────────────────────────────────────────

    -- Enables hexcode color previews in all buffers, like #00aaee
    {
        "catgoose/nvim-colorizer.lua",
        config = function()
            require("colorizer").setup({ "*" }, {
                RGB      = false,
                RRGGBB   = true,
                RRGGBBAA = true,
            })
        end,
    },

    -- Enables the catppuccin colorscheme
    {
        "catppuccin/nvim",
        name = "catppuccin",
        priority = 1000,
        config = function()
            vim.cmd.colorscheme("catppuccin-macchiato")
        end,
    },

    -- Draws the statusline: mode, table mode, git branch, file, LSP counts
    {
        "nvim-lualine/lualine.nvim",
        dependencies = { "ryanoasis/vim-devicons", "catppuccin" },
        config = function()
            -- Only the mode is a bright block, in magentas and blues; the rest is one slate bar
            local c = require("catppuccin.palettes").get_palette("macchiato")
            local function mode_colors(accent)
                local dim, text = { fg = c.subtext0, bg = c.surface0 }, { fg = c.text, bg = c.surface0 }
                return {
                    a = { fg = c.mantle, bg = accent, gui = "bold" },
                    b = dim, c = text, x = dim, y = dim, z = text,
                }
            end
            local unfocused = { fg = c.overlay1, bg = c.mantle }

            require("lualine").setup({
                options = {
                    theme = {
                        normal   = mode_colors(c.mauve),
                        insert   = mode_colors(c.pink),
                        visual   = mode_colors(c.blue),
                        replace  = mode_colors(c.red),
                        command  = mode_colors(c.sapphire),
                        terminal = mode_colors(c.pink),
                        inactive = { a = unfocused, b = unfocused, c = unfocused },
                    },
                    section_separators   = "",
                    component_separators = "",
                },
                sections = {
                    lualine_a = {
                        "mode",
                        {
                            function() return "TABLE MODE" end,
                            cond  = function() return vim.fn["tablemode#IsActive"]() == 1 end,
                            color = { fg = c.pink, bg = c.surface1, gui = "bold" },
                        },
                    },
                    lualine_b = { "branch" },
                    lualine_c = { { "filename", path = 1 } }, -- path relative to the working directory
                    lualine_x = { "diagnostics", "filetype" },
                    lualine_y = { "progress" },
                    lualine_z = { "location" },
                },
                inactive_sections = {
                    lualine_c = { { "filename", path = 1 } },
                    lualine_x = { "location" },
                },
                extensions = { "nerdtree" },
            })
        end,
    },

    -- Enables the vifm file browser inside nvim
    { "vifm/vifm.vim" },

    -- Provides a file tree sidebar (<leader>e), with file-type icons
    {
        "preservim/nerdtree",
        dependencies = { "ryanoasis/vim-devicons" },
        init = function()
            -- Enter opens files like 'tab drop': in their tab if open, else a new one
            vim.g.NERDTreeCustomOpenArgs = { file = { reuse = "all", where = "t", keepopen = 1 }, dir = vim.empty_dict() }
        end,
    },

    -- Renders markdown inside the editable file; files open plain, :Preview toggles it.
    -- The cursor line shows raw markdown
    {
        "MeanderingProgrammer/render-markdown.nvim",
        ft   = { "markdown" },
        opts = {
            enabled      = false, -- off until :Preview
            render_modes = true,  -- in every mode, insert included
        },
    },

    -- Aligns table columns while typing | (<leader>tm toggles it, off at start);
    -- while on, <leader>tr realigns the table; :TableModeRealign works any time
    { "dhruvasagar/vim-table-mode" },

    -- ── LaTeX ─────────────────────────────────────────────────────────────
    -- Provides compiling (latexmk), PDF preview (:Preview), motions, completion.
    -- Loads itself by filetype; lazy-loading it breaks PDF-to-source jumps
    {
        "lervag/vimtex",
        lazy = false,
        init = function()
            vim.g.tex_flavor = "latex" -- .tex files are LaTeX, not plain TeX
            if vim.fn.has("win32") == 0 then
                vim.g.vimtex_view_method = "zathura"
                return
            end
            -- A separate settings folder, so SumatraPDF looks normal elsewhere
            local dir = vim.fn.stdpath("data") .. "/sumatra-preview"
            local settings = dir .. "/SumatraPDF-settings.txt"
            if vim.fn.filereadable(settings) == 0 then
                vim.fn.mkdir(dir, "p")
                vim.fn.writefile({
                    "ShowToolbar = false",
                    "ShowMenubar = false",
                    "ShowToc = false",
                    "UseTabs = false",
                    "RestoreSession = false",
                    "CheckForUpdates = false",
                    "DefaultZoom = fit width",
                    "ReloadModifiedDocuments = true",
                    "EnableTeXEnhancements = true",
                    -- Double-click in the PDF jumps to the source line
                    [[InverseSearchCmdLine = cmd /c start /min "" nvim --headless -c "VimtexInverseSearch %l '%f'"]],
                }, settings)
            end
            vim.g.vimtex_view_general_viewer  = "SumatraPDF"
            vim.g.vimtex_view_general_options = '-appdata "' .. dir:gsub("/", "\\")
                .. '" -reuse-instance -forward-search @tex @line @pdf'
        end,
    },

    -- ── LSP + Completion ──────────────────────────────────────────────────
    -- Provides LSP support, completion, and autopairs
    -- Install clangd via: winget install LLVM.LLVM
    -- Point clangd at compile_commands.json: cmake -DCMAKE_EXPORT_COMPILE_COMMANDS=ON
    {
        "hrsh7th/nvim-cmp",
        dependencies = {
            "hrsh7th/cmp-nvim-lsp",
            "hrsh7th/cmp-buffer",
            "hrsh7th/cmp-path",
            "windwp/nvim-autopairs", -- loaded here to integrate with cmp confirm
            "neovim/nvim-lspconfig", -- default configs (cmd, filetypes, root) for the servers below
        },
        config = function()
            -- ── nvim-autopairs ────────────────────────────────────────────
            -- Automatically inserts matching pairs for '', "", (), {}, [], <>
            -- and allows typing over a closing token to skip it
            local ap   = require("nvim-autopairs")
            local Rule = require("nvim-autopairs.rule")
            ap.setup({})
            ap.add_rule(Rule("<", ">"))

            -- ── nvim-cmp ─────────────────────────────────────────────────
            -- Completion engine; sources are prioritized in order
            local cmp    = require("cmp")
            local cmp_ap = require("nvim-autopairs.completion.cmp")
            cmp.event:on("confirm_done", cmp_ap.on_confirm_done())

            cmp.setup({
                mapping = cmp.mapping.preset.insert({
                    -- Manual completion trigger
                    ["<C-Space>"] = cmp.mapping.complete(),
                    ["<C-@>"]     = cmp.mapping.complete(), -- <C-Space> in some terminals

                    -- Confirms ONLY an explicitly selected item AND inserts a space
                    ["<Space>"]   = cmp.mapping(function(fallback)
                        if cmp.visible() then
                            cmp.confirm({ select = false })
                        end
                        fallback()
                    end, { "i" }),

                    -- Browses the completion list (falls back to normal Tab/Shift-Tab when closed)
                    ["<Tab>"]     = cmp.mapping(function(fallback)
                        if cmp.visible() then
                            cmp.select_next_item()
                        else
                            fallback()
                        end
                    end, { "i", "s" }),

                    ["<S-Tab>"]   = cmp.mapping(function(fallback)
                        if cmp.visible() then
                            cmp.select_prev_item()
                        else
                            fallback()
                        end
                    end, { "i", "s" }),

                    -- Closes the completion list
                    ["<Esc>"]     = cmp.mapping(function(fallback)
                        if cmp.visible() then
                            cmp.abort()
                        else
                            fallback()
                        end
                    end, { "i" }),
                }),
                sources = cmp.config.sources({
                    { name = "nvim_lsp" },
                    { name = "buffer" },
                    { name = "path" },
                }),
            })

            -- ── LSP servers ──────────────────────────────────────────────
            -- Keymaps for every server live in the 'lsp_keymaps' LspAttach
            -- autocmd (Augroups section), so each server config below only
            -- describes how to start that server.

            -- '*' applies to every server: advertise nvim-cmp's completion support
            vim.lsp.config('*', {
                capabilities = require("cmp_nvim_lsp").default_capabilities(),
            })

            -- clangd: LSP for C/C++; reads compile_commands.json for project context
            vim.lsp.config('clangd', {
                cmd          = { "clangd", "--background-index", "--clang-tidy" },
                filetypes    = { "c", "cpp", "objc", "objcpp", "cuda" },
                root_markers = { "compile_commands.json", "compile_flags.txt", ".git" },
            })
            vim.lsp.enable('clangd')

            -- lua_ls: LSP for Lua; install via: winget install LuaLS.lua-language-server
            vim.lsp.config('lua_ls', {
                cmd          = { 'lua-language-server' },
                filetypes    = { 'lua' },
                root_markers = { '.luarc.json', '.luarc.jsonc', '.git' },
                settings     = {
                    Lua = {
                        runtime = { version = 'LuaJIT' },
                        diagnostics = { globals = { 'vim' } }, -- Stops "Undefined global 'vim'" warnings
                        format = { enable = true },
                    },
                },
            })
            vim.lsp.enable('lua_ls')

            -- Servers for the other workspace languages (`dotfiles new` offers
            -- to install them). Each uses nvim-lspconfig's defaults and is
            -- enabled only when its program is installed: server = program
            local servers = {
                basedpyright  = "basedpyright-langserver", -- Python types
                ruff          = "ruff",                    -- Python lint/format
                ts_ls         = "typescript-language-server",
                html          = "vscode-html-language-server",
                cssls         = "vscode-css-language-server",
                jsonls        = "vscode-json-language-server",
                csharp_ls     = "csharp-ls",
                jdtls         = "jdtls",
                metals        = "metals",
                rust_analyzer = "rust-analyzer",
                gopls         = "gopls",
                hls           = "haskell-language-server-wrapper",
                ocamllsp      = "ocamllsp",
                fortls        = "fortls",
                verible       = "verible-verilog-ls",
                sqls          = "sqls",
                lemminx       = "lemminx",
            }
            for server, program in pairs(servers) do
                if vim.fn.executable(program) == 1 then
                    vim.lsp.enable(server)
                end
            end
        end,
    },

    -- ── Tags ──────────────────────────────────────────────────────────────
    -- Refreshes ctags on file open; loads Gutentags with advanced commands
    { "ludovicchabant/vim-gutentags" },

    -- ── Build ─────────────────────────────────────────────────────────────
    -- Provides access to :Make without blocking the editor
    { "tpope/vim-dispatch" },

    -- Provides :Bdelete, which closes a buffer but keeps the window layout
    -- (:bd is abbreviated to it in the Custom Commands section)
    { "moll/vim-bbye" },

    -- ── XML ───────────────────────────────────────────────────────────────
    -- Enables XML formatting support
    { "chrisbra/vim-xml-runtime" },
    -- Provides % support for HTML/XML/XAML tags; offscreen preview disabled for performance
    {
        "andymass/vim-matchup",
        config = function()
            vim.g.matchup_matchparen_offscreen = { method = "none" }
        end,
    },

    -- ── QOL ───────────────────────────────────────────────────────────────
    -- Provides access to fzf, most useful via :Rg
    { "junegunn/fzf",    build = ":call fzf#install()" },
    { "junegunn/fzf.vim" },

    -- Provides autocomment with gcc
    {
        "numToStr/Comment.nvim",
        config = function() require("Comment").setup() end,
    },

    -- Provides ys<motion><token> and cs<token><token>
    -- i.e. ysiw' will take apple -> 'apple'; cs'> will take 'apple' -> <apple>
    {
        "kylechui/nvim-surround",
        config = function() require("nvim-surround").setup() end,
    },

    -- Maintains a yank ring browsable via <leader>y
    -- p and P are overridden to register each yank into the ring
    {
        "gbprod/yanky.nvim",
        dependencies = { "junegunn/fzf", "junegunn/fzf.vim" },
        config = function()
            require("yanky").setup({ ring = { history_length = 100 } })
            -- Override p/P to feed the yank ring
            vim.keymap.set({ "n", "x" }, "p", "<Plug>(YankyPutAfter)", {})
            vim.keymap.set({ "n", "x" }, "P", "<Plug>(YankyPutBefore)", {})
        end,
    },

    -- nvim-autopairs is declared under nvim-cmp dependencies above;
    -- its setup() is called there to guarantee correct load order

}, {
    checker = { enabled = false }, -- disable automatic update checking
})

-- ─── Functions ──────────────────────────────────────────────────────────────
local function show_sidebars() -- Shows line numbers, relative numbers, signcolumn
    vim.opt.number         = true
    vim.opt.relativenumber = true
    vim.opt.signcolumn     = "yes"
    vim.opt.colorcolumn    = tostring(sidebar_width_on)
end

local function hide_sidebars() -- Hides line numbers, relative numbers, signcolumn
    vim.opt.number         = false
    vim.opt.relativenumber = false
    vim.opt.signcolumn     = "no"
    vim.opt.colorcolumn    = tostring(sidebar_width_off)
end

local function restore_buffer_and_view(buf, view)
    vim.cmd("buffer " .. buf)
    vim.fn.winrestview(view)
end

-- Peeks the destination of a vim jump command, then opens it via 'tab drop'
-- Used for gf and gF (LSP jumps use lsp_tab_drop_list instead)
local function tab_drop_cmd(cmd)
    local old_view = vim.fn.winsaveview()
    local old_buf  = vim.fn.bufnr("%")
    vim.cmd("w")
    local ok = pcall(function()
        vim.cmd("normal! " .. cmd)
        local new_file = vim.fn.expand("%:p")
        local new_pos  = vim.fn.getpos(".")
        vim.cmd("bd")
        restore_buffer_and_view(old_buf, old_view)
        vim.cmd("tab drop " .. vim.fn.fnameescape(new_file))
        vim.fn.setpos(".", new_pos)
    end)
    if not ok then
        print("Cmd " .. cmd .. " failed...")
        restore_buffer_and_view(old_buf, old_view)
    end
end

-- Inserts a blank line below the current line without leaving normal mode
local function insert_line_below()
    local pos = vim.fn.getpos(".")
    vim.cmd("normal! o")
    vim.fn.cursor(pos[2], pos[3])
end

-- Inserts a blank line above the current line without leaving normal mode
local function insert_line_above()
    local pos = vim.fn.getpos(".")
    vim.cmd("normal! O")
    vim.fn.cursor(pos[2] + 1, pos[3])
end

-- Collects open tabs and their buffers, then browses them with fzf
local function select_tab()
    local output  = vim.fn.execute("tabs")
    local entries = {}
    local idx     = 0

    for _, line in ipairs(vim.split(output, "\n")) do
        if line:sub(1, 8) == "Tab page" then
            table.insert(entries, line)
            idx = idx + 1
        elseif idx > 0 then
            entries[idx] = entries[idx] .. " " .. vim.trim(line)
        end
    end

    vim.fn["fzf#run"]({
        source = entries,
        sink   = function(choice)
            local n = choice:match("Tab page (%d+)")
            if n then vim.cmd("tabnext " .. n) end
        end,
    })
end

-- Toggles the file tree; opens it with the current file highlighted
local function toggle_tree()
    if vim.fn.eval("g:NERDTree.IsOpen()") == 1 then
        vim.cmd("NERDTreeClose")
    elseif vim.bo.buftype == "" and vim.fn.filereadable(vim.api.nvim_buf_get_name(0)) == 1 then
        vim.cmd("NERDTreeFind")
    else
        vim.cmd("NERDTree")
    end
end

-- Browses the yanky yank ring with fzf and pastes the selected entry
local function yank_history_picker()
    local history = require("yanky.history").all()
    if vim.tbl_isempty(history) then
        print("Yank ring is empty")
        return
    end

    local entries = {}
    for i, item in ipairs(history) do
        local content = item.regcontents
        if type(content) == "table" then
            content = table.concat(content, "↵")
        end
        table.insert(entries, string.format("%3d  %s", i, content))
    end

    vim.fn["fzf#run"](vim.fn["fzf#wrap"]({
        source  = entries,
        options = { "--prompt", "Yanks> ", "--no-sort" },
        sink    = function(choice)
            local i = tonumber(choice:match("^%s*(%d+)"))
            if i and history[i] then
                local item     = history[i]
                local contents = item.regcontents
                if type(contents) == "table" then
                    contents = table.concat(contents, "\n")
                end
                vim.fn.setreg('"', contents, item.regtype or "v")
                -- Schedule the put so fzf has time to close first
                vim.schedule(function() vim.cmd('normal! ""p') end)
            end
        end,
    }))
end

-- Opens a quickfix-style item (filename/bufnr, lnum, col) via 'tab drop'
local function tab_drop_item(item)
    local file = item.filename or vim.api.nvim_buf_get_name(item.bufnr)
    vim.cmd("tab drop " .. vim.fn.fnameescape(file))
    pcall(vim.api.nvim_win_set_cursor, 0, { item.lnum, math.max((item.col or 1) - 1, 0) })
    vim.cmd("silent! normal! zv")
end

-- on_list callback for LSP jumps and lists (gd, gD, gi, gy, gR, gO) so they
-- follow the same 'tab drop' workflow as gf. Neovim 0.11+ no longer routes
-- these through vim.lsp.handlers, so they must be passed { on_list = ... }.
-- One result opens directly; several are browsed with fzf first.
local function lsp_tab_drop_list(list)
    local items = list.items
    if #items == 1 then
        tab_drop_item(items[1])
        return
    end

    local entries = {}
    for i, item in ipairs(items) do
        local file = item.filename or vim.api.nvim_buf_get_name(item.bufnr)
        entries[i] = string.format("%3d  %s:%d:%d  %s",
            i, vim.fn.fnamemodify(file, ":~:."), item.lnum, item.col or 1, vim.trim(item.text or ""))
    end

    vim.fn["fzf#run"](vim.fn["fzf#wrap"]({
        source  = entries,
        options = { "--prompt", (list.title or "LSP") .. "> ", "--no-sort" },
        sink    = function(choice)
            local i = tonumber(choice:match("^%s*(%d+)"))
            if i and items[i] then
                -- Schedule the jump so fzf has time to close first
                vim.schedule(function() tab_drop_item(items[i]) end)
            end
        end,
    }))
end

-- Removes the title bar of the SumatraPDF window showing pdf (Windows). The
-- resize frame stays: without it Win+arrows can't snap the window.
local function hide_pdf_title_bar(pdf)
    local ffi = require("ffi")
    if not pcall(function() return ffi.C.FindWindowExA end) then
        ffi.cdef([[
            void*    FindWindowExA(void*, void*, const char*, const char*);
            int      GetWindowTextW(void*, uint16_t*, int);
            intptr_t GetWindowLongPtrW(void*, int);
            intptr_t SetWindowLongPtrW(void*, int, intptr_t);
            int      SetWindowPos(void*, void*, int, int, int, int, unsigned int);
        ]])
    end
    local user32     = ffi.load("user32")
    local GWL_STYLE  = -16
    local WS_CAPTION = 0x00C00000
    local SWP_FLAGS  = 0x0037 -- keep size, position, z-order and focus; redraw the frame
    local name       = vim.fs.basename(pdf)
    local title      = ffi.new("uint16_t[512]")

    local function find()
        local win = nil
        repeat
            win = user32.FindWindowExA(nil, win, "SUMATRA_PDF_FRAME", nil)
            if win ~= nil then
                local len  = user32.GetWindowTextW(win, title, 512)
                local text = vim.iconv(ffi.string(title, len * 2), "utf-16le", "utf-8") or ""
                if text:sub(1, #name) == name then return win end
            end
        until win == nil
    end

    -- The window appears a moment after SumatraPDF starts: look for 10 s
    local tries, timer = 0, vim.uv.new_timer()
    timer:start(100, 100, vim.schedule_wrap(function()
        if timer:is_closing() then return end
        tries = tries + 1
        local win = find()
        if win then
            local style = tonumber(user32.GetWindowLongPtrW(win, GWL_STYLE))
            user32.SetWindowLongPtrW(win, GWL_STYLE, bit.band(style, bit.bnot(WS_CAPTION)))
            user32.SetWindowPos(win, nil, 0, 0, 0, 0, SWP_FLAGS)
        end
        if win or tries >= 100 then timer:close() end
    end))
end

-- Opens the current file in the system's default app (the browser for HTML, SVG)
local function preview_in_browser()
    vim.cmd("silent update")
    local _, err = vim.ui.open(vim.api.nvim_buf_get_name(0))
    if err then vim.notify("Preview: " .. err, vim.log.levels.ERROR) end
end

-- What :Preview does, by filetype
local previewers = {
    -- Switches the file between plain and rendered; editable either way
    markdown = function() vim.cmd("RenderMarkdown buf_toggle") end,

    -- Compiles on every save and shows the PDF; \\ll stops compiling
    tex = function()
        for _, program in ipairs({ "latexmk", "perl", vim.fn.has("win32") == 1 and "SumatraPDF" or "zathura" }) do
            if vim.fn.executable(program) == 0 then
                vim.notify("Preview: " .. program .. " not found (dotfiles install prog installs it)", vim.log.levels.ERROR)
                return
            end
        end
        if vim.fn.eval("b:vimtex.compiler.is_running()") == 1 then
            vim.cmd("VimtexView")
        else
            vim.cmd("silent update")
            vim.cmd("VimtexCompile") -- opens the PDF once it's built
        end
    end,

    html = preview_in_browser,
    svg  = preview_in_browser,
}

-- Previews the current file
local function preview()
    local open = previewers[vim.bo.filetype]
    if open then
        open()
    else
        local ft = vim.bo.filetype ~= "" and vim.bo.filetype or "this"
        vim.notify("Preview: no preview for " .. ft .. " files", vim.log.levels.WARN)
    end
end

-- ─── Augroups ───────────────────────────────────────────────────────────────
local function make_augroup(name)
    return vim.api.nvim_create_augroup(name, { clear = true })
end
local autocmd = vim.api.nvim_create_autocmd

-- Restores the cursor position and centers the line when re-opening files
do
    local grp = make_augroup("restore_cursor")
    autocmd("BufReadPost", {
        group    = grp,
        callback = function()
            local mark = vim.fn.line("'\"")
            if mark > 0
                and mark <= vim.fn.line("$")
                and not vim.bo.filetype:match("commit")
                and not vim.bo.filetype:match("rebase")
            then
                vim.cmd("keepjumps normal! g`\"zv")
                vim.b.needs_center = true
            end
        end,
    })
    -- zz cannot run inside BufReadPost; deferred to BufWinEnter after render
    autocmd("BufWinEnter", {
        group    = grp,
        callback = function()
            if vim.b.needs_center then
                vim.cmd("silent! normal! zz")
                vim.b.needs_center = nil
            end
        end,
    })
end

-- Treats .h files as C++ rather than C
autocmd({ "BufRead", "BufNewFile" }, {
    group   = make_augroup("HFilesAreCpp"),
    pattern = "*.h",
    command = "set filetype=cpp",
})

-- Disables the colorcolumn in XML files (formatting options vary too much)
autocmd("FileType", {
    group   = make_augroup("NoColorColumnXml"),
    pattern = "xml",
    command = "set colorcolumn=0",
})

-- Removes the buffer-local gf set by some filetypes so the global
-- tab_drop_cmd remap takes effect consistently across all filetypes
autocmd("FileType", {
    group    = make_augroup("GFOverride"),
    pattern  = "*",
    callback = function()
        pcall(vim.keymap.del, "n", "gf", { buffer = true })
    end,
})

if vim.fn.has("win32") == 1 then
    -- Shows the LaTeX preview without a title bar
    autocmd("User", {
        group    = make_augroup("pdf_title_bar"),
        pattern  = "VimtexEventView",
        callback = function() hide_pdf_title_bar(vim.fn.eval("b:vimtex.compiler.get_file('pdf')")) end,
    })
end

-- Realigns the table under the cursor, keeping the cursor on the same text
local function realign_table()
    if vim.fn["tablemode#table#IsRow"](".") ~= 1 then return end
    local row, col = unpack(vim.api.nvim_win_get_cursor(0))
    -- Only padding changes, so the count of non-blanks before the cursor holds
    local _, before = vim.api.nvim_get_current_line():sub(1, col):gsub("%S", "")
    pcall(vim.cmd, "undojoin") -- one u undoes the edit and the realign (fails after an undo)
    vim.cmd("TableModeRealign")
    local line, pos = vim.api.nvim_get_current_line(), 0
    for _ = 1, before do pos = line:find("%S", pos + 1) or pos end
    local on_text = line:find("%S", pos + 1)
    vim.api.nvim_win_set_cursor(0, { row, (on_text or pos) - 1 })
end

-- While table mode is on: easier keys for cells, realigning on leaving insert
-- mode, and no line wrapping (wrapped rows look misaligned)
do
    local grp  = make_augroup("table_mode")
    autocmd("InsertLeave", {
        group    = grp,
        callback = function(args)
            if not vim.b[args.buf].table_mode_active or vim.b[args.buf].table_mode_active == 0 then return end
            -- Typing | leaves insert mode for a moment too: by the time this
            -- runs, that's over and the mode is insert again
            vim.schedule(function()
                if vim.api.nvim_get_current_buf() == args.buf and vim.fn.mode() == "n" then
                    realign_table()
                end
            end)
        end,
    })
    local keys = {
        { "n",          "<Tab>",   "<Plug>(table-mode-motion-right)" },
        { "n",          "<S-Tab>", "<Plug>(table-mode-motion-left)" },
        { { "o", "x" }, "ic",      "<Plug>(table-mode-cell-text-object-i)" }, -- cic, dic, yic, vic
        { { "o", "x" }, "ac",      "<Plug>(table-mode-cell-text-object-a)" },
    }
    autocmd("User", {
        group    = grp,
        pattern  = "TableModeEnabled",
        callback = function()
            vim.w.wrap_before_tables = vim.wo.wrap
            vim.opt_local.wrap = false
            for _, k in ipairs(keys) do
                vim.keymap.set(k[1], k[2], k[3], { buffer = true, silent = true })
            end
            require("lualine").refresh()
        end,
    })
    autocmd("User", {
        group    = grp,
        pattern  = "TableModeDisabled",
        callback = function()
            if vim.w.wrap_before_tables ~= nil then
                vim.opt_local.wrap = vim.w.wrap_before_tables
                vim.w.wrap_before_tables = nil
            end
            for _, k in ipairs(keys) do
                pcall(vim.keymap.del, k[1], k[2], { buffer = true })
            end
            require("lualine").refresh()
        end,
    })
end

-- Opens all folds when a buffer is read
autocmd("BufReadPost", {
    group    = make_augroup("open_folds"),
    callback = function() vim.cmd("silent! %foldopen!") end,
})

-- Filetypes whose <leader>F runs a shell formatter over the buffer instead of
-- asking the LSP. Every other filetype with an LSP attached formats via LSP.
local shell_formatters = {
    xml = "tidy -xml -i -m -q --indent-attributes yes --indent-spaces 4 --wrap 0",
    c   = "clang-format -style=file", -- reads .clang-format from the project root
    cpp = "clang-format -style=file",
}

-- Shell-formatter <leader>F bindings (work whether or not an LSP is attached)
autocmd("FileType", {
    group    = make_augroup("ftype_formatting"),
    pattern  = vim.tbl_keys(shell_formatters),
    callback = function(args)
        vim.keymap.set("n", "<leader>F",
            ":%!" .. shell_formatters[vim.bo[args.buf].filetype] .. "<CR>",
            { buffer = args.buf, silent = true, desc = "Format buffer (shell)" })
    end,
})

-- LSP keymaps for every language server (clangd, lua_ls, any added later).
-- LspAttach fires each time a server attaches to a buffer, after FileType.
autocmd("LspAttach", {
    group    = make_augroup("lsp_keymaps"),
    callback = function(args)
        local bufnr = args.buf
        local map   = vim.keymap.set
        local o     = { buffer = bufnr, silent = true }
        local tab   = { on_list = lsp_tab_drop_list }

        -- Symbol navigation — all open via 'tab drop' (see lsp_tab_drop_list)
        map("n", "gd", function() vim.lsp.buf.definition(tab) end, o)
        map("n", "gD", function() vim.lsp.buf.declaration(tab) end, o)
        map("n", "gi", function() vim.lsp.buf.implementation(tab) end, o)
        -- gy is most useful for typed languages (C, Rust, TS, Scala, OCaml)
        map("n", "gy", function() vim.lsp.buf.type_definition(tab) end, o)
        -- gR: references to the symbol (gr greps the word as plain text)
        map("n", "gR", function() vim.lsp.buf.references(nil, tab) end, o)
        -- gO: outline of the file's symbols
        map("n", "gO", function() vim.lsp.buf.document_symbol(tab) end, o)

        map("n", "<leader>rn", vim.lsp.buf.rename, o)
        map({ "n", "x" }, "<leader>ca", vim.lsp.buf.code_action, o)
        map("n", "<leader>h", vim.lsp.buf.hover, o)
        -- Signature help: cursor must be inside a call's argument list
        map("n", "<leader>sh", vim.lsp.buf.signature_help, o)
        map("n", "<leader>d", vim.diagnostic.open_float, o)

        -- Removes Neovim's buffer-local K (hover); <leader>h covers it
        pcall(vim.keymap.del, "n", "K", { buffer = bufnr })

        -- Toggles inlay hints
        map("n", "<leader>ih", function()
            vim.lsp.inlay_hint.enable(
                not vim.lsp.inlay_hint.is_enabled({ bufnr = bufnr }),
                { bufnr = bufnr }
            )
        end, o)

        -- LSP formatting, unless the filetype uses a shell formatter above
        -- (that mapping was set at FileType; don't overwrite it here)
        if not shell_formatters[vim.bo[bufnr].filetype] then
            map("n", "<leader>F", function() vim.lsp.buf.format({ async = true }) end, o)
        end
    end,
})

-- ─── Settings ───────────────────────────────────────────────────────────────

-- General
vim.opt.shada         = "'100,<1000,:20" -- marks for 100 files, 1000 register lines, 20 cmd history
vim.opt.foldmethod    = "syntax"
vim.opt.hidden        = true             -- allows moving across buffers without saving
vim.opt.tabpagemax    = 999              -- maximum number of tabs vim is allowed to open
vim.opt.updatetime    = 300              -- how long vim waits before certain async actions
vim.opt.timeoutlen    = 500              -- key mapping timeout
vim.opt.ttimeoutlen   = 10               -- escape key delay
vim.opt.lazyredraw    = true             -- don't redraw screen during macros/scripts

-- Appearance
vim.opt.cursorline    = true
vim.opt.ruler         = true -- always shows cursor position and percentage
vim.opt.termguicolors = true -- enables 24-bit colors in terminal
vim.opt.splitright    = true -- :vsplit opens to the right
vim.opt.splitbelow    = true -- :split opens below
vim.opt.scrolloff     = 4    -- vertical scroll margin (lines to keep visible)
vim.opt.laststatus    = 2    -- always show statusline (drawn by lualine)
vim.opt.showmode      = false -- lualine shows the mode

-- Search / Navigation
vim.opt.ignorecase    = true
vim.opt.incsearch     = true
vim.opt.hlsearch      = true
vim.opt.wildmode      = "list:full"     -- tab completion lists all options then cycles
vim.opt.whichwrap:append("h,l,<,>,[,]") -- h/l wrap around line endings in all modes

-- Live substitution preview
vim.opt.inccommand  = "nosplit"

-- Indent / Format
vim.opt.expandtab   = true -- use spaces instead of tabs
vim.opt.shiftwidth  = 4
vim.opt.tabstop     = 4
vim.opt.softtabstop = 0    -- disables <BS> from deleting 4 spaces at once
vim.opt.autoindent  = true
vim.opt.smartindent = true -- recognizes C directives for indentation

-- C/C++ navigation
vim.opt.path:append("**")      -- adds all subfolders to path
vim.opt.tags = "./tags;,tags;" -- searches parent directories for tags file

-- Filetype / syntax (on by default in nvim, included for explicitness)
vim.cmd("filetype plugin indent on")
vim.cmd("syntax on")

-- ─── Plugin Settings ────────────────────────────────────────────────────────
vim.g.gutentags_define_advanced_commands = 1
vim.g.gutentags_cache_dir                = vim.fn.expand("~/.cache/gutentags")
vim.g.gutentags_project_root             = {
    ".root", ".git", ".hg", ".svn", "compile_commands.json", "Makefile",
}

-- :Make runs make with one job per CPU (works in any shell, on any OS)
vim.opt.makeprg                          = "make -j" .. #vim.uv.cpu_info()

-- All fzf results open in a new tab regardless of which key is pressed
vim.g.fzf_action                         = {
    ["return"] = "tab drop",
    ["ctrl-t"] = "tab drop",
    ["ctrl-x"] = "tab drop",
    ["ctrl-v"] = "tab drop",
}

-- ─── Show Sidebars on Launch ────────────────────────────────────────────────
show_sidebars()

-- ─── Custom Commands ────────────────────────────────────────────────────────
local cmd = vim.api.nvim_create_user_command
-- Opens init.lua in a new tab or switches to it if already open
cmd("VimConfig", "tab drop $MYVIMRC", {})
-- Reloads init.lua
cmd("VimRestart", "source $MYVIMRC", {})
-- Opens vifmrc in a new tab or switches to it if already open
local is_windows = vim.fn.has("win32") == 1
local vifmrc = is_windows and (vim.env.APPDATA .. "/Vifm/vifmrc") or "~/.config/vifm/vifmrc"
cmd("VifmConfig", "tab drop " .. vifmrc, {})
-- Opens the shell's config in a new tab: the pwsh $PROFILE on Windows,
-- ~/.bashrc elsewhere. pwsh is asked for $PROFILE only when the command runs
-- (Documents can be redirected, e.g. into OneDrive)
cmd("ShellConfig", function()
    local file = "~/.bashrc"
    if is_windows then
        local out = vim.fn.system({ "pwsh", "-NoLogo", "-NoProfile", "-Command", "$PROFILE" })
        if vim.v.shell_error ~= 0 then
            vim.notify("ShellConfig: couldn't ask pwsh for $PROFILE", vim.log.levels.ERROR)
            return
        end
        file = vim.trim(out)
    end
    vim.cmd("tab drop " .. vim.fn.fnameescape(vim.fn.expand(file)))
end, {})
vim.cmd("cnoreabbrev shellrc ShellConfig")
-- Previews the current file: markdown, LaTeX, HTML, SVG
cmd("Preview", preview, {})
-- Browses open tabs with fzf
cmd("Tabs", function() select_tab() end, {})

vim.cmd("cnoreabbrev vifm   TabVifm")
vim.cmd("cnoreabbrev vimrc  VimConfig")
vim.cmd("cnoreabbrev vifmrc VifmConfig")
-- :bd closes the buffer without closing its window (vim-bbye)
vim.cmd("cnoreabbrev bd Bdelete")

-- ─── Keymaps ────────────────────────────────────────────────────────────────
local map = vim.keymap.set
local s   = { silent = true }

-- ── Remove Neovim's default LSP keymaps ───────────────────────────────────
-- grn/gra/grr/gri/grt/grx, gO and insert <C-s> duplicate the maps in the
-- lsp_keymaps LspAttach autocmd, and the gr* ones delay gr (:Rg) below
for _, lhs in ipairs({ "grn", "gra", "grr", "gri", "grt", "grx", "gO" }) do
    pcall(vim.keymap.del, "n", lhs)
end
pcall(vim.keymap.del, "x", "gra")
pcall(vim.keymap.del, { "i", "s" }, "<C-S>")

-- ── Normal: Appearance ────────────────────────────────────────────────────
-- Toggles sidebars and line numbers
map("n", "#", function()
    if vim.opt.signcolumn:get() == "yes" then
        hide_sidebars()
    else
        show_sidebars()
    end
end, s)
-- Clears search highlights and redraws the screen
map("n", "<C-l>", ":nohl<CR>:redraw!<CR>", s)

-- ── Normal + Visual: Movement ─────────────────────────────────────────────
map({ "n", "v" }, "H", "^", s) -- <Shift-H> instead of <HOME>
map({ "n", "v" }, "L", "$", s) -- <Shift-L> instead of <END>
-- Move by visual character even when lines are wrapping
map({ "n", "v" }, "j", "gj", s)
map({ "n", "v" }, "k", "gk", s)
-- Y yanks to end of line, consistent with C and D
map("n", "Y", "y$", s)

-- ── Normal: Buffers / Tabs ────────────────────────────────────────────────
map("n", "qq", ":wqa!<CR>", s) -- saves all buffers and quits
map("n", "gb", ":bnext<CR>", s)
map("n", "gB", ":bprevious<CR>", s)
-- Jumps to the most recently accessed tab, or the alternate buffer if no tabs
map("n", "tt", function()
    local key = vim.fn.tabpagenr("$") > 1 and "g<Tab>" or "<C-^>"
    vim.api.nvim_feedkeys(
        vim.api.nvim_replace_termcodes(key, true, false, true),
        "n", false
    )
end, s)

-- ── Normal: Insertions / Changes ──────────────────────────────────────────
-- Inserts a line below/above the current line without leaving normal mode
map("n", "<leader>o", insert_line_below, s)
map("n", "<leader>O", insert_line_above, s)
-- Inserts a line break at the cursor without entering insert mode
map("n", "<C-N>", "i<CR><ESC>0<LEFT>", s)
-- Inserts a space at the cursor without entering insert mode
map("n", "<C-space>", "i<SPACE><ESC>", s)
map("n", "<leader>ww", ":w<CR>", s)

-- ── Normal: File Navigation ───────────────────────────────────────────────
-- Opens <cfile> using the 'tab drop' jump style
map("n", "gf", function() tab_drop_cmd("gF") end, s)
map("n", "gF", function() tab_drop_cmd("gF") end, s)
-- Toggles the file tree
map("n", "<leader>e", toggle_tree, s)

-- ── Normal: Search / Replace ──────────────────────────────────────────────
-- Searches for the word under the cursor with Ripgrep/fzf
map("n", "gr", ":Rg <C-R><C-W><CR>", s)
-- Find-replaces the word under the cursor in the entire file
map("n", "<leader>rw", ":%s/\\<<C-r><C-w>\\>//g<Left><Left>", s)

-- ── Normal: Yank History ──────────────────────────────────────────────────
-- Browses the yank ring with fzf and pastes the selected entry
map("n", "<leader>y", yank_history_picker, s)

-- ── Normal: Quickfix (build errors via :Make) ─────────────────────────────
map("n", "<leader>[", ":cprev<CR>", s)
map("n", "<leader>]", ":cnext<CR>", s)
map("n", "<leader>\\", ":copen<CR>", s)

-- ── Insert ────────────────────────────────────────────────────────────────
map("i", "jj", "<Esc>", s) -- quickly leave insert mode
map("i", "<C-h>", "<LEFT>", s)
map("i", "<C-l>", "<RIGHT>", s)
map("i", "<C-BS>", "<C-g>u<C-w>", s) -- deletes the previous word; undo restores it
-- Deletes the next word, from the cursor to the word's end; at the end of a
-- line in insert mode, joins the next line. Also in the : and / prompts.
local function delete_next_word()
    local cmdline = vim.fn.mode():sub(1, 1) == "c"
    local line = cmdline and vim.fn.getcmdline() or vim.api.nvim_get_current_line()
    local col = cmdline and vim.fn.getcmdpos() - 1 or vim.api.nvim_win_get_cursor(0)[2]
    local rest = line:sub(col + 1)
    if rest == "" and cmdline then return "" end -- <Del> would delete backwards here
    local word = vim.fn.matchstr(rest, [[^\s*\%(\k\+\|\%(\k\@!\S\)\+\)\|^\s\+]])
    return (cmdline and "" or "<C-g>u") .. ("<Del>"):rep(math.max(vim.fn.strcharlen(word), 1))
end
-- Windows Terminal sends Alt+D for Ctrl+Delete (Claude Code only knows Alt+D)
for _, key in ipairs({ "<C-Del>", "<M-d>" }) do
    map({ "i", "c" }, key, delete_next_word, { expr = true, noremap = true, desc = "Delete next word" })
end
-- <C-Space>, <TAB>, <C-j>, <C-k>, and qq in insert mode are
-- handled by the nvim-cmp mapping table in the Plugins section above
