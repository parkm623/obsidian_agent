from datetime import date, datetime
from pathlib import Path
import re

from obsidian_agent.notes import frontmatter, note_name, note_path


REVIEW_ITEM = re.compile(r"^- \[ \] (?P<content>.*?)(?: \(source: (?P<source>.*?)\))?$")


def daily_note_title(day: str | None = None) -> str:
    if day is None or not day.strip():
        resolved = date.today().isoformat()
    else:
        resolved = date.fromisoformat(day.strip()).isoformat()
    return f"Daily/{resolved}"


def daily_note_body(day: str) -> str:
    return (
        f"# {day}\n\n"
        "## Inbox\n\n"
        "## Focus\n\n"
        "## Notes\n\n"
        "## Review\n"
    )


def create_daily_note(vault_path: Path, day: str | None = None) -> str:
    title = daily_note_title(day)
    resolved_day = title.split("/", 1)[1]
    file_path = note_path(title, vault_path)
    if file_path.exists():
        return f"OK: daily note '{title}' already exists."

    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(frontmatter(["daily"]) + daily_note_body(resolved_day), encoding="utf-8")
    return f"OK: created daily note '{title}'."


def capture_inbox(vault_path: Path, content: str, source: str = "") -> str:
    clean_content = content.strip()
    if not clean_content:
        return "ERROR: inbox content is required."

    file_path = note_path("Inbox", vault_path)
    file_path.parent.mkdir(parents=True, exist_ok=True)

    if not file_path.exists():
        file_path.write_text(frontmatter(["inbox"]) + "# Inbox\n\n", encoding="utf-8")

    timestamp = datetime.now().isoformat(timespec="minutes")
    clean_source = source.strip()
    source_text = f" (source: {clean_source})" if clean_source else ""
    needs_newline = file_path.stat().st_size > 0
    with file_path.open("a", encoding="utf-8") as inbox_file:
        if needs_newline:
            inbox_file.write("\n")
        inbox_file.write(f"- [{timestamp}] {clean_content}{source_text}\n")

    return "OK: captured inbox item."


def _ensure_review_queue(review_path: Path) -> None:
    if review_path.exists():
        return
    review_path.write_text(
        frontmatter(["review"]) + "# Review Queue\n\n## Pending\n\n",
        encoding="utf-8",
    )


def add_review_item(vault_path: Path, content: str, source: str = "") -> str:
    clean_content = content.strip()
    if not clean_content:
        return "ERROR: review content is required."

    review_path = note_path("Review Queue", vault_path)
    review_path.parent.mkdir(parents=True, exist_ok=True)
    _ensure_review_queue(review_path)

    clean_source = source.strip()
    source_text = f" (source: {clean_source})" if clean_source else ""
    with review_path.open("a", encoding="utf-8") as review_file:
        review_file.write(f"- [ ] {clean_content}{source_text}\n")

    return "OK: added review item."


def list_review_queue(vault_path: Path) -> list[dict[str, object]]:
    review_path = note_path("Review Queue", vault_path)
    if not review_path.exists():
        return []

    items = []
    for line_number, line in enumerate(review_path.read_text(encoding="utf-8").splitlines(), start=1):
        match = REVIEW_ITEM.match(line.strip())
        if not match:
            continue
        items.append(
            {
                "content": match.group("content"),
                "source": match.group("source") or "",
                "line": line_number,
            }
        )

    return items


def complete_review_item(vault_path: Path, line: int) -> str:
    review_path = note_path("Review Queue", vault_path)
    if not review_path.exists():
        return "ERROR: review item line was not found."

    try:
        target_line = int(line)
    except (TypeError, ValueError):
        return "ERROR: review item line must be a number."

    lines = review_path.read_text(encoding="utf-8").splitlines()
    if target_line < 1 or target_line > len(lines):
        return "ERROR: review item line was not found."

    index = target_line - 1
    if not REVIEW_ITEM.match(lines[index].strip()):
        return "ERROR: review item line was not found."

    lines[index] = lines[index].replace("- [ ]", "- [x]", 1)
    review_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return f"OK: completed review item on line {target_line}."


