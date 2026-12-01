"""Emit a bounded public evidence packet with exact source and page anchors."""
from collections import Counter
import json
from pathlib import Path
import re
import subprocess
import sys
from public_extract import checksum, extract, inputs, UNITS, VisibleText

ARTICLE=re.compile(r'(?<![A-Za-z0-9])(?:A[A-Z]{0,4}[0-9]{3,6}(?:[-.][A-Z0-9]{1,8})?|[A-Z]{2,4}[0-9]{3,6}(?:[-.][A-Z0-9]{1,8})?)(?![A-Za-z0-9])')
ORDER=re.compile(r'\b(?:order(?:ing)?\s*(?:no|number|code)|article\s*(?:no|number)|part\s*(?:no|number)|cat(?:alogu?e)?\.?\s*(?:no|number))',re.I)
QUAL=re.compile(r'\b(?:maximum|minimum|typical|nominal|approximate|up to|range|inner diameter|outer diameter|flow rate|pressure|temperature)\b',re.I)
PIN='e0535a67b941359c4af4fc860ed4ece308818c7f840944497a7db5e6790a1e11'
def main():
    tasks,skips=inputs(Path(sys.argv[1]),PIN)
    packet={'public_source_artifact_sha256':PIN,'qualification':'Documentary extraction only. Candidate quantities and identifiers require identity, quantity-kind and operating-condition review.',
            'locator_convention':'One-based PDF page and line of Poppler -layout UTF-8 output; zero-based half-open character offsets in that line. HTML positions refer to normalized visible-text blocks.',
            'documents':[],'unavailable_sources':skips}
    for url,kind,raw in tasks:
        doc=extract((url,kind,raw))
        if kind=='pdf':
            proc=subprocess.run(['pdftotext','-layout','-enc','UTF-8','-','-'],input=raw,capture_output=True,check=True,timeout=30)
            pages=proc.stdout.decode().split('\f')
            if pages and not pages[-1].strip(): pages.pop()
            lines=[p.splitlines() for p in pages]
            first=[' '.join(line.split()) for line in lines[0] if line.strip()]
            doc['first_page_excerpt']=' '.join(' '.join(first[:3]).split()[:10])
            doc['document_class']='retained PDF catalog or technical document'
        else:
            parser=VisibleText();parser.feed(raw.decode('utf8',errors='replace'));parser.close()
            lines=[parser.blocks]
            if re.search(r'brochure/?$',url):
                doc['document_class']='HTML brochure landing page; linked brochure bytes are outside this evidence record'
            else: doc['document_class']='HTML product or catalog page'
        numbers=[];codes=[]
        for page,records in enumerate(lines,1):
            for line_no,row in enumerate(records,1):
                flags=sorted(set(x.group().lower() for x in QUAL.finditer(row)))
                for hit in UNITS.finditer(row):
                    numbers.append(dict(page=page,line=line_no,start=hit.start(),end=hit.end(),literal=hit.group(),local_qualifier_terms=flags))
                if kind=='pdf':
                    context=' '.join(records[max(0,line_no-5):line_no])
                    for hit in ARTICLE.finditer(row):
                        codes.append(dict(page=page,line=line_no,start=hit.start(),end=hit.end(),literal=hit.group(),near_order_or_part_label=bool(ORDER.search(context))))
        doc['quantity_leads']=numbers;doc['identifier_leads']=codes
        doc['counts']={'line_anchored_quantities':len(numbers),'lexical_identifier_occurrences':len(codes),
                       'distinct_lexical_identifiers':len({r['literal'] for r in codes}),'identifier_occurrences_near_part_labels':sum(r['near_order_or_part_label'] for r in codes)}
        packet['documents'].append(doc)
    dest=Path('public-preparation.json')
    dest.write_text(json.dumps(packet,ensure_ascii=False,sort_keys=True,separators=(',',':'))+'\n',encoding='utf8')
    pdf=next(d for d in packet['documents'] if d['kind']=='pdf')
    preferred=[r for r in pdf['identifier_leads'] if r['near_order_or_part_label']] or pdf['identifier_leads']
    overview={'packet_sha256':checksum(dest.read_bytes()),'packet_bytes':dest.stat().st_size,
              'pdf_url':pdf['url'],'pdf_source_sha256':pdf['source_sha256'],'pdf_title_excerpt':pdf.get('first_page_excerpt'),'pdf_counts':pdf['counts'],
              'pdf_sample_identifier_leads':preferred[:4],'pdf_sample_quantity_leads':pdf['quantity_leads'][:4],
              'document_classes':dict(Counter(x['document_class'] for x in packet['documents'])),'unavailable_sources':skips}
    print('PUBLIC_PREPARATION_JSON '+json.dumps(overview,ensure_ascii=False,sort_keys=True))
if __name__=='__main__':main()
