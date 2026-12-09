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
    $links = $toolbar.FindAll([Windows.Automation.TreeScope]::Children, (ByProperty $element::ControlTypeProperty ([Windows.Automation.ControlType]::Hyperlink)))
    $projectIds = @(foreach ($link in $links) {
        $value = ElementValue $link
        if ($value -is [string] -and $value -match "^https://claude\.ai/(?:cowork/)?project/($uuid)$") {
            $Matches[1].ToLowerInvariant()
        }
    })
    $projectIds = @($projectIds | Sort-Object -Unique)
    if ($projectIds.Count -eq 1) { $project = $projectIds[0] }
    if (-not $known -and $request.projects -notcontains $project) { return }
    $name = $doc.Current.Name
    if (-not $name.EndsWith(' - Claude')) { return }
    $title = $name.Substring(0, $name.Length - ' - Claude'.Length)
    if (-not $title.Trim() -or $title.Length -gt 500) { return }
    # A navigation or rename can update the document and header at different times.
    $walker = [Windows.Automation.TreeWalker]::ControlViewWalker
    $header = $toolbar.FindAll([Windows.Automation.TreeScope]::Children, (ByProperty $element::NameProperty $title))
    $confirmed = $false
    foreach ($item in $header) {
        $button = $walker.GetFirstChild($item)
        if ($button -and $button.Current.ControlType -eq [Windows.Automation.ControlType]::Button -and
            $button.Current.Name.StartsWith($title + ', ')) { $confirmed = $true; break }
    }
    if (-not $confirmed) { return }
    $hash = $null
    if ($request.projects -contains $project -and $request.checkPrompt) {
        $texts = $doc.FindAll($descendants, (ByProperty $element::ControlTypeProperty ([Windows.Automation.ControlType]::Text)))
        $lastHeading = $null
        foreach ($item in $texts) {
            if ($item.Current.LocalizedControlType -notin @('제목','heading')) { continue }
            if ($item.Current.Name -cnotmatch '^(?:입력 내용|You said|Your message): ') { continue }
            $message = $walker.GetParent($item)
            if ($message.Current.LocalizedControlType -notin @('문서','document')) { continue }
            $feed = $walker.GetParent($message)
            if ($feed.Current.Name -in @('채팅 메시지','Chat messages')) { $lastHeading = $item }
        }
        if ($lastHeading) {
            # Claude shortens its accessibility heading to the first sentence.
            # Use only the visible user text immediately following it, and skip
            # old on-screen prompts when first associating a recording session.
            $message = $walker.GetParent($lastHeading)
            $clock = @($message.FindAll($descendants, (ByProperty $element::LocalizedControlTypeProperty 'time')))
            $fresh = @($clock | Where-Object {
                $label = $walker.GetFirstChild($_)
                $label -and $label.Current.Name -match '^(지금|방금(?: 전)?|[12]분 전|now|just now|[12] min(?:utes?)? ago)$'
            })
            $part = $walker.GetNextSibling($lastHeading)
            $lines = @(while ($part -and $part.Current.ControlType -eq [Windows.Automation.ControlType]::Text) {
                $part.Current.Name
                $part = $walker.GetNextSibling($part)
            })
            $latest = $lines -join "`n"
        }
        if ($lastHeading -and $fresh.Count -eq 1 -and $latest) {
            $sha = [Security.Cryptography.SHA256]::Create()
            try { $hash = [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($latest))).Replace('-','').ToLowerInvariant() }
            finally { $sha.Dispose() }
        }
    }
    if ((ElementValue $doc) -ne $url -or $doc.Current.Name -cne $name) { return }
    return @{url=$url; title=$title; project=$project; prompt_hash=$hash}
}
while ($line = [Console]::ReadLine()) {
    try {
        $result = CurrentChat (ConvertFrom-Json -InputObject $line)
        if ($null -eq $result) { [Console]::WriteLine('null') }
        else { [Console]::WriteLine((ConvertTo-Json -Depth 4 -Compress -InputObject $result)) }
    } catch { [Console]::WriteLine('null') }
}
