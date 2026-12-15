#!/usr/bin/env python3
"""Normalise human activity from agent transcripts, input history and read-only caches."""
import argparse, collections, datetime as dt, glob, json, os, re, sqlite3
from pathlib import Path
from contextlib import closing
from urllib.parse import unquote, urlparse

p = argparse.ArgumentParser()
p.add_argument('--config', required=True)
p.add_argument('--out', required=True)
p.add_argument('--hermes', action='append', default=[])
p.add_argument('--home', default=os.path.expanduser('~'))
p.add_argument('--codex-home')
p.add_argument('--grok-home')
p.add_argument('--agy-home')
a = p.parse_args()
cfg = json.load(open(a.config))
HOME = a.home
CODEX_HOME = Path(a.codex_home or os.environ.get('CODEX_HOME', f'{HOME}/.codex'))
GROK_HOME = Path(a.grok_home or os.environ.get('GROK_HOME', f'{HOME}/.grok')).expanduser()
AGY_HOME = Path(a.agy_home or os.environ.get('AGY_HOME', f'{HOME}/.gemini/antigravity-cli')).expanduser()
TZ = dt.timedelta(hours=cfg.get('tz_offset_hours', 0))
UTC = dt.timezone.utc
W0 = (dt.datetime.fromisoformat(cfg['period']['from']) - TZ).replace(tzinfo=UTC)
W1 = (dt.datetime.fromisoformat(cfg['period']['to']) + dt.timedelta(days=1) - TZ).replace(tzinfo=UTC)
AUTO = tuple(cfg.get('auto_prefixes', [])) + (
    'Chat from', '<task-notification', '<codex_internal_context', '↻ Automatic capacity retry',
    'This session is being continued from a previous conversation', 'Base directory for this skill:',
    '[Earlier usage-limit', '[Your previous response', '<realtime_delegation>', '<skill>',
)
AGENT_RX = {k: re.compile(v['agent'], re.I) for k, v in cfg['projects'].items() if v.get('agent')}
coverage = {'period': cfg['period'], 'sources': {}, 'codex': {}, 'warnings': []}


def instant(value, millis=False):
    try:
        if isinstance(value, (int, float)):
            return dt.datetime.fromtimestamp(value / (1000 if millis else 1), UTC)
        when = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
        return when.replace(tzinfo=UTC) if when.tzinfo is None else when.astimezone(UTC)
    except (TypeError, ValueError, OverflowError, OSError, AttributeError):
        return None


def in_window(value):
    when = value if isinstance(value, dt.datetime) else instant(value)
    return when is not None and W0 <= when < W1


def iso(when):
    return when.astimezone(UTC).isoformat().replace('+00:00', 'Z')


def auto(txt):
    return not txt or txt.lstrip().startswith(AUTO)


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        text = ' '.join(c['text'] for c in content if isinstance(c, dict)
                        and c.get('type') in ('text', 'input_text') and isinstance(c.get('text'), str))
        if not text and any(c.get('type') in ('image', 'input_image', 'localImage')
                            for c in content if isinstance(c, dict)):
            return '[User attached an image]'
        return text
    return ''


def human_text(txt):
    text = text_of(txt).strip()
    query = re.fullmatch(r'<user_query>(.*?)</user_query>', text, re.S)
    if query:
        text = query.group(1).strip()
    had_image = bool(re.search(r'<image\b|\[Image #\d+\]', text))
    text = re.sub(r'<image\b[^>]*>.*?</image>', '', text, flags=re.S)
    text = re.sub(r'\[Image #\d+\]', '', text).strip()
    text = re.sub(r'\[(\$[\w-]+)\]\([^)]*\)', r'\1', text)
    if not text and had_image:
        text = '[User attached an image]'
    if text.startswith('<send_user_message_question_reply>'):
        body = text[len('<send_user_message_question_reply>'):].split('</send_user_message_question_reply>', 1)[0]
        try:
            replies = json.loads(body)
            if isinstance(replies, dict):
                replies = replies.get('answers', [])
            text = '\n'.join(str(r['answer']) for r in replies if isinstance(r, dict) and 'answer' in r)
        except (TypeError, ValueError):
            return ''
    if text.startswith(('<command-name>', '<command-message>')):
        name = re.search(r'<command-name>(.*?)</command-name>', text, re.S)
        args = re.search(r'<command-args>(.*?)</command-args>', text, re.S)
        text = ' '.join(x.group(1) for x in (name, args) if x).strip()
    return '' if auto(text) else text


