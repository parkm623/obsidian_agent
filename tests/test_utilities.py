import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path


class NoteUtilityTests(unittest.TestCase):
    def test_note_path_sanitizes_nested_titles_and_rejects_empty_paths(self):
        from obsidian_agent.notes import note_path

        vault_path = Path("vault").resolve()

        self.assertEqual(note_path("Projects/Bad:Name", vault_path), vault_path / "Projects" / "Bad_Name.md")

        with self.assertRaises(ValueError):
            note_path("../", vault_path)

    def test_extract_tags_and_links_from_markdown(self):
        from obsidian_agent.notes import extract_links, extract_tags

        content = (
            "---\n"
            "tags:\n"
            "  - frontmatter\n"
            "---\n\n"
            "Body has #inline/tag and [[Project Alpha|Alpha]] plus [[Daily Note]]."
        )

        self.assertEqual(extract_tags(content), ["frontmatter", "inline/tag"])
        self.assertEqual(extract_links(content), ["Daily Note", "Project Alpha"])


class IndexUtilityTests(unittest.TestCase):
    def test_note_index_row_extracts_metadata(self):
        from obsidian_agent.index import note_index_row

        with tempfile.TemporaryDirectory() as temp_dir:
            vault_path = Path(temp_dir)
            note = vault_path / "Projects" / "Alpha.md"
            note.parent.mkdir()
            note.write_text("---\ntags: [project]\n---\n\nSee [[Beta]] and #active.", encoding="utf-8")

            row = note_index_row(note, vault_path, "2026-06-18T00:00:00")

        self.assertEqual(row["path"], "Projects/Alpha.md")
        self.assertEqual(row["title"], "Projects/Alpha")
        self.assertEqual(row["tags"], '["active", "project"]')
        self.assertEqual(row["links"], '["Beta"]')
        self.assertRegex(row["content_hash"], r"^[0-9a-f]{64}$")

    def test_markdown_note_paths_respects_ignored_folders(self):
        from obsidian_agent.index import markdown_note_paths

        with tempfile.TemporaryDirectory() as temp_dir:
            vault_path = Path(temp_dir)
            (vault_path / "Keep.md").write_text("keep", encoding="utf-8")
            ignored = vault_path / "Archive"
            ignored.mkdir()
            (ignored / "Hidden.md").write_text("hidden", encoding="utf-8")

            paths = markdown_note_paths(vault_path, {"Archive"})

        self.assertEqual([path.name for path in paths], ["Keep.md"])


class SafetyUtilityTests(unittest.TestCase):
    def test_replace_heading_section_preserves_following_sections(self):
        from obsidian_agent.safety import replace_heading_section

        content = "# Title\nold intro\n\n## Details\nold details\n\n## Next\nkeep\n"

        replaced = replace_heading_section(content, "Details", "new details")

        self.assertIsNotNone(replaced)
        new_content, old_section = replaced
        self.assertIn("## Details\nold details\n", old_section)
        self.assertIn("## Details\nnew details\n\n## Next\nkeep\n", new_content)

    def test_create_backup_writes_metadata_and_audit(self):
        from obsidian_agent.safety import create_backup, list_audit_entries, list_backups

        with tempfile.TemporaryDirectory() as temp_dir:
            vault_path = Path(temp_dir) / "vault"
            backup_path = vault_path / ".obsidian_agent" / "backups"
            audit_log_path = vault_path / ".obsidian_agent" / "audit.log"
            note = vault_path / "Projects" / "Alpha.md"
            note.parent.mkdir(parents=True)
            note.write_text("body", encoding="utf-8")

            metadata = create_backup(note, vault_path, backup_path, audit_log_path, "checkpoint")
            backups = list_backups(backup_path, "Projects/Alpha")
            audit_entries = list_audit_entries(audit_log_path)

        self.assertEqual(metadata["title"], "Projects/Alpha")
        self.assertEqual(backups[0]["backup_id"], metadata["backup_id"])
        self.assertEqual(audit_entries[0]["action"], "backup_note")
        self.assertEqual(audit_entries[0]["reason"], "checkpoint")


class ServiceUtilityTests(unittest.TestCase):
    def test_build_note_graph_finds_missing_and_orphan_notes(self):
        from obsidian_agent.services import (
            build_note_graph,
            find_missing_links_in_graph,
            find_orphan_notes_in_graph,
        )

        notes = [
            {"title": "A", "path": "A.md", "tags": [], "links": ["B", "Missing"]},
            {"title": "B", "path": "B.md", "tags": [], "links": []},
            {"title": "C", "path": "C.md", "tags": [], "links": []},
        ]

        graph = build_note_graph(notes, include_unresolved=True)

        self.assertEqual(find_missing_links_in_graph(graph), [{"target": "Missing", "sources": ["A"]}])
        self.assertEqual(find_orphan_notes_in_graph(build_note_graph(notes, include_unresolved=False)), ["C"])

    def test_rebuild_index_and_search_work_without_server_module(self):
        from obsidian_agent.index import connect, ensure_schema
        from obsidian_agent.services import rebuild_index, search_indexed_note_rows

        with tempfile.TemporaryDirectory() as temp_dir:
            vault_path = Path(temp_dir) / "vault"
            vault_path.mkdir()
            (vault_path / "Alpha.md").write_text("Roadmap discussion", encoding="utf-8")
            index_path = Path(temp_dir) / "index.sqlite3"
            connect_to_index = lambda: connect(index_path)

            rebuild_result = rebuild_index(connect_to_index, ensure_schema, vault_path, set())
            search_result = search_indexed_note_rows(connect_to_index, ensure_schema, "Roadmap")

        self.assertEqual(rebuild_result, "OK: indexed 1 notes.")
        self.assertEqual(search_result, [{"title": "Alpha", "path": "Alpha.md"}])