# --- 프로젝트 메모리 (ai-vault taxonomy: brief / progress / playbook / decisions) ---
#
# 이 볼트 taxonomy와 문서 형식은 공유 볼트의 `AGENTS.md`와 `_templates/`를 따른다.
# 서버가 생성하는 문서가 사람이 손으로 쓴 문서와 구분되지 않도록 같은 섹션·헤딩을 쓴다.

# 진행 로그가 최신순으로 쌓이는 헤딩과, 아이디어가 모이는 헤딩.
PROGRESS_LOG_HEADING = "## 최근 로그 (최신이 위)"
PROGRESS_IDEA_HEADING = "## 아이디어 / 나중에"

INVALID_SLUG_CHARS = re.compile(r'[\\/*?:"<>|]')
SLUG_SEPARATORS = re.compile(r"\s+")
ADR_FILENAME = re.compile(r"^(\d{4})-")
MAX_SLUG_LENGTH = 48


def project_base_title(project_name: str) -> str:
    clean_name = project_name.strip()
    if not clean_name:
        raise ValueError("project name is required")
    return f"projects/{clean_name}"


def _doc_frontmatter(tags: list[str], status: str = "active") -> str:
    today = datetime.now().strftime("%Y-%m-%d")
    tags_yaml = "".join(f"\n  - {tag}" for tag in tags)
    return f"---\nstatus: {status}\nupdated: {today}\ntags:{tags_yaml}\n---\n\n"


def _brief_body(project_label: str) -> str:
    return (
        _doc_frontmatter(["project", "brief"])
        + f"# {project_label} — Brief\n\n"
        "## 한 줄 정의\n\n\n"
        "## 왜 (목적·동기)\n\n\n"
        "## 범위\n"
        "- 포함:\n"
        "- 제외 (하지 않을 것):\n\n"
        "## 제약\n"
        "- 기술 스택 / 버전 고정:\n"
        "- 마감·리소스·규정 제약:\n\n"
        "## 확정된 큰 결정 (요약)\n"
        "자세한 근거는 `decisions/` 참조. 여기엔 결론만.\n"
        "-\n"
    )


def _progress_body(project_label: str) -> str:
    return (
        _doc_frontmatter(["progress"])
        + f"# {project_label} — Progress\n\n"
        "## 현재 상태 (한 문단)\n\n\n"
        f"{PROGRESS_LOG_HEADING}\n\n"
        "## 지금 하는 일\n-\n\n"
        "## 다음 할 일\n-\n\n"
        f"{PROGRESS_IDEA_HEADING}\n-\n\n"
        "## 열린 질문 / 막힌 것\n-\n"
    )


def _playbook_body(project_label: str) -> str:
    return (
        _doc_frontmatter(["playbook"])
        + f"# {project_label} — AI 운용 플레이북\n\n"
        "## 이 프로젝트에서 AI를 다룰 때\n-\n\n"
        "## 자주 걸리는 함정\n-\n\n"
        "## 이 프로젝트만의 비관례적 패턴\n"
        "표준 도구(npm, pytest 등)가 아는 건 적지 말 것. 에이전트가 **알 수 없는 것**만.\n-\n\n"
        "## 검증 방법 (끝내기 전 돌릴 것)\n-\n"
    )


def _write_if_missing(path: Path, content: str) -> None:
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _decisions_dir(vault_path: Path, project_name: str) -> Path:
    base_title = project_base_title(project_name)
    # note_path 는 .md 를 붙이므로 폴더 경로는 부모에서 파생한다.
    marker = note_path(f"{base_title}/decisions/_", vault_path)
    return marker.parent


def create_project_workspace(vault_path: Path, project_name: str) -> str:
    base_title = project_base_title(project_name)
    project_label = base_title.split("/", 1)[1]

    _write_if_missing(note_path(f"{base_title}/brief", vault_path), _brief_body(project_label))
    _write_if_missing(note_path(f"{base_title}/progress", vault_path), _progress_body(project_label))
    _write_if_missing(note_path(f"{base_title}/playbook", vault_path), _playbook_body(project_label))

    decisions_dir = _decisions_dir(vault_path, project_name)
    decisions_dir.mkdir(parents=True, exist_ok=True)
    gitkeep = decisions_dir / ".gitkeep"
    if not gitkeep.exists():
        gitkeep.write_text("", encoding="utf-8")

    return f"OK: project workspace '{base_title}' is ready."


