"""Read and export source conversations without a model or synthesized state."""
import re
from pathlib import Path
from obsidian_agent.record_store import RecordStore
from obsidian_agent.record_io import read_json, checked, encoded
from obsidian_agent.message_origin import classify_messages
from obsidian_agent.history_scope import scope_review_required
from obsidian_agent.conversation_view import build_conversations, current_messages, map_markdown_prose, service_name
from obsidian_agent.conversation_excerpts import is_excerpt, excerpt_state


def snapshot(vault, project_id):
    store=RecordStore(vault,project_id)
    rows=[store.read(r['record_id'])[0] for r in store.list()]
    path=store.root/'views.json'
    manifest=read_json(path) if path.exists() else {'files':{},'messages':{}}
    classification=classify_messages(rows)
    hub=(store.area/'프로젝트').relative_to(store.vault).as_posix()
    files,_,catalog=build_conversations(store,rows,manifest,classification,hub)
    for entry in catalog:
        entry['note_path']=manifest.get('files',{}).get(entry['note_path'],{}).get('actual_path',entry['note_path'])
    files={manifest.get('files',{}).get(path,{}).get('actual_path',path):body for path,body in files.items()}
    return store,rows,classification,files,catalog


def list_conversations(vault,project_id):
    return snapshot(vault,project_id)[4]


def link_continuation(vault, project_id, continuation_id, original_id):
    from obsidian_agent.shared_work import project_lock
    from obsidian_agent.record_views import project_records
    with project_lock(vault, '_mcp_chat_' + project_id):
        store, rows, _, _, catalog = snapshot(vault, project_id)
        if not store.registry.get(project_id)['enabled']:
            raise ValueError('Project recording is stopped')
        if continuation_id == original_id:
            raise ValueError('Select two different conversations')
        by_id = {c['conversation_id']: c for c in catalog}
        original = by_id.get(original_id)
        if not original:
            raise ValueError('Select an existing original conversation in this project')
        if continuation_id not in original['continuation_ids']:
            child = by_id.get(continuation_id)
            if not child:
                raise ValueError('Continuation is missing or already linked elsewhere')
            with_messages = {r['record_id'] for r in rows if r['source']['messages'] or is_excerpt(r['source'])}
            def anchor(chat):
                return next(rid for rid in chat['records'] if rid in with_messages)
            link = dict(original_record=anchor(original), continuation_record=anchor(child))
            store.append(encoded(link), dict(kind='conversation_link', client='obsidian', session_id=continuation_id,
                         event_name='LinkContinuation', event_id=original_id, messages=[],
                         coverage=['explicit_continuation'], **link))
    return project_records(vault, project_id)


