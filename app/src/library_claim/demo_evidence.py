"""Freeze an actual fresh small live demo; never manufacture observations or video."""
import hashlib
import io
import json
import time
import zipfile
from .outputs import numeric_json
from .store import Conflict, utc_now


class DemoEvidence:
    def __init__(self, store):
        self.store=store
        self.starts={}

    def begin(self, device):
        state=self.store.create(device);sid=state['packet']['sweep']['id']
        started=utc_now();self.starts[sid]=time.perf_counter()
        marker={'label':'Small live demo — user-owned three-book setup','source':'user_owned_capture',
                'sweep_id':sid,'started_at':started,'baseline_revision':state['revision'],
                'baseline_book_count':0,'baseline_item_count':0,'declared_setup_book_count':3,
                'setup_count_basis':'user-declared setup, not independent ground truth','status':'started'}
        (self.store.root/sid/'demo_manifest.json').write_text(numeric_json(marker),encoding='utf-8')
        return {'state':state,'demo':marker}

    def finish(self, sid):
        # Validate the ID through the database before using it as a filesystem path.
        state=self.store.state(sid);directory=self.store.root/sid;path=directory/'demo_manifest.json'
        if not path.is_file():raise ValueError('This sweep was not started as a fresh demo')
        marker=json.loads(path.read_text(encoding='utf-8'))
        if marker['status']=='finished':return marker
        if sid not in self.starts:raise ValueError('Server restarted; monotonic demo duration unavailable. Retain this interrupted attempt separately.')
        packet=state['packet'];ended=utc_now();duration=time.perf_counter()-self.starts[sid]
        bundle=self.store.export(sid,all_frames=True)
        if self.store.state(sid)['revision']!=state['revision']:raise Conflict('Inventory changed while freezing the demo')
        with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
            exported=json.loads(archive.read('claim_packet.json'))
            transcript=json.loads(archive.read('transcript.json'))
            telemetry=json.loads(archive.read('telemetry.json'))
        marker.update({'status':'finished','finished_at':ended,'elapsed_seconds':round(duration,3),
            'timing_definition':'server monotonic time from fresh-demo creation to finish request; not speech latency',
            'final_revision':state['revision'],'observed_book_candidates':len(packet['books']),
            'observed_item_candidates':len(packet['items']),'saved_frame_count':len(exported['frames']),
            'user_transcript_turns':sum(t['speaker']=='user' for t in transcript),
            'agent_transcript_turns':sum(t['speaker']=='agent' for t in transcript),
            'manual_amendments':sum(a['actor']=='manual' for a in packet['amendments']),
            'voice_amendments':sum(a['actor']=='voice' for a in packet['amendments']),
            'manual_statement_sources':sum(s['basis']=='user' and not s.get('source_turn_id') for s in packet['observation_sources']),
            'telemetry_events':len(telemetry),'sdk_usage_snapshots':sum(bool(e.get('usage')) for e in telemetry),
            'cost':None,'cost_reason':'No SDK monetary billing amount available',
            'unedited_video':'Not recorded by this feature. Preserve an external continuous screen/camera recording to demonstrate an unedited live run.',
            'scope':'Small live functional demo only; not a 60-book real-room accuracy evaluation.'})
        output=io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(bundle)) as source,zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as target:
            for name in source.namelist():target.writestr(name,source.read(name))
            target.writestr('demo_manifest.json',numeric_json(marker))
            target.writestr('DEMO_README.txt',marker['label']+'\n'+marker['scope']+'\n'+marker['unedited_video']+'\nThis is a frozen copy. Later sweep edits do not alter this bundle.\n')
        payload=output.getvalue();(directory/'small-live-demo.zip').write_bytes(payload)
        marker['bundle_sha256']=hashlib.sha256(payload).hexdigest()
        path.write_text(numeric_json(marker),encoding='utf-8');self.starts.pop(sid,None)
        return marker

    def bundle_path(self,sid):
        self.store.state(sid)
        path=self.store.root/sid/'small-live-demo.zip'
        if not path.is_file():raise KeyError('Demo not finished')
        return path