def hits(txt):
    return {k: len(r.findall(txt)) for k, r in AGENT_RX.items() if r.search(txt)}


def records(path, windowed=False):
    try:
        with open(path, errors='ignore') as f:
            for line in f:
                if windowed:
                    match = re.search(r'"timestamp"\s*:\s*"([^"]+)"', line[:600])
                    if match and not in_window(match.group(1)):
                        continue
                try:
                    record = json.loads(line)
                    if isinstance(record, dict):
                        yield record
                except (ValueError, TypeError):
                    continue
    except OSError:
        coverage['warnings'].append(f'Unable to read {Path(path).name}')


def session(tool, sid, cwd=None):
    return dict(tool=tool, id=sid, cwd=cwd, entry='human', branches=[], prompts=[], bhits=[], _inputs=[])


def add_prompt(s, value, txt, source, event_id=None):
    when = value if isinstance(value, dt.datetime) else instant(value)
    text = human_text(txt)
    if not in_window(when) or not text:
        return
    s['_inputs'].append((when, text, source, event_id))
    info = coverage['sources'].setdefault(source, {'records': 0, 'first': iso(when), 'last': iso(when), 'weeks': {}})
    info['records'] += 1
    info['first'], info['last'] = min(info['first'], iso(when)), max(info['last'], iso(when))
    local = when + TZ
    week = f'{local.isocalendar().year}-W{local.isocalendar().week:02d}'
    info['weeks'][week] = info['weeks'].get(week, 0) + 1


def finish(s, match_by_text=True):
    ranks = {'claude-history': 0, 'codex-history': 0, 'agy-history': 0, 'grok-history': 0, 'claude': 1, 'codex-rollout': 1,
             'agy': 1, 'codex-event': 2, 'codex-cache': 3}
    groups, by_text, by_id = [], collections.defaultdict(list), {}
    for when, text, source, event_id in sorted(s.pop('_inputs'), key=lambda x: (ranks.get(x[2], 1), x[0])):
        signature = ' '.join(text.split())
        group = by_id.get(event_id) if event_id else None
        if group is None and match_by_text:
            candidates = [g for g in by_text[signature] if
                          (g['when'] == when or source not in g['sources'])
                          and abs((g['when'] - when).total_seconds()) <= 60]
            if candidates:
                group = min(candidates, key=lambda g: abs((g['when'] - when).total_seconds()))
        if group is None:
            group = dict(when=when, text=text, sources=set())
            groups.append(group)
            by_text[signature].append(group)
        group['sources'].add(source)
        if event_id:
            by_id[event_id] = group
    s['prompts'] = [(iso(g['when']), g['text'][:800]) for g in sorted(groups, key=lambda g: g['when'])]
    s['sources'] = sorted({source for g in groups for source in g['sources']})
    s['branches'] = sorted(set(s['branches']))
    return s


