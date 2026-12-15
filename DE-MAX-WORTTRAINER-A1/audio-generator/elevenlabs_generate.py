"""DE-MAX ElevenLabs batch generator. No API calls in student pages."""
import argparse, hashlib, html as escape, json, os, pathlib, re, shutil, sys, urllib.request, urllib.error
from urllib.parse import urlsplit, unquote

ROOT=pathlib.Path.cwd()
PREFIX=ROOT/"DE-MAX-WORTTRAINER-A1"
OUT=ROOT/"eleven-output"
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

def voice_id(value):
    value=value.strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,100}",value):
        raise ValueError("Unesi Voice ID iz ElevenLabs, ne ime glasa ili API kljuc.")
    return value
def spoken_text(text):
    # Keep original text in cards; speak alternatives separated by a pause.
    return re.sub(r"\s*/\s*", ", ", text)

def digest(lang,vid,model,text):
    text=spoken_text(text)
    return hashlib.sha256(json.dumps(["demax-eleven-v1",lang,vid,model,text],ensure_ascii=False,separators=(",",":")).encode()).hexdigest()[:32]
def synthesis(key,vid,model,lang,text,dest):
    body={"text":spoken_text(text),"model_id":model,"language_code":lang}
    req=urllib.request.Request("https://api.elevenlabs.io/v1/text-to-speech/"+vid+"?output_format=mp3_44100_128",data=json.dumps(body).encode(),headers={"xi-api-key":key,"Content-Type":"application/json","Accept":"audio/mpeg"},method="POST")
    try:
        with urllib.request.urlopen(req,timeout=90) as response:
            audio=response.read(15_000_001)
            if len(audio)<100 or len(audio)>15_000_000 or not response.headers.get("Content-Type","").lower().startswith("audio/"):
                raise ValueError("ElevenLabs nije vratio ispravan audio.")
            dest.write_bytes(audio)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"ElevenLabs HTTP {e.code}. Proveri API kljuc, Voice ID, model i kredite. Generisanje je zaustavljeno bez automatskog ponavljanja zahteva.") from None
    except (TimeoutError,urllib.error.URLError):
        raise RuntimeError("Veza sa ElevenLabs je prekinuta. Zahtev nije automatski ponovljen, kako ne bi duplo trosio kredite.") from None

