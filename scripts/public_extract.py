"""Measure extraction of a pinned, public manufacturer-document artifact."""
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
import time
from zipfile import ZipFile

def checksum(data):
    return sha256(data).hexdigest()

def digest(obj):
    return checksum(json.dumps(obj,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode())

class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden=[]
        self.blocks=[]
        self.cell_count=0
    def handle_starttag(self,tag,attrs):
        if tag in {'style','script','svg','noscript','template'}:
            self.hidden.append(tag)
        elif not self.hidden and tag in {'td','th'}:
            self.cell_count+=1
    def handle_endtag(self,tag):
        if self.hidden and self.hidden[-1]==tag:
            self.hidden.pop()
    def handle_data(self,text):
        if not self.hidden and text.strip():
            self.blocks.append(' '.join(text.split()))

UNITS=re.compile(r'(?<![\w.])[-+]?(?:\d+\.\d+|\d+)\s*(?:°C|µm|μm|mm|nm|mL|min|kPa|kHz|Hz|mA|mV|V|psi|bar)(?![\w])')

def extract(item):
    url,kind,raw=item
    cells=0
    if kind=='pdf':
        out=subprocess.run(['pdftotext','-layout','-enc','UTF-8','-','-'],input=raw,capture_output=True,check=True,timeout=30)
        parts=out.stdout.decode().split('\f')
        if parts and not parts[-1].strip(): parts.pop()
        pages=[' '.join(text.split()) for text in parts]
    elif kind=='html':
        parser=VisibleText()
        parser.feed(raw.decode('utf8',errors='replace'))
        parser.close()
        pages=[' '.join(parser.blocks)]
        cells=parser.cell_count
    else:
        raise ValueError(kind)
    terms=[(i,m.start(),m.end(),m.group()) for i,text in enumerate(pages,1) for m in UNITS.finditer(text)]
    return dict(url=url,kind=kind,bytes=len(raw),source_sha256=checksum(raw),pages=len(pages),
                text_characters=sum(map(len,pages)),normalized_text_sha256=digest(pages),html_table_cells=cells,
                numeric_unit_mentions=len(terms),located_mentions_sha256=digest(terms))

def inputs(path,pin):
    if checksum(path.read_bytes())!=pin: raise ValueError('Public artifact checksum mismatch')
    tasks=[];skip={}
    with ZipFile(path) as archive:
        entries={v['path']:v for v in json.loads(archive.read('SHA256_MANIFEST.json'))}
        def verified(name):
            data=archive.read(name); ent=entries[name]
            if len(data)!=ent['bytes'] or checksum(data)!=ent['sha256']: raise ValueError(name)
            return data
        for name in sorted(n for n in entries if re.fullmatch(r'documents/[^/]+/record\.json',n)):
            r=json.loads(verified(name));url=r['source']['url']
            if r['outcome']=='RETRIEVED':
                f=r['payload']; tasks.append((url,f.rsplit('.',1)[1],verified(f)))
            else: skip[url]=r['outcome']
    return tasks,skip

def main():
    first,skips=inputs(Path(sys.argv[1]),'e0535a67b941359c4af4fc860ed4ece308818c7f840944497a7db5e6790a1e11')
    second,repeat_skips=inputs(Path(sys.argv[2]),'60990875e9eac8337818cbb21f122c529c77592cc3751c6eda8b3567461fd36f')
    assert len(first)==10 and len(skips)==2
    repeats={'serial':[],'parallel':[]}; reference=None; summaries=[]
    for pair in range(4):
        for mode in (('serial','parallel') if pair%2==0 else ('parallel','serial')):
            start=time.perf_counter()
            if mode=='serial':
                result=list(map(extract,first))
            else:
                with ProcessPoolExecutor(max_workers=4) as pool:
                    result=list(pool.map(extract,first))
            repeats[mode].append(round(time.perf_counter()-start,6))
            if reference is None: reference=result
            if result!=reference: raise ValueError('Scientific extraction outputs differ')
            summaries.append(digest(result))
    reference_by_url={r['url']:r for r in reference}
    recollected={r['url']:r for r in map(extract,second)}
    shared=set(recollected)&set(reference_by_url)
    med={k:statistics.median(v) for k,v in repeats.items()}
    report=dict(available_cpus=len(os.sched_getaffinity(0)),workers=4,elapsed_seconds=repeats,median_seconds=med,
                serial_over_parallel=med['serial']/med['parallel'],documents=reference,skips=skips,
                total_original_bytes=sum(r['bytes'] for r in reference),total_mentions=sum(r['numeric_unit_mentions'] for r in reference),
                digest_of_document_results=summaries[0],all_eight_outputs_identical=len(set(summaries))==1,
                repeat_retrieval_documents=len(recollected),repeat_common_urls=len(shared),
                repeat_identical_original_bytes=sum(recollected[u]['source_sha256']==reference_by_url[u]['source_sha256'] for u in shared),
                repeat_identical_extracted_text=sum(recollected[u]['normalized_text_sha256']==reference_by_url[u]['normalized_text_sha256'] for u in shared),
                repeat_identical_located_mentions=sum(recollected[u]['located_mentions_sha256']==reference_by_url[u]['located_mentions_sha256'] for u in shared),
                repeat_same_skip_outcomes=skips==repeat_skips,
                timing_scope='Cached document bytes; parsing and result hashing including process startup and transfer. Retrieval excluded.')
    print('PUBLIC_BENCHMARK_JSON '+json.dumps(report,ensure_ascii=False,sort_keys=True))
    with open(os.environ['GITHUB_STEP_SUMMARY'],'a') as f:
        f.write(f"## Document extraction comparison\n\n{len(reference)} documents and {len(skips)} original skips. Eight outputs matched.\n\n")
        f.write(f"Median serial {med['serial']:.4f} s; four-process {med['parallel']:.4f} s.\n")
if __name__=='__main__':main()
