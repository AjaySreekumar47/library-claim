"""Offline original-JPEG replay, followed by a labelled synthetic voice extension."""
import argparse
import asyncio
import hashlib
import io
import json
import tempfile
import zipfile
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from library_claim.store import Store
from library_claim.live import LiveBridge
from test_latest_demo import replay
from test_bottle_first import FIXTURE,exclude_and_repeat


async def main(source,output):
    fixture=json.loads(FIXTURE.read_text())
    digest=hashlib.sha256(source.read_bytes()).hexdigest()
    if digest!=fixture['source_sha256']:raise ValueError('Not the frozen bottle-first export')
    output.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(source) as archive,tempfile.TemporaryDirectory() as directory:
        images={e['frame']['ref']:archive.read(e['frame']['saved_path']) for e in fixture['frames']}
        store=Store(Path(directory));sid=store.create('OFFLINE bottle-first regression')['packet']['sweep']['id']
        bridge=LiveBridge(NS(send_json=AsyncMock()),store,sid,AsyncMock())
        steps=await replay(store,bridge,fixture,images)
        original_replay=store.state(sid)['packet']
        assert [s['active'] for s in steps]==[0,3,3,3,3,3]
        assert len(original_replay['items'])==1 and not original_replay['amendments']
        (output/'captured-events-replay.zip').write_bytes(store.export(sid))
        state=await exclude_and_repeat(store,bridge,fixture,images[fixture['frames'][-1]['frame']['ref']])
        assert state['packet']['totals']['book_count']==2
        assert len(state['packet']['items'])==1 and len(state['packet']['amendments'])==1
        await bridge.speak_inventory_count()
        (output/'synthetic-exclusion-extension.zip').write_bytes(store.export(sid))
        report={'label':'Offline bottle-first regression; original capture has no voice exclusion',
                'source_sha256':digest,'offline_replay':'passed','next_live_run':'not_run','api_calls':0,
                'captured_event_steps':steps,'captured_event_final':{'active_books':3,'items':1,'voice_amendments':0},
                'synthetic_extension':{'label':'Synthetic voice exclusion and repeated final frame; not captured live behavior',
                    'active_books':2,'items':1,'voice_amendments':1,'amendment':state['packet']['amendments'][0]},
                'method':'Original saved JPEGs and candidate observations with original capture/analysis order; no recognition calls. New replay IDs; source ZIP unchanged.'}
        (output/'result.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    assert hashlib.sha256(source.read_bytes()).hexdigest()==digest
    print('Original JPEG replay: bottle retained; books 0,3,3,3,3,3. Synthetic exclusion extension: 2 active books, one voice amendment. API calls: 0.')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path)
    parser.add_argument('--output',type=Path,default=Path('data/regressions/bottle-first'))
    args=parser.parse_args();asyncio.run(main(args.source,args.output))
