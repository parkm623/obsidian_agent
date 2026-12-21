"""Resolve a client at the input boundary without changing any bindings."""
import os
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

import anyio
from mcp import McpError, types

from obsidian_agent.daily_chat import daily_enabled, new_context_key, read_note_context
from obsidian_agent import desktop_relay
from obsidian_agent.mcp_chat import McpChat
from obsidian_agent.project_identity import resolve_project
from obsidian_agent.record_io import read_json
from obsidian_agent.recording_policy import (
    DAILY_FOLLOWUP, DESKTOP_FOLLOWUP, FIRST_QUESTION, POLICY_REVISION, UNRESOLVED_NOTICE,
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

    def resolve():
        return resolve_project(vault, service, cwd=cwd, client_root=root,
                               source_project=source_project, project_id=project_id)

    registration = resolve()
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
        if conversation_key is None:
            conversation_key = new_context_key()

    def check_scope():
        if resolve() != registration or daily_enabled(vault) != daily:
            raise ScopeChanged('Project binding changed')

    result = dict(resolved=True, status='resolved', service=service, capture_mode=capture_mode,
                  project_id=pid, project_name=registration['project_name'],
                  cadence='daily' if daily else 'per_turn', policy_revision=POLICY_REVISION,
                  automatic_invocation_guaranteed=False)
    try:
        if daily:
            result.update(instructions=DAILY_FOLLOWUP if conversation_key is not None else FIRST_QUESTION,
                          relay_required=False)
            if conversation_key is not None:
                result['conversation_key'] = conversation_key
                workspace = settings.config.get('chat_context_workspaces', {}).get(pid, {}).get(service)
                result.update(read_note_context(vault, pid, conversation_key, service, query=query, force=force,
                                                state_workspace=workspace, check_scope=check_scope))
                if (service == 'claude' and capture_mode == 'mcp-chat' and source_project is not None
                        and not desktop_relay.is_desktop(conversation_key)):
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
                                      instructions=DESKTOP_FOLLOWUP + DAILY_FOLLOWUP)
        else:
            guide = chat.guide(capture_mode)
            result.update(instructions=guide['instructions'], relay_required=guide['relay_required'],
                          recording_ready=guide['recording_ready'])
        check_scope()
    except ScopeChanged:
        return unresolved()
    return result
