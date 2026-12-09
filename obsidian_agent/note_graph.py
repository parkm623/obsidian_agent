"""Native Markdown graph; no independent entity store."""
import posixpath

def resolve_wiki_link(target: str, source_title: str, notes: list[dict[str, object]]) -> dict[str, object]:
    """Resolve a Markdown target conservatively; never select an ambiguous note."""
    original = target.split('|', 1)[0].split('#', 1)[0].strip().replace('\\', '/')
    if original.lower().endswith('.md'):
        original = original[:-3]
    titles = {str(note['title']) for note in notes}
    relative = original.startswith(('./', '../'))
    normalized = posixpath.normpath(posixpath.join(posixpath.dirname(source_title), original)) if relative else posixpath.normpath(original.lstrip('/'))
    candidates = []
    if relative or '/' in original or original.startswith('/'):
        if normalized in titles:
            candidates = [normalized]
        elif not relative and not original.startswith('/') and not normalized.startswith('../'):
            candidates = sorted(title for title in titles if title.endswith('/' + normalized))
    else:
        for note in notes:
            title = str(note['title'])
            if title.rsplit('/', 1)[-1] == original or original in note.get('aliases', []):
                candidates.append(title)
        candidates = sorted(set(candidates))
    resolved = len(candidates) == 1
    return {'target': candidates[0] if resolved else original, 'resolved': resolved,
            'ambiguous': len(candidates) > 1, 'candidates': candidates}


def build_note_graph(notes: list[dict[str, object]], include_unresolved: bool = True) -> dict[str, list[dict[str, object]]]:
    nodes = [
        {
            "id": note["title"],
            "path": note["path"],
            "tags": note["tags"],
        }
        for note in notes
    ]
    edges = []

    for note in notes:
        for link in note["links"]:
            resolution = resolve_wiki_link(link, str(note["title"]), notes)
            edge = {
                "source": note["title"],
                "target": resolution['target'],
                "resolved": resolution['resolved'],
            }
            if resolution['ambiguous']:
                edge.update(ambiguous=True, candidates=resolution['candidates'])
            if include_unresolved or edge["resolved"]:
                edges.append(edge)

    return {
        "nodes": sorted(nodes, key=lambda node: node["id"]),
        "edges": sorted(edges, key=lambda edge: (edge["source"], edge["target"])),
    }


def find_missing_links_in_graph(graph: dict[str, list[dict[str, object]]]) -> list[dict[str, object]]:
    sources_by_target: dict[str, set[str]] = {}

    for edge in graph["edges"]:
        if not edge["resolved"]:
            sources_by_target.setdefault(edge["target"], set()).add(edge["source"])

    return [
        {"target": target, "sources": sorted(sources)}
        for target, sources in sorted(sources_by_target.items())
    ]


def find_orphan_notes_in_graph(graph: dict[str, list[dict[str, object]]]) -> list[str]:
    note_ids = {node["id"] for node in graph["nodes"]}
    connected_ids = set()

    for edge in graph["edges"]:
        connected_ids.add(edge["source"])
        connected_ids.add(edge["target"])

    return sorted(note_ids - connected_ids)


