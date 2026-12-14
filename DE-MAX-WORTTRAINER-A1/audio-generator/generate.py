import argparse, hashlib, json, pathlib, re, shutil, subprocess, tempfile, urllib.request, wave, zipfile
from urllib.parse import urlsplit, unquote
from piper_tts import PiperVoice, SynthesisConfig

ROOT=pathlib.Path.cwd()
BASE="https://huggingface.co/rhasspy/piper-voices/resolve/main/"
def fetch(url, dest):
    with urllib.request.urlopen(url, timeout=180) as response, open(dest,"wb") as output:
        shutil.copyfileobj(response,output)
def source(url):
    u=urlsplit(url)
    if u.scheme!="https" or u.hostname!="nemackidemax13-oss.github.io" or u.username or u.password or u.port:
        raise ValueError("Koristi HTTPS link svoje De-Max GitHub Pages lekcije.")
    segments=unquote(u.path).strip("/").split("/")
    if len(segments)<2 or any(p in ("",".","..") for p in segments) or not segments[-1].endswith(".html"):
        raise ValueError("Potreban je direktan HTML link lekcije.")
    if segments[0]=="A1-nivo":
        p=ROOT.joinpath(*segments[1:]).resolve()
        if not p.is_relative_to(ROOT): raise ValueError("Neispravna putanja")
        if p.is_file(): return p.read_text(encoding="utf-8")
    clean="https://nemackidemax13-oss.github.io"+u.path
    with urllib.request.urlopen(clean,timeout=60) as response:
        if urlsplit(response.geturl()).hostname!="nemackidemax13-oss.github.io": raise ValueError("Preusmeravanje nije dozvoljeno")
        return response.read(8_000_000).decode("utf-8")
def words(html):
    m=re.search(r'\bconst\s+WORDS\s*=\s*',html)
    if not m: raise ValueError("Lekcija mora imati De-Max const WORDS niz (kao V21/V23).")
    data,_=json.JSONDecoder().raw_decode(html[m.end():])
    if not isinstance(data,list) or not 1<=len(data)<=2000 or not all(isinstance(w,list) and len(w)==2 and all(isinstance(t,str) and t.strip() and len(t)<=500 for t in w) for w in data):
        raise ValueError("Neispravan spisak reči.")
    return data
def manual_words(raw):
    pairs=[]
    for i,line in enumerate(re.split(r"[\r\n;]+",raw),1):
        line=line.strip()
        if not line: continue
        fields=re.split(r"\s*(?:\||=|\t| → | – | — | - )\s*",line,maxsplit=1)
        if len(fields)!=2 or not all(t.strip() for t in fields):
            raise ValueError(f"Par {i}: koristi format nemacka rec | srpski prevod.")
        pair=[t.strip() for t in fields]
        if any(len(t)>500 for t in pair): raise ValueError(f"Par {i} je predugacak.")
        if pair not in pairs: pairs.append(pair)
    if not 1<=len(pairs)<=2000: raise ValueError("Unesi od 1 do 2000 parova reci.")
    return pairs
def manual_html(pairs):
    html=(ROOT/"DE-MAX-WORTTRAINER-A1/lektion-1-pearl-white.html").read_text(encoding="utf-8")
    m=re.search(r'\bconst\s+WORDS\s*=\s*',html)
    if not m: raise ValueError("Sablon nema WORDS niz.")
    _,end=json.JSONDecoder().raw_decode(html[m.end():])
    payload=json.dumps(pairs,ensure_ascii=False).replace("<",r"\u003c")
    html=html[:m.end()]+payload+html[m.end()+end:]
    html=html.replace("Lekcija 1 · A1","Moje reči").replace("A1 · Lekcija 1","Moje reči").replace("Lekcija 1","Moje reči")
    html=html.replace('id="remaining">91<',f'id="remaining">{len(pairs)}<').replace('aria-valuemax="91"',f'aria-valuemax="{len(pairs)}"')
    return html
def voice_model(code,lang,models,out):
    model,_,speaker=code.partition(":")
    if not re.fullmatch(lang+r"_[A-Z]{2}-[a-z0-9_]+-(?:x_low|low|medium|high)",model):
        raise ValueError("Neispravan model: "+code)
    locale,name,quality=model.split("-")
    directory=f"{lang}/{locale}/{name}/{quality}/"
    dest=models/(model+".onnx")
    cfg=models/(model+".onnx.json")
    fetch(BASE+directory+model+".onnx",dest)
    fetch(BASE+directory+model+".onnx.json",cfg)
    fetch(BASE+directory+"MODEL_CARD",out/(model+"-MODEL_CARD.txt"))
    config=json.loads(cfg.read_text())
    sid=int(speaker or "0")
    if not 0<=sid<int(config.get("num_speakers",1)): raise ValueError("Nepostojeći govornik")
    return PiperVoice.load(str(dest)),SynthesisConfig(speaker_id=sid,length_scale=1.0)