def claude():
    sessions, transcripts = {}, set()
    for path in glob.glob(f'{HOME}/.claude/projects/*/*.jsonl'):
        sid = Path(path).stem
        s = sessions.setdefault(sid, session('claude', sid))
        for d in records(path, windowed=True):
            ts = d.get('timestamp')
            if not in_window(ts) or d.get('isSidechain') or d.get('type') not in ('user', 'assistant'):
                continue
            s['cwd'] = s['cwd'] or d.get('cwd')
            if d.get('gitBranch'):
                s['branches'].append(d['gitBranch'])
            transcripts.add(sid)
            if d['type'] == 'assistant':
                h = hits(json.dumps(d.get('message', {}).get('content', ''), ensure_ascii=False))
                if h:
                    s['bhits'].append((iso(instant(ts)), h))
                continue
            if d.get('isCompactSummary') or d.get('isMeta'):
                continue
            if d.get('turnOrigin') in ('peer', 'scheduled', 'task_notification', 'sdk', 'auto_continuation', 'subagent'):
                continue
            if d.get('promptSource') in ('system', 'sdk'):
                continue
            add_prompt(s, ts, d.get('message', {}).get('content'), 'claude', d.get('uuid'))
    for n, d in enumerate(records(f'{HOME}/.claude/history.jsonl')):
        ts = instant(d.get('timestamp'), millis=True)
        if not in_window(ts):
            continue
        sid = d.get('sessionId') or f'history-{n}'
        s = sessions.setdefault(sid, session('claude-history', sid, d.get('project')))
        s['cwd'] = s['cwd'] or d.get('project')
        text = d.get('display') or ''
        for v in (d.get('pastedContents') or {}).values():
            if isinstance(v, dict) and v.get('content'):
                text += ' ' + v['content']
        add_prompt(s, ts, text, 'claude-history')
    for sid, s in sessions.items():
        if sid not in transcripts:
            s['content_routed'] = True
        if s['_inputs'] or s['bhits']:
            yield finish(s)


def latest_db(pattern):
    paths = [path for path in CODEX_HOME.glob(pattern) if re.search(r'_(\d+)\.sqlite$', path.name)]
    return max(paths, key=lambda x: int(re.search(r'_(\d+)\.sqlite$', x.name).group(1))) if paths else None


def readonly(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)


def human_thread(meta):
    source = meta.get('source')
    if isinstance(source, dict) or source in ('exec', 'subagent') or (isinstance(source, str) and source.startswith('{')):
        return False
    if meta.get('originator') == 'codex_exec' or meta.get('attached_thread_parent_id'):
        return False
    return source in (None, 'vscode', 'cli', 'app') and meta.get('thread_source') in (None, 'user', 'voice_chat')


def thread_index():
    path = latest_db('state_*.sqlite')
    if path is None:
        return {}
    wanted = ('id', 'cwd', 'rollout_path', 'git_branch', 'source', 'thread_source', 'originator',
              'attached_thread_parent_id', 'created_at', 'updated_at')
    try:
        with closing(readonly(path)) as db:
            columns = {r[1] for r in db.execute('pragma table_info(threads)')}
            selected = [c for c in wanted if c in columns]
            if 'id' not in selected:
                raise ValueError('No thread identity column')
            return {r[0]: dict(zip(selected, r)) for r in db.execute('select ' + ','.join(selected) + ' from threads')}
    except (sqlite3.Error, OSError, ValueError):
        coverage['warnings'].append('Codex thread index unavailable; history without verified session identity is not attributed')
        return {}


