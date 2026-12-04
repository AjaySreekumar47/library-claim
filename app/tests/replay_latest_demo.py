"""Replay the user-supplied latest ZIP offline; preserve its original bytes.

Run from app/: .venv/Scripts/python.exe tests/replay_latest_demo.py <source.zip>
"""
import argparse
import asyncio
import hashlib
import io
import json
import tempfile
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from test_latest_demo import FIXTURE, replay
from library_claim.live import LiveBridge
from library_claim.store import Store


async def main(source, output, fixture_path=FIXTURE):
    fixture=json.loads(fixture_path.read_text(encoding='utf-8'))
    digest=hashlib.sha256(source.read_bytes()).hexdigest()
    if digest!=fixture['source_sha256']:raise ValueError('ZIP differs from the frozen latest-demo regression case')
    output.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(source) as original, tempfile.TemporaryDirectory() as temporary:
        images={e['frame']['ref']:original.read(e['frame']['saved_path']) for e in fixture['frames']}
        store=Store(Path(temporary));sid=store.create('OFFLINE latest-demo replay')['packet']['sweep']['id']
        messages=[]
        async def send(message):messages.append(message)
        bridge=LiveBridge(SimpleNamespace(send_json=send),store,sid,AsyncMock())
        steps=await replay(store,bridge,fixture,images)
        await bridge.speak_inventory_count()
        payload=store.export(sid)
        (output/'offline-replay-packet.zip').write_bytes(payload)
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            packet=json.loads(archive.read('claim_packet.json'))
        summary={'label':'Offline replay of latest user-owned export; not a fresh live run',
                 'offline_replay':'passed','next_live_run':'not_run',
                 'source_sha256':digest,'model_calls':0,'original_active_count':fixture['original_active_count'],
                 'steps':steps,'retained_books':len(packet['books']),'active_books':packet['totals']['book_count'],
                 'amendments':packet['amendments'],'spoken_summary':messages[-1]['summary'],
                 'method':'Original saved candidates/JPEGs and capture/persistence timestamps. Amendment replayed at original persistence time through LiveBridge. Replay IDs differ; original ZIP unchanged.'}
        (output/'result.json').write_text(json.dumps(summary,indent=2)+'\n',encoding='utf-8')
        assert [s['active'] for s in steps]==fixture.get('expected_active_counts',[3,3,2,2,2])
        assert len(packet['amendments'])==1
    assert hashlib.sha256(source.read_bytes()).hexdigest()==digest
    print('Offline replay: active counts '+', '.join(str(s['active']) for s in steps)+'; one voice amendment; API calls 0. Next live run: not run.')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path)
    parser.add_argument('--output',type=Path,default=Path('data/regressions/latest-demo'))
    parser.add_argument('--fixture',type=Path,default=FIXTURE)
    args=parser.parse_args();asyncio.run(main(args.source,args.output,args.fixture))
