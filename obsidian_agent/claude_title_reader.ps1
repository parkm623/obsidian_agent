# Read Claude's current conversation identity without activating its window.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$element = [Windows.Automation.AutomationElement]
$descendants = [Windows.Automation.TreeScope]::Descendants
$uuid = '[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}'
function ByProperty($property, $value) {
    return [Windows.Automation.PropertyCondition]::new($property, $value)
}
function ElementValue($node) {
    $value = $node.GetCurrentPropertyValue([Windows.Automation.ValuePattern]::ValueProperty)
    if ($value -is [string] -and $value) { return $value }
    $legacy = [Windows.Automation.AutomationProperty]::LookupById(30093)
    if ($legacy) { return $node.GetCurrentPropertyValue($legacy) }
}
function CurrentChat($request) {
    $windows = @(Get-Process -Name claude -ErrorAction SilentlyContinue | Where-Object MainWindowHandle -ne 0)
    if ($windows.Count -ne 1) { return }
    $window = $element::FromHandle($windows[0].MainWindowHandle)
    $roots = $window.FindAll($descendants, (ByProperty $element::AutomationIdProperty 'RootWebArea'))
    return ReadChat $request $roots ([Windows.Automation.TreeWalker]::ControlViewWalker)
}
function MessageTime($message, $walker) {
    if (-not $message) { return }
    $clocks = $message.FindAll($descendants, (ByProperty $element::LocalizedControlTypeProperty 'time'))
    if ($clocks.Count -ne 1) { return }
    $clock = $clocks[0]
    $value = $clock.Current.HelpText
    # A bare time of day could also be yesterday. Never supply a missing date.
    if ($value -match '\b\d{4}\b') {
        $date = [datetime]::MinValue
        foreach ($culture in @('ko-KR', 'en-US')) {
            if ([datetime]::TryParse($value, [cultureinfo]$culture, [Globalization.DateTimeStyles]::AssumeLocal, [ref]$date)) {
                return $date.ToUniversalTime().ToString('o')
            }
        }
    }
    $label = $walker.GetFirstChild($clock)
    if ($label -and $label.Current.Name -match '^(지금|방금(?: 전)?|[12]분 전|now|just now|[12] min(?:utes?)? ago)$') {
        return 'recent'
    }
}
function ReadTurn($doc, $walker, $sample) {
    $feeds = @(foreach ($feed in @('채팅 메시지','Chat messages')) {
        $doc.FindAll($descendants, (ByProperty $element::NameProperty $feed)) |
            Where-Object { $_.Current.ControlType -eq [Windows.Automation.ControlType]::Group }
    })
    if ($feeds.Count -ne 1) { return }
    $message = $walker.GetLastChild($feeds[0])
    $reply = $null
    while ($message) {
        if ($message.Current.LocalizedControlType -in @('문서','document')) {
            $heading = $walker.GetFirstChild($message)
            if (-not $heading -or $heading.Current.LocalizedControlType -notin @('제목','heading')) { return }
            if ($heading.Current.Name -cmatch '^(?:입력 내용|You said|Your message): ') { break }
            if ($reply -or $heading.Current.Name -notmatch '^Claude (?:응답|responded|said|response):') { return }
            $reply = $message
        }
        $message = $walker.GetPreviousSibling($message)
    }
    if (-not $message) { return }
    # The heading is abbreviated. Only the adjacent user text (possibly grouped)
    # is eligible. Never use text from the response, tools or input editor.
    $part = $walker.GetNextSibling($heading)
    $body = $null
    if ($part -and $part.Current.ControlType -eq [Windows.Automation.ControlType]::Group) {
        $body = $part
        $part = $walker.GetFirstChild($part)
    }
    $lines = @(while ($part -and $part.Current.ControlType -eq [Windows.Automation.ControlType]::Text) {
        $part.Current.Name
        $part = $walker.GetNextSibling($part)
    })
    # An attachment, link or second block can make this a prefix of the prompt.
    if ($body) {
        if ($part) { return }
        $part = $walker.GetNextSibling($body)
    }
    while ($part) {
        # Claude leaves an empty accessibility group after the action button.
        if ($part.Current.ControlType -eq [Windows.Automation.ControlType]::Group) {
            if ($part.Current.Name -or $walker.GetFirstChild($part)) { return }
        } elseif ($part.Current.ControlType -notin @([Windows.Automation.ControlType]::ToolBar,
                [Windows.Automation.ControlType]::Button)) { return }
        $part = $walker.GetNextSibling($part)
    }
    $latest = ($lines -join "`n").Replace("`r`n", "`n")
    if (-not $latest) { return }
    $sample.prompt_time = MessageTime $message $walker
    $sample.reply_time = MessageTime $reply $walker
    if (-not ($sample.prompt_time -or $sample.reply_time)) { return }
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $sample.prompt_hash = [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($latest))).Replace('-','').ToLowerInvariant() }
    finally { $sha.Dispose() }
}
function ReadChat($request, $roots, $walker) {
    foreach ($root in $roots) {
        $page = ElementValue $root
        if ($page -isnot [string] -or $page -notmatch "^https://claude\.ai/(?:cowork/)?project/($uuid)$") { continue }
        $projectId = $Matches[1].ToLowerInvariant()
        if ($request.listProjects -notcontains $projectId) { return }
        $tables = $root.FindAll($descendants, (ByProperty $element::ControlTypeProperty ([Windows.Automation.ControlType]::Table)))
        if ($tables.Count -ne 1) { return }
        $rows = @(foreach ($link in $tables[0].FindAll($descendants, (ByProperty $element::ControlTypeProperty ([Windows.Automation.ControlType]::Hyperlink)))) {
            $href = ElementValue $link
            if ($href -isnot [string] -or $href -notmatch "^https://claude\.ai/chat/$uuid$") { continue }
            $label = $link.Current.Name
            if ($label.Trim() -and $label.Length -le 500) {
                @{url=$href.ToLowerInvariant(); title=$label; project=$projectId}
            }
        })
        if ((ElementValue $root) -eq $page) { return @{project=$projectId; listed=$rows} }
        return
    }
    $chats = @(foreach ($root in $roots) {
        $url = ElementValue $root
        if ($url -is [string] -and $url -match "^https://claude\.ai/chat/$uuid$") { $root }
    })
    if ($chats.Count -ne 1) { return }
    $doc = $chats[0]
    $url = (ElementValue $doc).ToLowerInvariant()
    $known = $request.urls -contains $url
    if (-not $known -and -not $request.projects) { return }
    $project = $null
    $bars = @($doc.FindAll($descendants, (ByProperty $element::ControlTypeProperty ([Windows.Automation.ControlType]::ToolBar))) |
        Where-Object { $_.Current.Name -in @('페이지 도구','Page tools','Page actions') })
    if ($bars.Count -ne 1) { return }
    $toolbar = $bars[0]
    $links = $toolbar.FindAll($descendants, (ByProperty $element::ControlTypeProperty ([Windows.Automation.ControlType]::Hyperlink)))
    $projectIds = @(foreach ($link in $links) {
        $value = ElementValue $link
        if ($value -is [string] -and $value -match "^https://claude\.ai/(?:cowork/)?project/($uuid)$") {
            $Matches[1].ToLowerInvariant()
        }
    })
    $projectIds = @($projectIds | Sort-Object -Unique)
    if ($projectIds.Count -gt 1) { return }
    if ($projectIds.Count -eq 1) { $project = $projectIds[0] }
    if (-not $known -and $request.projects -notcontains $project) { return }
    $name = $doc.Current.Name
    if (-not $name.EndsWith(' - Claude')) { return }
    $title = $name.Substring(0, $name.Length - ' - Claude'.Length)
    if (-not $title.Trim() -or $title.Length -gt 500) { return }
    # A navigation or rename can update the document and header at different times.
    $buttons = $toolbar.FindAll($descendants, (ByProperty $element::ControlTypeProperty ([Windows.Automation.ControlType]::Button)))
    $confirmed = @($buttons | Where-Object {
        $_.Current.Name -cin @("$title, 채팅 이름 바꾸기", "$title, Rename chat", "$title, Rename conversation")
    })
    if ($confirmed.Count -ne 1) { return }
    $sample = @{url=$url; title=$title; project=$project; prompt_hash=$null}
    if ($request.projects -contains $project -and $request.checkPrompt) {
        ReadTurn $doc $walker $sample
    }
    if ((ElementValue $doc) -ne $url -or $doc.Current.Name -cne $name) { return }
    return $sample
}
while ($line = [Console]::ReadLine()) {
    try {
        $result = CurrentChat (ConvertFrom-Json -InputObject $line)
        if ($null -eq $result) { [Console]::WriteLine('null') }
        else { [Console]::WriteLine((ConvertTo-Json -Depth 4 -Compress -InputObject $result)) }
    } catch { [Console]::WriteLine('null') }
}