def codex():
    metadata, sessions, active = thread_index(), {}, set()

    def get(sid):
        meta = metadata[sid]
        s = sessions.setdefault(sid, session('codex', sid, meta.get('cwd')))
        s['cwd'] = s['cwd'] or meta.get('cwd')
        branch = meta.get('git_branch') or (meta.get('git') or {}).get('branch')
        if branch:
            s['branches'].append(branch)
        return s

    paths = glob.glob(str(CODEX_HOME / 'sessions/*/*/*/*.jsonl'))
    paths += glob.glob(str(CODEX_HOME / 'archived_sessions/**/*.jsonl'), recursive=True)
    for path in paths:
        try:
            with open(path, errors='ignore') as f:
                first = json.loads(f.readline())
            if first.get('type') != 'session_meta':
                continue
            meta = first['payload']
        except (OSError, ValueError, KeyError):
            continue
        sid = meta.get('id') or meta.get('session_id') or Path(path).stem
        merged = dict(metadata.get(sid, {}))
        merged.update({k: v for k, v in meta.items() if v is not None})
        metadata[sid] = merged
        if not human_thread(merged):
            continue
        s = get(sid)
        for d in records(path, windowed=True):
            ts, pl = d.get('timestamp'), d.get('payload') or {}
            if not in_window(ts):
                continue
            if d.get('isCompactSummary') or pl.get('isCompactSummary') or pl.get('isMeta'):
                continue
            if pl.get('type') == 'user_message':
                add_prompt(s, ts, pl.get('message'), 'codex-event', pl.get('id'))
            elif pl.get('type') == 'message' and pl.get('role') == 'user':
                add_prompt(s, ts, pl.get('content'), 'codex-rollout', pl.get('id'))
            elif pl.get('role') == 'assistant' or pl.get('type') in ('function_call', 'custom_tool_call'):
                h = hits(json.dumps(pl, ensure_ascii=False))
                if h:
                    s['bhits'].append((iso(instant(ts)), h))
        if s['_inputs']:
            active.add(sid)
    unknown = 0
    for d in records(CODEX_HOME / 'history.jsonl'):
        ts, sid = instant(d.get('ts')), d.get('session_id')
        if not in_window(ts):
            continue
        meta = metadata.get(sid)
        if meta is None:
            unknown += 1
            continue
        if human_thread(meta):
            add_prompt(get(sid), ts, d.get('text'), 'codex-history')
            active.add(sid)
    for sid, meta in metadata.items():
        created, updated = instant(meta.get('created_at')), instant(meta.get('updated_at'))
        if human_thread(meta) and (created is None or updated is None or (created < W1 and updated >= W0)):
            active.add(sid)
    eligible = [sid for sid in active if human_thread(metadata[sid])]
    missing = sum(bool(metadata[sid].get('rollout_path')) and not Path(metadata[sid]['rollout_path']).is_file()
                  for sid in eligible)
    coverage['codex'].update(eligible_threads=len(eligible), missing_rollout_files=missing,
                             unmapped_history_records=unknown)
    cache = latest_db('thread_history_*.sqlite')
    if cache is not None:
        try:
            with closing(readonly(cache)) as db:
                columns = {r[1] for r in db.execute('pragma table_info(thread_items)')}
                if not {'thread_id', 'created_at_ms', 'item_json'} <= columns:
                    raise ValueError('Unsupported cached message schema')
                typed = " and item_type='userMessage'" if 'item_type' in columns else ''
                query = ('select created_at_ms,item_json from thread_items where thread_id=?'
                         + typed + ' and created_at_ms>=? and created_at_ms<?')
                for sid in eligible:
                    for ts, raw in db.execute(query, (sid, int(W0.timestamp() * 1000), int(W1.timestamp() * 1000))):
                        try:
                            item = json.loads(raw)
                        except (ValueError, TypeError):
                            continue
                        if item.get('type') != 'userMessage':
                            continue
                        add_prompt(get(sid), instant(ts, millis=True), item.get('content'), 'codex-cache', item.get('id'))
        except (sqlite3.Error, OSError, ValueError):
            coverage['warnings'].append('Codex cached user messages unavailable; remaining history coverage may be partial')
    for s in sessions.values():
        if s['_inputs'] or s['bhits']:
            yield finish(s)


def human_origin(*parts):
    for part in parts:
        if not isinstance(part, dict):
            continue
        meta = part.get('_meta')
        if isinstance(meta, dict) and not human_origin(meta):
            return False
        if any(part.get(key) for key in ('isCompactSummary', 'isMeta', 'isSidechain', 'isSimulatedMsg',
                                         'syntheticPrompt', 'hideFromScrollback', 'parentSessionId',
                                         'attached_thread_parent_id', 'parent_thread_id')):
            return False
        if part.get('source') in ('exec', 'subagent', 'scheduled', 'sdk') or isinstance(part.get('source'), dict):
            return False
        if part.get('thread_source') in ('subagent', 'guardian_review', 'agent_created_thread'):
            return False
        if part.get('turnOrigin') in ('peer', 'scheduled', 'task_notification', 'sdk', 'auto_continuation', 'subagent'):
            return False
        if part.get('promptSource') in ('system', 'sdk', 'peer', 'scheduled', 'subagent'):
            return False
    return True


