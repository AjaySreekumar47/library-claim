"""Explicit public-data download command; never run by offline tests or inference.

Downloads a fixed matched sample using HTTP ZIP ranges, not the full 1.4 GB archive.
"""
import argparse
import collections
import csv
import hashlib
import io
import json
from pathlib import Path
import zipfile
import httpx
from .public_image_eval import DEFAULT_ROOT, LABEL, now, write

COMMIT='24a16b1a93faaafab726e771143ba6f5a2c6c16c'
ARCHIVE='https://cvcuab-my.sharepoint.com/:u:/g/personal/allabres_cvc_uab_cat/ES2oBS5DuhROlKbHQIGS0akBQuG3KO_8c5QNd27QhZaYOg?e=Y6XTyz&download=1'


class RangeArchive(io.RawIOBase):
    def __init__(self,client,url,size):self.client,self.url,self.size,self.position=client,url,size,0
    def seekable(self):return True
    def tell(self):return self.position
    def seek(self,offset,whence=0):
        self.position=offset if whence==0 else self.position+offset if whence==1 else self.size+offset
        if not 0<=self.position<=self.size:raise ValueError('Invalid ZIP offset')
        return self.position
    def read(self,n=-1):
        n=self.size-self.position if n<0 else min(n,self.size-self.position)
        if n==0:return b''
        if n>50_000_000:raise ValueError('Refusing unexpectedly large ZIP member')
        start=self.position
        response=self.client.get(self.url,headers={'Range':f'bytes={start}-{start+n-1}'})
        expected=f'bytes {start}-{start+n-1}/{self.size}'
        if response.status_code!=206 or len(response.content)!=n or response.headers.get('content-range')!=expected:
            raise ValueError('Archive ranges unavailable; do not silently replace the frozen sample')
        self.position+=n
        return response.content


def fetch(root):
    if (root/'selection.json').exists():raise ValueError('Existing selection is immutable; use a separate directory for a new declared run')
    root.mkdir(parents=True,exist_ok=True)
    with httpx.Client(timeout=60,follow_redirects=True) as client:
        for local,remote in [('annotations.csv','data/annotations/library_books_annotations.csv'),('README.source.md','README.md'),('LICENSE.source.txt','LICENSE')]:
            response=client.get(f'https://raw.githubusercontent.com/llabres/library-dataset/{COMMIT}/{remote}');response.raise_for_status()
            (root/local).write_bytes(response.content)
        with client.stream('GET',ARCHIVE,headers={'Range':'bytes=-65557'}) as response:
            if response.status_code!=206:raise ValueError('Archive inaccessible or no range support; verify matched GitHub fallback before inference')
            size=int(response.headers['content-range'].split('/')[-1])
            write(root/'split-archive.json',{'status':response.status_code,'content_range':response.headers['content-range'],'url':ARCHIVE,'checked_at':now()})
        rows=list(csv.DictReader((root/'annotations.csv').open(encoding='utf-8-sig')));group=collections.defaultdict(list)
        for row in rows:group[row['image_name']].append(row)
        with zipfile.ZipFile(RangeArchive(client,ARCHIVE,size)) as archive:
            members={}
            for member in archive.infolist():
                name=Path(member.filename).name
                if name in group:
                    if name in members:raise ValueError('Ambiguous filename match')
                    members[name]=member
            eligible=[name for name in sorted(members) if not any(r['segmentation_merged_books']=='True' for r in group[name]) and any(r['not_book']=='False' for r in group[name])]
            selected=[];count=0
            for name in eligible:
                selected.append(name);count+=sum(r['not_book']=='False' for r in group[name])
                if count>=60:break
            selection={'label':LABEL,'frozen_at':now(),'repository_commit':COMMIT,'annotation_sha256':hashlib.sha256((root/'annotations.csv').read_bytes()).hexdigest(),
                'matched_image_count':len(members),'eligible_image_count':len(eligible),'selected_annotated_books':count,
                'selection_rule':'Lexicographically sorted exact-basename-matched split images, no merged-book rows, positive book-row count; shortest prefix reaching at least 60 book rows.',
                'images':[],'redistribution':'Local ignored third-party cache only; excluded from submission exports.'}
            (root/'inputs').mkdir(exist_ok=True)
            for name in selected:
                data=archive.read(members[name]);(root/'inputs'/name).write_bytes(data)
                selection['images'].append({'image_id':name,'archive_member':members[name].filename,'sha256':hashlib.sha256(data).hexdigest(),'bytes':len(data),
                    'annotated_book_rows':sum(r['not_book']=='False' for r in group[name]),'not_book_rows':sum(r['not_book']=='True' for r in group[name])})
            write(root/'selection.json',selection)
            write(root/'selected_annotations.json',[r for name in selected for r in group[name]])
            write(root/'archive_member_index.json',{name:m.filename for name,m in members.items()})
    print(f'Matched {len(members)} images; selected {len(selected)} images and {count} book annotation instances. No model calls.')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--root',type=Path,default=DEFAULT_ROOT)
    fetch(parser.parse_args().root)
