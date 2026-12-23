"""Restore a downloaded backup only after matching its trusted local SHA256."""
import argparse
import json
from pathlib import Path
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from obsidian_agent.record_io import checked, digest, encoded
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_views import locate_message
from obsidian_agent.record_context import build_context


def verify(archive, expected_sha256, output):
    archive, output = Path(archive), Path(output).absolute()
    checked(Path(output.anchor), output)
    if output.exists():
        raise ValueError('Restore output must not exist')
    if digest(archive.read_bytes()) != expected_sha256.lower():
        raise ValueError('Downloaded ZIP differs from the original backup')
    with zipfile.ZipFile(archive) as z:
        manifest = json.loads(z.read('manifest.json'))
        files = manifest['files']
        if len(z.namelist()) != len(files) + 1 or set(z.namelist()) != set(files) | {'manifest.json'}:
            raise ValueError('Unexpected or duplicate archive entry')
        payload = {}
        for name, info in files.items():
            target = checked(output, output / name)
            raw = z.read(name)
            if digest(raw) != info['sha256'] or len(raw) != info['size']:
                raise ValueError('Backup entry integrity mismatch')
            payload[target] = raw
    output.mkdir(parents=True)
    for target, raw in payload.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as handle:
            handle.write(raw)
        if digest(target.read_bytes()) != digest(raw):
            raise ValueError('Restored file integrity mismatch')
    store = RecordStore(output / 'vault', manifest['project_id'])
    result = store.verify()
    links = 0
    for row in store.list():
        for message in row['source']['messages']:
            locate_message(store.vault, store.project_id, row['record_id'], message['message_id'])
            links += 1
    store.rebuild_index()
    context = build_context(store.vault, store.project_id)
    result.update(archive_sha256=expected_sha256.lower(), files=len(files),
                  verified_message_links=links, context_sequence=context['through_sequence'],
                  context_nonempty=bool(context['text']), restored_vault=str(store.vault))
    (output / 'verification.json').write_bytes(encoded(result))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive')
    parser.add_argument('expected_sha256')
    parser.add_argument('output')
    args = parser.parse_args()
    print(json.dumps(verify(args.archive, args.expected_sha256, args.output), ensure_ascii=False, indent=2))
