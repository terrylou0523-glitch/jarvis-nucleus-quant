import subprocess,zipfile,hashlib,json,time,pathlib,os
P=pathlib.Path
subprocess.run(['g++','-O3','-std=c++17','compact.cpp','-o','compact'],check=True)
manifest=P('sources.json')
expected={r['url']:r['sha256'] for r in json.loads(manifest.read_text())['files']} if manifest.exists() else {}
for url in P('urls').read_text().splitlines():
    if not url.startswith('https://www.sec.gov/files/'):raise ValueError('Bad SEC URL')
    f=P(url.split('/')[-1])
    js=P(f.stem+'.json')
    if js.exists() and f.with_suffix('.gz').exists() and f.with_suffix('.tsv').exists():
        if expected and expected[url]!=json.loads(js.read_text())['sha256']:raise ValueError('Archive changed: '+url)
        continue
    temporary=P(f.name+'.part')
    if not f.exists():
        time.sleep(.5)
        subprocess.run(['curl','--fail','--silent','--show-error','--location','-A',os.environ['SEC_USER_AGENT'],'--retry','1','--max-time','140','-o',str(temporary),url],check=True)
        temporary.replace(f)
    digest=hashlib.sha256(f.read_bytes()).hexdigest()
    if expected and expected[url]!=digest:raise ValueError('Archive changed: '+url)
    print('process',f,flush=True)
    with zipfile.ZipFile(f) as z:
        names={n.split('/')[-1].upper():n for n in z.namelist()}
        P(f.stem+'.tsv').write_bytes(z.read(names['SUBMISSION.TSV']))
    with P(f.stem+'.gz').open('wb') as dest:
        src=subprocess.Popen(['unzip','-p',str(f),names['INFOTABLE.TSV']],stdout=subprocess.PIPE)
        dedup=subprocess.Popen(['./compact'],stdin=src.stdout,stdout=subprocess.PIPE)
        src.stdout.close()
        save=subprocess.run(['gzip','-1'],stdin=dedup.stdout,stdout=dest,check=True)
        if dedup.wait() or src.wait():raise RuntimeError("TSV compaction failed")
    js.write_text(json.dumps(dict(url=url,bytes=f.stat().st_size,sha256=digest)))
    f.unlink()
