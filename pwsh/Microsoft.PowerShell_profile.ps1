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
