"""Public-source byte capture on standard GitHub runners. No keys or AI APIs."""
import json,hashlib,gzip,re,time,urllib.request,urllib.error
import pymupdf
from pathlib import Path
from datetime import datetime,timezone
from html.parser import HTMLParser
from urllib.parse import urlsplit,urljoin
from portable_bocyl import parse_summary,selected,latest_summary_url

HOSTS={'empleopublico.jcyl.es','www.empleopublico.jcyl.es','bocyl.jcyl.es','analisis.datosabiertos.jcyl.es'}
def now():return datetime.now(timezone.utc).isoformat()
def allowed(url):
    p=urlsplit(url);return p.scheme=='https' and p.hostname in HOSTS and not p.username and p.port in (None,443)
def write(p,data):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
class Links(HTMLParser):
    def __init__(self):super().__init__();self.urls=[]
    def handle_starttag(self,tag,attrs):
        if tag=='a' and dict(attrs).get('href'):self.urls.append(dict(attrs)['href'])
class Watch:
    def __init__(self,root):
        self.root=Path(root);p=self.root/'catalog.json';self.catalog=json.loads(p.read_bytes()) if p.exists() else {'schema':1,'sources':{},'versions':{},'bocyl_days':{},'bocyl_cursor':None}
        self.size=sum(p.stat().st_size for p in (self.root/'objects').glob('*.gz'));self.errors=[];self.warnings=[];self.changed=0;self.pruned_bocyl_objects=0
        self.failures=self.catalog.setdefault('source_failures',{})
        text_path=self.root/'bocyl-text-index.json'
        self.text_index=json.loads(text_path.read_bytes()) if text_path.exists() else {'schema':'supernumerario.bocyl-text-index/1.0','records':[]}
        if self.text_index.get('schema')!='supernumerario.bocyl-text-index/1.0' or not isinstance(self.text_index.get('records'),list):
            raise ValueError('Invalid BOCYL text index')
        self.text_records={}
        for row in self.text_index['records']:
            key=(row.get('url'),row.get('sha256'))
            if key in self.text_records and self.text_records[key]!=row:raise ValueError('Conflicting BOCYL text records')
            self.text_records[key]=row
    def extract_pdf_text(self,raw):
        with pymupdf.open(stream=raw,filetype='pdf') as doc:
            pages=[f'[PÁGINA {i+1}]\n{page.get_text("text",sort=True)}' for i,page in enumerate(doc)]
        text='\n'.join(pages).rstrip()
        if not text.strip():raise ValueError('BOCYL PDF has no extractable text; cursor held for review')
        return text
    def retained_bocyl_text(self,url):
        entry=self.catalog.get('sources',{}).get(url,{})
        if entry.get('role')!='bocyl.notice.pdf':return None
        row=self.text_records.get((url,entry.get('sha256')))
        if not row:return None
        path=self.root/row['text_file']
        try:raw=path.read_bytes()
        except OSError:return None
        if hashlib.sha256(raw).hexdigest()!=row.get('text_sha256'):return None
        if row.get('text_size_bytes') is not None and len(raw)!=row['text_size_bytes']:return None
        return {'sha256':entry['sha256'],'text_sha256':row['text_sha256']}
    def prune_bocyl_objects(self):
        """Replace only hash-verified BOCYL binaries whose text is retained."""
        non_bocyl_objects=set();bocyl_entries=[]
        for url,entry in self.catalog.get('sources',{}).items():
            if entry.get('role')=='bocyl.notice.pdf':bocyl_entries.append(entry)
            elif entry.get('object'):non_bocyl_objects.add(entry['object'])
        for url,versions in self.catalog.get('versions',{}).items():
            for entry in versions:
                if entry.get('role')=='bocyl.notice.pdf':bocyl_entries.append(entry)
                elif entry.get('object'):non_bocyl_objects.add(entry['object'])
        trusted={};candidates={};bocyl_object_trust={}
        for entry in bocyl_entries:
            url=entry.get('url');digest=entry.get('sha256');obj=entry.get('object');row=self.text_records.get((url,digest))
            if obj:bocyl_object_trust.setdefault(obj,True)
            if not row or not allowed(url) or row.get('text_file')!='texts/'+str(digest)+'.txt':
                if obj:bocyl_object_trust[obj]=False
                continue
            target=self.root/row['text_file']
            try:text_raw=target.read_bytes()
            except OSError as exc:self.errors.append({'url':url,'error':'Verified BOCYL text is missing: '+str(exc)});continue
            if hashlib.sha256(text_raw).hexdigest()!=row.get('text_sha256') or (row.get('text_size_bytes') is not None and len(text_raw)!=row['text_size_bytes']):
                self.errors.append({'url':url,'error':'Verified BOCYL text hash/size mismatch; binary retained'});continue
            trusted[(url,digest)]=row
            if obj and obj not in non_bocyl_objects:candidates.setdefault(obj,(digest,entry.get('size_bytes')))
        candidates={obj:meta for obj,meta in candidates.items() if bocyl_object_trust.get(obj,False)}
        verified_objects=set()
        for obj,(digest,size) in candidates.items():
            if not re.fullmatch(r'objects/[0-9a-f]{64}\.gz',obj) or obj!='objects/'+digest+'.gz':
                self.errors.append({'scope':'bocyl','error':'Unexpected BOCYL object path; binary retained'});continue
            path=self.root/obj
            if not path.exists():verified_objects.add(obj);continue
            try:
                with gzip.open(path,'rb') as stream:raw=stream.read(50_000_001)
                if len(raw)>50_000_000 or len(raw)!=size or hashlib.sha256(raw).hexdigest()!=digest:
                    raise ValueError('compressed PDF does not match recorded size/hash')
                verified_objects.add(obj)
            except Exception as exc:self.errors.append({'scope':'bocyl','object':obj,'error':'Binary hash check failed; retained: '+str(exc)})
        for entry in bocyl_entries:
            url=entry.get('url');digest=entry.get('sha256');row=trusted.get((url,digest))
            if not row:continue
            obj=entry.get('object')
            if obj and obj not in verified_objects and obj not in non_bocyl_objects:continue
            if entry.get('text_object')!=row['text_file'] or entry.get('text_sha256')!=row['text_sha256'] or 'object' in entry:
                entry.pop('object',None)
                entry.update({'text_object':row['text_file'],'text_sha256':row['text_sha256'],'text_size_bytes':row['text_size_bytes'],'original_bytes_verified':True})
                self.changed+=1
        for obj in verified_objects:
            if obj in non_bocyl_objects:continue
            path=self.root/obj
            if path.exists():
                removed=path.stat().st_size;path.unlink();self.size=max(0,self.size-removed);self.pruned_bocyl_objects+=1
    def acquire(self,url,role):
        for attempt in range(3):
            try:return self.acquire_once(url,role)
            except urllib.error.HTTPError as exc:
                if exc.code<500 or attempt==2:raise
            except Exception:
                if attempt==2:raise
            time.sleep(.25*(attempt+1))
    def acquire_once(self,url,role):
        if not allowed(url):raise ValueError('Outside approved public hosts')
        with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'SUPERNUMERARIO-public-source-monitor/1.0','Accept-Encoding':'identity','Cache-Control':'no-cache'}),timeout=45) as r:
            if not allowed(r.url):raise ValueError('Redirect outside public source hosts')
            raw=r.read(50_000_001)
            if r.headers.get('Content-Length') and len(raw)!=int(r.headers['Content-Length']):raise ValueError('Truncated HTTP response: byte count differs')
        if len(raw)>50_000_000:raise ValueError('Original exceeds 50 MB capture bound')
        is_pdf=urlsplit(url).path.lower().endswith('.pdf')
        if is_pdf and (not raw.lstrip().startswith(b'%PDF-') or b'%%EOF' not in raw[-8192:]):raise ValueError('Invalid or truncated PDF response')
        if role=='statistics.export' and not isinstance(json.loads(raw),list):raise ValueError('Invalid statistical export')
        digest=hashlib.sha256(raw).hexdigest();previous=self.catalog['sources'].get(url,{})
        if role=='bocyl.notice.pdf':
            key=(url,digest);old_row=self.text_records.get(key)
            same_hash_rows=[item for item in self.text_index['records'] if item.get('sha256')==digest]
            known=old_row or (same_hash_rows[0] if same_hash_rows else None)
            if known:
                text_file='texts/'+digest+'.txt'
                if known.get('text_file')!=text_file or any(item.get('text_file')!=text_file or item.get('text_sha256')!=known.get('text_sha256') for item in same_hash_rows):raise ValueError('Conflicting verified BOCYL text index for the same PDF hash')
                target=self.root/text_file
                if not target.is_file():raise ValueError('Verified BOCYL text is missing for an already indexed PDF hash')
                text_raw=target.read_bytes();text_sha=hashlib.sha256(text_raw).hexdigest()
                if text_sha!=known.get('text_sha256') or (known.get('text_size_bytes') is not None and len(text_raw)!=known['text_size_bytes']):raise ValueError('Verified BOCYL text changed after indexing')
            else:
                text=self.extract_pdf_text(raw);text_raw=text.encode('utf-8');text_sha=hashlib.sha256(text_raw).hexdigest();text_file='texts/'+digest+'.txt';target=self.root/text_file;target.parent.mkdir(parents=True,exist_ok=True)
                if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest()!=text_sha:raise ValueError('Existing unindexed BOCYL text has a conflicting hash')
                if not target.exists():target.write_bytes(text_raw)
            row={'url':url,'sha256':digest,'text_sha256':text_sha,'text_file':text_file,'text_size_bytes':len(text_raw)}
            if old_row and (old_row.get('text_sha256')!=text_sha or old_row.get('text_file')!=text_file):raise ValueError('BOCYL text index conflict')
            if not old_row:self.text_index['records'].append(row);self.text_records[key]=row
            entry={'url':url,'role':role,'sha256':digest,'text_object':text_file,'text_sha256':text_sha,'text_size_bytes':len(text_raw),'original_bytes_verified':True,'captured_at':now(),'size_bytes':len(raw)}
            history=self.catalog['versions'].setdefault(url,[])
            matching=next((i for i in range(len(history)-1,-1,-1) if history[i].get('role')==role and history[i].get('sha256')==digest),None)
            if previous.get('sha256')!=digest or previous.get('text_object')!=text_file:
                self.catalog['sources'][url]=entry
                if matching is None:history.append(entry)
                else:history[matching]=entry
                self.changed+=1
            self.failures.pop(url,None)
            return raw
        compressed=gzip.compress(raw,mtime=0);target=self.root/'objects'/(digest+'.gz')
        if not target.exists():
            if self.size+len(compressed)>256*1024*1024:raise ValueError('256 MB evidence cap reached; capture stopped without paid storage')
            target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(compressed);self.size+=len(compressed)
        if previous.get('sha256')!=digest:
            entry={'url':url,'role':role,'sha256':digest,'object':'objects/'+digest+'.gz','captured_at':now(),'size_bytes':len(raw)}
            self.catalog['sources'][url]=entry;self.catalog['versions'].setdefault(url,[]).append(entry);self.changed+=1
        self.failures.pop(url,None)
        return raw
    def commissions(self,seeds):
        queue=list(seeds);seen=set()
        while queue and len(seen)<300:
            item=queue.pop(0);url=item['url']
            if url in seen:continue
            seen.add(url)
            try:
                raw=self.acquire(url,item['role'])
                if item['role']=='commission.page':
                    links=Links();links.feed(raw.decode('utf-8',errors='replace'))
                    for href in links.urls:
                        target=urljoin(url,href)
                        if not allowed(target):continue
                        if re.search(r'\.(?:pdf|xlsx?|docx?|csv)(?:\?|$)',target,re.I):queue.append({'url':target,'role':'commission.document'})
                        elif any(s in target for s in ('PlantillaSimpleDetalle','SEDescargarTablaCombinada')):queue.append({'url':target,'role':'commission.page'})
            except Exception as exc:
                previous=self.catalog['sources'].get(url)
                retained=previous and (self.root/previous['object']).is_file()
                if retained:
                    try:
                        with gzip.open(self.root/previous['object'],'rb') as stream:cached=stream.read(50_000_001)
                        retained=len(cached)<=50_000_000 and hashlib.sha256(cached).hexdigest()==previous['sha256'] and len(cached)==previous['size_bytes']
                    except (OSError,EOFError):retained=False
                timeout=isinstance(exc,TimeoutError) or isinstance(exc,urllib.error.URLError) and not isinstance(exc,urllib.error.HTTPError) and 'timed out' in str(exc).lower()
                if timeout:self.failures[url]=self.failures.get(url,0)+1
                if isinstance(exc,urllib.error.HTTPError) and exc.code==404 and retained:
                    self.warnings.append({'url':url,'role':item['role'],'error':'HTTP 404; retained original is available, not a current successful fetch','retained_sha256':previous['sha256']})
                elif timeout and retained and self.failures[url]<3:
                    self.warnings.append({'url':url,'role':item['role'],'error':'Download timed out after retries; verified historical original retained. Current bytes were not checked.','retained_sha256':previous['sha256'],'last_successful_capture_at':previous['captured_at'],'current_fetch_verified':False,'consecutive_failed_runs':self.failures[url]})
                else:self.errors.append({'url':url,'role':item['role'],'error':str(exc)})
        if queue:self.errors.append({'scope':'commission','error':'Public-source discovery bound reached; pending URLs retained for review'})
    def bocyl(self):
        cursor=self.catalog['bocyl_cursor'];url=latest_summary_url(self.acquire('https://bocyl.jcyl.es/','bocyl.portal'));chain=[];seen=set();reached=False
        while url and len(chain)<62:
            if url in seen:raise ValueError('Archive navigation loop')
            seen.add(url);raw=self.acquire(url,'bocyl.summary');p=parse_summary(raw,url)
            if cursor and p.day<cursor:reached=True;break
            if not cursor and p.day<'2026-10-01':reached=True;break
            chain.append(p)
            if p.day==cursor or p.day=='2026-10-01':reached=True;break
            url=p.previous
        for p in reversed(chain):
            success=True
            for notice in p.rows.values():
                if not selected(notice):continue
                try:
                    self.acquire(notice['source_url'],'bocyl.notice.html')
                    try:self.acquire(notice['pdf_url'],'bocyl.notice.pdf')
                    except urllib.error.HTTPError as exc:
                        retained=self.retained_bocyl_text(notice['pdf_url']) if exc.code==404 else None
                        if retained:self.warnings.append({'url':notice['pdf_url'],'role':'bocyl.notice.pdf','error':'HTTP 404; verified historical text and official URL retained','retained_sha256':retained['sha256'],'retained_text_sha256':retained['text_sha256']})
                        else:raise
                except Exception as exc:success=False;self.errors.append({'url':notice['pdf_url'],'error':str(exc)})
            if p.edition_links:success=False;self.errors.append({'day':p.day,'error':'Additional editions require explicit archive check; cursor held'})
            self.catalog['bocyl_days'][p.day]={'capture_complete':success,'checked_at':now(),'previous_url':p.previous}
        if not reached:self.errors.append({'scope':'bocyl','error':'Earlier checkpoint not reached; no cursor advance'})
        if reached:
            for p in reversed(chain):
                if not self.catalog['bocyl_days'][p.day]['capture_complete']:break
                self.catalog['bocyl_cursor']=p.day
    def finish(self):
        stamp=now();self.text_index['records'].sort(key=lambda row:(row['url'],row['sha256']));write(self.root/'bocyl-text-index.json',self.text_index);write(self.root/'catalog.json',self.catalog)
        report={'checked_at':stamp,'changed_public_sources':self.changed,'status':'PARTIAL_ERROR' if self.errors else ('COMPLETE_WITH_WARNINGS' if self.warnings else 'COMPLETE'),'errors':self.errors,'warnings':self.warnings,'bocyl_capture_cursor':self.catalog['bocyl_cursor'],
            'public_source_urls':len(self.catalog['sources']),'stored_compressed_bytes':self.size,'bocyl_binary_objects_removed':self.pruned_bocyl_objects,'capture_is_not_legal_validation':True,'paid_services_used':False}
        write(self.root/'status.json',report);write(self.root/'reports'/(stamp[:10]+'.json'),report)
        print(json.dumps({k:v for k,v in report.items() if k!='errors'}));return 1 if self.errors else 0
def main():
    w=Watch('data');w.prune_bocyl_objects();seeds=json.loads(Path('sources.json').read_bytes());w.commissions(seeds)
    try:w.bocyl()
    except Exception as exc:w.errors.append({'scope':'bocyl','error':str(exc)})
    return w.finish()
if __name__=='__main__':raise SystemExit(main())
