"""Keep a local Drive pause out of the shared, append-only sync history."""
from obsidian_agent import sync_log
from obsidian_agent.project_groups import ProjectGroups
from obsidian_agent.sync_records import record_key
from obsidian_agent.sync_settings import empty_settings, merge_settings, validate_settings


def pull_records(drive, state, paused):
    """Remember commit IDs, never paused transcript bytes or unverified receipt hashes."""
    deferred = state.pop('deferred', {})
    replay = {sha for sha, ids in deferred.items() if set(ids) - paused}
    for sha in replay:
        del deferred[sha]

    def remember(sha, batch):
        held = {record_key(item).split('/')[0] for item in batch} & paused
        if held:
            deferred[sha] = sorted(held.union(deferred.get(sha, ())))

    commits = state['commits']
    objects, records = sync_log.pull(drive, commits, state['scope'], replay=replay,
                                     on_packet=remember if paused else None)
    if deferred:
        state['deferred'] = deferred
    heads, remote = sync_log.remote_settings(commits)
    incoming = []
    for item in records:
        pid = record_key(item).split('/')[0]
        if pid not in remote['projects']:
            raise ValueError('Incoming record outside synchronized registrations')
        if pid not in paused:
            incoming.append(item)
    return objects, heads, remote, incoming


def _held_groups(paused, registries):
    # Membership or a default may have changed on either side. Keep both ends of
    # each affected default together so a pause cannot widen a local search scope.
    held = {g['group_id'] for data in registries for g in data['groups']
            if any(m['project_id'] in paused for m in g['members'])}
    defaults = [item for data in registries for item in data['defaults'].items()]
    while True:
        pids = {pid for pid, gid in defaults if gid in held}
        extra = {gid for pid, gid in defaults if pid in pids} - held
        if not extra:
            return held
        held.update(extra)


def _replace(settings, source, paused, held):
    """Use only source's paused registrations and associated settings."""
    def combine(left, right):
        return {**{k: v for k, v in left.items() if k not in paused},
                **{k: v for k, v in right.items() if k in paused}}

    result = dict(settings)
    for key in ('projects', 'mcp_chat'):
        result[key] = combine(settings[key], source[key])
    saved = (source['daily'] or {}).get('sources', {})
    if settings['daily'] is not None or paused.intersection(saved):
        sources = combine((settings['daily'] or {}).get('sources', {}), saved)
        result['daily'] = dict(schema=1, sources=sources)
    groups, defaults = [], {}
    for data, keep in ((settings['groups'], False), (source['groups'], True)):
        groups.extend(g for g in data['groups'] if (g['group_id'] in held) == keep)
        defaults.update((pid, gid) for pid, gid in data['defaults'].items() if (gid in held) == keep)
    result['groups'] = dict(schema=1, groups=sorted(groups, key=lambda g: g['group_id']), defaults=defaults)
    return validate_settings(result)


def merge_active(vault, state, local, remote, paused):
    """Merge only active settings. Retain the last shared ancestor for a later resume."""
    base = state.pop('merge_base', None)
    if base is None:
        base = state['commits'][state['head']]['settings'] if state['head'] else empty_settings()
    if not paused:
        merged = merge_settings(base, local, remote)
        return base, merged, merged

    states = base, local, remote
    held = _held_groups(paused, [ProjectGroups(vault)._load(), *(s['groups'] for s in states)])
    active = [_replace(s, empty_settings(), paused, held) for s in states]
    merged = merge_settings(*active)
    # Each side retains its own copy. Number reservations and policies remain vault-wide.
    ancestor, apply, publish = (_replace(merged, s, paused, held) for s in states)
    if ancestor != publish:
        state['merge_base'] = ancestor
    return active[0], apply, publish
