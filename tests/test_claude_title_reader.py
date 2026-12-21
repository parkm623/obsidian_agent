"""Exercise Claude's grouped accessibility tree without opening a real desktop app."""
import base64
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import unittest


# Load the real reader with an empty input stream so its process lookup never runs.
FIXTURE = r"""
$ErrorActionPreference = 'Stop'
. ([scriptblock]::Create([IO.File]::ReadAllText((Resolve-Path 'obsidian_agent/claude_title_reader.ps1'))))

class Node {
    [hashtable] $Current
    [object[]] $Children
    [object] $Parent
    [object] $Previous
    [object] $Next
    [string] GetCurrentPropertyValue($prop) { return $this.Current.Value }
    [object[]] FindAll($scope, $condition) {
        $key = $condition.Property.ProgrammaticName.Split('.')[1] -replace 'Property$',''
        $found = @()
        foreach ($item in $this.Children) {
            $field = $item.Current[$key]
            if ($key -eq 'ControlType') { $field = $field.Id }
            if ($field -eq $condition.Value) { $found += $item }
            if ($scope -eq 'Descendants') { $found += $item.FindAll($scope, $condition) }
        }
        return $found
    }
}
class Walker {
    [object] GetParent($item) { return $item.Parent }
    [object] GetFirstChild($item) { return $item.Children[0] }
    [object] GetLastChild($item) { return $item.Children[-1] }
    [object] GetPreviousSibling($item) { return $item.Previous }
    [object] GetNextSibling($item) { return $item.Next }
}
function New-Node($type, $name, $children=@(), $role='', $value='', $help='') {
    $item = [Node]::new()
    $item.Current = @{Name=$name; Value=$value; HelpText=$help; LocalizedControlType=$role
                      ControlType=[Windows.Automation.ControlType]::$type}
    $item.Children = $children
    $prev = $null
    foreach ($child in $children) {
        $child.Parent = $item
        $child.Previous = $prev
        if ($prev) { $prev.Next = $child }
        $prev = $child
    }
    return $item
}

$id = '22222222-2222-4222-8222-222222222222'
$url = 'https://claude.ai/chat/11111111-1111-4111-8111-111111111111'
$link = New-Node Hyperlink 'Project' -value "https://claude.ai/project/$id"
$rename = New-Node Button 'Test, 채팅 이름 바꾸기'
$tools = New-Node ToolBar '페이지 도구' @((New-Node Group '' @($link, $rename)))
$user = New-Node Group '2개 메시지 중 1번째' @(
    New-Node Text '입력 내용: First.' -role '제목'
    New-Node Group '' @((New-Node Text 'First. Second.'))
    New-Node Button '메시지 작업 표시'
    New-Node Group ''
) -role '문서'
$clock = New-Node Text '' @((New-Node Text '오후 1:53')) -role 'time' -help '2026. 12. 21. 오후 1:53:40'
$reply = New-Node Group '2개 메시지 중 2번째' @(
    New-Node Text 'Claude 응답: Answer' -role '제목'
    New-Node Group '' @((New-Node Text 'Answer'))
    New-Node ToolBar '메시지 작업' @($clock)
) -role '문서'
$feed = New-Node Group '채팅 메시지' @($user, $reply) -role '피드'
$other = New-Node Hyperlink 'Sidebar' -value 'https://claude.ai/project/33333333-3333-4333-8333-333333333333'
$doc = New-Node Document 'Test - Claude' @($other, $tools, $feed) -value $url
$request = @{projects=@($id); urls=@(); listProjects=@(); checkPrompt=$true}
$result = ReadChat $request @($doc) ([Walker]::new())
$first = $user.Children[1].Children[0]
$first.Next = New-Node Hyperlink 'more'
$mixed = ReadChat $request @($doc) ([Walker]::new())
$first.Next = $null
$clock.Current.HelpText = ''
$undated = ReadChat $request @($doc) ([Walker]::new())
$rename.Current.Name = 'Test, Previous, 채팅 이름 바꾸기'
$stale = ReadChat $request @($doc) ([Walker]::new())
ConvertTo-Json -Compress -Depth 5 -InputObject @{result=$result; mixed=$mixed; undated=$undated; stale=($null -ne $stale)}
"""


@unittest.skipUnless(os.name == 'nt', 'Claude Desktop uses Windows UI Automation')
class ClaudeTitleReaderTests(unittest.TestCase):
    def test_grouped_question_and_reply_time(self):
        shell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
        command = base64.b64encode(FIXTURE.encode('utf-16-le')).decode('ascii')
        proc = subprocess.run([str(shell), '-NoProfile', '-NonInteractive', '-EncodedCommand', command],
                              cwd=Path(__file__).resolve().parents[1], stdin=subprocess.DEVNULL,
                              capture_output=True, encoding='utf-8', timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        observation = json.loads(proc.stdout)
        self.assertFalse(observation['stale'])
        self.assertIsNone(observation['mixed']['prompt_hash'])
        self.assertIsNone(observation['undated']['prompt_hash'])
        sample = observation['result']
        self.assertTrue(sample)
        self.assertEqual(sample['project'], '22222222-2222-4222-8222-222222222222')
        self.assertEqual(sample['url'], 'https://claude.ai/chat/11111111-1111-4111-8111-111111111111')
        self.assertEqual(sample['title'], 'Test')
        self.assertEqual(sample['prompt_hash'], hashlib.sha256(b'First. Second.').hexdigest())
        self.assertIsNone(sample['prompt_time'])
        self.assertEqual(datetime.fromisoformat(sample['reply_time']), datetime(2026, 12, 21, 13, 53, 40).astimezone())
        self.assertNotIn('Second.', proc.stdout)
        self.assertNotIn('Answer', proc.stdout)
