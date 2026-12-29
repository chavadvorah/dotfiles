#Use CTRL+Space to accept powershell autocomplete suggestions
Set-PSReadLineKeyHandler -Key Ctrl+Spacebar -Function AcceptSuggestion

Clear-Host

# Start in home instead of System32 (where elevated and some app-launched
# shells open); folders chosen on purpose (VS Code, "open here") are kept
if ($PWD.ProviderPath -eq [Environment]::SystemDirectory) { Set-Location $HOME }

# Update-Path: reloads PATH from the system and user settings, so programs
# installed since this terminal opened are found. Folders this session added
# itself (a venv ...) stay in front. -Quiet: print only what was added.
function Update-Path([switch]$Quiet) {
    if (-not $IsWindows) {
        if (-not $Quiet) { 'Update-Path: Windows only (bash: update-path)' }
        return
    }
    $saved = @(
        [Environment]::GetEnvironmentVariable('Path', 'Machine') -split ';'
        [Environment]::GetEnvironmentVariable('Path', 'User') -split ';'
    ) | Where-Object { $_ }
    $current = $env:Path -split ';' | Where-Object { $_ }
    $own = $current | Where-Object { $_ -notin $saved }
    $env:Path = (@($own) + $saved | Select-Object -Unique) -join ';'
    $added = $saved | Where-Object { $_ -notin $current } | Select-Object -Unique
    if ($added) { $added | ForEach-Object { "PATH: + $_" } }
    elseif (-not $Quiet) { 'PATH: no changes' }
}

# On every load (new terminal, `. $PROFILE`), before anything below runs a
# program: terminals started by apps that were already running (VS Code ...)
# otherwise keep those apps' old PATH
Update-Path -Quiet

# Oh-my-posh prompt
oh-my-posh init pwsh --config "$env:USERPROFILE\.config\oh-my-posh\moonlight_custom-catppuccin.omp.json" | Invoke-Expression

# Choco tab completion
$ChocolateyProfile = "$env:ChocolateyInstall\helpers\chocolateyProfile.psm1"
if (Test-Path($ChocolateyProfile)) {
    Import-Module "$ChocolateyProfile"
}

# Aliases and Functions

# nvim: expands wildcard file arguments like bash does (nvim -O *.cpp)
# PowerShell never expands globs for native programs, so this function
# (which shadows nvim.exe) does it. Options (-O, +10) and plain file names
# pass through unchanged, as does the argument after -c/--cmd. A pattern
# that matches no files is passed through literally, like bash.
function nvim {
    $prev = $null
    # @( ): one result would be a plain string, which splatting splits into letters
    $expandedArgs = @(foreach ($arg in $args) {
        if ($arg -is [string] -and
            $arg -notmatch '^[-+]' -and
            $prev -notin '-c', '--cmd' -and
            [WildcardPattern]::ContainsWildcardCharacters($arg)) {
            $found = @(Get-ChildItem -Path $arg -File -ErrorAction SilentlyContinue)
            if ($found.Count -gt 0) { $found.FullName } else { $arg }
        } else {
            $arg
        }
        $prev = $arg
    })
    & nvim.exe @expandedArgs
}

# vim runs the nvim function above (an alias to nvim.exe would skip it)
Set-Alias -Name vim -Value nvim