def _insert_under_heading(path: Path, heading: str, entry: str) -> None:
    """heading 바로 아래에 entry 를 끼워넣는다 (없으면 파일 끝에 헤딩째 추가)."""
    lines = path.read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(lines):
        if line.strip() == heading:
            lines.insert(index + 1, entry)
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            return

    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"\n{heading}\n{entry}\n")


def _timestamped_entry(content: str) -> str:
    timestamp = datetime.now().isoformat(timespec="minutes")
    return f"- [{timestamp}] {content}"


def log_project_update(vault_path: Path, project_name: str, content: str) -> str:
    clean_content = content.strip()
    if not clean_content:
        return "ERROR: project entry content is required."

    base_title = project_base_title(project_name)
    progress_path = note_path(f"{base_title}/progress", vault_path)
    if not progress_path.exists():
        create_project_workspace(vault_path, project_name)

    _insert_under_heading(progress_path, PROGRESS_LOG_HEADING, _timestamped_entry(clean_content))
    return "OK: logged project update."


def capture_project_idea(vault_path: Path, project_name: str, idea: str) -> str:
    clean_idea = idea.strip()
    if not clean_idea:
        return "ERROR: project entry content is required."

    base_title = project_base_title(project_name)
    progress_path = note_path(f"{base_title}/progress", vault_path)
    if not progress_path.exists():
        create_project_workspace(vault_path, project_name)

    _insert_under_heading(progress_path, PROGRESS_IDEA_HEADING, _timestamped_entry(clean_idea))
    return "OK: captured project idea."


def _decision_slug(decision: str) -> str:
    cleaned = INVALID_SLUG_CHARS.sub(" ", decision)
    cleaned = SLUG_SEPARATORS.sub("-", cleaned.strip()).strip("-").lower()
    if not cleaned:
        return "decision"
    return cleaned[:MAX_SLUG_LENGTH].strip("-") or "decision"


def _next_adr_number(decisions_dir: Path) -> int:
    highest = 0
    if decisions_dir.exists():
        for adr_file in decisions_dir.glob("*.md"):
            match = ADR_FILENAME.match(adr_file.name)
            if match:
                highest = max(highest, int(match.group(1)))
    return highest + 1


def _adr_body(number_text: str, decision: str, rationale: str) -> str:
    rationale_line = rationale.strip() or "(사유 미기재)"
    return (
        _doc_frontmatter(["adr"], status="accepted")
        + f"# ADR-{number_text}: {decision}\n\n"
        "## 맥락\n어떤 상황·문제 때문에 이 결정이 필요했는가.\n\n"
        f"## 결정\n{decision}\n\n"
        f"## 이유\n{rationale_line}\n\n"
        "## 결과 / 트레이드오프\n이 결정으로 감수하는 비용·제약. 나중에 뒤집으려면 무엇을 봐야 하는가.\n"
    )


def record_project_decision(
    vault_path: Path,
    project_name: str,
    decision: str,
    rationale: str = "",
) -> str:
    clean_decision = decision.strip()
    if not clean_decision:
        return "ERROR: project decision is required."

    base_title = project_base_title(project_name)
    if not note_path(f"{base_title}/brief", vault_path).exists():
        create_project_workspace(vault_path, project_name)

    decisions_dir = _decisions_dir(vault_path, project_name)
    decisions_dir.mkdir(parents=True, exist_ok=True)

    number_text = f"{_next_adr_number(decisions_dir):04d}"
    adr_path = note_path(
        f"{base_title}/decisions/{number_text}-{_decision_slug(clean_decision)}",
        vault_path,
    )
    adr_path.write_text(_adr_body(number_text, clean_decision, rationale), encoding="utf-8")

    relative = adr_path.relative_to(vault_path).as_posix()
    return f"OK: recorded decision ADR-{number_text} ({relative})."
