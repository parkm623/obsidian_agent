"""Resolve a client at the input boundary without changing any bindings."""
import os
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

import anyio
from mcp import McpError, types

from obsidian_agent.daily_chat import daily_enabled, new_context_key, read_note_context
from obsidian_agent import desktop_relay, project_note, sync_events
from obsidian_agent.mcp_chat import McpChat
from obsidian_agent.project_identity import auto_context_enabled, auto_save_enabled, resolve_project
from obsidian_agent.record_io import read_json
from obsidian_agent.recording_policy import (
    DESKTOP_FOLLOWUP, LOCAL_HOOKS_ONLY, POLICY_REVISION, UNRESOLVED_NOTICE, daily_followup,
)


class ScopeChanged(ValueError):
    pass


def unresolved():
    return dict(resolved=False, status='unresolved', policy_revision=POLICY_REVISION,
                instructions=UNRESOLVED_NOTICE)


async def client_workspace(ctx):
    """No roots capability means the caller must supply evidence. Never use os.getcwd()."""
    if ctx is None:
        return None
    capability = types.ClientCapabilities(roots=types.RootsCapability())
    if not ctx.session.check_client_capability(capability):
        return None
    with anyio.fail_after(2):
        roots = (await ctx.session.list_roots()).roots
    if not roots:
        return None  # A folderless client may still supply its exact native project ID.
    if len(roots) != 1:
        raise ValueError('A single client workspace is required')
    uri = urlsplit(str(roots[0].uri))
    if uri.scheme != 'file' or uri.netloc not in ('', 'localhost') or uri.query or uri.fragment:
        raise ValueError('Expected a local workspace')
    path = unquote(uri.path, errors='strict')
    if os.name == 'nt':
        if not re.match(r'^/[A-Za-z]:/', path):
            raise ValueError('Expected a local drive')
        path = path[1:]
    if not path.startswith('//') and Path(path).is_absolute():
        return path
    raise ValueError('Expected an absolute workspace')


async def identify(settings, service, *, ctx=None, cwd=None, source_project=None, project_id=None,
                   conversation_key=None, query='', force=False, capture_mode='mcp-chat', new_chat=False):
    if capture_mode not in ('code-hooks', 'mcp-chat'):
        raise ValueError('Use code-hooks or mcp-chat')
    if type(new_chat) is not bool:
        raise ValueError('new_chat must be a boolean')
    try:
        root = await client_workspace(ctx)
    except (TimeoutError, McpError, OSError, ValueError, anyio.EndOfStream, anyio.ClosedResourceError):
        return unresolved()
    vault = settings.vault_path

    def resolve(expected_id):
        return resolve_project(vault, service, cwd=cwd, client_root=root,
                               source_project=source_project, project_id=expected_id)

    registration = resolve(project_id)
    if registration is None:
        return unresolved()
    pid = registration['project_id']
    daily = daily_enabled(vault)
    chat = McpChat(vault, pid)
    if cwd is not None or root is not None:
        setup = chat.store._path('client-setup.json')
        if setup.exists() and service in read_json(setup).get('installed_clients', []):
            capture_mode = 'code-hooks'

    if new_chat:
        # A generated context key is never a service chat ID or a recording key.
        if not daily or source_project is None or capture_mode != 'mcp-chat':
            return unresolved()
        if not isinstance(query, str) or not query.strip():
            raise ValueError('Provide the first user question when starting a chat')

    if conversation_key is not None or new_chat:
        # A restore path alone cannot authorize a sync. Check the local binding
        # first and keep it pinned while the note and Drive update preferences.
        project_note.process_project_note(vault)
        if resolve(pid) is None:
            return unresolved()
        sync_events.before_chat(settings, service, conversation_key, new_chat=new_chat)
        registration = resolve(pid)
        if registration is None or daily_enabled(vault) != daily:
            return unresolved()
    if new_chat and conversation_key is None:
        conversation_key = new_context_key()
    save = auto_save_enabled(registration)
    restore = auto_context_enabled(registration)

    def check_scope():
        if resolve(pid) != registration or daily_enabled(vault) != daily:
            raise ScopeChanged('Project binding changed')

    result = dict(resolved=True, status='resolved', service=service, capture_mode=capture_mode,
                  project_id=pid, project_name=registration['project_name'],
                  auto_save=save, auto_context=restore,
                  cadence='daily' if daily else 'per_turn', policy_revision=POLICY_REVISION,
                  automatic_invocation_guaranteed=False)
    try:
        if daily:
            desktop = save and service == 'claude' and capture_mode == 'mcp-chat' and source_project is not None
            if capture_mode == 'code-hooks' or source_project is None:
                followup = LOCAL_HOOKS_ONLY
            else:
                followup = daily_followup(save, restore, needs_key=conversation_key is None and (restore or desktop))
            if not save:
                result['recording_ready'] = False
            result.update(instructions=followup, relay_required=False)
            if conversation_key is not None:
                result['conversation_key'] = conversation_key
                workspace = settings.config.get('chat_context_workspaces', {}).get(pid, {}).get(service)
                result.update(read_note_context(vault, pid, conversation_key, service, query=query, force=force,
                                                state_workspace=workspace, check_scope=check_scope))
                if desktop and not desktop_relay.is_desktop(conversation_key):
                    check_scope()
                    try:
                        key = desktop_relay.issue(chat, source_project, conversation_key)
                    except (OSError, ValueError):
                        # A read-only vault can still supply context, never permission to record.
                        key = None
                        result.update(recording_ready=False, recording_error='desktop_session_unavailable')
                    if key:
                        result.update(relay_key=key, relay_required=True, recording_ready=True,
                                      capture_cadence='per_turn', complete_transcript_verified=False,
                                      instructions=DESKTOP_FOLLOWUP + followup)
        else:
            guide = chat.guide(capture_mode)
            result.update(instructions=guide['instructions'], relay_required=guide['relay_required'],
                          recording_ready=guide['recording_ready'])
            # A per-turn client normally gets context from the write response.
            # With saving off, deliver it here without submitting a new message.
            if not save and restore and conversation_key is not None:
                from obsidian_agent.auto_context import automatic_context
                if (not isinstance(conversation_key, str) or not conversation_key.strip()
                        or len(conversation_key) > 512 or not isinstance(query, str)):
                    raise ValueError('A stable chat key and text query are required')
                result.update(automatic_context(chat.store, query, 8000))
        check_scope()
    except ScopeChanged:
        return unresolved()
    return result