# ── Wildcard expansion for external programs ─────────────────────────────
# PowerShell commands (Remove-Item, Copy-Item ...) expand wildcards
# themselves, but external programs (git.exe, clang-format.exe ...) receive
# the literal text. On Enter, unquoted wildcard arguments of external
# programs are replaced by the matching files and folders, like bash:
#   git add *.cpp      ->  git add a.cpp b.cpp
#   rg 'foo.*' src     ->  unchanged (quoted: never expanded)
#   Remove-Item *.tmp  ->  unchanged (PowerShell command: expands itself)
# A pattern matching nothing is left as typed. History keeps what you typed.
# Only typed commands are affected; scripts run unchanged.
function Expand-NativeGlobs([string]$line) {
    if ((Get-Location).Provider.Name -ne 'FileSystem') { return $line }
    $tokens = $errors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseInput(
        $line, [ref]$tokens, [ref]$errors)
    if ($errors.Count -gt 0) { return $line }

    $edits = foreach ($cmd in $ast.FindAll(
            { $args[0] -is [System.Management.Automation.Language.CommandAst] }, $true)) {
        # Only external programs (directly or through an alias)
        $name = $cmd.GetCommandName()
        if (-not $name) { continue }
        $info = Get-Command $name -ErrorAction Ignore | Select-Object -First 1
        if ($info.CommandType -eq 'Alias') { $info = $info.ResolvedCommand }
        if ($info.CommandType -ne 'Application') { continue }

        foreach ($el in @($cmd.CommandElements | Select-Object -Skip 1)) {
            # Unquoted words with wildcards only; skips /flags like /?
            if ($el -isnot [System.Management.Automation.Language.StringConstantExpressionAst] -or
                $el.StringConstantType -ne 'BareWord' -or
                $el.Value.StartsWith('/') -or
                -not [WildcardPattern]::ContainsWildcardCharacters($el.Value)) { continue }

            $found = @(Get-Item -Path $el.Value -ErrorAction Ignore | Sort-Object FullName)
            if ($found.Count -eq 0) { continue }

            # Keep the folder part as typed (..\src\*.h -> ..\src\a.h) when the
            # wildcard is only in the file name; otherwise use a path from here
            $dir    = [IO.Path]::GetDirectoryName($el.Value)
            $keep   = $dir -and -not [WildcardPattern]::ContainsWildcardCharacters($dir)
            $rooted = [IO.Path]::IsPathRooted($el.Value)
            $words = foreach ($item in $found) {
                $p = if ($keep) { [IO.Path]::Combine($dir, $item.Name) }
                     elseif ($rooted) { $item.FullName }
                     else { [IO.Path]::GetRelativePath($PWD.ProviderPath, $item.FullName) }
                # Quote names PowerShell would otherwise misread (spaces, $, -x ...)
                if ($p -match '^[\w.\\:~+=\[\]]+$' -and $p -notmatch '^-') { $p }
                else { "'" + $p.Replace("'", "''") + "'" }
            }
            [pscustomobject]@{
                Start = $el.Extent.StartOffset
                End   = $el.Extent.EndOffset
                Text  = $words -join ' '
            }
        }
    }

    # Apply from the end so earlier offsets stay valid
    foreach ($e in @($edits) | Sort-Object Start -Descending) {
        $line = $line.Substring(0, $e.Start) + $e.Text + $line.Substring($e.End)
    }
    $line
}

Set-PSReadLineKeyHandler -Key Enter -BriefDescription 'AcceptLineExpandGlobs' `
    -Description 'Expands wildcards for external programs, then runs the line' -ScriptBlock {
    $line = $cursor = $null
    [Microsoft.PowerShell.PSConsoleReadLine]::GetBufferState([ref]$line, [ref]$cursor)
    $expanded = try { Expand-NativeGlobs $line } catch { $line }
    if ($expanded -cne $line) {
        # Save the line as typed, so recalling it re-expands against current files
        [Microsoft.PowerShell.PSConsoleReadLine]::AddToHistory($line)
        $global:GlobExpandedLine = $expanded
        [Microsoft.PowerShell.PSConsoleReadLine]::Replace(0, $line.Length, $expanded)
    }
    [Microsoft.PowerShell.PSConsoleReadLine]::AcceptLine()
}

# Keeps the expanded form out of history (the typed form was saved above);
# everything else gets PSReadLine's default handling
Set-PSReadLineOption -AddToHistoryHandler {
    param([string]$line)
    if ($null -ne $global:GlobExpandedLine -and $line -ceq $global:GlobExpandedLine) {
        $global:GlobExpandedLine = $null
        return $false
    }
    [Microsoft.PowerShell.PSConsoleReadLine]::GetDefaultAddToHistoryOption($line)
}


# vifm will launch in the current folder if no args provided
function vifm {
    if ($args.Count -eq 0) {
        & vifm.exe .
    }
    else {
        & vifm.exe $args 
    }
}

# rmrf == ri -r -fo
function rmrf {
    Remove-Item -Recurse:$true -Force:$true -ErrorAction SilentlyContinue $args
}

# DO NOT MODIFY -- coreutils -- 60b36fc6-2d59-49df-be51-28dd2f4c3c9a
# vvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvv
# Inlining the template into the profile shaves off ~10ms (25%).
$script:__COREUTILS__ = [System.Collections.Generic.HashSet[string]]::new(
    [string[]]@('arch','b2sum','base32','base64','basename','basenc','cat','cksum','comm','cp','csplit','cut','date','df','dirname','du','echo','env','expr','factor','false','find','fmt','fold','grep','head','hostname','join','la','link','ln','ls','md5sum','mkdir','mktemp','mv','nl','nproc','numfmt','od','paste','pathchk','pr','printenv','printf','ptx','pwd','readlink','realpath','rm','rmdir','seq','sha1sum','sha224sum','sha256sum','sha384sum','sha512sum','shuf','sleep','sort','split','stat','sum','tac','tail','tee','test','touch','tr','true','truncate','tsort','unexpand','uniq','unlink','uptime','wc','xargs','yes'),
    [System.StringComparer]::OrdinalIgnoreCase
)

$script:__COREUTILS_FAST_SKIP__ = [regex]::new(
    '\b(?:' + ($script:__COREUTILS__ -join '|') + ')\b',
    [System.Text.RegularExpressions.RegexOptions]::Compiled -bor `
        [System.Text.RegularExpressions.RegexOptions]::IgnoreCase
)