def event_time(*parts):
    for part in parts:
        if not isinstance(part, dict):
            continue
        for key in ('timestamp', 'createdAt', 'agentTimestampMs'):
            value = part.get(key)
            when = instant(value, millis=isinstance(value, (int, float)) and abs(value) > 100_000_000_000)
            if when is not None:
                return when
    return None


GROK_QUEUE_DELAY = dt.timedelta(minutes=15)


def grok_near_window(when):
    return when is not None and W0 - GROK_QUEUE_DELAY <= when < W1 + GROK_QUEUE_DELAY


def grok_updates(path, cwd, info):
    prompts, seen, pending = [], set(), None
    in_scope = True
    resolved_cwd = Path(cwd).resolve()

    def flush():
        nonlocal pending
        if pending and pending['human'] and grok_near_window(pending['when']):
            text = ''.join(pending['chunks'])
            text = human_text(text or ('[User attached an image]' if pending['image'] else ''))
            if text:
                prompts.append((pending['when'], text))
        pending = None

    for d in records(path):
        params = d.get('params')
        update = params.get('update') if isinstance(params, dict) else None
        if not isinstance(update, dict):
            continue
        event = update.get('sessionUpdate')
        meta = params.get('_meta')
        if d.get('method') not in ('session/update', '_x.ai/session/update'):
            if event == 'user_message_chunk' and in_window(event_time(d, meta, update)):
                info['unknown_update_records'] += 1
            continue
        recorded_cwd = d.get('cwd') or params.get('cwd') or update.get('cwd')
        if isinstance(recorded_cwd, str):
            in_scope = Path(recorded_cwd).resolve() == resolved_cwd
            if not in_scope:
                info['cwd_mismatches'] += 1
        if not in_scope:
            flush()
            continue
        if event != 'user_message_chunk':
            if event in ('agent_message_chunk', 'agent_thought_chunk', 'tool_call', 'tool_call_update', 'turn_completed'):
                flush()
            continue
        event_id = meta.get('eventId') if isinstance(meta, dict) else None
        if isinstance(event_id, str) and event_id:
            if event_id in seen:
                continue
            seen.add(event_id)
        content = update.get('content')
        if not isinstance(content, dict):
            continue
        update_meta = update.get('_meta')
        index = update_meta.get('promptIndex') if isinstance(update_meta, dict) else None
        when = event_time(d, meta, update)
        if when is None:
            info['untimed_user_records'] += 1
        if pending is not None and pending['index'] != index:
            flush()
        if pending is None:
            pending = dict(index=index, when=when, chunks=[], image=False, human=True)
        pending['when'] = pending['when'] or when
        pending['human'] = pending['human'] and human_origin(d, params, update, content)
        if content.get('type') == 'text':
            pending['chunks'].append(text_of(content.get('text')))
        elif content.get('type') == 'image':
            pending['image'] = True
    flush()
    return prompts


def grok_reconcile(s, history, updates, info):
    by_text = collections.defaultdict(list)
    for index, (when, text) in enumerate(updates):
        by_text[' '.join(text.split())].append((when, index))
    matched = set()
    for index, (when, text) in enumerate(sorted(history)):
        candidates = by_text[' '.join(text.split())]
        nearest = min(
            ((abs(other - when), n) for other, n in candidates if n not in matched
             and abs(other - when) <= GROK_QUEUE_DELAY),
            default=None,
        )
        if nearest:
            matched.add(nearest[1])
        if not in_window(when):
            continue
        event_id = f'history:{index}'
        add_prompt(s, when, text, 'grok-history', event_id)
        if nearest:
            info['matched_prompts'] += 1
            add_prompt(s, *updates[nearest[1]], 'grok', event_id)
        else:
            info['history_only_prompts'] += 1
    for index, (when, text) in enumerate(updates):
        if index not in matched and in_window(when):
            info['stream_only_prompts'] += 1
            add_prompt(s, when, text, 'grok', f'update:{index}')