def main():
    p=argparse.ArgumentParser()
    p.add_argument("--lesson",default="");p.add_argument("--words",default="");p.add_argument("--de",required=True);p.add_argument("--sr",required=True);p.add_argument("--mode",choices=["probe","full"],default="probe")
    args=p.parse_args()
    if args.words.strip():
        pairs=manual_words(args.words)
        html=manual_html(pairs)
    else:
        html=source(args.lesson);pairs=words(html)
    if args.mode=="probe": pairs=pairs[:5]
    out=ROOT/"audio-output";out.mkdir(exist_ok=True);(out/"audio").mkdir(exist_ok=True)
    mapping={}
    with tempfile.TemporaryDirectory() as temp:
        models=pathlib.Path(temp)
        for lang,code,col in [("de",args.de,0),("sr",args.sr,1)]:
            voice,cfg=voice_model(code,lang,models,out)
            for i,text in enumerate(dict.fromkeys(w[col] for w in pairs),1):
                digest=hashlib.sha256((lang+"\0"+code+"\0"+text).encode()).hexdigest()[:24]
                mp3=out/"audio"/(digest+".mp3")
                wav=models/"tmp.wav"
                with wave.open(str(wav),"wb") as f: voice.synthesize_wav(text,f,syn_config=cfg)
                subprocess.run(["ffmpeg","-loglevel","error","-y","-i",str(wav),"-codec:a","libmp3lame","-q:a","5",str(mp3)],check=True)
                mapping.setdefault(lang,{})[text]="audio/"+mp3.name
                print(f"{lang}: {i} – {text}",flush=True)
    payload=json.dumps(mapping,ensure_ascii=False).replace("<",r"\u003c")
    if args.mode=="full":
        # Replace only the speech entry point; all learning behavior is retained.
        marker="function speak(word,lang){"
        if marker not in html: raise ValueError("Lekcija nema kompatibilnu speak funkciju.")
        html=html.replace(marker,"const GENERATED_AUDIO="+payload+";\nlet recordedAudio=null;\n"+marker+"if(GENERATED_AUDIO[lang]?.[word]){stop();const token=voiceToken;recordedAudio=new Audio(GENERATED_AUDIO[lang][word]);recordedAudio.playbackRate=1;recordedAudio.onplay=()=>{if(token===voiceToken)$('stage').classList.add('speaking')};recordedAudio.onended=()=>{if(token===voiceToken)$('stage').classList.remove('speaking')};recordedAudio.play().catch(()=>notify('Dodirni karticu za izgovor.'));return;}",1)
        html=html.replace("function stop(){","function stop(){if(recordedAudio){recordedAudio.pause();recordedAudio=null;}",1)
        (out/"lektion.html").write_text(html,encoding="utf-8")
    import html as escape
    items=[]
    for a,b in pairs:
        items.append("<tr><td>"+escape.escape(a)+"</td><td><audio controls preload='none' src='"+mapping["de"][a]+"'></audio></td><td>"+escape.escape(b)+"</td><td><audio controls preload='none' src='"+mapping["sr"][b]+"'></audio></td></tr>")
    (out/"slusaj.html").write_text("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><style>body{font:16px system-ui;color:#142b4b;padding:12px}td{padding:8px;border-bottom:1px solid #ddd}audio{width:150px}</style><h1>DE-MAX • Proba izgovora</h1><p>Za lično testiranje. Pre komercijalne upotrebe proveriti MODEL_CARD i uslove modela.</p><table>"+"".join(items)+"</table>",encoding="utf-8")
    (out/"README.txt").write_text("Raspakuj ZIP. Otvori slusaj.html za pregled snimaka. U režimu full otvori lektion.html za kartice. Ne razdvajaj audio folder. Samo lična proba dok se ne potvrde licence. MODEL_CARD fajlovi su priloženi. Rezultat nije objavljen na GitHub Pages.",encoding="utf-8")
    print("Gotovo:",len(pairs),"parova,",sum(map(len,mapping.values())),"MP3 snimaka.")
if __name__=="__main__": main()