# Casting the scriptblock to Func<Ast,bool> once and reusing it avoids the
# per-FindAll scriptblock-to-delegate wrapping overhead (~1.7x faster).
$script:__COREUTILS_CMD_PREDICATE__ = [System.Func[System.Management.Automation.Language.Ast, bool]] {
    param($n) $n -is [System.Management.Automation.Language.CommandAst]
}

$script:__COREUTILS_ARG_SPECIAL__ = [char[]] @("'", '"', '`', '$')

# Wrap arguments into quotes. By being a function we can properly handle $variables.
# As per MSVCRT, any `\` before `"` must be doubled to escape them.
function global:__coreutils_q {
    param($s)
    '"' + (([string]$s) -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1') + '"'
}

# PowerShell tokenizes `*"a"*` as [BareWord] instead of the expected [DoubleQuoted, BareWord, DoubleQuoted].
# To work around that we use... regex. Group 1 = 'single', 2 = "double", 3 = `escape, 4 = bare run.
$script:__COREUTILS_ARG_RX__ = [regex]::new(
    "'((?:[^']|'')*)'|""((?:[^""``]|""""|``.)*)""|``(.)|([^'""``]+)",
    [System.Text.RegularExpressions.RegexOptions]::Compiled
)
$script:__COREUTILS_ARG_EVAL__ = [System.Text.RegularExpressions.MatchEvaluator] {
    param($m)
    if ($m.Groups[1].Success) {
        # Single-quoted: literal. PS '' -> ', then MSVCRT-quote.
        $body = $m.Groups[1].Value.Replace("''", "'")
        if ($body -match '^(.*?)(\\+)$') {
            return '"' + ($matches[1] -replace '(\\*)"', '$1$1\"') + '"' + $matches[2]
        }
        return '"' + ($body -replace '(\\*)"', '$1$1\"') + '"'
    }
    if ($m.Groups[2].Success) {
        # Double-quoted: collapse PS quote-escapes to raw " / ', let ExpandString
        # resolve `n / `t / $var, then MSVCRT-quote.
        $body = $m.Groups[2].Value.
        Replace('`"', '"').
        Replace("``'", "'").
        Replace('""', '"')
        $body = $ExecutionContext.InvokeCommand.ExpandString($body)
        if ($body -match '^(.*?)(\\+)$') {
            return '"' + ($matches[1] -replace '(\\*)"', '$1$1\"') + '"' + $matches[2]
        }
        return '"' + ($body -replace '(\\*)"', '$1$1\"') + '"'
    }
    if ($m.Groups[3].Success) {
        # Backtick-escaped char outside a string: " -> \"; everything else
        # becomes a one-char quoted region so glob metas stay literal.
        $c = $m.Groups[3].Value
        if ($c -eq '"') {
            return '\"'
        }
        return '"' + $c + '"'
    }
    # Bare run: passed through unquoted so coreutils can glob it; expand $vars.
    return $ExecutionContext.InvokeCommand.ExpandString($m.Groups[4].Value)
}

# 0: not tested, 1: coreutils not installed, 2: coreutils installed.
$script:__COREUTILS_CMD_DIR_TEST__ = 0

# PSConsoleHostReadLine override that rewrites coreutils command names to their
# .cmd equivalents after PSReadLine returns (history keeps the original).
#
# Why .cmd over .exe: PSNativeCommandArgumentPassing = 'Windows' results in a behavior
# where passing bare quotes to CreateProcess() is impossible. This prevents us from
# passing "*" as "*" to coreutils and instead will be given as a bare *.
# This causes it to treat it as a glob pattern. "*.cmd" files however are automatically
# treated as PSNativeCommandArgumentPassing = 'Legacy', which preserves quotes.
# It is the only possible workaround and the only way coreutils can work at all.
function PSConsoleHostReadLine {
    [System.Diagnostics.DebuggerHidden()]
    param()

    $lastRunStatus = $?
    Microsoft.PowerShell.Core\Set-StrictMode -Off
    $line = [Microsoft.PowerShell.PSConsoleReadLine]::ReadLine($host.Runspace, $ExecutionContext, $lastRunStatus)

    # If the line contains no coreutils name, we don't need to parse the AST at all.
    if (-not $script:__COREUTILS_FAST_SKIP__.IsMatch($line)) {
        return $line
    }

    # Roamed/synced profiles can load this snippet on machines where coreutils is not installed.
    # Test for the existence of the command directory once and remember the result.
    if ($script:__COREUTILS_CMD_DIR_TEST__ -eq 0) {
        $script:__COREUTILS_CMD_DIR_TEST__ = 1
        if (Test-Path -LiteralPath 'C:\Program Files\coreutils\cmd\' -PathType Container -ErrorAction Ignore) {
            $script:__COREUTILS_CMD_DIR_TEST__ = 2
        }
    }
    if ($script:__COREUTILS_CMD_DIR_TEST__ -ne 2) {
        return $line
    }

    $ast = [System.Management.Automation.Language.Parser]::ParseInput($line, [ref]$null, [ref]$null)
    $commands = $ast.FindAll($script:__COREUTILS_CMD_PREDICATE__, $true)

    # Process right-to-left so earlier offsets stay valid after each splice.
    # In-place reverse beats Sort-Object for the typical 1-command line.
    if ($commands.Count -gt 1) {
        $commands = [System.Collections.Generic.List[object]]::new($commands)
        $commands.Reverse()
    }

    foreach ($cmd in $commands) {
        $name = $cmd.GetCommandName()
        if (!$name) {
            continue
        }

        $baseName = $name
        if ($name.EndsWith('.exe') -or $name.EndsWith('.cmd')) {
            $baseName = $name.Substring(0, $name.Length - 4)
        }
        if (!$script:__COREUTILS__.Contains($baseName)) {
            continue
        }

        # ls/la get colour + listing flags injected; la also rewrites to ls.
        $cmdElement = $cmd.CommandElements[0]
        $start = $cmdElement.Extent.StartOffset
        $end = $cmdElement.Extent.EndOffset
        $replacement = "& 'C:\Program Files\coreutils\cmd\"

        switch ($baseName) {
            'la' { $replacement += "ls.cmd' --color=auto -AFhl" }
            'ls' { $replacement += "ls.cmd' --color=auto" }
            default { $replacement += "$baseName.cmd'" }
        }

        # Walk command elements, merging adjacent ones whose extents touch
        # (e.g. `'a'*` parses as [SingleQuoted, BareWord] but is one shell word).
        # The inverse case `*'a'*` parses as a single BareWord whose text
        # contains the embedded quotes, which is why AST-only analysis
        # isn't enough and we still need to re-tokenize the source span.
        $argsStart = $end
        $argsEnd = $cmd.Extent.EndOffset
        $rewrittenArgs = ''
        $elements = $cmd.CommandElements
        $count = $elements.Count
        $i = 1
        while ($i -lt $count) {
            $first = $elements[$i]
            $wordStart = $first.Extent.StartOffset
            $wordEnd = $first.Extent.EndOffset
            $merged = $false
            while ($i + 1 -lt $count -and $elements[$i + 1].Extent.StartOffset -eq $wordEnd) {
                $i++
                $wordEnd = $elements[$i].Extent.EndOffset
                $merged = $true
            }
            $source = $line.Substring($wordStart, $wordEnd - $wordStart)
            $rewrittenArgs += $line.Substring($argsStart, $wordStart - $argsStart)
            $argsStart = $wordEnd
            # IndexOfAny beats running the regex per arg.
            if ($source.IndexOfAny($script:__COREUTILS_ARG_SPECIAL__) -lt 0) {
                $rewrittenArgs += $source
                $i++
                continue
            }
            # A single un-merged PS expression that needs $var resolution
            # (bare $var, "...$var...", $x.Member, $($expr), etc.).
            # Defer evaluation to runtime so the value reaches coreutils as a literal arg.
            # This matches POSIX behaviour where variable expansions don't result in globbing.
            if (-not $merged -and
                ($first -is [System.Management.Automation.Language.VariableExpressionAst] -or
                $first -is [System.Management.Automation.Language.ExpandableStringExpressionAst] -or
                $first -is [System.Management.Automation.Language.MemberExpressionAst])) {
                $rewrittenArgs += '(__coreutils_q ' + $source + ')'
                $i++
                continue
            }
            # Slow path: re-tokenise and re-emit as MSVCRT-style quoting,
            # then wrap in PS single quotes so PS hands the body verbatim.
            $windowsQuoted = $script:__COREUTILS_ARG_RX__.Replace($source, $script:__COREUTILS_ARG_EVAL__)
            $rewrittenArgs += "'" + $windowsQuoted.Replace("'", "''") + "'"
            $i++
        }
        $rewrittenArgs += $line.Substring($argsStart, $argsEnd - $argsStart)

        $line = $line.Substring(0, $start) + $replacement + $rewrittenArgs + $line.Substring($argsEnd)
    }

    return $line
}
# ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
# DO NOT MODIFY -- coreutils -- 60b36fc6-2d59-49df-be51-28dd2f4c3c9a
