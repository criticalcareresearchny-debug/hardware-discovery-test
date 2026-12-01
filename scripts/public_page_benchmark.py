"""Measure page-range parallelism with an equivalent fixed public PDF payload."""
from concurrent.futures import ProcessPoolExecutor
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time
from public_extract import checksum, digest, inputs, UNITS
from public_prepare_packet import PIN

def run_range(job):
    file,lo,hi=job
    argv=['pdftotext','-layout','-enc','UTF-8','-f',str(lo),'-l',str(hi),file,'-']
    raw=subprocess.run(argv,capture_output=True,check=True,timeout=30).stdout.decode('utf8')
    pages=raw.split('\f')
    if pages and not pages[-1].strip(): pages.pop()
    if len(pages)!=hi-lo+1: raise ValueError(f'Unexpected page count {lo}:{hi}')
    result=[]
    for n,layout in enumerate(pages,lo):
        normalized=' '.join(layout.split())
        terms=[(m.start(),m.end(),m.group()) for m in UNITS.finditer(normalized)]
        offsets=[(idx,m.start(),m.end(),m.group()) for idx,line in enumerate(layout.splitlines(),1) for m in UNITS.finditer(line)]
        result.append(dict(page=n,layout_sha256=checksum(layout.encode()),text_sha256=checksum(normalized.encode()),
                           normalized_offsets_sha256=digest(terms),layout_line_offsets_sha256=digest(offsets),mentions=len(terms)))
    return result

def main():
    tasks,_=inputs(Path(sys.argv[1]),PIN)
    [(url,_,pdf)]=[doc for doc in tasks if doc[1]=='pdf']
    with tempfile.TemporaryDirectory() as tmp:
        file=Path(tmp)/'public.pdf';file.write_bytes(pdf)
        meta=subprocess.check_output(['pdfinfo',file],text=True)
        count=int(next(k.split(':',1)[1] for k in meta.splitlines() if k.startswith('Pages:')).strip())
        width=math.ceil(count/4)
        jobs=[(str(file),lo,min(count,lo+width-1)) for lo in range(1,count+1,width)]
        single_job=(str(file),1,count);ref=run_range(single_job)
        timings={'one_pdf_process':[],'four_sequential_ranges':[],'four_concurrent_ranges':[]}
        # Rotate the first position, including reversal, to mitigate order effects.
        order=list(timings)
        for rep in range(6):
            base=order if rep<3 else list(reversed(order))
            start=rep%3
            for mode in base[start:]+base[:start]:
                st=time.perf_counter()
                if mode=='one_pdf_process':rows=run_range(single_job)
                elif mode=='four_sequential_ranges':rows=[x for job in jobs for x in run_range(job)]
                else:
                    with ProcessPoolExecutor(max_workers=4) as pool:
                        rows=[x for group in pool.map(run_range,jobs) for x in group]
                sec=time.perf_counter()-st
                if rows!=ref:raise ValueError('Page order, layout, text or extraction offset differs. Mode '+mode)
                timings[mode].append(round(sec,6))
        med={k:statistics.median(v) for k,v in timings.items()}
        report=dict(source_url=url,source_sha256=checksum(pdf),artifact_sha256=PIN,corpus_pages=count,page_groups=[[i,j] for _,i,j in jobs],
                worker_cpu_affinity=len(os.sched_getaffinity(0)),median_seconds=med,elapsed_seconds=timings,
                file_to_concurrent_speed_ratio=med['one_pdf_process']/med['four_concurrent_ranges'],
                sequential_ranges_to_concurrent_ratio=med['four_sequential_ranges']/med['four_concurrent_ranges'],
                all_18_outputs_match=True,ordered_page_evidence_sha256=digest(ref),source_pages=ref,
                timing_scope='Warm pinned local PDF. Poppler calls, per-page layout and normalized text digests, all quantity offsets, input/output transfer, worker startup; excludes network and installation.')
        Path('public-page-benchmark.json').write_text(json.dumps(report,indent=2)+'\n')
        print('PUBLIC_PAGE_BENCHMARK_JSON '+json.dumps({k:v for k,v in report.items() if k!='source_pages'},sort_keys=True))
if __name__=='__main__':main()