def grok():
    root = GROK_HOME / 'sessions'
    info = coverage['grok'] = {'store_present': root.is_dir(), 'transcript_files': 0, 'history_files': 0,
                               'untimed_user_records': 0, 'cwd_mismatches': 0, 'unmapped_history_records': 0,
                               'unknown_update_records': 0,
                               'matched_prompts': 0, 'history_only_prompts': 0, 'stream_only_prompts': 0,
                               'delegated_sessions': 0}
    if not root.is_dir():
        coverage['warnings'].append('Grok session store absent; human activity coverage is unavailable')
        return
    for workspace in sorted(root.iterdir()):
        if not workspace.is_dir():
            continue
        cwd = unquote(workspace.name)
        streams = {path.parent.name: path for path in workspace.glob('*/updates.jsonl')}
        info['transcript_files'] += len(streams)
        history_path = workspace / 'prompt_history.jsonl'
        history = collections.defaultdict(list)
        if history_path.is_file():
            info['history_files'] += 1
            for row in records(history_path):
                text = human_text(row.get('prompt'))
                if not text or not human_origin(row):
                    continue
                when = event_time(row)
                if when is None:
                    info['untimed_user_records'] += 1
                if not grok_near_window(when):
                    continue
                sid = row.get('session_id')
                if not cwd.startswith('/') or not isinstance(sid, str) or sid in ('', '.', '..') or '/' in sid:
                    info['unmapped_history_records'] += int(in_window(when))
                    continue
                history[sid].append((when, text))
        if not cwd.startswith('/'):
            continue
        for sid in sorted(streams.keys() | history.keys()):
            summary_path = workspace / sid / 'summary.json'
            if summary_path.is_file():
                try:
                    summary = json.loads(summary_path.read_text())
                except (OSError, ValueError):
                    coverage['warnings'].append('Unable to read Grok session provenance from summary.json')
                    summary = None
                if isinstance(summary, dict) and (summary.get('session_kind') in ('subagent', 'subagent_resume')
                                                  or not human_origin(summary)):
                    info['delegated_sessions'] += 1
                    continue
            updates = grok_updates(streams[sid], cwd, info) if sid in streams else []
            s = session('grok', sid, cwd)
            grok_reconcile(s, history.get(sid, []), updates, info)
            if s['_inputs']:
                yield finish(s, match_by_text=False)
    if info['untimed_user_records']:
        coverage['warnings'].append('Grok user records without input timestamps were excluded from hours')
    if info['cwd_mismatches']:
        coverage['warnings'].append('Grok records with cwd outside their project store were excluded from hours')
    if info['unmapped_history_records']:
        coverage['warnings'].append('Grok input history records could not be mapped to a session and workspace')
    if info['unknown_update_records']:
        coverage['warnings'].append('Grok user chunks used an unsupported update method; inspect the raw streams')


def cursor():
    root = Path(HOME) / '.cursor'
    paths = list(root.glob('projects/*/agent-transcripts/*.jsonl'))
    paths += list(root.glob('projects/*/agent-transcripts/*/*.jsonl'))
    opaque = list(root.glob('chats/*/*/store.db'))
    info = coverage['cursor'] = {'transcript_files': len(paths), 'opaque_cli_stores': len(opaque),
                                  'untimed_user_records': 0, 'unmapped_transcripts': 0}
    sessions, excluded = {}, set()
    for path in paths:
        if path.stem in excluded:
            continue
        s = sessions.setdefault(path.stem, session('cursor', path.stem))
        for d in records(path):
            if d.get('isSidechain') or d.get('parentSessionId') or d.get('thread_source') == 'subagent':
                sessions.pop(path.stem, None)
                excluded.add(path.stem)
                break
            message = d.get('message') or d
            if not isinstance(message, dict):
                continue
            s['cwd'] = s['cwd'] or d.get('cwd') or message.get('cwd')
            if message.get('role', d.get('role')) != 'user' or not human_origin(d, message):
                continue
            when = event_time(d, message)
            if when is None:
                info['untimed_user_records'] += 1
                continue
            add_prompt(s, when, message.get('content'), 'cursor-transcript', d.get('uuid') or d.get('id'))
        if not s['cwd']:
            info['unmapped_transcripts'] += 1
            s['content_routed'] = True
    cursor_composers(sessions, info, excluded)
    if opaque:
        coverage['warnings'].append('Cursor CLI SQLite stores are opaque; export timestamped conversations to recover their activity')
    if info['untimed_user_records']:
        coverage['warnings'].append('Cursor user records without input timestamps were excluded from hours')
    if info['unmapped_transcripts']:
        coverage['warnings'].append('Cursor transcript cwd unavailable; lossy project directory names require content routing')
    for s in sessions.values():
        if s['_inputs']:
            first = min(s['_inputs'], key=lambda x: x[0])[1]
            if first.startswith(('Act as ', 'Run exhaustive ', 'Review the latest commit ', 'You are one reviewer')):
                continue
            yield finish(s)