def write_player(pairs,mapping,title):
    page=manual_html(pairs)
    label=escape.escape(title,quote=True)
    page=page.replace("Moje reči",label)
    payload=json.dumps(mapping,ensure_ascii=False).replace("<",r"\u003c")
    marker="function speak(word,lang){"
    if marker not in page or "function stop(){" not in page: raise ValueError("Neispravan sablon kartica.")
    page=page.replace(marker,"const GENERATED_AUDIO="+payload+";\nlet recordedAudio=null;\n"+marker+"""
if(!word)return;
stop();
const source=Object.hasOwn(GENERATED_AUDIO[lang]||{},word)?GENERATED_AUDIO[lang][word]:null;
if(!source){notify('Snimak nije dostupan.');return}
const token=voiceToken;
if(!recordedAudio)recordedAudio=new Audio();
const a=recordedAudio;a.src=source;a.playbackRate=1;
a.onplay=()=>{if(token===voiceToken){$('stage').classList.add('speaking');$('enableAudio').hidden=true}};
a.onended=()=>{if(token===voiceToken)$('stage').classList.remove('speaking')};
a.onerror=()=>{if(token===voiceToken){$('stage').classList.remove('speaking');notify('Snimak nije dostupan.')}};
a.play().catch(()=>{if(token===voiceToken){$('stage').classList.remove('speaking');$('enableAudio').hidden=false}});
}
function unusedBrowserSpeech(word,lang){""",1)
    page=page.replace("function stop(){","function stop(){if(recordedAudio)recordedAudio.pause();",1)
    page=page.replace('<div class="audio-status" id="toast"','<button id="enableAudio" hidden style="position:fixed;bottom:14px;left:50%;transform:translateX(-50%);z-index:40;background:#1664cf;color:white;border:1px solid #a8cfff;padding:10px 16px">🔊 Uključi izgovor</button><div class="audio-status" id="toast"',1)
    page=page.replace("if(!restoreStudy())start(WORDS);","$('enableAudio').onclick=()=>{if(deck[index])speak(deck[index][revealed?1:0],revealed?'sr':'de')};\nif(!restoreStudy())start(WORDS);",1)
    # Recorded audio replaces device-voice settings; keep sound-effects switch and dictionary.
    page=page.replace('<button id="voiceSettings"','<button hidden id="voiceSettings"',1)
    (OUT/"lektion.html").write_text(page,encoding="utf-8")

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--lesson",default="")
    p.add_argument("--words",default="")
    p.add_argument("--title",default="Moje reči")
    p.add_argument("--de",default="")
    p.add_argument("--sr",default="")
    p.add_argument("--model",choices=["eleven_v4","eleven_v3"],default="eleven_v4")
    p.add_argument("--mode",choices=["estimate","probe","full","sync"],default="estimate")
    p.add_argument("--max-chars",type=int,default=20000)
    a=p.parse_args()
    if not 1<=a.max_chars<=200000: raise ValueError("Limit mora biti izmedju 1 i 200000 znakova.")
    if a.words.strip().upper().startswith("ISPRAVI:"):
        from stable_audio import generate_repair
        return generate_repair(a)
    if not a.words.strip():
        from stable_audio import generate
        return generate(a)
    if a.mode == "sync":
        raise ValueError("Sync koristi postojeci link lekcije; polje reci ostavi prazno.")
    pairs=manual_words(a.words)
    if a.mode=="probe": pairs=pairs[:5]
    OUT.mkdir(exist_ok=True);(OUT/"audio").mkdir(exist_ok=True)
    # Cache only ElevenLabs files previously published under our dedicated path.
    cache={}
    for f in (PREFIX/"generated-elevenlabs").glob("run-*/audio/*.mp3"):
        if f.is_file() and f.stat().st_size>100: cache[f.name]=f
    if a.mode!="estimate": de,sr=voice_id(a.de),voice_id(a.sr)
    else: de,sr=a.de.strip(),a.sr.strip()
    jobs=[];mapping={"de":{},"sr":{}}
    for lang,vid,col in [("de",de,0),("sr",sr,1)]:
        for text in dict.fromkeys(w[col] for w in pairs):
            name=digest(lang,vid,a.model,text)+".mp3"
            mapping[lang][text]="audio/"+name
            jobs.append((lang,vid,text,name))
    total=sum(len(t) for _,_,t,_ in jobs)
    charge=sum(len(spoken_text(t)) for _,_,t,n in jobs if n not in cache)
    summary=f"Parovi: {len(pairs)} | Snimci: {len(jobs)} | Ukupno znakova: {total} | Novi znakovi: {charge} | Model: {a.model}"
    print(summary,flush=True)
    report=os.getenv("GITHUB_STEP_SUMMARY")
    if report:
        with open(report,"a",encoding="utf-8") as f: f.write("## DE-MAX ElevenLabs\n\n"+summary+"\n\n")
    if a.mode=="estimate": return
    if charge>a.max_chars: raise ValueError(f"Potrebno {charge} novih znakova, limit je {a.max_chars}. Nista nije generisano.")
    key=os.getenv("ELEVENLABS_API_KEY","").strip()
    if not key and charge: raise ValueError("Dodaj ELEVENLABS_API_KEY u GitHub Actions Secrets.")
    for i,(lang,vid,text,name) in enumerate(jobs,1):
        dest=OUT/"audio"/name
        if name in cache: shutil.copyfile(cache[name],dest)
        else: synthesis(key,vid,a.model,lang,text,dest)
        print(f"{i}/{len(jobs)} {lang}: {'cache' if name in cache else 'novi audio'}",flush=True)
    write_player(pairs,mapping,a.title.strip()[:100] or "Moje reči")
    rows=[]
    for de_word,sr_word in pairs:
        rows.append("<tr><td>"+escape.escape(de_word)+"</td><td><audio controls preload='none' src='"+mapping["de"][de_word]+"'></audio></td><td>"+escape.escape(sr_word)+"</td><td><audio controls preload='none' src='"+mapping["sr"][sr_word]+"'></audio></td></tr>")
    (OUT/"slusaj.html").write_text("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><style>body{font:16px system-ui;color:#15365e;padding:12px}td{padding:8px;border-bottom:1px solid #ddd}audio{width:145px}</style><h1>DE-MAX ElevenLabs</h1><table>"+"".join(rows)+"</table>",encoding="utf-8")
    (OUT/"manifest.json").write_text(json.dumps({"model":a.model,"voices":{"de":de,"sr":sr},"pairs":len(pairs),"characters":total,"new_characters":charge,"audio":mapping},ensure_ascii=False,indent=2),encoding="utf-8")
    print("Gotovo. Snimci su lokalni MP3; ucenici ne trose API kredite.",flush=True)
if __name__=="__main__":
    try: main()
    except (ValueError,RuntimeError) as e:
        sys.exit(str(e))
