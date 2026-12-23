"""Synthetic external account, two machines, no external services or application writes."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

from obsidian_agent import public_drive, public_setup, new_pc, sync_drive
from obsidian_agent.config import load_settings
from obsidian_agent.drive_backup import load_policy
from obsidian_agent.drive_sync import run_sync
from obsidian_agent.project_registry import ProjectRegistry
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_views import project_records
from obsidian_agent.record_io import digest
from tests.test_public_auth import CLIENT
from tests.test_drive_sync import Cloud
from tests.record_helpers import RecordCase


class BackupFiles:
    folder_id = 'archive'

    def __init__(self):
        self.data = {}

    def list_files(self):
        return [meta for _,meta in self.data.values()]

    def upload(self,name,path):
        raw = path.read_bytes()
        assert name not in self.data
        meta = dict(name=name,id='item'+str(len(self.data)),size=str(len(raw)),sha256Checksum=digest(raw),
                    ownedByMe=True,shared=False,trashed=False,parents=[self.folder_id])
        self.data[name]=(raw,meta)
        return meta


class PublicSetupTests(RecordCase):
    def setUp(self):
        super().setUp()
        self.cloud=Cloud()
        self.cloud.list_note_files=self.cloud.list_files
        self.public=dict(sync=self.cloud.folder_id,backup='archive',pair=self.cloud.folder_id)
        self.archives=BackupFiles()
        self.discover=self.enterContext(patch.object(public_drive,'list_pairs',return_value=[]))
        self.create=self.enterContext(patch.object(public_drive,'ensure_pair',return_value=self.public))
        self.connect=self.enterContext(patch.object(sync_drive,'connect',return_value=self.cloud))
        self.store=self.enterContext(patch.object(public_drive,'backup_store',return_value=self.archives))
        self.auth=self.enterContext(patch.object(sync_drive,'authorize_public',
                                                side_effect=lambda _id,p:p.write_bytes(b'grant')))
        self.private=self.enterContext(patch.object(sync_drive,'authorize_sync',side_effect=AssertionError))
        self.a=self.root/'machine-a'
        self.b=self.root/'machine-b'

    def session(self):
        s=self.enterContext(public_setup.PublicSession(self.root/'profiles',self.root,CLIENT))
        s.login()
        options=s.discover()
        self.assertEqual(len(options),1)
        s.inspect(options[0],lambda n:None)
        s.targets={'codex':s.profile/'app/settings.toml'}
        return s

    def new(self,session,folder=True):
        roots={'first':self.repo} if folder else {}
        return session.install(new_pc.Selection(self.a,roots,[],['codex'],False))

    def settings(self,session):
        self.enterContext(new_pc._environment(OBSIDIAN_AGENT_CONFIG=session.config,OBSIDIAN_VAULT_PATH=None))
        return load_settings(self.root)

    def test_new_user_empty_account_does_not_take_personal_vault(self):
        previous=self.registry.path.read_bytes()
        self.enterContext(patch.dict(os.environ,OBSIDIAN_AGENT_SYNC_ACCESS_TOKEN='private'))
        s=self.session()
        self.create.assert_not_called()
        self.assertFalse(self.a.exists())
        self.new(s,False)
        self.assertEqual(self.registry.path.read_bytes(),previous)
        self.assertEqual(ProjectRegistry(self.a).list(),[])
        self.assertEqual(self.cloud.writes,[])
        self.private.assert_not_called()
        self.create.assert_called_once_with(s.token,None)
        reg=ProjectRegistry(self.a).register(None,'first user selection',['claude'])
        self.assertEqual(reg['drive_backup']['folder_id'],'archive')
        self.assertEqual(load_policy(self.a)['automation_id'],'public-drive-v1')

    def test_selected_work_folder_registers_and_first_turn_syncs_and_backs_up(self):
        s=self.session()
        self.new(s)
        settings=self.settings(s)
        self.assertEqual(settings.config['drive_sync']['public_backup_folder_id'],'archive')
        reg=ProjectRegistry(self.a).list()[0]
        self.assertEqual(Path(reg['project_root']),self.repo)
        pid=reg['project_id']
        store=RecordStore(self.a,pid)
        store.append(b'{"text":"account A"}',self.source())
        project_records(self.a,pid)
        area=store.area
        (area/'private.md').write_bytes(b'not approved for notes')
        report=run_sync(settings,'save')
        self.assertEqual(report['status'],'synced',report)
        self.assertEqual(report['backup']['status'],'synced',report)
        self.assertEqual(report['backup']['uploaded'],1,report)
        self.assertEqual(self.connect.call_args.kwargs['public_backup_id'],'archive')
        self.assertEqual(self.connect.call_args.kwargs['token_file'],str(s.token))
        self.assertEqual(run_sync(settings,'save')['backup']['uploaded'],0)
        self.assertEqual(len([k for k in self.archives.data if k.endswith('.zip')]),1)
        self.discover.return_value=[self.public]
        s2=self.session()
        prev=dict(self.cloud.data)
        report=s2.install(new_pc.Selection(self.b,{},[],[],False))
        self.assertEqual(report['records'],1)
        self.assertEqual(self.cloud.data,prev)
        self.assertFalse((ProjectRegistry(self.b).area(pid)/'private.md').exists())
        self.assertEqual(RecordStore(self.b,pid).verified_rows(),store.verified_rows())
        self.assertNotEqual(s.token,s2.token)

    def test_invalid_path_and_wrong_policy_cannot_trigger_upload(self):
        s=self.session()
        self.a.mkdir()
        original=self.a/'mine.md'
        original.write_bytes(b'existing')
        with self.assertRaises(ValueError):
            self.new(s)
        self.assertEqual(original.read_bytes(),b'existing')
        self.create.assert_not_called()
        self.connect.assert_not_called()
        self.a=self.root/'empty'
        self.new(s)
        settings=self.settings(s)
        settings.config['drive_sync']['public_backup_folder_id']='other'
        self.connect.reset_mock()
        self.assertIn(run_sync(settings)['status'],('pending','blocked'))
        self.connect.assert_not_called()

    def test_zip_failure_is_reported_without_losing_sync(self):
        s=self.session()
        self.new(s)
        settings=self.settings(s)
        pid=ProjectRegistry(self.a).list()[0]['project_id']
        RecordStore(self.a,pid).append(b'{}',self.source())
        project_records(self.a,pid)
        self.store.side_effect=OSError('do-not-disclose')
        report=run_sync(settings,'save')
        self.assertEqual(report['status'],'synced')
        self.assertEqual(report['backup']['status'],'pending')
        self.assertNotIn('do-not-disclose',str(report))
        self.assertEqual(len(RecordStore(self.a,pid).verified_rows()),1)