def cursor_composers(sessions, info, excluded):
    path = Path(HOME) / 'Library/Application Support/Cursor/User/globalStorage/state.vscdb'
    if not path.exists():
        path = Path(HOME) / '.config/Cursor/User/globalStorage/state.vscdb'
    if not path.exists():
        info['composer_store_present'] = False
        if not info['transcript_files'] and not info['opaque_cli_stores']:
            coverage['warnings'].append('Cursor conversation stores absent; human activity coverage is unavailable')
        return
    info['composer_store_present'] = True
    try:
        with closing(readonly(path)) as db:
            for key, val in db.execute("select key,value from cursorDiskKV where key>='composerData:' and key<'composerData;'"):
                try:
                    c = json.loads(val)
                except (TypeError, ValueError):
                    continue
                if (c.get('lastUpdatedAt') or c.get('createdAt') or 0) < W0.timestamp() * 1000:
                    continue
                sid = key.split(':', 1)[1]
                if sid in excluded or not human_origin(c):
                    sessions.pop(sid, None)
                    continue
                s = sessions.setdefault(sid, session('cursor', sid))
                s['cwd'] = s['cwd'] or c.get('cwd')
                repos = collections.Counter()
                for _, raw in db.execute("select key,value from cursorDiskKV where key>=? and key<?",
                                         (f'bubbleId:{sid}:', f'bubbleId:{sid};')):
                    if raw is None:
                        continue
                    text = raw if isinstance(raw, str) else raw.decode('utf8', 'ignore')
                    repos.update(re.findall(re.escape(HOME) + r'/[^/\s"]+/([A-Za-z0-9._-]+)', text[:100000]))
                    try:
                        d = json.loads(raw)
                    except (TypeError, ValueError):
                        continue
                    if d.get('type') != 1 or not human_origin(d):
                        continue
                    when = event_time(d)
                    if when is None:
                        info['untimed_user_records'] += 1
                    add_prompt(s, when, d.get('text') or text_of(d.get('images')), 'cursor')
                if repos and not s['cwd']:
                    s['cwd'] = str(Path(HOME) / 'www' / repos.most_common(1)[0][0])
                if s['_inputs']:
                    first = min(s['_inputs'], key=lambda x: x[0])[1]
                    if first.startswith(('Act as ', 'Run exhaustive ', 'Review the latest commit ', 'You are one reviewer')):
                        sessions.pop(sid, None)
                        continue
    except (sqlite3.Error, OSError):
        coverage['warnings'].append('Cursor composer database unavailable or unsupported; remaining coverage may be partial')


def agy_workspace_uri(uri):
    if not isinstance(uri, str) or not uri:
        return None
    parsed = urlparse(uri)
    if parsed.scheme == 'file':
        return unquote(parsed.path) or None
    return uri if uri.startswith('/') else None


def agy_user_text(content):
    text = text_of(content).strip()
    match = re.search(r'<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>', text, re.S)
    return match.group(1).strip() if match else text


