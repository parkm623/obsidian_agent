"""Exercise the real settings form without starting a browser, touching a vault or connecting clients."""
from pathlib import Path
import tkinter as tk
from types import SimpleNamespace
import unittest

from obsidian_agent.new_pc_ui import Review, summary


class FormTests(unittest.TestCase):
    def test_fresh_drive_shows_scope_and_requires_explicit_note_selection(self):
        try:
            root = tk.Tk()
        except tk.TclError as err:
            self.skipTest(str(err))
        self.addCleanup(root.destroy)
        root.withdraw()
        home = Path.home()
        session = SimpleNamespace(home=home, public=True, targets={'codex':home/'.codex/config.toml'})
        data = dict(first_run=True, projects={'first':dict(project_name='첫 프로젝트',enabled=True,
                                                          clients=['codex','claude'])},
                    numbers=0, groups=0, project_numbers={}, note_projects=[])
        form = Review(root,session,data,{})
        labels = ' '.join(str(w.cget('text')) for w in form.winfo_children() if 'text' in w.keys())
        self.assertIn('비공개',labels)
        self.assertIn('ZIP',labels)
        self.assertIn('등록',labels)
        self.assertNotIn('복원',labels)
        picked = form.read()
        self.assertNotEqual(picked.vault,home/'Obsidian Agent Vault')
        self.assertEqual((picked.roots,picked.note_projects),({},[]))
        form.notes['first'].set(True)
        form.roots['first'].set(str(home/'work'))
        self.assertEqual(form.read().note_projects,['first'])

    def test_summary_distinguishes_pending_from_empty(self):
        base = dict(status='created',projects=0,groups=0,numbers=0,records=0,notes=0,links=0,panel=True,
                    clients=dict(installed=['codex'],errors={},hooks={}))
        self.assertIn('등록',summary(base))
        self.assertIn('대기',summary(dict(base,projects=1,initial_sync='pending')))

    def test_recommendations_do_not_grant_device_consent_without_the_confirm_action(self):
        try:
            root = tk.Tk()
        except tk.TclError as err:
            self.skipTest(str(err))
        self.addCleanup(root.destroy)
        root.withdraw()
        home = Path.home()
        session = SimpleNamespace(home=home, targets={'codex':home/'.codex/config.toml'})
        data = dict(projects={'a':dict(project_name='업무',enabled=True,clients=['codex']),
                              'b':dict(project_name='대화 전용',enabled=True,clients=['chatgpt']),
                              'c':dict(project_name='중지',enabled=False,clients=['claude'])},
                    numbers=5, groups=1, project_numbers={'b':2,'a':1}, note_projects=['a'])
        form = Review(root,session,data,{'a':home/'work'})
        root.update_idletasks()
        picked = form.read()
        self.assertEqual(picked.note_projects, ['a'])
        self.assertEqual(picked.roots, {'a':home/'work'})
        self.assertEqual(picked.clients, ['codex'])
        self.assertTrue(picked.hooks)
        form.notes['a'].set(False)
        form.roots['a'].set('')
        self.assertEqual(form.read().note_projects,[])
        self.assertEqual(form.read().roots, {})
        self.assertNotIn('b',form.roots)
        self.assertNotIn('c',form.roots)
        form.vault.set('')
        with self.assertRaises(ValueError):
            form.read()

    def test_partial_app_setup_cannot_look_like_a_successful_connection(self):
        report = dict(projects=3,groups=2,numbers=27,records=103,notes=5,links=23,panel=True,
                      clients=dict(installed=['codex'],errors={'claude':'conflict'},hooks={}))
        text = summary(report)
        self.assertIn('103', text)
        self.assertIn('claude', text.lower())
        self.assertIn('확인 필요', text)