def read_conversation(vault,project_id,conversation_id,cursor=None,max_chars=12000):
    if type(max_chars) is not int or not 512<=max_chars<=50000:
        raise ValueError('max_chars must be 512..50000')
    after=(0,0,0)
    if cursor is not None:
        if not isinstance(cursor,str) or not re.fullmatch(r'\d+:\d+:\d+',cursor):
            raise ValueError('Invalid conversation cursor')
        after=tuple(map(int,cursor.split(':')))
    store,rows,classification,_,catalog=snapshot(vault,project_id)
    conversation=next((c for c in catalog if c['conversation_id']==conversation_id or conversation_id in c['continuation_ids']),None)
    if not conversation:
        raise ValueError('Conversation not found in selected project')
    selected=set(conversation['records'])
    records=[r for r in rows if r['record_id'] in selected]
    candidates=[]
    for position, row, msg in current_messages(records):
        if scope_review_required(row):
            continue
        if msg['role'] not in ('user','assistant','source') or classification[(row['record_id'],msg['message_id'])]['excluded_from_context']:
            continue
        if position >= after[:2]:
            candidates.append((position,row,msg))
    if any(is_excerpt(r['source']) for r in records):
        from obsidian_agent.conversation_view import group_conversations
        for group in group_conversations(records,{}).values():
            for row,i,pair in excerpt_state(group)[0]:
                for offset,(role,field) in enumerate((('user','question'),('assistant','answer'))):
                    if role=='user' and pair.get('question_already_visible'):
                        continue
                    position = row['sequence'], i*2 + offset
                    if position >= after[:2]:
                        msg = dict(message_id=f'excerpt-{i}-{role}',role=role,text=pair[field])
                        candidates.append((position,row,msg))
        candidates.sort(key=lambda item:item[0])
    result=[]
    remaining=max_chars
    next_cursor=None
    for (sequence,i),row,msg in candidates:
        offset=after[2] if (sequence,i)==after[:2] else 0
        if offset>len(msg['text']):
            raise ValueError('Cursor outside message')
        if remaining==0 or len(result)>=100:
            next_cursor=f"{sequence}:{i}:{offset}"
            break
        text=msg['text'][offset:offset+remaining]
        complete=offset+len(text)==len(msg['text'])
        result.append(dict(record_id=row['record_id'],message_id=msg['message_id'],role=msg['role'],
            text=text,service=service_name(row['source']),received_at=row['received_at'],source_time=msg.get('source_time'),
            phase=row['source']['event_name'],text_offset=offset,complete=complete,
            supersedes_record_id=msg.get('supersedes_record_id') or row['source'].get('supersedes_record_id'),
            content_status='present' if msg['text'].strip() else msg.get('content_status', 'missing_or_unknown')))
        remaining-=len(text)
        if not complete:
            next_cursor=f"{sequence}:{i}:{offset+len(text)}"
            break
    return dict(conversation=conversation,messages=result,next_cursor=next_cursor,
                complete_transcript_verified=False,coverage='received source messages only')


def export_conversations(vault,project_id,destination):
    destination=Path(destination)
    if not destination.is_absolute() or destination.exists():
        raise ValueError('A new absolute export directory is required')
    checked(Path(destination.anchor),destination)
    store,_,_,files,catalog=snapshot(vault,project_id)
    destination.mkdir(parents=True)
    mapping={}
    used=set()
    for c in catalog:
        name=Path(c['note_path']).name
        base=Path(name).stem
        number=2
        while name.casefold() in used:
            name=f'{base} ({number}).md'
            number+=1
        used.add(name.casefold())
        mapping[c['note_path'][:-3]]='conversations/'+name
    hub=(store.area/'프로젝트').relative_to(store.vault).as_posix()
    mapping[hub]='../index.md'
    index=['# '+store.registry.get(project_id)['project_name'],'','사용자와 AI의 수집된 대화입니다. 자동 해석·요약은 포함하지 않습니다.','']
    written=[]
    for c in catalog:
        target=destination/mapping[c['note_path'][:-3]]
        target.parent.mkdir(parents=True,exist_ok=True)
        source=checked(store.vault,store.vault/c['note_path'])
        text=source.read_text(encoding='utf-8') if source.exists() else files[c['note_path']]
        def link(match):
            address,label=match[1],match[2] or match[1].rsplit('/',1)[-1]
            base,sep,anchor=address.partition('#')
            if base not in mapping:
                return label+' (원래 보관소의 연결)'
            path=mapping[base]
            if base!=hub:
                path=Path(path).name
            return '['+label+'](<'+path+(sep+anchor if sep else '')+'>)'
        text=map_markdown_prose(text, lambda prose: re.sub(r'\[\[([^\]|]+)(?:\|([^\]]+))?\]\]',link,prose))
        target.write_text(text,encoding='utf-8')
        rel=target.relative_to(destination).as_posix()
        index.append('- ['+c['title']+'](<'+rel+'>) · '+c['service'])
        written.append(rel)
    (destination/'index.md').write_text('\n'.join(index)+'\n',encoding='utf-8')
    return dict(directory=str(destination),files=['index.md']+written,complete_transcript_verified=False)