def agy():
    paths = list((AGY_HOME / 'brain').glob('*/.system_generated/logs/transcript.jsonl')) if AGY_HOME.is_dir() else []
    history_path = AGY_HOME / 'history.jsonl'
    meta_path = AGY_HOME / 'cache/conversation_metadata.json'
    info = coverage['agy'] = {'store_present': AGY_HOME.is_dir(), 'transcript_files': len(paths),
                              'history_present': history_path.is_file(), 'untimed_user_records': 0}
    if not AGY_HOME.is_dir():
        coverage['warnings'].append('Antigravity session store absent; human activity coverage is unavailable')
        return
    meta_map = {}
    if meta_path.is_file():
        try:
            raw_meta = json.loads(meta_path.read_text(errors='ignore'))
            convs = raw_meta.get('conversations') if isinstance(raw_meta, dict) else None
            if isinstance(convs, dict):
                for cid, entry in convs.items():
                    if not isinstance(entry, dict):
                        continue
                    summary = entry.get('summary') if isinstance(entry.get('summary'), dict) else {}
                    uris = summary.get('WorkspaceURIs') or []
                    cwd = next((agy_workspace_uri(u) for u in uris if agy_workspace_uri(u)), None)
                    meta_map[cid] = {
                        'cwd': cwd,
                        'internal': bool(entry.get('is_internal') or summary.get('Internal')),
                    }
        except (OSError, ValueError):
            coverage['warnings'].append('Antigravity conversation metadata unavailable; workspace mapping may be partial')
    sessions, transcripts = {}, set()
    for path in paths:
        sid = path.parent.parent.parent.name
        meta = meta_map.get(sid, {})
        if meta.get('internal'):
            continue
        s = sessions.setdefault(sid, session('agy', sid, meta.get('cwd')))
        transcripts.add(sid)
        for d in records(path):
            rtype = d.get('type')
            if rtype == 'PLANNER_RESPONSE':
                when = instant(d.get('created_at')) or event_time(d)
                if in_window(when) and isinstance(d.get('content'), str):
                    h = hits(d['content'])
                    if h:
                        s['bhits'].append((iso(when), h))
                continue
            if rtype != 'USER_INPUT':
                continue
            if d.get('source') not in (None, 'USER_EXPLICIT') or not human_origin(d):
                continue
            when = instant(d.get('created_at')) or event_time(d)
            if when is None:
                info['untimed_user_records'] += 1
                continue
            step_id = f"step:{d['step_index']}" if d.get('step_index') is not None else None
            add_prompt(s, when, agy_user_text(d.get('content')), 'agy', step_id)
    if history_path.is_file():
        for n, d in enumerate(records(history_path)):
            ts = instant(d.get('timestamp'), millis=True)
            if not in_window(ts):
                continue
            sid = d.get('conversationId') or f'agy-history-{n}'
            meta = meta_map.get(sid, {})
            if meta.get('internal'):
                continue
            cwd = d.get('workspace') or meta.get('cwd')
            s = sessions.setdefault(sid, session('agy-history', sid, cwd))
            s['cwd'] = s['cwd'] or cwd
            add_prompt(s, ts, d.get('display'), 'agy-history')
    if info['untimed_user_records']:
        coverage['warnings'].append('Antigravity user records without input timestamps were excluded from hours')
    for sid, s in sessions.items():
        if sid not in transcripts:
            s['content_routed'] = True
        if s['_inputs'] or s['bhits']:
            yield finish(s)


def hermes():
    for path in a.hermes:
        d = json.load(open(path))
        s = session('hermes', Path(path).name, cfg.get('hermes_cwd', 'hermes'))
        s['content_routed'] = True
        for ts, text in d['prompts']:
            add_prompt(s, ts, text, 'hermes')
        if s['_inputs']:
            yield finish(s)


counts = collections.Counter()
with open(a.out, 'w') as out:
    for gen in (claude(), codex(), cursor(), grok(), agy(), hermes()):
        for s in gen:
            counts[s['tool']] += len(s['prompts'])
            out.write(json.dumps(s, ensure_ascii=False) + '\n')
for tool, count in sorted(counts.items()):
    print(f'{tool:15s} human prompts={count}')
coverage['normalized_prompts'] = dict(counts)
coverage['total_prompts'] = sum(counts.values())
Path(a.out + '.coverage.json').write_text(json.dumps(coverage, ensure_ascii=False, indent=2) + '\n')
