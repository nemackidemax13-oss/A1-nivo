"""Fill existing A1 audio maps; never regenerate the HTML interface."""
import argparse
import hashlib
import json
import os
import pathlib
import re
import shutil
import sys
from urllib.parse import urlsplit, unquote

from elevenlabs_generate import ROOT, PREFIX, OUT, digest, synthesis, voice_id, words, spoken_text

STABLE = PREFIX / "generated-elevenlabs" / "run-2"
LESSONS = ["lektion.html"] + [f"lekcija-{i}.html" for i in range(2, 8)]
COMBINED = "sve-lekcije-ucenje.html"
PANEL = "lekcija-8.html"
PAGES = LESSONS + [COMBINED]
MARKER = "stable-audio.json"
HOST = "nemackidemax13-oss.github.io"
BASE_URL = f"https://{HOST}/A1-nivo/{STABLE.relative_to(ROOT).as_posix()}/"

def target_from_url(url):
    u = urlsplit(url.strip())
    if u.scheme != "https" or u.netloc != HOST:
        raise ValueError("Unesi direktan HTTPS link postojece A1 lekcije.")
    path = unquote(u.path)
    prefix = "/A1-nivo/" + STABLE.relative_to(ROOT).as_posix() + "/"
    if not path.startswith(prefix) or path[len(prefix):] not in PAGES + [PANEL]:
        raise ValueError("Za postojeci dizajn koristi jedan od osam linkova iz run-2. Za nove reci koristi polje reci.")
    name = path[len(prefix):]
    return COMBINED if name == PANEL else name

def read_constant(page, name):
    m = re.search(r"\bconst\s+" + re.escape(name) + r"\s*=\s*", page)
    if not m:
        raise ValueError(f"Nedostaje {name}; dizajn nije menjan.")
    value, length = json.JSONDecoder().raw_decode(page[m.end():])
    return value, m.end(), m.end() + length

