# Claude Code hook (Stop, PreToolUse:AskUserQuestion): silent toast, stays until dismissed
# or replaced by the same session's next one. notify.py decides whether to show it.
# Always exits 0.
try {
    $raw = [Console]::In.ReadToEnd()
    $data = $null
    if ($raw) { $data = $raw | ConvertFrom-Json }

    $cwd = if ($data -and $data.cwd) { $data.cwd } else { (Get-Location).Path }
    $evt = if ($data) { $data.hook_event_name } else { '' }

    if ($evt -eq 'PreToolUse') {
        $line1 = 'Question waiting'
        $q = $null
        try { $q = $data.tool_input.questions[0].question } catch {}
        $line2 = if ($q) { $q } else { "Session: $cwd" }
        if ($line2.Length -gt 160) { $line2 = $line2.Substring(0, 157) + '...' }
    } else {
        $line1 = 'Finished'
        $line2 = "Session: $cwd"
    }

    # Skip if the foreground window's process is an ancestor (this session's terminal).
    try {
        Add-Type -Namespace ToastHook -Name Win -MemberDefinition @'
[DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
[DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
'@
        $fgPid = [uint32]0
        [void][ToastHook.Win]::GetWindowThreadProcessId([ToastHook.Win]::GetForegroundWindow(), [ref]$fgPid)
        if ($fgPid -ne 0) {
            $parent = @{}
            Get-CimInstance Win32_Process -Property ProcessId,ParentProcessId |
                ForEach-Object { $parent[[int]$_.ProcessId] = [int]$_.ParentProcessId }
            $p = $PID
            for ($i = 0; $i -lt 30 -and $p -gt 0; $i++) {
                if ($p -eq [int]$fgPid) { exit 0 }
                if (-not $parent.ContainsKey($p)) { break }
                $p = $parent[$p]
            }
        }
    } catch {}

    $esc = { param($s) [System.Security.SecurityElement]::Escape([string]$s) }

    [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
    [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null

    $xml = @"
<toast scenario="reminder">
  <visual>
    <binding template="ToastGeneric">
      <text>Claude Code</text>
      <text>$(& $esc $line1)</text>
      <text>$(& $esc $line2)</text>
    </binding>
  </visual>
  <actions>
    <action activationType="system" arguments="dismiss" content="Dismiss"/>
  </actions>
  <audio silent="true"/>
</toast>
"@
    $doc = New-Object Windows.Data.Xml.Dom.XmlDocument
    $doc.LoadXml($xml)
    $appId = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
    $toast = [Windows.UI.Notifications.ToastNotification]::new($doc)
    if ($data -and $data.session_id) {
        $toast.Tag = [string]$data.session_id
        $toast.Group = 'claude-code'
    }
    [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId).Show($toast)
} catch {}
exit 0