def replace_constant(page, name, value):
    _, a, b = read_constant(page, name)
    payload = json.dumps(value, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    return page[:a] + payload + page[b:]

def read_pages():
    pages = {}
    for name in PAGES:
        html = (STABLE / name).read_text(encoding="utf-8")
        pairs = words(html)
        mapping, _, _ = read_constant(html, "GENERATED_AUDIO")
        if not isinstance(mapping, dict) or not all(isinstance(mapping.get(lang), dict) for lang in ("de", "sr")):
            raise ValueError(f"Neispravna audio mapa: {name}")
        pages[name] = (html, pairs, mapping)
    panel = (STABLE / PANEL).read_text(encoding="utf-8")
    data, _, _ = read_constant(panel, "DATA")
    expected = [(n, de, sr) for n, name in enumerate(LESSONS, 1) for de, sr in pages[name][1]]
    if sorted((x["lesson"], x["de"], x["sr"]) for x in data) != sorted(expected):
        raise ValueError("Panel i lekcije se razlikuju; prvo uskladi reci, bez trosenja kredita.")
    if sorted(map(tuple, pages[COMBINED][1])) != sorted((de, sr) for _, de, sr in expected):
        raise ValueError("Zajednicki trening i lekcije se razlikuju; prvo uskladi reci.")
    return pages, panel, data

def audio_file(name):
    return name.is_file() and name.stat().st_size > 100

def valid_ref(ref):
    if not isinstance(ref, str) or not re.fullmatch(r"audio/[0-9a-f]{32}\.mp3", ref):
        return None
    p = STABLE / ref
    return p if audio_file(p) else None

def cache_files():
    cache = {}
    for p in sorted((PREFIX / "generated-elevenlabs").glob("run-*/audio/*.mp3")):
        if re.fullmatch(r"[0-9a-f]{32}\.mp3", p.name) and audio_file(p):
            cache[p.name] = p
    # Prefer files already in the stable directory.
    for p in (STABLE / "audio").glob("*.mp3"):
        if re.fullmatch(r"[0-9a-f]{32}\.mp3", p.name) and audio_file(p):
            cache[p.name] = p
    return cache

def existing_pool(pages):
    pool = {"de": {}, "sr": {}}
    for _, pairs, mapping in pages.values():
        for lang, col in (("de", 0), ("sr", 1)):
            for text in dict.fromkeys(w[col] for w in pairs):
                p = valid_ref(mapping[lang].get(text))
                if p:
                    pool[lang].setdefault(text, p)
    return pool

def pair_hash(pairs):
    return hashlib.sha256(json.dumps(pairs, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()

def sr_cyrillic(text):
    # Serbian Latin -> Cyrillic; only used for explicitly selected repair words.
    table = dict(zip("abvgdđežzijklmnop rstćufhcčš".replace(" ", ""), "абвгдђежзијклмнопрстћуфхцчш"))
    digraphs = {"lj": "љ", "nj": "њ", "dž": "џ"}
    out = []
    i = 0
    while i < len(text):
        pair = text[i:i+2]
        if pair.lower() in digraphs:
            char = digraphs[pair.lower()]
            out.append(char.upper() if pair[0].isupper() else char)
            i += 2
            continue
        char = text[i]
        mapped = table.get(char.lower(), char)
        out.append(mapped.upper() if char.isupper() else mapped)
        i += 1
    return spoken_text("".join(out))

def generate_repair(a):
    target_from_url(a.lesson)
    if a.mode not in ("estimate", "full"):
        raise ValueError("ISPRAVI koristi samo estimate ili full.")
    pages, _, _ = read_pages()
    html, pairs, current = pages[COMBINED]
    requested = list(dict.fromkeys(t.strip() for t in re.split(r"[;\n]+", a.words.split(":", 1)[1]) if t.strip()))
    if not requested or len(requested) > 100:
        raise ValueError("Navedi 1–100 srpskih reci, odvojenih tackom-zarezom.")
    allowed = {w[1] for w in pairs}
    unknown = [t for t in requested if t not in allowed]
    if unknown:
        raise ValueError("Nepoznata rec (kopiraj tacan tekst): " + ", ".join(unknown))
    voices = {"de": voice_id(a.de), "sr": voice_id(a.sr)}
    cache = cache_files()
    jobs = []
    for text in requested:
        spoken = sr_cyrillic(text)
        if spoken == spoken_text(text):
            raise ValueError("Nije moguce promeniti zapis za: " + text)
        name = digest("sr", voices["sr"], a.model, spoken) + ".mp3"
        jobs.append((text, spoken, name, cache.get(name)))
    charge = sum(len(spoken) for _, spoken, _, found in jobs if not found)
    summary(f"## DE-MAX — ciljana ispravka izgovora\nSrpskih snimaka: {len(jobs)} | Novi znakovi: {charge} | Model: {a.model}")
    for text, spoken, _, found in jobs:
        summary(f"{text} → {spoken} ({'cache' if found else 'novi snimak'})")
    if a.mode == "estimate":
        return
    if charge > a.max_chars:
        raise ValueError(f"Potrebno {charge} znakova, limit je {a.max_chars}. Nista nije generisano.")
    key = os.getenv("ELEVENLABS_API_KEY", "").strip()
    if charge and not key:
        raise ValueError("Nedostaje ELEVENLABS_API_KEY.")
    OUT.mkdir(exist_ok=True)
    (OUT / "audio").mkdir(exist_ok=True)
    mapping = {"de": {}, "sr": {}}
    for text, spoken, name, found in jobs:
        dest = OUT / "audio" / name
        if found:
            shutil.copyfile(found, dest)
        else:
            synthesis(key, voices["sr"], a.model, "sr", spoken, dest)
        mapping["sr"][text] = "audio/" + name
    (OUT / MARKER).write_text(json.dumps({"target": COMBINED, "pair_hash": pair_hash(pairs), "voices": voices, "model": a.model, "mode": "full", "repair": True, "audio": mapping}, ensure_ascii=False), encoding="utf-8")
    import html as html_escape
    rows = "".join("<p>"+html_escape.escape(t)+" — "+html_escape.escape(sp)+" <audio controls preload='none' src='"+mapping["sr"][t]+"'></audio></p>" for t, sp, _, _ in jobs)
    (OUT / "slusaj.html").write_text("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'><h1>Provera novog izgovora</h1>"+rows, encoding="utf-8")
    summary("Pripremljene su samo oznacene srpske reci; nemacki snimci i ostale reci nisu generisani.")

def choose_audio(text, lang, vid, model, current, pool, cache):
    # Keep existing recordings in place. For missing audio, first reuse the exact
    # selected voice/model cache, then another already-linked recording of the same text.
    name = digest(lang, vid, model, text) + ".mp3"
    if spoken_text(text) != text:
        # Preserve an explicitly repaired Cyrillic recording if already selected.
        p = valid_ref(current.get(text))
        if lang == "sr" and p and p.name == digest(lang, vid, model, sr_cyrillic(text)) + ".mp3":
            return p
        # A legacy recording may speak the slash; only use the normalized cache.
        return cache.get(name)
    p = valid_ref(current.get(text))
    if p:
        return p
    return cache.get(name) or pool[lang].get(text)

def summary(text):
    print(text, flush=True)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(text + "\n\n")

def generate(a):
    target = target_from_url(a.lesson)
    pages, _, _ = read_pages()
    html, all_pairs, current = pages[target]
    pairs = all_pairs[:5] if a.mode == "probe" else all_pairs
    voices = {"de": voice_id(a.de), "sr": voice_id(a.sr)}
    cache, pool = cache_files(), existing_pool(pages)
    jobs = []
    for lang, col in (("de", 0), ("sr", 1)):
        for text in dict.fromkeys(w[col] for w in pairs):
            vid = voices[lang]
            found = choose_audio(text, lang, vid, a.model, current[lang], pool, cache)
            if not found and a.mode == "sync":
                found = valid_ref(current[lang].get(text)) or pool[lang].get(text)
            jobs.append((lang, text, vid, found, found.name if found else digest(lang, vid, a.model, text) + ".mp3"))
    missing = [(lang, text) for lang, text, _, found, _ in jobs if not found]
    charge = sum(len(spoken_text(text)) for _, text in missing)
    summary(f"## DE-MAX: {target}\nKartice: {len(pairs)} | Postojeci snimci: {len(jobs)-len(missing)} | Nedostajuci: {len(missing)} | Novi znakovi: {charge} | Model: {a.model}")
    if a.mode == "estimate":
        return
    if a.mode != "sync" and charge > a.max_chars:
        raise ValueError(f"Potrebno {charge} novih znakova, limit {a.max_chars}. Nista nije generisano.")
    key = os.getenv("ELEVENLABS_API_KEY", "").strip()
    if a.mode != "sync" and charge and not key:
        raise ValueError("Nedostaje ELEVENLABS_API_KEY.")
    OUT.mkdir(exist_ok=True)
    (OUT / "audio").mkdir(exist_ok=True)
    mapping = {"de": {}, "sr": {}}
    for i, (lang, text, vid, found, name) in enumerate(jobs, 1):
        if not found and a.mode == "sync":
            continue
        dest = OUT / "audio" / name
        if found:
            shutil.copyfile(found, dest)
        else:
            synthesis(key, vid, a.model, lang, text, dest)
        mapping[lang][text] = "audio/" + name
        print(f"{i}/{len(jobs)} {lang}: {'cache' if found else 'novi audio'}", flush=True)
    (OUT / MARKER).write_text(json.dumps({"target": target, "pair_hash": pair_hash(all_pairs), "voices": voices, "model": a.model, "mode": a.mode, "audio": mapping}, ensure_ascii=False), encoding="utf-8")
    # Artifact preview keeps the submitted page's exact interface, not the legacy template.
    (OUT / "lektion.html").write_text(replace_constant(html, "GENERATED_AUDIO", mapping), encoding="utf-8")
    summary("Snimci su pripremljeni. " + ("Nije pozvan ElevenLabs API." if a.mode == "sync" or not charge else "Novi snimci generisani samo za nedostajuce reci."))

def publish(package):
    package = pathlib.Path(package)
    meta = json.loads((package / MARKER).read_text(encoding="utf-8"))
    target = meta["target"]
    if target not in PAGES or meta["mode"] not in ("full", "sync"):
        raise ValueError("Neispravan paket za objavu.")
    voices = {lang: voice_id(meta["voices"][lang]) for lang in ("de", "sr")}
    model = meta["model"]
    if model not in ("eleven_v4", "eleven_v3"):
        raise ValueError("Neispravan model.")
    pages, panel, data = read_pages()
    if pair_hash(pages[target][1]) != meta["pair_hash"]:
        raise ValueError("Reci ciljane lekcije promenjene su tokom generisanja; objava zaustavljena.")
    # Never replace HTML with an artifact snapshot: read the current main branch.
    for lang, col in (("de", 0), ("sr", 1)):
        allowed = {w[col] for w in pages[target][1]}
        for text, ref in meta["audio"][lang].items():
            if text not in allowed or not re.fullmatch(r"audio/[0-9a-f]{32}\.mp3", ref):
                raise ValueError("Neispravna audio mapa paketa.")
            if not audio_file(package / ref):
                raise ValueError("Nedostaje MP3 u paketu.")
    stable_audio = STABLE / "audio"
    stable_audio.mkdir(exist_ok=True)
    for p in (package / "audio").glob("*.mp3"):
        if re.fullmatch(r"[0-9a-f]{32}\.mp3", p.name) and audio_file(p) and not audio_file(stable_audio / p.name):
            shutil.copyfile(p, stable_audio / p.name)
    cache, pool = cache_files(), existing_pool(pages)
    for lang in ("de", "sr"):
        for text, ref in meta["audio"][lang].items():
            p = valid_ref(ref)
            if p:
                pool[lang].setdefault(text, p)
    updated = {}
    def localize(p):
        if not p:
            return None
        dest = stable_audio / p.name
        if not audio_file(dest):
            shutil.copyfile(p, dest)
        return "audio/" + p.name
    for name, (html, pairs, old) in pages.items():
        mapping = {"de": {}, "sr": {}}
        for lang, col in (("de", 0), ("sr", 1)):
            for text in dict.fromkeys(w[col] for w in pairs):
                if meta.get("repair"):
                    # Replace only the explicit repair selection, never other recordings.
                    selected_ref = meta["audio"][lang].get(text)
                    found = valid_ref(selected_ref) if selected_ref else valid_ref(old[lang].get(text))
                else:
                    found = choose_audio(text, lang, voices[lang], model, old[lang], pool, cache)
                    # Keep legacy audio until its corrected replacement exists.
                    if not found and spoken_text(text) != text:
                        found = valid_ref(old[lang].get(text)) or pool[lang].get(text)
                ref = localize(found)
                if ref:
                    mapping[lang][text] = ref
                    pool[lang].setdefault(text, STABLE / ref)
        updated[name] = mapping
        page = replace_constant(html, "GENERATED_AUDIO", mapping)
        if page != html:
            (STABLE / name).write_text(page, encoding="utf-8")
        count = sum(bool(mapping["de"].get(de)) + bool(mapping["sr"].get(sr)) for de, sr in pairs)
        summary(f"{name}: {count}/{2*len(pairs)} izgovora")
    # Search result audio must match the individual lesson.
    for row in data:
        mapping = updated[LESSONS[row["lesson"] - 1]]
        row["ad"] = mapping["de"].get(row["de"])
        row["as"] = mapping["sr"].get(row["sr"])
    updated_panel = replace_constant(panel, "DATA", data)
    if updated_panel != panel:
        (STABLE / PANEL).write_text(updated_panel, encoding="utf-8")
    summary(f"### Postojeci link (bez promene dizajna)\n{BASE_URL}{target}\n\nSve reci i pretraga: {BASE_URL}{PANEL}")
    return BASE_URL + target

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--publish", required=True)
    args = parser.parse_args()
    try:
        publish(args.publish)
    except (ValueError, RuntimeError) as e:
        sys.exit(str(e))
