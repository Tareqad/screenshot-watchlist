#!/usr/bin/env python3
# Screenshot Watchlist. Copyright (c) 2026 Tariq Adwan. All rights reserved except as granted by the license.
# Free for personal and other noncommercial use under the PolyForm Noncommercial License 1.0.0 (see LICENSE).
# Selling it, or using it in a business, needs written permission from the author.
"""Screenshot Watchlist (local-first). Needs only Python 3.8+ and Ollama.

Setup:
  1. Install Ollama: https://ollama.com   (and keep it running)
  2. ollama pull qwen2.5vl:7b
  3. python watchlist_local.py            (opens http://localhost:8765)

Options:  --port 8765   --model qwen2.5vl:7b (default model)   --tmdb-key KEY (movie look-ups)

Cloud providers (optional): add keys in Settings, or create keys.json next to this script:
  {"gemini": "your-key", "deepseek": "your-key", "openai": "your-key", "openrouter": "your-key", "tmdb": "your-key"}
or set GEMINI_API_KEY / DEEPSEEK_API_KEY / OPENAI_API_KEY / OPENROUTER_API_KEY.
keys.json is re-read on every page refresh, so no restart is needed after editing it.
DeepSeek's API is text-only, so it can be the Refiner but not the Reader.
Your list is saved in watchlist.json next to this script. Copy the whole folder to move to another PC.
Look-ups: anime -> AniList, with MyAnimeList (Jikan) as a backup, TV -> TVmaze, movies need a free TMDB key.
"""
import argparse, glob, json, os, re, shutil, sys, threading, time, urllib.error, urllib.parse, urllib.request, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

__version__ = "0.1.0"
_BUILD = "7f3a9c"  # opaque build id (not personal data); also appears in the page and in look-up requests
OLLAMA = "http://127.0.0.1:11434"
# When packaged as an .exe, keep keys.json and watchlist.json next to the program, not in a temporary folder
BASE = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
ap = argparse.ArgumentParser()
ap.add_argument("--model", default="qwen2.5vl:7b")
ap.add_argument("--port", type=int, default=8765)
ap.add_argument("--tmdb-key", default=os.environ.get("TMDB_KEY", ""))
args = ap.parse_args()

PROMPT = """This screenshot contains text, for example social media comments recommending shows.
Find every anime, movie, TV series, cartoon or documentary that is mentioned or recommended.
The text may be in any language, including Arabic, or a mix. Always give the title in English or romaji, even when the text writes it in another script (such as Arabic) or spells it phonetically.
Include every title, even if it is only mentioned in passing, in a short comment or in a list of recommendations, and expand common abbreviations (for example AOT = Attack on Titan).
Go through the comments one by one. For each title, put the words from the image that name it in "seen" (keep the original script). Do not add titles that are not written in the image.
Reply ONLY with JSON in this shape:
{"items":[{"seen":"exact words from the image","title":"official title (English or romaji)","type":"anime|movie|tv|other","country":null,"year":null,"episodes":null,"rating":null,"genre":null}]}
country is the 2-letter code of the country that made it (for example KR, JP, CN, TW, TH, US) or null. Asian dramas are type tv.
year, episodes (series only) and rating (approx MAL/IMDb, 0-10) must be numbers or null.
Use null when unsure. If none, reply {"items":[]}."""

REFINE = """Below is a JSON list of titles of anime, movies and TV series that were read from screenshots of social media comments. Some may be misspelled, abbreviated, nicknamed, joined together (for example "shrek2" means "Shrek 2"), written in another language (for example Arabic) or in the wrong category.
For each one, in the same order, return the real official title (in English or romaji), its type (anime|movie|tv|other; Asian dramas are tv), the 2-letter country code of the country that made it (for example KR, JP, CN, TW, TH, US), year, episodes (series only), approximate rating (0-10) and genre.
Reply ONLY with JSON: {"items":[{"id":1,"seen":null,"title":"...","orig":null,"type":"...","country":null,"year":null,"episodes":null,"rating":null,"genre":null}]}
Some items have "seen" instead of a title: the exact words from the screenshot (possibly Arabic, Korean, Chinese or slang). Find the anime, movie or series those words name and give its real official title (for example لعبة الحبار = Squid Game, المخطوفة = Spirited Away, سولو ليفلينج = Solo Leveling).
If "seen" clearly does not name any anime, movie or series (for example ordinary chat), return "title": null for that item.
For items with "seen", copy "seen" unchanged into your answer, and set "orig" to just the title words copied exactly from "seen" (same script, without words like series, movie, anime or opinions). Otherwise "seen" and "orig" are null.
Return exactly one item per input title, with the same "id" as the input. If you do not recognise a title, return it unchanged with null for the other fields. Never invent facts.

Titles:
"""

FILL = """For each anime, movie or TV series below, fill in ONLY the fields listed in "missing", using your own knowledge.
Fields: year (first release year, a number), episodes (episodes so far for a series, a number, null for a movie), rating (approximate MAL or IMDb score from 0 to 10, a number), genre (up to 3 genres as short text), country (2-letter code of the country that made it, for example KR, JP, CN, TW, TH, US).
Use null for anything you are not confident about. Never invent facts.
Reply ONLY with JSON: {"items":[{"year":null,"episodes":null,"rating":null,"genre":null,"country":null}]}
Return exactly one item per input, in the same order.

Items:
"""

PROVIDERS = {
    "openai": {"label": "OpenAI", "url": "https://api.openai.com/v1", "env": "OPENAI_API_KEY",
               "vision": True, "models": ["gpt-4o-mini", "gpt-4o"]},
    "deepseek": {"label": "DeepSeek", "url": "https://api.deepseek.com", "env": "DEEPSEEK_API_KEY",
                 "vision": False, "models": ["deepseek-chat", "deepseek-reasoner"]},
    "gemini": {"label": "Google Gemini", "url": "https://generativelanguage.googleapis.com/v1beta/openai",
               "env": "GEMINI_API_KEY", "vision": True, "models": ["gemini-2.0-flash", "gemini-1.5-flash"]},
    "openrouter": {"label": "OpenRouter", "url": "https://openrouter.ai/api/v1", "env": "OPENROUTER_API_KEY",
                   "vision": True, "models": ["google/gemini-2.0-flash-001", "deepseek/deepseek-chat"]},
}


ALIASES = {"gemini": ("gemini", "google"), "openai": ("openai",), "deepseek": ("deepseek",),
           "openrouter": ("openrouter",), "tmdb": ("tmdb", "themoviedb")}
LABELS = {"gemini": "Google Gemini", "deepseek": "DeepSeek", "openai": "OpenAI", "openrouter": "OpenRouter",
          "tmdb": "TMDB (movies)"}


def load_keys():
    dirs = []
    for d in (BASE, os.getcwd()):
        if d not in dirs:
            dirs.append(d)
    for d in dirs:
        for name in ("keys.json", "keys.json.txt"):
            path = os.path.join(d, name)
            if not os.path.exists(path):
                continue
            try:
                with open(path, encoding="utf-8-sig") as f:  # utf-8-sig also accepts Notepad's BOM
                    raw = json.load(f)
                keys = {}
                for k, v in raw.items():  # forgiving names: "Gemini", "GEMINI_API_KEY", "google"...
                    cleaned = re.sub(r"[^a-z]", "", str(k).lower())
                    val = str(v).strip().strip("\"'")
                    for prov, al in ALIASES.items():
                        if val and any(a in cleaned for a in al):
                            keys[prov] = val
                found = ", ".join(k for k in keys) or "none (check the names in the file)"
                return keys, f"{path} loaded. Keys found for: {found}"
            except Exception as e:
                return {}, f"{path} could not be read ({e}). Check the quotes and commas."
    return {}, "keys.json not found. Looked in: " + " and ".join(dirs) + ". You can also paste a key below."


def key_for(name):
    env = PROVIDERS[name]["env"] if name in PROVIDERS else ""
    return (os.environ.get(env, "") if env else "").strip() or load_keys()[0].get(name, "").strip()


def tmdb_key():
    return (args.tmdb_key or os.environ.get("TMDB_KEY", "") or load_keys()[0].get("tmdb", "")).strip()


def set_key(provider, key):
    if provider not in ALIASES:
        raise ValueError("unknown provider")
    # write to the same file load_keys() reads, so saving one key never hides the others
    path = os.path.join(BASE, "keys.json")
    for d in (BASE, os.getcwd()):
        hit = next((os.path.join(d, n) for n in ("keys.json", "keys.json.txt") if os.path.exists(os.path.join(d, n))), None)
        if hit:
            path = hit
            break
    data = {}
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8-sig") as f:
                data = json.load(f)
        except Exception:
            shutil.copyfile(path, path + ".bak")  # unreadable file: keep a copy and start fresh
    if key.strip():
        data[provider] = key.strip()
    else:
        data.pop(provider, None)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)


def status(ok, names):
    keys, note = load_keys()
    ms = ([args.model] if args.model in names else []) + [n for n in names if n != args.model]
    prov = {"ollama": {"label": "Local (Ollama)", "ready": ok, "vision": True, "models": ms or [args.model]}}
    for k, v in PROVIDERS.items():
        prov[k] = {"label": v["label"], "ready": bool(key_for(k)), "vision": v["vision"], "models": v["models"]}
    keylist = [{"id": k, "label": LABELS[k], "ready": bool(tmdb_key() if k == "tmdb" else key_for(k))} for k in LABELS]
    return {"ok": ok, "model": args.model, "models": names, "providers": prov, "keys_note": note, "keylist": keylist}


class AgentError(RuntimeError):
    def __init__(self, msg, kind="other"):
        super().__init__(msg)
        self.kind = kind


def cloud_chat(name, model, messages):
    pv, key = PROVIDERS[name], key_for(name)
    if not key:
        raise AgentError(f"No API key saved for {pv['label']}", "auth")

    def call(json_mode):
        body = {"model": model, "messages": messages, "temperature": 0}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        req = urllib.request.Request(pv["url"] + "/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                return json.loads(r.read())["choices"][0]["message"]["content"]
        except urllib.error.HTTPError as e:
            e.detail = e.read().decode(errors="replace")[:300]
            raise
        except OSError as e:
            raise AgentError(f"Could not reach {pv['label']} ({e})", "net")

    try:
        return call(True)
    except urllib.error.HTTPError as e:
        if e.code == 400:  # some models reject JSON mode, retry without it
            try:
                return call(False)
            except urllib.error.HTTPError as e2:
                e = e2
        detail = getattr(e, "detail", "")
        if e.code in (402, 429) or (e.code != 400 and re.search(r"quota|credit|billing|balance|exceed|rate.?limit", detail, re.I)):
            kind = "limit"
        elif e.code in (401, 403):
            kind = "auth"
        else:
            kind = "other"
        raise AgentError(f"{pv['label']} error {e.code}: {detail}", kind)


def ollama(path, payload=None, timeout=600):
    req = urllib.request.Request(OLLAMA + path, data=json.dumps(payload).encode() if payload is not None else None,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


RUN = {"mode": "auto", "switch": True}   # mode: auto | gpu | share ; switch = try another local model if one fails
SHARE_LAYERS = 18                          # refiner layers kept on the GPU in "share" mode (rest run on CPU/RAM)
VISION_HINT = ("vl", "llava", "vision", "minicpm-v", "gemma3", "moondream", "llama3.2-vision")


def gpu_opts(role, model):
    """Extra Ollama options. 'share' keeps the refiner partly on CPU/RAM so both models fit in VRAM and don't swap."""
    mode = RUN["mode"]
    if mode == "auto":
        mode = "share" if role == "refiner" and model != ARGS_READER.get("model") and ARGS_READER.get("model") else "gpu"
    if mode == "share" and role == "refiner" and model != ARGS_READER.get("model"):
        return {"num_gpu": SHARE_LAYERS, "num_thread": max(2, (os.cpu_count() or 8) // 2)}
    return {}


ARGS_READER = {}
BAD = {}   # model that failed -> replacement that worked (per run), so a bad model isn't retried every call


def llm(provider, model, prompt, img=None, role=None):
    role = role or ("reader" if img else "refiner")
    if provider in PROVIDERS:
        model = model or PROVIDERS[provider]["models"][0]
        content = prompt if not img else [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + img}}]
        return cloud_chat(provider, model, [{"role": "user", "content": content}])
    msg = {"role": "user", "content": prompt}
    if img:
        msg["images"] = [img]
    name = model or args.model
    base = {"model": name, "stream": False, "keep_alive": "5m", "options": {"temperature": 0, "num_ctx": 8192, **gpu_opts(role, name), **({"num_predict": 2500, "repeat_penalty": 1.1} if img else {})}, "messages": [msg]}
    last, thought = None, False
    # Ask for JSON with thinking off; if the model returns nothing, try once more without JSON mode
    for extra in ({"format": "json", "think": False}, {"think": False}):
        try:
            try:
                m = ollama("/api/chat", {**base, **extra})["message"]
            except urllib.error.HTTPError as e:
                if e.code != 400:
                    raise
                m = ollama("/api/chat", {**base, **{k: v for k, v in extra.items() if k != "think"}})["message"]
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:200]
            last = AgentError(f"Ollama error {e.code}: {detail}", "model" if e.code == 404 else "other")
            if e.code == 404:  # model not installed
                raise last
            continue
        except TimeoutError:
            raise AgentError(f"{name} took too long to answer. Try Split = GPU only in Settings, or a smaller model.", "other")
        except OSError as e:
            if "timed out" in str(e):
                raise AgentError(f"{name} took too long to answer. Try Split = GPU only in Settings, or a smaller model.", "other")
            raise AgentError("Could not reach Ollama. Start the Ollama app and try again.", "down")
        text = m.get("content") or ""
        if text.strip():
            return text
        if (m.get("thinking") or "").strip():
            thought = True
            break  # a "thinking" model used its whole answer on thinking; retrying only wastes minutes
    if thought:
        raise AgentError(f"{name} spent its whole answer 'thinking' and returned nothing. "
                         "Pick a model that doesn't think, such as qwen2.5vl:7b or qwen3-vl:8b-instruct.", "model")
    if last:
        raise last
    return ""


def pick_auto(role):
    """Best installed local model for a role: reader = a vision model (qwen2.5vl first), refiner = aya-expanse first."""
    have = [m["name"] for m in ollama("/api/tags", timeout=5).get("models", []) if "embed" not in m["name"]]
    order = ("qwen2.5vl", "gemma3", "llava", "minicpm-v") if role == "reader" else ("aya-expanse", "qwen2.5", "llama3", "gemma", "qwen")
    for pref in order:
        for n in have:
            if n.lower().startswith(pref) and not (role == "reader" and not any(v in n.lower() for v in VISION_HINT)):
                return n
    if not have:
        raise AgentError("No Ollama models are installed. Run: ollama pull qwen2.5vl:7b", "model")
    return have[0]


def llm_switch(prov, model, prompt, img=None, role="refiner"):
    if prov not in PROVIDERS and model == "auto":
        model = pick_auto(role)
    """Call llm(); if a local model is missing or a 'thinker', try the other installed local models. Returns (text, used_model)."""
    if prov not in PROVIDERS and (model or args.model) in BAD and RUN["switch"] and BAD[model or args.model] != "":
        model = BAD[model or args.model]  # a replacement already proved to work this session
    try:
        return llm(prov, model, prompt, img, role), ""
    except AgentError as e:
        if prov in PROVIDERS or not RUN["switch"] or e.kind != "model":
            raise
        first = e
    BAD.setdefault(model or args.model, "")
    have = [m["name"] for m in ollama("/api/tags", timeout=5).get("models", [])]
    cands = [n for n in have if n != (model or args.model) and "embed" not in n]
    if role == "reader":
        cands = [n for n in cands if any(v in n.lower() for v in VISION_HINT)]
    else:  # refiner: prefer text models, then vision ones
        cands.sort(key=lambda n: any(v in n.lower() for v in VISION_HINT))
    for n in cands[:3]:
        try:
            out = llm(prov, n, prompt, img, role)
            BAD[model or args.model] = n
            return out, n
        except AgentError as e:
            if e.kind not in ("model", "other"):
                raise
    raise first


def unload_all():
    """Ask Ollama to drop every loaded model from RAM/VRAM right now."""
    names = [m.get("name") or m.get("model") for m in ollama("/api/ps", timeout=5).get("models", [])]
    for n in names:
        ollama("/api/generate", {"model": n, "keep_alive": 0}, timeout=30)
    return len(names)


def parse_items(text):
    text = (text or "").strip()
    dec = json.JSONDecoder()
    for m in re.finditer(r"[\[{]", text):
        try:
            data, _ = dec.raw_decode(text[m.start():])  # ignores any text around the JSON
        except ValueError:
            continue
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            return data["items"]
        if isinstance(data, list) and all(isinstance(x, dict) for x in data):
            return data
    # The answer was cut off: keep every complete {"title": ...} object it managed to write
    found, end = [], 0
    for m in re.finditer(r"\{", text):
        if m.start() < end:
            continue
        try:
            data, n = dec.raw_decode(text[m.start():])
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("title"):
            found.append(data)
            end = m.start() + n
    if found:
        return found
    why = f"it said: {text[:150]!r}" if text else "it returned an empty answer"
    raise ValueError(f"the model did not return a usable list of titles ({why}). Try another model")


UA = {"User-Agent": f"watchlist-local/{__version__} (build {_BUILD})"}


def get(url, timeout=15, data=None, headers=None, tries=2):
    """GET (or POST when data is given) JSON, retrying once on timeouts and temporary server errors."""
    for i in range(tries):
        try:
            req = urllib.request.Request(url, data=data, headers={**UA, **(headers or {})})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and i < tries - 1:
                try:  # rate limited: wait as long as the site asks (up to 10 s)
                    wait = min(10.0, float(e.headers.get("Retry-After") or 1.5))
                except (TypeError, ValueError):
                    wait = 1.5
                time.sleep(wait)
                continue
            raise
        except OSError:  # timeouts, DNS problems, blocked connections
            if i < tries - 1:
                time.sleep(1)
                continue
            raise


def q(t):
    return urllib.parse.quote(t)


_jlock, _jlast = threading.Lock(), [0.0]


def jikan_gate():
    with _jlock:  # Jikan allows about 3 requests per second, even when several look-ups run at once
        wait = _jlast[0] + 0.4 - time.time()
        if wait > 0:
            time.sleep(wait)
        _jlast[0] = time.time()


def look_jikan(t):
    jikan_gate()
    rows = get(f"https://api.jikan.moe/v4/anime?q={q(t)}&limit=1&sfw=true", timeout=8, tries=1).get("data") or []
    if not rows:
        return None
    d = rows[0]
    year = d.get("year") or ((d.get("aired") or {}).get("prop", {}).get("from", {}) or {}).get("year")
    return {"title": d.get("title_english") or d["title"], "year": year, "episodes": d.get("episodes"),
            "rating": d.get("score"), "genre": ", ".join(g["name"] for g in d.get("genres", [])[:3]),
            "poster": d["images"]["jpg"]["image_url"], "url": d["url"], "source": "MyAnimeList"}


def look_anilist(t):
    query = ("query($s:String){Media(search:$s,type:ANIME){title{english romaji} startDate{year} episodes "
             "averageScore genres countryOfOrigin coverImage{medium} siteUrl}}")
    try:
        d = get("https://graphql.anilist.co", data=json.dumps({"query": query, "variables": {"s": t}}).encode(),
                headers={"Content-Type": "application/json", "Accept": "application/json"}, tries=3)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None  # no match
        raise
    m = (d.get("data") or {}).get("Media")
    if not m:
        return None
    sc = m.get("averageScore")
    return {"title": m["title"].get("english") or m["title"].get("romaji"),
            "year": (m.get("startDate") or {}).get("year"), "episodes": m.get("episodes"),
            "rating": round(sc / 10, 1) if sc else None, "genre": ", ".join((m.get("genres") or [])[:3]),
            "poster": (m.get("coverImage") or {}).get("medium"), "url": m.get("siteUrl"), "country": m.get("countryOfOrigin"), "source": "AniList"}


def look_itunes(t):
    rows = get(f"https://itunes.apple.com/search?term={q(t)}&entity=movie&limit=1").get("results") or []
    if not rows:
        return None
    m = rows[0]
    return {"title": m.get("trackName"), "year": (m.get("releaseDate") or "")[:4] or None, "episodes": None,
            "rating": None, "genre": m.get("primaryGenreName"), "poster": m.get("artworkUrl100"),
            "url": m.get("trackViewUrl"), "source": "Apple iTunes"}


def look_tvmaze(t):
    try:
        d = get(f"https://api.tvmaze.com/singlesearch/shows?q={q(t)}&embed=episodes")
    except urllib.error.HTTPError:
        return None  # 404 means no match
    eps = len((d.get("_embedded") or {}).get("episodes", []))
    return {"title": d["name"], "year": (d.get("premiered") or "")[:4] or None, "episodes": eps or None,
            "rating": (d.get("rating") or {}).get("average"), "genre": ", ".join(d.get("genres", [])[:3]),
            "poster": (d.get("image") or {}).get("medium"), "url": d.get("url"), "source": "TVmaze",
            "country": ((d.get("network") or {}).get("country") or (d.get("webChannel") or {}).get("country") or {}).get("code")}


ASIA = {"KR", "JP", "CN", "TW", "HK", "TH", "VN", "PH", "ID", "MY", "SG", "IN"}
LANG_CC = {"ko": "KR", "ja": "JP", "th": "TH", "vi": "VN", "id": "ID", "ms": "MY", "tl": "PH", "fil": "PH",
           "hi": "IN", "ta": "IN", "te": "IN", "ml": "IN", "cn": "HK"}


def tmdb_fits(r, cc):
    """Does this TMDB search result come from country cc?"""
    lang, oc = r.get("original_language"), r.get("origin_country") or []
    if cc in oc:
        return True
    if lang == "zh":
        return cc in ("CN", "TW", "HK")
    if lang == "en":
        return cc in ("US", "GB", "CA", "AU", "IE", "NZ")
    return LANG_CC.get(lang) == cc


def look_tmdb(t, kind, cc=""):
    first = "movie" if kind == "movie" else "tv"
    key = urllib.parse.quote(tmdb_key())
    fallback, fits = None, []
    # With a country hint (from the reader), prefer the best-known version made there (Korean "The Glory",
    # Thai "Bad Genius"), searching movies and series together because readers often mix them up
    for k in ([first, "tv" if first == "movie" else "movie"] if cc else [first]):
        rows = (get(f"https://api.themoviedb.org/3/search/{k}?api_key={key}&query={q(t)}").get("results") or [])[:8]
        if rows and not fallback:
            fallback = (k, rows[0])
        fits += [(k, r) for r in rows if tmdb_fits(r, cc)] if cc else []
    pick = max(fits, key=lambda kr: kr[1].get("vote_count") or 0) if fits else fallback
    if not pick:
        return None
    k, row = pick
    d = get(f"https://api.themoviedb.org/3/{k}/{row['id']}?api_key={key}")
    date = d.get("release_date") or d.get("first_air_date") or ""
    va = d.get("vote_average")
    if k == "tv":
        oc = d.get("origin_country") or []
        country = next((c for c in oc if c in ASIA), oc[0] if oc else None)
    else:
        lang = d.get("original_language")
        pcs = [c.get("iso_3166_1") for c in d.get("production_countries") or []]
        country = LANG_CC.get(lang)
        if lang == "zh":
            country = next((c for c in pcs if c in ("CN", "TW", "HK")), "CN")
        elif not country and pcs:
            country = pcs[0]
    return {"title": d.get("title") or d.get("name"), "year": date[:4] or None,
            "episodes": d.get("number_of_episodes"), "rating": round(va, 1) if va else None,
            "genre": ", ".join(g["name"] for g in d.get("genres", [])[:3]), "country": country,
            "poster": "https://image.tmdb.org/t/p/w154" + d["poster_path"] if d.get("poster_path") else None,
            "url": f"https://www.themoviedb.org/{k}/{d['id']}", "source": "TMDB", "kind": k}


def native_name(words, orig=""):
    """Find a show from its name as written in Arabic, Korean, Chinese... TMDB stores names in many languages.
    Tries the refiner's title words (orig) first, then runs of 2+ non-Latin words from the comment
    ("مسلسل لعبة الحبار رهيب" -> "لعبة الحبار"), longest first. Returns its English name and kind, or None. Free, no AI."""
    if not tmdb_key() or not (words.strip() or orig.strip()):
        return None
    key = urllib.parse.quote(tmdb_key())
    w = [x for x in re.split(r"[\s,.!?،؟:;()\"'“”«»]+", words)
         if x and not re.search(r"[A-Za-z\d]", x) and not re.fullmatch(r"[\W_]+", x)]
    spans = [" ".join(w[i:i + n]) for n in range(min(len(w), 5), 1, -1) for i in range(len(w) - n + 1)]
    spans += [x for x in w if len(x) >= 2 and re.search(r"[぀-ヿ㐀-鿿฀-๿]", x)]  # Chinese, Japanese, Thai: no spaces between words
    spans = [s for s in dict.fromkeys(([orig.strip()] if orig.strip() else []) + spans) if len(s.replace(" ", "")) >= 3][:12]
    for s in spans:
        rows = get(f"https://api.themoviedb.org/3/search/multi?api_key={key}&language=en-US&query={q(s)}").get("results") or []
        rows = [r for r in rows[:4] if r.get("media_type") in ("movie", "tv") and (r.get("title") or r.get("name"))]
        if not rows:
            continue
        best = max(rows, key=lambda r: r.get("vote_count") or 0)  # المخطوفة: Spirited Away, not the 1991 film of that name
        name = best.get("title") or best.get("name")
        # only well-known shows with an English name, so ordinary words don't match some obscure film
        if (best.get("vote_count") or 0) >= 100 and re.search(r"[A-Za-z]", name):
            return {"title": name, "kind": best["media_type"], "matched": s}
    return None


def net_msg(site, e):
    if isinstance(e, urllib.error.HTTPError):
        return f"{site} rejected the API key" if e.code == 401 else f"{site} returned error {e.code}"
    return f"could not reach {site} (timed out or blocked)"


DOWN, CACHE = {}, {}


def variants(t):
    t = t.strip()
    out = [t]

    def add(v):
        v = re.sub(r"\s+", " ", v).strip()
        if v and v.lower() not in [o.lower() for o in out]:
            out.append(v)

    add(re.sub(r"(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])", " ", t))  # shrek2 -> shrek 2
    add(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", t))  # AttackOnTitan -> Attack On Titan
    add(re.sub(r"[_\-.:!?]+", " ", t))
    add(re.sub(r"\b(?:season|part|cour|s)\s*\d+\b|\b\d+(?:st|nd|rd|th)\s+season\b", "", t, flags=re.I))
    return out[:4]


def lookup(t, kind, cc=""):
    cc = cc.upper() if re.fullmatch(r"[A-Za-z]{2}", cc or "") else ""
    ck = (t.strip().lower(), kind, cc)
    if ck in CACHE:
        return CACHE[ck]
    r, errs = None, []

    def attempt(site, fn, *a):
        if DOWN.get(site, 0) > time.time():
            errs.append(f"{site} is not responding, skipped for a moment")
            return None
        try:
            return fn(*a)
        except Exception as e:
            if not isinstance(e, urllib.error.HTTPError) or e.code >= 500 or e.code == 429:
                DOWN[site] = time.time() + 90  # stop waiting on a dead site for 90 seconds
            errs.append(net_msg(site, e))
            return None

    def find(site, fn, *a):
        for v in variants(t):
            n = len(errs)
            res = attempt(site, fn, v, *a)
            if res or len(errs) > n:
                return res
        return None

    if kind == "anime":
        r = find("AniList", look_anilist)
        if not r and not errs:  # AniList answered "no match": MyAnimeList is only a bonus, so if it is unreachable that is not an error
            n = len(errs)
            r = find("MyAnimeList", look_jikan)
            if not r:
                del errs[n:]
    elif kind == "movie":
        r = (tmdb_key() and find("TMDB", look_tmdb, kind, cc)) or find("Apple iTunes", look_itunes)
    elif kind == "tv":
        r = (tmdb_key() and find("TMDB", look_tmdb, kind, cc)) or find("TVmaze", look_tvmaze)
    elif kind == "other" and tmdb_key():
        r = find("TMDB", look_tmdb, kind, cc)
    if r:
        CACHE[ck] = {"found": True, **r}
        return CACHE[ck]
    if errs:
        return {"error": "; ".join(errs) + ". Check your internet connection, VPN or firewall, then try again"}
    if kind == "movie" and not tmdb_key():
        return {"found": False, "note": "No match found. A free TMDB key (Settings > API keys) finds more movies and adds ratings"}
    return {"found": False, "note": "No match found. Edit the name and try again"}


DATA_FILE = os.path.join(BASE, "watchlist.json")


def load_data():
    try:
        with open(DATA_FILE, encoding="utf-8-sig") as f:
            d = json.load(f)
        return {"exists": True, "path": DATA_FILE, "items": d.get("items", []), "prefs": d.get("prefs", {}), "ts": d.get("ts", 0)}
    except FileNotFoundError:
        return {"exists": False, "path": DATA_FILE}
    except Exception as e:
        return {"exists": False, "path": DATA_FILE, "error": f"watchlist.json is unreadable ({e})."}


_save_lock = threading.Lock()


def save_data(d):
    with _save_lock:  # one writer at a time, so overlapping saves can never corrupt the file
        tmp = DATA_FILE + f".{threading.get_ident()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"items": d.get("items", []), "prefs": d.get("prefs", {}), "ts": d.get("ts", 0)},
                      f, ensure_ascii=False, indent=1)
        if os.path.exists(DATA_FILE):
            shutil.copyfile(DATA_FILE, DATA_FILE + ".bak")  # the previous version
            dated = os.path.join(BASE, "watchlist.backup-" + time.strftime("%Y%m%d") + ".json")
            if not os.path.exists(dated):  # one backup per day, the last 7 are kept
                shutil.copyfile(DATA_FILE, dated)
                for old in sorted(glob.glob(os.path.join(BASE, "watchlist.backup-*.json")))[:-7]:
                    os.remove(old)
        os.replace(tmp, DATA_FILE)


PAGE = r"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Screenshot Watchlist</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
:root{--bg:#f4f3ef;--card:#fff;--ink:#1c1c1a;--mute:#74736c;--line:#e3e1d9;--acc:#4f46e5;--accink:#fff;--ok:#1f8a4c;--warn:#b7791f;--bad:#c0392b;--chip:#efeee8}
@media(prefers-color-scheme:dark){:root{--bg:#141417;--card:#1e1e22;--ink:#ecebe6;--mute:#9a9992;--line:#32323a;--acc:#8b7dff;--accink:#13131a;--ok:#4cc38a;--warn:#e0a84a;--bad:#ff7a6b;--chip:#2a2a30}}
*{box-sizing:border-box}[hidden]{display:none!important}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1080px;margin:0 auto;padding:16px 16px 40px;display:flex;flex-direction:column;gap:12px}
.top{display:flex;align-items:center;gap:10px}h1{font-size:20px;margin:0}.sp{flex:1}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:12px;display:flex;flex-direction:column;gap:10px}
.bar{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
button,select,input[type=search],input:not([type]),input[type=password],summary.btn,a.btnlink{font:inherit;color:var(--ink);background:var(--card);border:1px solid var(--line);border-radius:9px;padding:6px 12px;text-decoration:none}
button{cursor:pointer}button:hover:not(:disabled){border-color:var(--mute)}button:disabled{opacity:.45;cursor:default}
button.pri{background:var(--acc);border-color:var(--acc);color:var(--accink);font-weight:600}
button.ghost{border-color:transparent;background:transparent;color:var(--mute)}
.ic{padding:2px 7px;border-radius:7px;line-height:1.3}.ic.on{background:var(--ok);border-color:var(--ok);color:#fff}
select{padding:5px 8px;max-width:210px}
.chip{font-size:12px;padding:2px 9px;border-radius:99px;background:var(--chip);color:var(--mute)}.chip.ok{color:var(--ok)}.chip.bad{color:var(--bad)}
.note{display:flex;gap:10px;align-items:flex-start;justify-content:space-between;padding:9px 12px;border-radius:10px;border:1px solid var(--line);background:var(--card);font-size:13px}
.note.ok{border-color:var(--ok)}.note.warn{border-color:var(--warn)}.note.err{border-color:var(--bad);color:var(--bad)}
.drop{display:block;border:2px dashed var(--line);border-radius:12px;padding:16px;text-align:center;cursor:pointer;color:var(--mute)}.drop.over{border-color:var(--acc)}
.thumbs{display:flex;gap:6px;flex-wrap:wrap}.thumbs:empty{display:none}.thumbs img{height:48px;border-radius:6px;border:1px solid var(--line)}
.chk{display:flex;gap:5px;align-items:center;color:var(--mute)}
.tabs{display:flex;gap:4px;flex-wrap:wrap}.tabs button{border-radius:99px;padding:4px 12px}.tabs .on{background:var(--ink);color:var(--bg);border-color:var(--ink)}
table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:7px 8px;border-bottom:1px solid var(--line);vertical-align:middle}
th{font-size:11px;color:var(--mute);text-transform:uppercase;font-weight:600}td.n{white-space:nowrap}
.tt{display:flex;gap:10px;align-items:center}.poster{height:48px;width:34px;object-fit:cover;border-radius:5px;flex:none;background:var(--chip)}
.ti{font-weight:600}.ti a{color:inherit;text-decoration:none}.ti a:hover{text-decoration:underline}
.meta{font-size:11px;color:var(--mute)}.meta .w{color:var(--warn)}.meta button,.meta a{all:unset;cursor:pointer;color:var(--acc);margin-left:6px}
tr.done .ti{opacity:.5;text-decoration:line-through}
.o{font-size:11px;font-weight:600;padding:1px 7px;border-radius:99px;background:var(--chip)}.o.a{background:color-mix(in srgb,var(--acc) 18%,transparent);color:var(--acc)}
.empty{color:var(--mute);text-align:center;padding:22px}.mute{color:var(--mute)}
.menu{position:relative}summary.btn{list-style:none;cursor:pointer}summary.btn::-webkit-details-marker{display:none}
.pop{position:absolute;right:0;top:calc(100% + 4px);z-index:5;background:var(--card);border:1px solid var(--line);border-radius:10px;padding:5px;display:flex;flex-direction:column;min-width:180px;box-shadow:0 6px 20px rgba(0,0,0,.15)}
.pop button{border:0;text-align:left;background:transparent}.pop button:hover{background:var(--chip)}
dialog{border:1px solid var(--line);border-radius:14px;background:var(--card);color:var(--ink);padding:18px;width:min(560px,calc(100% - 32px))}dialog::backdrop{background:rgba(0,0,0,.5)}
dialog h3{margin:0 0 10px;font-size:16px}dialog h4{margin:14px 0 6px;font-size:12px;color:var(--mute);text-transform:uppercase}
.fld{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:6px 0}.fld>b{width:62px}.fld input:not([type]),.fld input[type=password]{flex:1;min-width:140px}
.foot{display:flex;gap:8px;justify-content:flex-end;align-items:center;margin-top:14px;flex-wrap:wrap}
.credit{color:var(--mute);font-size:11px;text-align:center;padding:14px 16px 22px}
.ti .tl{cursor:pointer}.ti .tl:hover{text-decoration:underline}
dialog.cardd{width:min(720px,calc(100% - 32px));padding:0;overflow:hidden}.cdb{display:flex;gap:20px;padding:20px}
.cdb img{width:260px;max-height:400px;object-fit:cover;border-radius:12px;flex:none;background:var(--chip);align-self:flex-start}.cdb img[hidden]{display:none}
.cdi{flex:1;min-width:0}.cdi h2{margin:0 0 6px;font-size:22px}.cdi dl{display:grid;grid-template-columns:auto 1fr;gap:5px 14px;margin:14px 0}.cdi dt{color:var(--mute);font-size:12px;text-transform:uppercase;align-self:center}.cdi dd{margin:0}
.btnlink{display:inline-block;padding:5px 12px;border:1px solid var(--line);border-radius:8px;color:var(--ink);text-decoration:none;background:var(--chip)}.btnlink[hidden]{display:none}
@media(max-width:620px){.cdb{flex-direction:column;align-items:center}.cdb img{width:200px}}
@media(max-width:860px){.hg{display:none}}
</style></head><body><main>
<header class="top"><h1>Screenshot Watchlist</h1><span id="ollama" class="chip"></span><span class="sp"></span><button id="cfgb">⚙ Settings</button></header>
<div id="note" class="note" hidden><span id="nt"></span><button id="nd" class="ic" title="Dismiss">×</button></div>

<section class="card">
<label class="drop" id="drop"><input id="file" type="file" accept="image/*" multiple hidden>Drop, paste or click to add screenshots</label>
<div class="thumbs" id="thumbs"></div>
<div class="bar">
<button class="pri" id="go" disabled>Extract titles</button>
<span id="ctl" hidden><button id="pb">Pause</button> <button id="sb">Stop</button></span>
<label class="chk" title="Splits tall phone screenshots into overlapping parts so small text stays readable. Slower, finds more."><input type="checkbox" id="hd" checked>High detail</label>
<span class="sp"></span><button class="ghost" id="clr">Clear screenshots</button>
</div>
</section>

<section class="card">
<div class="bar"><div class="tabs" id="tabs"></div><span class="sp"></span><input type="search" id="sq" placeholder="Search titles"></div>
<div class="bar">
<select id="rg" title="Country of origin"><option value="all">All origins</option><option value="asia">Asian (any)</option><option value="kr">Korean</option><option value="jp">Japanese</option><option value="cn">Chinese / Taiwan / HK</option><option value="th">Thai</option><option value="oa">Other Asian</option><option value="na">Not Asian</option><option value="un">Unknown origin</option></select>
<select id="wf" title="Status"><option value="all">All titles</option><option value="todo">To watch</option><option value="done">Watched</option><option value="liked">👍 Liked</option><option value="disliked">👎 Disliked</option><option value="nf">Not found online</option><option value="inc">Missing details</option></select>
<span class="sp"></span>
<button id="rnd" title="Pick a random title you haven't watched. Uses the current tab and filters, skips 👎 titles.">🎲 Random</button><button class="pri" id="lk">Look up missing</button><button id="rk" hidden>Re-check selected</button>
<details class="menu" id="menu"><summary class="btn">More ▾</summary><div class="pop">
<button id="copy">Copy list</button><button id="csv">Download CSV</button><button id="exp">Export backup</button><button id="impb">Import backup</button><button id="purge" title="Removes titles that are 'Not found online' and were seen only once. Titles you rated or watched are kept.">Remove junk (not found, seen once)</button><button id="forget">Forget read screenshots</button><button id="reset">Reset list</button></div></details>
<input id="imp" type="file" accept=".json,application/json" hidden>
</div>
<table><thead><tr><th><input type="checkbox" id="sa" title="Select all in this view"></th><th>Title</th><th>Type</th><th>Origin</th><th>Year</th><th>Eps</th><th>Rating</th><th class="hg">Genre</th><th></th></tr></thead><tbody id="body"></tbody></table>
<div class="bar"><button id="pv">‹</button><span id="pg" class="mute"></span><button id="nx">›</button><span class="sp"></span><select id="ps" title="Rows per page"><option>10</option><option>20</option><option>50</option></select></div>
</section>
</main>
<!-- wl:7f3a9c -->
<footer class="credit">Screenshot Watchlist v%VERSION% · © 2026 Tariq Adwan · Free for personal use (PolyForm Noncommercial) · This product uses the TMDB API but is not endorsed or certified by TMDB.</footer>

<dialog id="cfg"><h3>Settings</h3>
<h4>Agents</h4>
<div class="fld"><b>Reader</b><select id="rp"></select><select id="rm"></select><input id="rc" hidden placeholder="model name"></div>
<div class="fld"><b>Refiner</b><select id="fp"></select><select id="fm"></select><input id="fc" hidden placeholder="model name"></div>
<h4>API keys</h4>
<div class="fld"><select id="kp"></select><input type="password" id="kv" placeholder="paste key" autocomplete="off"><button id="ks">Save</button></div>
<h4>Models</h4>
<div class="fld"><b>Split</b><select id="rmode" title="Auto shares the Refiner between GPU and CPU/RAM when the two models differ, so they don't swap in and out of VRAM"><option value="auto">Auto</option><option value="gpu">GPU only</option><option value="share">Share GPU + CPU</option></select>
<label class="chk" title="If a local model is missing or only 'thinks', try another installed one"><input type="checkbox" id="rsw" checked>Auto-switch model on failure</label></div>
<h4>Memory</h4>
<div class="fld"><label class="chk"><input type="checkbox" id="ul" checked>Free memory when a job finishes</label><button id="fn">Free memory now</button></div>
<div class="meta" id="cm"></div><div class="meta" id="keys"></div><div class="meta" id="fpath"></div>
<div class="foot"><button class="pri" id="cfgx">Done</button></div></dialog>

<dialog id="ag"><h3 id="agt"></h3><p id="agm" class="mute"></p>
<div class="fld"><b>Agent</b><select id="ap"></select><select id="am"></select><input id="ac" hidden placeholder="model name"></div>
<div class="fld"><b>API key</b><input type="password" id="ak" placeholder="paste a new key (optional)" autocomplete="off"></div>
<div class="meta" id="agerr"></div>
<div class="foot"><button id="agx">Stop</button><button id="ags">Skip AI</button><button class="pri" id="agc">Continue</button></div></dialog>

<dialog id="cd" class="cardd"><div class="cdb"><img id="cdp" alt=""><div class="cdi"><h2 id="cdt"></h2><div id="cdm" class="meta"></div><dl id="cdl"></dl><div id="cdn" class="meta"></div>
<div class="foot"><a id="cdg" class="btnlink" target="_blank" rel="noopener">Google</a><a id="cdd" class="btnlink" target="_blank" rel="noopener">TMDB page</a><a id="cds" class="btnlink" target="_blank" rel="noopener" hidden></a><span class="sp"></span></div>
<div class="foot"><button id="cdu" title="I liked it">👍</button><button id="cdn2" title="I didn't like it">👎</button><button id="cdw">Mark watched</button><span class="sp"></span><button id="cdr" hidden>🎲 Another</button><button id="cde">Edit</button><button class="pri" id="cdx">Close</button></div></div></div></dialog>

<dialog id="ed"><h3>Edit title</h3>
<div class="fld"><b>Name</b><input id="et" placeholder="e.g. Shrek 2"></div>
<div class="fld"><b>Type</b><select id="ey"></select></div>
<div class="fld"><b>Origin</b><select id="eo"></select></div>
<div class="foot"><a id="eg" class="btnlink" target="_blank" rel="noopener">Search Google</a><span class="sp"></span><button id="ecx">Cancel</button><button class="pri" id="esv">Save &amp; look up</button></div></dialog>

<script>
const TYPES={anime:"Anime",movie:"Movie",tv:"TV series",other:"Other"};
const CN={KR:"South Korea",JP:"Japan",CN:"China",TW:"Taiwan",HK:"Hong Kong",TH:"Thailand",VN:"Vietnam",PH:"Philippines",ID:"Indonesia",MY:"Malaysia",SG:"Singapore",IN:"India",US:"United States",GB:"United Kingdom",FR:"France",DE:"Germany",ES:"Spain",IT:"Italy",CA:"Canada",AU:"Australia",MX:"Mexico",BR:"Brazil",TR:"Turkey"};
const ASIA=["KR","JP","CN","TW","HK","TH","VN","PH","ID","MY","SG","IN"];
const NAMES={"south korea":"KR","korea":"KR","japan":"JP","china":"CN","taiwan":"TW","hong kong":"HK","thailand":"TH","vietnam":"VN","philippines":"PH","indonesia":"ID","malaysia":"MY","singapore":"SG","india":"IN","united states":"US","usa":"US","united kingdom":"GB","uk":"GB"};
let items=[];try{items=JSON.parse(localStorage.getItem("wl")||"[]")}catch(e){}
let files=[],filter="all",page=1,PS=10,q="",PROV={},saveT=0,fileOK=true,firstDirty=0,paused=false,stopped=false,isBusy=false,aiSkip=false,editing=null,rsT=0,agRes=null,agRole="refiner";
const sel=new Set();
const $=id=>document.getElementById(id);
const h=(t,p={},...c)=>{const e=document.createElement(t);for(const[k,v]of Object.entries(p)){if(k==="class")e.className=v;else if(k==="text")e.textContent=v;else if(k.startsWith("on"))e[k]=v;else e.setAttribute(k,v)}e.append(...c.filter(x=>x!=null));return e};
const norm=s=>{const t=String(s).toLowerCase().trim();return t.replace(/[^\p{L}\p{N}]+/gu,"")||t};
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
function say(t,k="info"){const n=$("note");n.className="note "+k;$("nt").textContent=t;n.hidden=!t}
$("nd").onclick=()=>say("");

/* ---------- saving ---------- */
const save=()=>{if(!firstDirty)firstDirty=Date.now();clearTimeout(saveT);saveT=setTimeout(flush,Date.now()-firstDirty>=2000?0:400)};
function flush(){saveT=0;firstDirty=0;const ts=Date.now();localStorage.setItem("wl",JSON.stringify(items));localStorage.setItem("wlts",String(ts));push(ts)}
function prefs(){const o={};for(let i=0;i<localStorage.length;i++){const k=localStorage.key(i);if(k.startsWith("wl_"))o[k]=localStorage.getItem(k)}return o}
function setPref(k,v){localStorage.setItem(k,v);save()}
function push(ts){if(!fileOK)return;const body=JSON.stringify({items,prefs:prefs(),ts:ts||+localStorage.getItem("wlts")||Date.now()});
fetch("/api/data",{method:"POST",keepalive:body.length<60000,body}).then(r=>r.json()).then(d=>{if(d.error)throw new Error(d.error)}).catch(e=>say("Could not save the list to the file: "+e.message,"err"))}
addEventListener("pagehide",()=>{if(saveT){clearTimeout(saveT);flush()}});

/* ---------- data helpers ---------- */
function clean(k,v){if(v==null||v==="")return null;
if(k==="genre")return typeof v==="string"&&v.trim()?v.trim():null;
if(k==="country"){const s=String(v).trim();if(/^[A-Za-z]{2}$/.test(s))return s.toUpperCase();return NAMES[s.toLowerCase()]||null}
const n=Number(v);if(!isFinite(n))return null;
if(k==="year")return n>1900&&n<2100?Math.round(n):null;if(k==="episodes")return n>0&&n<5000?Math.round(n):null;return n>0&&n<=10?Math.round(n*10)/10:null}
const cc=i=>i.country||(i.type==="anime"?"JP":"");
function region(i){const c=cc(i);if(!c)return"un";if(c==="KR")return"kr";if(c==="JP")return"jp";if(["CN","TW","HK"].includes(c))return"cn";if(c==="TH")return"th";return ASIA.includes(c)?"oa":"na"}
const inRegion=(i,f)=>f==="all"||(f==="asia"?["kr","jp","cn","th","oa"].includes(region(i)):region(i)===f);
const need=t=>t==="movie"?["year","rating","genre","country"]:t==="tv"?["year","episodes","rating","genre","country"]:t==="anime"?["year","episodes","rating","genre"]:["year","genre"];
const miss=i=>need(i.type).filter(k=>i[k]===""||i[k]==null);
const rOn=()=>!!$("fp").value;
const known=i=>i.looked||i.poster||(i.src&&i.src!=="AI guess");
const unres=i=>i.looked&&i.src==="AI guess";
/* Arabic (and similar) text: hide the reader's guess from the refiner, which then translates the original words much better */
const blind=i=>!!i.seen&&!i.refined&&/[\p{Script=Arabic}\p{Script=Hebrew}\p{Script=Cyrillic}]/u.test(i.seen);
const needCC=i=>known(i)&&["TMDB","TVmaze"].includes(i.src)&&!i.country&&!i.ccChk;
const pending=i=>!known(i)||needCC(i)||(rOn()&&((unres(i)&&!i.refined)||(miss(i).length>0&&!i.filled)));
const gurl=(t,ty)=>"https://www.google.com/search?q="+encodeURIComponent(t+" "+({anime:"anime",movie:"movie",tv:"tv series"}[ty]||""));
const tidy=s=>String(s).replace(/^[\s"'“”«»]+|[\s"'“”«»!?~*…]+$/gu,"").trim();
const GENERIC=/^(movies?|films?|series|tv show|anime|part \d+|season \d+|various anime|name of the film|movie named please|new anime bro|superhero drama)$/i;
const isHandle=s=>/^\s*@/.test(s||"")||/\b(creator|author)\s*$/i.test(s||"");/* a username or a "· Creator" line, not a title */
function merge(list){let n=0;for(const r of list||[]){if(!r||!r.title||!tidy(r.title)||/^(none|null|n\/?a|unknown)$/i.test(tidy(r.title))||GENERIC.test(tidy(r.title))||isHandle(r.seen))continue;r.title=tidy(r.title);const k=norm(r.title),ex=items.find(i=>norm(i.title)===k);
if(ex){ex.mentions=(ex.mentions||1)+1;if(!ex.country){const c=clean("country",r.country);if(c)ex.country=c}continue}
items.push({title:String(r.title).trim(),type:TYPES[r.type]?r.type:"other",country:clean("country",r.country)||"",year:clean("year",r.year)||"",episodes:clean("episodes",r.episodes)||"",rating:clean("rating",r.rating)||"",genre:clean("genre",r.genre)||"",seen:r.seen?String(r.seen).slice(0,200):"",mentions:1,watched:false,src:"AI guess"});n++}return n}
function dedupe(){const seen=new Map();items=items.filter(i=>{const k=norm(i.title),e=seen.get(k);if(e){e.mentions=(e.mentions||1)+(i.mentions||1);e.watched=e.watched||i.watched;return false}seen.set(k,i);return true})}

/* ---------- screenshots ---------- */
const thumbEls=new Map();let thumbQ=Promise.resolve();
async function small(f){const b=await createImageBitmap(f),k=72/b.height,c=document.createElement("canvas");c.width=Math.max(1,Math.round(b.width*k));c.height=72;
c.getContext("2d").drawImage(b,0,0,c.width,c.height);if(b.close)b.close();return c.toDataURL("image/jpeg",.6)}
function thumbs(){for(const[f,el]of thumbEls)if(!files.includes(f)){el.remove();thumbEls.delete(f)}
for(const f of files)if(!thumbEls.has(f)){const im=h("img");thumbEls.set(f,im);$("thumbs").appendChild(im);thumbQ=thumbQ.then(()=>small(f)).then(u=>{im.src=u}).catch(()=>{})}
$("go").disabled=isBusy||!files.length}
/* Remember which screenshots were already read (by name+size+date), so re-dropping a folder after a restart skips them */
const fkey=f=>{let h=2166136261;for(const c of`${f.name}|${f.size}|${f.lastModified}`){h^=c.charCodeAt(0);h=Math.imul(h,16777619)>>>0}return h.toString(36)};
const readSet=()=>{try{return new Set((localStorage.getItem("wl_read")||"").split(" ").filter(Boolean))}catch(e){return new Set}};
const markRead=f=>{try{const s=readSet();s.add(fkey(f));localStorage.setItem("wl_read",[...s].join(" "))}catch(e){}};
function add(l){const rd=readSet();let skip=0;for(const f of l)if(f.type.startsWith("image/")){if(rd.has(fkey(f)))skip++;else files.push(f)}thumbs();
if(skip)say(`Skipped ${skip} screenshot${skip===1?"":"s"} already read. ("More → Forget read screenshots" to read them again.)`,"ok")}
async function tiles(f,high){const b=await createImageBitmap(f),W=b.width,H=b.height,out=[];
const enc=(sy,sh)=>{const k=Math.min(1,1400/Math.max(W,sh)),c=document.createElement("canvas");c.width=Math.round(W*k);c.height=Math.round(sh*k);
c.getContext("2d").drawImage(b,0,sy,W,sh,0,0,c.width,c.height);return c.toDataURL("image/jpeg",.88).split(",")[1]};
if(!high||H<=W*1.6)out.push(enc(0,H));
else{const th=Math.round(W*1.25),step=Math.round(th*.85);for(let y=0;;y+=step){if(y+th>=H){out.push(enc(Math.max(0,H-th),Math.min(th,H)));break}out.push(enc(y,th))}}
if(b.close)b.close();return out}
$("file").onchange=e=>{add(e.target.files);e.target.value=""};
$("drop").ondragover=e=>{e.preventDefault();$("drop").classList.add("over")};$("drop").ondragleave=()=>$("drop").classList.remove("over");
$("drop").ondrop=e=>{e.preventDefault();$("drop").classList.remove("over");add(e.dataTransfer.files)};
addEventListener("paste",e=>add([...(e.clipboardData?.files||[])]));
$("clr").onclick=()=>{files=[];thumbs()};

/* ---------- jobs: pause / stop ---------- */
async function gate(){while(paused&&!stopped)await sleep(250);if(stopped)throw new Error("Stopped")}
function busy(on){$("ctl").hidden=!on;$("go").disabled=on||!files.length;updateLk()}
async function job(fn){if(isBusy){say("Busy with another job. Wait for it to finish, or press Stop.","warn");return}isBusy=true;stopped=false;paused=false;aiSkip=false;busy(true);
try{await fn()}catch(e){if(!stopped)say(e.message,"err")}
finally{isBusy=false;paused=false;$("pb").textContent="Pause";busy(false);if(stopped)say("Stopped. Everything finished so far was kept.","warn");if($("ul").checked)unload();render()}}
$("pb").onclick=()=>{paused=!paused;$("pb").textContent=paused?"Resume":"Pause";if(paused)say("Paused. The step in progress will finish first.","warn")};
$("sb").onclick=()=>{stopped=true;paused=false};
async function unload(){try{return await(await fetch("/api/unload",{method:"POST",body:"{}"})).json()}catch(e){return{error:String(e)}}}

/* ---------- agent pickers ---------- */
function mk(P,M,C,o){const ps=$(P),ms=$(M),ci=$(C),pk=o.persist?"wl_"+P:null;
ps.innerHTML="";if(o.off)ps.add(new Option("Off",""));
for(const[k,v]of Object.entries(PROV)){if(o.vision&&!v.vision)continue;ps.add(new Option(v.label+(v.ready?"":" (no key)"),k))}
const sv=pk?localStorage.getItem(pk):null;if(sv!==null&&[...ps.options].some(x=>x.value===sv))ps.value=sv;
const sync=()=>{ms.innerHTML="";const v=PROV[ps.value];ms.hidden=!v;ci.hidden=true;if(!v)return;
if(ps.value==="ollama")ms.add(new Option("Auto (best installed)","auto"));v.models.forEach(n=>ms.add(new Option(n,n)));ms.add(new Option("Custom…","__c"));
const sm=o.persist?localStorage.getItem("wl_"+M+"_"+ps.value):null;
if(sm){if([...ms.options].some(x=>x.value===sm))ms.value=sm;else{ms.value="__c";ci.value=sm}}
ci.hidden=ms.value!=="__c"};
ps.onchange=()=>{if(pk)setPref(pk,ps.value);sync()};
ms.onchange=()=>{ci.hidden=ms.value!=="__c";if(o.persist)setPref("wl_"+M+"_"+ps.value,ms.value==="__c"?ci.value:ms.value)};
ci.onchange=()=>{if(o.persist)setPref("wl_"+M+"_"+ps.value,ci.value)};
sync()}
const model=(m,c)=>$(m).value==="__c"?$(c).value.trim():$(m).value;
function setAgent(P,M,C,prov,mod){const ps=$(P),ms=$(M),ci=$(C);ps.value=prov;if(ps.value!==prov||(prov&&!PROV[prov]))ps.selectedIndex=0;ps.onchange();
if(!PROV[ps.value])return;
if(mod&&[...ms.options].some(o=>o.value===mod&&o.value!=="__c"))ms.value=mod;else if(mod){ms.value="__c";ci.value=mod}
ms.onchange()}
async function saveKey(prov,key){const d=await(await fetch("/api/setkey",{method:"POST",body:JSON.stringify({provider:prov,key})})).json();if(d.error)throw new Error(d.error);await loadStatus()}

/* ---------- agent dialog: pause when credits run out ---------- */
function agentDialog(role,msg,kind){return new Promise(res=>{agRes=res;agRole=role;
const P=role==="reader"?["rp","rm","rc"]:["fp","fm","fc"];
$("agt").textContent=({limit:"Credits or daily limit reached",auth:"The API key is missing or was rejected",down:"Can't reach the local model",model:"That model isn't available",net:"Can't reach the provider"})[kind]||"The agent returned an error";
$("agm").textContent=msg.length>300?msg.slice(0,300)+"…":msg;$("agerr").textContent="";$("ak").value="";$("ags").hidden=role==="reader";
mk("ap","am","ac",{vision:role==="reader"});setAgent("ap","am","ac",$(P[0]).value,model(P[1],P[2]));
say("Paused until you choose an agent.","warn");$("ag").showModal()})}
$("ag").oncancel=e=>e.preventDefault();
$("agc").onclick=async()=>{try{const key=$("ak").value.trim(),pv=$("ap").value,P=agRole==="reader"?["rp","rm","rc"]:["fp","fm","fc"];
if(key&&pv&&pv!=="ollama")await saveKey(pv,key);
setAgent(P[0],P[1],P[2],pv,model("am","ac"));$("ag").close();say("Trying again with "+(PROV[pv]?PROV[pv].label:pv)+"…");agRes("retry")}catch(e){$("agerr").textContent="Could not save the key: "+e.message}};
$("ags").onclick=()=>{aiSkip=true;$("ag").close();say("");agRes("skip")};
$("agx").onclick=()=>{stopped=true;paused=false;$("ag").close();agRes("stop")};
async function callAgent(role,path,build){for(;;){await gate();if(aiSkip&&role==="refiner")return{skipped:true};
let d;try{d=await(await fetch(path,{method:"POST",body:JSON.stringify(build())})).json()}catch(e){d={error:"Could not reach the app server ("+e.message+")",kind:"other"}}
if(!d.error){if(d.switched)say(`The ${role} model wasn't usable, so ${d.switched} was used instead.`,"warn");return d}
if(["limit","auth","down","model","net"].includes(d.kind)){const c=await agentDialog(role,d.error,d.kind);if(c==="retry")continue;if(c==="skip")return{skipped:true};throw new Error("Stopped")}
throw new Error(d.error)}}

/* ---------- look-up pipeline ---------- */
/* Country hint for picking the right version online: the script of the original words beats the AI's guess */
function hintCC(it){const s=it.seen||"";
if(/\p{Script=Hangul}/u.test(s))return"KR";if(/[\p{Script=Hiragana}\p{Script=Katakana}]/u.test(s))return"JP";if(/\p{Script=Thai}/u.test(s))return"TH";if(/\p{Script=Han}/u.test(s))return"CN";
const w=s.toLowerCase();
return/\b(k-?drama|korean)\b/.test(w)?"KR":/\b(thai|lakorn)\b/.test(w)?"TH":/\b(c-?drama|chinese)\b/.test(w)?"CN":/\b(j-?drama|japanese)\b/.test(w)?"JP":(it.country||"")}
async function lookupOne(it){const r=await fetch("/api/lookup?title="+encodeURIComponent(it.title)+"&type="+it.type+"&country="+hintCC(it)),d=await r.json();
if(d.error)throw new Error(d.error);it.looked=true;
if(d.found){for(const k of["year","episodes","rating","genre"])it[k]=d[k]||"";const c=clean("country",d.country);if(c)it.country=c;it.poster=d.poster||"";it.url=d.url||"";it.src=d.source;it.ai=[];it.filled=false;it.note="";if((d.kind==="movie"||d.kind==="tv")&&it.type!=="anime")it.type=d.kind}
else{it.src="AI guess";it.note=d.note||""}
save()}
async function refine(list){if(!rOn()||!list.length||aiSkip)return"";
try{say(`Asking the refiner about ${list.length} title${list.length===1?"":"s"}…`);
const d=await callAgent("refiner","/api/refine",()=>({provider:$("fp").value,model:model("fm","fc"),reader:$("rp").value==="ollama"?model("rm","rc"):"",titles:list.map((i,n)=>blind(i)?{id:n+1,seen:i.seen,type:i.type}:{id:n+1,title:i.title,type:i.type})}));
if(d.skipped)return"";
if(!Array.isArray(d.items))throw new Error("it did not return a list");
/* match answers to questions by id, so a model that skips an item can't shift all the others */
const sq=s=>String(s||"").replace(/\s+/g," ").trim(),bySeen=new Map(d.items.filter(x=>x&&x.seen).map(x=>[sq(x.seen),x]));
const byId=d.items.every(x=>x&&Number.isInteger(+x.id)&&+x.id>=1);
if(!bySeen.size&&!byId&&d.items.length!==list.length)throw new Error("it returned a different number of titles, so its changes were skipped");
/* match answers to questions by the copied words, then by id, so a model that skips an item can't shift all the others */
const used=new Set(),ans=list.map(it=>{const x=it.seen&&bySeen.get(sq(it.seen));if(x)used.add(x);return x||null});
list.forEach((it,n)=>{if(ans[n]||blind(it))return;const x=byId?d.items.find(y=>+y.id===n+1):d.items.length===list.length?d.items[n]:null;if(x&&!used.has(x))ans[n]=x});
const drop=new Set(),wasBlind=list.map(blind),noTitle=x=>!x||x.title==null||/^(none|null|n\/?a|unknown|anime|movie|tv|other)$/i.test(String(x.title).trim())||String(x.title).length>90||/\b(unclear|not sure|or a similar|possibly)\b/i.test(String(x.title));/* rambling guesses are not titles */
/* Safety nets for weak models: if it rejects most of the batch, or just copies the original words back, keep the reader's guess */
const nb=wasBlind.filter(Boolean).length,trustDrops=ans.filter((x,i)=>wasBlind[i]&&noTitle(x)).length<=nb/2;
ans.forEach((x,i)=>{const it=list[i];if(!it)return;it.refined=true;const re=wasBlind[i];if(!x&&!re)return;
if(re&&noTitle(x)){if(trustDrops&&(it.mentions||1)<2)drop.add(it);return}
if(re&&typeof x.orig==="string"&&x.orig.trim()&&it.seen.includes(x.orig.trim()))it.orig=x.orig.trim();
if(re&&/[\p{Script=Arabic}\p{Script=Hebrew}\p{Script=Cyrillic}]/u.test(String(x.title)))return;
if(x.title&&String(x.title).trim())it.title=String(x.title).trim();if(TYPES[x.type])it.type=x.type;
for(const k of["year","episodes","rating","genre","country"]){const v=clean(k,x[k]);if(v!==null&&(re||!it[k]))it[k]=v}});/* keep the reader's details unless the title was re-read from scratch */
if(drop.size)items=items.filter(i=>!drop.has(i));/* the refiner says these lines were just chat, not titles */
/* TMDB knows many shows by their Arabic name: when it finds the original words, trust it over the AI's translation */
for(const[n0,it]of list.entries())if(wasBlind[n0]&&!it.nat&&items.includes(it)){it.nat=true;try{const n=await(await fetch("/api/native?q="+encodeURIComponent(it.seen)+"&orig="+encodeURIComponent(it.orig||""))).json();
if(n.title){it.title=n.title;if(it.type!=="anime"&&(n.kind==="movie"||n.kind==="tv"))it.type=n.kind}}catch(e){}}
dedupe();save();return""}catch(e){if(stopped)throw e;return"The refiner failed: "+e.message+". "}}
async function fillMissing(list){const res={warn:"",n:0};if(!rOn()||aiSkip)return res;
const todo=list.filter(i=>items.includes(i)).map(i=>({it:i,m:miss(i)})).filter(x=>x.m.length&&!x.it.filled);
try{for(let c=0;c<todo.length;c+=20){const chunk=todo.slice(c,c+20);say(`Filling in missing details (${Math.min(c+20,todo.length)} of ${todo.length})…`);
const d=await callAgent("refiner","/api/fill",()=>({provider:$("fp").value,model:model("fm","fc"),reader:$("rp").value==="ollama"?model("rm","rc"):"",items:chunk.map(x=>({title:x.it.title,type:x.it.type,year:x.it.year||null,missing:x.m}))}));
if(d.skipped)return res;
if(!Array.isArray(d.items)||d.items.length!==chunk.length)throw new Error("it returned a different number of titles, so its answers were skipped");
d.items.forEach((x,i)=>{const it=chunk[i].it;it.filled=true;if(!x)return;it.ai=it.ai||[];let got=false;
for(const k of chunk[i].m){const v=clean(k,x[k]);if(v!==null){it[k]=v;got=true;if(!it.ai.includes(k))it.ai.push(k)}}if(got)res.n++});
save();renderSoon()}}catch(e){if(stopped)throw e;res.warn="Filling in details failed: "+e.message+". "}return res}
async function process(list,force=false,prefix=""){list=list.filter(i=>items.includes(i));
if(force)list.forEach(i=>{i.looked=false;i.refined=false;i.filled=false;i.ai=[]});
if(!force)list.forEach(i=>{if(!i.looked&&known(i))i.looked=true});/* a forced re-check must really look it up again */
list.forEach(i=>{if(needCC(i)){i.looked=false;i.ccChk=true}});/* old look-ups saved no country: ask the site again (free) before any AI */
let ok=0,note="";
const run=async(arr,label)=>{let bad=0,next=0,fin=0,halt=false;
const worker=async()=>{while(!halt){await gate();const i=next++;if(i>=arr.length)return;
try{await lookupOne(arr[i]);bad=0;if(arr[i].src!=="AI guess")ok++;else note=arr[i].note||note}
catch(e){note="Look-up failed ("+e.message+")";if(++bad>=3){halt=true;note+=". Stopped after 3 failures in a row"}}
fin++;say(`${prefix}${label} ${fin} of ${arr.length}…`);renderSoon()}};
await Promise.all([worker(),worker(),worker()])};
const todo=list.filter(i=>!i.looked);await run(todo,"Looking up");
let again=[],warn="";
if(rOn()&&!aiSkip){const failed=list.filter(i=>items.includes(i)&&unres(i)&&!i.refined);
if(failed.length){await gate();warn=await refine(failed);if(!warn){again=failed.filter(i=>items.includes(i));await run(again,"Re-checking")}}}
const f=warn?{warn:"",n:0}:await fillMissing(list);
const total=new Set([...todo,...again]).size,bits=[];
if(total)bits.push(`Looked up ${ok} of ${total}.`+(ok<total&&note?" "+note+".":""));
if(f.n)bits.push(`AI filled in details for ${f.n} title${f.n===1?"":"s"}.`);
say(prefix+warn+f.warn+(bits.join(" ")||"Nothing to look up. Everything here already has its details."),(warn||f.warn||(total&&ok<total))?"warn":"ok");render()}

/* ---------- extraction ---------- */
$("go").onclick=()=>job(async()=>{const queue=[...files],total=queue.length;let added=0,done=0,found=0,empty=0;const fails=[];
for(let i=0;i<queue.length;i++){const f=queue[i],tag=`Image ${i+1} of ${total}: `;
try{await gate();say(tag+"preparing…");
const parts=await tiles(f,$("hd").checked);let list=[];
for(let k=0;k<parts.length;k++){say(tag+(parts.length>1?`reading part ${k+1} of ${parts.length}…`:"reading…"));
const d=await callAgent("reader","/api/extract",()=>({image:parts[k],provider:$("rp").value,model:model("rm","rc")}));list=list.concat(d.items||[])}
found+=list.length;if(!list.length)empty++;
const before=items.length,n=merge(list);added+=n;markRead(f);save();render();
await gate();const fresh=items.slice(before),w=await refine(fresh);
await process(fresh,false,tag+w+`${n} new title${n===1?"":"s"}. `);
files=files.filter(x=>x!==f);thumbs();done++}
catch(e){if(stopped)break;fails.push(`Image ${i+1}: ${e.message}`)}}
if(!stopped){const bad=fails.length;say(`Finished ${done} of ${total} image${total===1?"":"s"}. The reader found ${found} title mention${found===1?"":"s"}: ${added} new, ${found-added} already in your list. ${empty} image${empty===1?"":"s"} had no titles.`+(bad?" Problems: "+fails.slice(0,3).join(" | ")+(bad>3?` (and ${bad-3} more)`:""):""),bad?"warn":"ok")}});

/* ---------- list ---------- */
function view(){const w=$("wf").value,rg=$("rg").value;
return items.filter(i=>(filter=="all"||i.type==filter)&&inRegion(i,rg)&&(!q||i.title.toLowerCase().includes(q))
&&(w=="all"||(w=="todo"&&!i.watched)||(w=="done"&&i.watched)||(w=="liked"&&i.mine===1)||(w=="disliked"&&i.mine===-1)||(w=="nf"&&unres(i))||(w=="inc"&&known(i)&&miss(i).length>0)))
.sort((a,b)=>(b.mentions||1)-(a.mentions||1)||a.title.localeCompare(b.title))}
const scopeList=()=>sel.size?[...sel].filter(i=>items.includes(i)):view();
function updateLk(){const n=scopeList().filter(pending).length;$("lk").textContent=n?`Look up missing (${n})`:"Nothing missing";$("lk").disabled=isBusy||!n;
$("lk").title=sel.size?"Only the ticked titles":"Everything in the current tab and filters";$("rk").hidden=!sel.size;$("rk").disabled=isBusy;$("rk").textContent=`Re-check selected (${sel.size})`}
function renderSoon(){if(rsT)return;rsT=setTimeout(()=>{rsT=0;render()},300)}
function rate(it,v){it.mine=it.mine===v?0:v;save();render();if($("cd").open)cardBtns(it)}/* click the same thumb again to clear it */
function row(it){const tr=h("tr",{class:it.watched?"done":""});
const pc=h("input",{type:"checkbox"});pc.checked=sel.has(it);pc.onchange=()=>{pc.checked?sel.add(it):sel.delete(it);render()};tr.append(h("td",{},pc));
const box=h("div",{class:"tt"});
if(it.poster&&it.poster.startsWith("https://"))box.append(h("img",{class:"poster",src:it.poster,loading:"lazy",alt:""}));
const ti=h("div",{class:"ti"});
ti.append(h("span",{class:"tl",title:"Open details",text:it.title,onclick:()=>openCard(it)}));
const mt=h("div",{class:"meta"}),seen=` · seen ${it.mentions||1}×`;
if(unres(it))mt.append(h("span",{class:"w",text:"Not found online"}),h("button",{text:"Edit",onclick:()=>openEdit(it)}),h("a",{href:gurl(it.title,it.type),target:"_blank",rel:"noopener",text:"Google"}));
else if(!known(it))mt.textContent="Not looked up yet";
else mt.textContent=(it.src||"AI guess")+(it.ai&&it.ai.length?" + AI ("+it.ai.join(", ")+")":"")+seen;
box.append(h("div",{},ti,mt));tr.append(h("td",{},box));
const s=h("select");for(const[k,v]of Object.entries(TYPES))s.add(new Option(v,k));s.value=it.type;
s.onchange=()=>{it.type=s.value;it.looked=false;it.refined=false;it.filled=false;save();render()};tr.append(h("td",{},s));
const c=cc(it);tr.append(h("td",{class:"n"},c?h("span",{class:"o"+(ASIA.includes(c)?" a":""),title:CN[c]||c,text:c}):h("span",{class:"mute",text:"–"})));
const td=(t,cl)=>tr.append(h("td",{class:cl||""},document.createTextNode(t==null?"":String(t))));
td(it.year,"n");td(it.episodes,"n");td(it.rating,"n");td(it.genre,"hg");
const act=h("td",{class:"n"});
act.append(h("button",{class:"ic"+(it.mine===1?" on":""),title:"I liked it",text:"👍",onclick:()=>rate(it,1)}),h("button",{class:"ic"+(it.mine===-1?" on":""),title:"I didn't like it",text:"👎",onclick:()=>rate(it,-1)})," ",
h("button",{class:"ic"+(it.watched?" on":""),title:"Mark as watched",text:"✓",onclick:()=>{it.watched=!it.watched;save();render()}})," ",
h("button",{class:"ic",title:"Edit name or type",text:"✎",onclick:()=>openEdit(it)})," ",
h("button",{class:"ic",title:"Re-check this title",text:"↻",onclick:()=>job(()=>process([it],true))})," ",
h("button",{class:"ic",title:"Remove",text:"✕",onclick:()=>{items=items.filter(i=>i!==it);sel.delete(it);save();render()}}));
tr.append(act);return tr}
function render(){for(const i of sel)if(!items.includes(i))sel.delete(i);
$("tabs").innerHTML="";[["all","All"],...Object.entries(TYPES)].forEach(([k,v])=>{const n=k=="all"?items.length:items.filter(i=>i.type==k).length;
$("tabs").append(h("button",{class:filter==k?"on":"",text:`${v} (${n})`,onclick:()=>{filter=k;page=1;render()}}))});
const list=view(),pages=Math.max(1,Math.ceil(list.length/PS));page=Math.min(Math.max(1,page),pages);
const body=$("body");body.innerHTML="";
if(!list.length)body.append(h("tr",{},h("td",{colspan:"9",class:"empty",text:items.length?"Nothing matches these filters.":"Nothing here yet. Add a screenshot above."})));
for(const it of list.slice((page-1)*PS,page*PS))body.append(row(it));
$("pg").textContent=`Page ${page} of ${pages} · ${list.length} title${list.length===1?"":"s"}`;$("pv").disabled=page<=1;$("nx").disabled=page>=pages;
$("sa").checked=list.length>0&&list.every(i=>sel.has(i));updateLk()}
$("pv").onclick=()=>{page--;render()};$("nx").onclick=()=>{page++;render()};
$("ps").onchange=()=>{PS=+$("ps").value;page=1;render()};$("sq").oninput=()=>{q=$("sq").value.trim().toLowerCase();page=1;render()};
$("wf").onchange=()=>{page=1;render()};$("rg").onchange=()=>{page=1;render()};
$("sa").onchange=()=>{view().forEach(i=>$("sa").checked?sel.add(i):sel.delete(i));render()};
$("lk").onclick=()=>job(()=>process(scopeList().filter(pending),false));
$("rk").onclick=()=>job(()=>process([...sel],true));

/* ---------- detail card ---------- */
const bigPoster=u=>(u||"").replace("/w154/","/w500/").replace("/medium/","/large/");
function cardBtns(it){$("cdu").classList.toggle("pri",it.mine===1);$("cdn2").classList.toggle("pri",it.mine===-1);$("cdw").textContent=it.watched?"Watched ✓":"Mark watched"}
function pickRandom(){const pool=view().filter(i=>!i.watched&&i.mine!==-1);
if(!pool.length){say("Nothing to pick: no unwatched titles in this tab and filters.","warn");return}
const it=pool[Math.floor(Math.random()*pool.length)];say(`Picked from ${pool.length} unwatched title${pool.length===1?"":"s"}${filter==="all"?"":" in "+TYPES[filter]}.`,"ok");openCard(it,true)}
$("rnd").onclick=pickRandom;
function openCard(it,rnd){cardBtns(it);$("cdr").hidden=!rnd;$("cdr").onclick=pickRandom;$("cdu").onclick=()=>rate(it,1);$("cdn2").onclick=()=>rate(it,-1);$("cdw").onclick=()=>{it.watched=!it.watched;save();render();cardBtns(it)};
const p=$("cdp"),b=bigPoster(it.poster);p.hidden=!(b&&b.startsWith("https://"));p.onerror=()=>{if(it.poster&&p.src!==it.poster)p.src=it.poster;else p.hidden=true};if(!p.hidden)p.src=b;
$("cdt").textContent=it.title;const c=cc(it);
$("cdm").textContent=[TYPES[it.type],it.year,c&&(CN[c]||c),it.src&&it.src!=="AI guess"?it.src:"AI guess"].filter(Boolean).join(" · ");
const dl=$("cdl");dl.innerHTML="";for(const[k,v]of[["Rating",it.rating&&it.rating+" / 10"],["Episodes",it.episodes],["Genre",it.genre],["Seen in",(it.mentions||1)+" screenshot comment"+((it.mentions||1)>1?"s":"")],["Original words",it.seen&&it.seen!==it.title?it.seen:""],["Status",it.watched?"Watched":"To watch"]])
if(v){dl.append(h("dt",{text:k}),h("dd",{text:String(v)}))}
$("cdn").textContent=it.note||"";
$("cdg").href=gurl(it.title,it.type);
const tm=it.url&&it.url.startsWith("https://www.themoviedb.org/");
$("cdd").href=tm?it.url:"https://www.themoviedb.org/search?query="+encodeURIComponent(it.title);$("cdd").textContent=tm?"TMDB page":"Search TMDB";
const other=it.url&&it.url.startsWith("https://")&&!tm;$("cds").hidden=!other;if(other){$("cds").href=it.url;$("cds").textContent=(it.src||"Source")+" page"}
$("cde").onclick=()=>{$("cd").close();openEdit(it)};$("cd").showModal()}
$("cdx").onclick=()=>$("cd").close();$("cd").onclick=e=>{if(e.target===$("cd"))$("cd").close()};

/* ---------- edit dialog ---------- */
for(const[k,v]of Object.entries(TYPES))$("ey").add(new Option(v,k));
$("eo").add(new Option("Unknown",""));for(const[k,v]of Object.entries(CN))$("eo").add(new Option(v,k));
const upG=()=>{$("eg").href=gurl($("et").value,$("ey").value)};$("et").oninput=upG;$("ey").onchange=upG;
function openEdit(it){editing=it;$("et").value=it.title;$("ey").value=it.type;
if(it.country&&![...$("eo").options].some(o=>o.value===it.country))$("eo").add(new Option(it.country,it.country));$("eo").value=it.country||"";upG();$("ed").showModal();$("et").select()}
$("ecx").onclick=()=>$("ed").close();
$("esv").onclick=()=>{const it=editing,t=$("et").value.trim();if(!it||!t)return;
const changed=t!==it.title||$("ey").value!==it.type;it.title=t;it.type=$("ey").value;it.country=$("eo").value;
if(changed){it.looked=false;it.refined=false;it.filled=false;it.ai=[];it.src="AI guess";it.poster="";it.url="";it.note=""}
dedupe();save();render();$("ed").close();
if(!items.includes(it))say("Merged with a title you already had.","ok");else if(changed)job(()=>process([it],false))};

/* ---------- model split ---------- */
function sendRun(){try{localStorage.setItem("wl_run",JSON.stringify({mode:$("rmode").value,switch:$("rsw").checked}))}catch(e){}
fetch("/api/runmode",{method:"POST",body:JSON.stringify({mode:$("rmode").value,switch:$("rsw").checked})}).catch(()=>{})}
try{const r=JSON.parse(localStorage.getItem("wl_run")||"{}");if(r.mode)$("rmode").value=r.mode;if("switch"in r)$("rsw").checked=!!r.switch}catch(e){}
$("rmode").onchange=sendRun;$("rsw").onchange=sendRun;sendRun();

/* ---------- settings, menu ---------- */
$("cfgb").onclick=()=>{$("cm").textContent="";$("cfg").showModal()};$("cfgx").onclick=()=>$("cfg").close();
$("ks").onclick=async()=>{const key=$("kv").value.trim();if(!key){$("cm").textContent="Paste a key first.";return}
try{await saveKey($("kp").value,key);$("kv").value="";$("cm").textContent="Key saved."}catch(e){$("cm").textContent="Could not save the key: "+e.message}};
$("fn").onclick=async()=>{const d=await unload();$("cm").textContent=d.error?"Could not free memory: "+d.error:(d.n?`Freed ${d.n} model${d.n===1?"":"s"} from memory.`:"No models were loaded.")};
$("ul").onchange=()=>setPref("wl_ul",$("ul").checked?"1":"0");
$("hd").onchange=()=>setPref("wl_dt",$("hd").checked?"hi":"lo");
const closeMenu=()=>{$("menu").open=false};
$("copy").onclick=()=>{closeMenu();navigator.clipboard.writeText(Object.keys(TYPES).map(k=>{const l=items.filter(i=>i.type==k);return l.length?TYPES[k]+":\n"+l.map(i=>"- "+(i.watched?"[x] ":"[ ] ")+i.title+(i.year?" ("+i.year+")":"")).join("\n"):""}).filter(Boolean).join("\n\n")).then(()=>say("List copied.","ok"),()=>say("The browser blocked copying.","err"))};
const dl=(name,type,text)=>{const a=h("a",{href:URL.createObjectURL(new Blob([text],{type})),download:name});a.click()};
$("csv").onclick=()=>{closeMenu();const qt=v=>{let s=String(v==null?"":v);if(/^[=+\-@\t\r]/.test(s))s="'"+s;return'"'+s.replace(/"/g,'""')+'"'};
dl("watchlist.csv","text/csv","Title,Type,Origin,Year,Episodes,Rating,Genre,Source,Watched,Seen\n"+items.map(i=>[i.title,TYPES[i.type],cc(i),i.year,i.episodes,i.rating,i.genre,i.src||"AI guess",i.watched?"yes":"no",i.mentions||1].map(qt).join(",")).join("\n"))};
$("exp").onclick=()=>{closeMenu();dl("watchlist-backup.json","application/json",JSON.stringify({items},null,1))};
$("impb").onclick=()=>{closeMenu();$("imp").click()};
$("imp").onchange=async e=>{const f=e.target.files[0];e.target.value="";if(!f)return;
try{const d=JSON.parse(await f.text()),list=Array.isArray(d)?d:d.items;if(!Array.isArray(list))throw new Error("no list found in this file");let n=0;
for(const r of list){if(!r||typeof r.title!=="string"||!r.title.trim())continue;
for(const k of["poster","url"])if(r[k]&&!(typeof r[k]==="string"&&r[k].startsWith("https://")))r[k]="";
for(const k of["year","episodes","rating","genre","country","seen","note","src"])if(r[k]!=null&&typeof r[k]==="object")r[k]="";
const ex=items.find(i=>norm(i.title)===norm(r.title));
if(ex){ex.watched=ex.watched||!!r.watched;ex.mentions=Math.max(ex.mentions||1,r.mentions||1)}else{items.push({...r,type:TYPES[r.type]?r.type:"other",mentions:r.mentions||1,watched:!!r.watched});n++}}
save();render();say(`Imported ${n} new title${n===1?"":"s"}. Existing titles were kept.`,"ok")}catch(err){say("Import failed: "+err.message,"err")}};
$("purge").onclick=()=>{closeMenu();if(isBusy){say("Busy with another job. Try again when it finishes.","warn");return}
const bad=items.filter(i=>unres(i)&&(i.mentions||1)<=1&&!i.watched&&!i.mine);
if(!bad.length){say("No junk to remove: nothing is 'not found' and seen only once.","ok");return}
if(confirm(`Remove ${bad.length} titles that were not found online and seen only once?\nExamples: ${bad.slice(0,5).map(i=>i.title).join(", ")}\n\nTip: use More > Export backup first. This can't be undone.`)){
const s=new Set(bad);items=items.filter(i=>!s.has(i));sel.clear();save();render();say(`Removed ${bad.length} junk titles.`,"ok")}};
$("forget").onclick=()=>{closeMenu();const n=readSet().size;if(n&&confirm(`Forget ${n} read screenshots? They will be read again if you drop them in.`)){localStorage.removeItem("wl_read");save();say("Forgot the read screenshots.","ok")}else if(!n)say("No read screenshots remembered yet.","ok")};
$("reset").onclick=()=>{closeMenu();if(confirm("Delete the whole list?")){items=[];sel.clear();save();render()}};

/* ---------- start ---------- */
async function loadStatus(){try{const s=await(await fetch("/api/status")).json();PROV=s.providers;
$("ollama").textContent=s.ok?`Ollama · ${s.models.length} model${s.models.length===1?"":"s"}`:"Ollama offline";$("ollama").className="chip "+(s.ok?"ok":"bad");
$("keys").textContent=s.keys_note;mk("rp","rm","rc",{vision:true,persist:true});mk("fp","fm","fc",{off:true,persist:true});
const kp=$("kp"),cur=kp.value;kp.innerHTML="";for(const k of s.keylist)kp.add(new Option(k.label+(k.ready?" ✓":""),k.id));if(cur)kp.value=cur;
if(s.ok&&!s.models.length)say("Ollama is running but has no models. Run: ollama pull "+s.model,"warn");render()}
catch(e){say("Could not reach the local server.","err")}}
async function start(){
try{const d=await(await fetch("/api/data")).json();
if(d.error){fileOK=false;say(d.error+" Saving to the file is paused so it is not overwritten. Rename or delete the file, then refresh the page.","err")}
else if(d.exists){const fi=Array.isArray(d.items)?d.items:[],lt=+localStorage.getItem("wlts")||0,ft=d.ts||0,useLocal=lt&&ft?lt>ft:items.length>fi.length;
if(useLocal){if(items.length>fi.length)say(`Recovered ${items.length} titles from this browser (the file had ${fi.length}).`,"ok");push(lt||Date.now())}
else{items=fi;for(const[k,v]of Object.entries(d.prefs||{}))localStorage.setItem(k,v);localStorage.setItem("wl",JSON.stringify(items));if(ft)localStorage.setItem("wlts",String(ft))}}
else if(items.length)push();
$("fpath").textContent=d.path?"List file: "+d.path:""}catch(e){}
$("ul").checked=localStorage.getItem("wl_ul")!=="0";$("hd").checked=(localStorage.getItem("wl_dt")||"hi")==="hi";
render();await loadStatus()}
render();start();
</script></body></html>
"""


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def allowed(self):
        # Only this page may use the API (blocks other websites from reaching your keys or list)
        host = (self.headers.get("Host") or "").split(":")[0]
        origin = self.headers.get("Origin")
        return host in ("localhost", "127.0.0.1") and origin in (None, f"http://localhost:{args.port}", f"http://127.0.0.1:{args.port}")

    def send(self, code, body, ctype="application/json"):
        b = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if not self.allowed():
            return self.send(403, "{}")
        if self.path == "/api/data":
            self.send(200, json.dumps(load_data()))
        elif self.path == "/api/status":
            try:
                names = [m["name"] for m in ollama("/api/tags", timeout=5)["models"]]
                self.send(200, json.dumps(status(True, names)))
            except Exception:
                self.send(200, json.dumps(status(False, [])))
        elif self.path.startswith("/api/native"):
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                self.send(200, json.dumps(native_name(qs.get("q", [""])[0], qs.get("orig", [""])[0]) or {}))
            except Exception as e:
                self.send(200, json.dumps({"error": f"{type(e).__name__}: {e}"}))
        elif self.path.startswith("/api/lookup"):
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                self.send(200, json.dumps(lookup(qs["title"][0], qs.get("type", ["other"])[0], qs.get("country", [""])[0])))
            except Exception as e:
                self.send(200, json.dumps({"error": f"{type(e).__name__}: {e}"}))
        else:
            self.send(200, PAGE.replace("%VERSION%", __version__), "text/html")

    def do_POST(self):
        if not self.allowed():
            return self.send(403, "{}")
        if self.path == "/api/setkey":
            try:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                set_key(body.get("provider", ""), body.get("key", ""))
                return self.send(200, '{"ok": true}')
            except Exception as e:
                return self.send(200, json.dumps({"error": f"{type(e).__name__}: {e}"}))
        if self.path == "/api/runmode":
            try:
                b = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if b.get("mode") in ("auto", "gpu", "share"):
                    RUN["mode"] = b["mode"]
                RUN["switch"] = bool(b.get("switch", RUN["switch"]))
                return self.send(200, json.dumps(RUN))
            except Exception as e:
                return self.send(200, json.dumps({"error": f"{type(e).__name__}: {e}"}))
        if self.path == "/api/unload":
            try:
                return self.send(200, json.dumps({"n": unload_all()}))
            except Exception as e:
                return self.send(200, json.dumps({"error": f"{type(e).__name__}: {e}"}))
        if self.path == "/api/data":
            try:
                save_data(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                return self.send(200, '{"ok": true}')
            except Exception as e:
                return self.send(200, json.dumps({"error": f"{type(e).__name__}: {e}"}))
        if self.path not in ("/api/extract", "/api/refine", "/api/fill"):
            return self.send(404, "{}")
        try:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            prov, model = body.get("provider") or "ollama", body.get("model") or ""
            if prov == "ollama" and body.get("reader") == "auto":
                body["reader"] = pick_auto("reader")
            if prov == "ollama" and model == "auto":
                model = pick_auto("reader" if self.path == "/api/extract" else "refiner")
            if self.path == "/api/extract":
                ARGS_READER["model"] = (model or args.model) if prov == "ollama" else ""
                text, used = llm_switch(prov, model, PROMPT, body["image"], "reader")
            elif self.path == "/api/fill":
                if "reader" in body:  # the page says which local model reads, so the split works after a restart
                    ARGS_READER["model"] = body.get("reader") or ""
                text, used = llm_switch(prov, model, FILL + json.dumps(body["items"], ensure_ascii=False), None, "refiner")
            else:
                if "reader" in body:
                    ARGS_READER["model"] = body.get("reader") or ""
                text, used = llm_switch(prov, model, REFINE + json.dumps(body["titles"], ensure_ascii=False), None, "refiner")
            self.send(200, json.dumps({"items": parse_items(text), "switched": used}))
        except Exception as e:
            msg = str(e) if isinstance(e, (AgentError, ValueError, RuntimeError)) else f"{type(e).__name__}: {e}"
            self.send(200, json.dumps({"error": msg, "kind": getattr(e, "kind", "other")}))


class Server(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"  # on Windows this flag would let a second copy share the same port
    request_queue_size = 64



if __name__ == "__main__":
    url = f"http://localhost:{args.port}"
    try:
        server = Server(("127.0.0.1", args.port), H)
    except OSError:
        print(f"Port {args.port} is already in use, so another copy of this script is probably still running.")
        print("Close that copy (and its terminal window) first, or start this one with --port 8766.")
        raise SystemExit(1)
    print(f"Watchlist running at {url}. Ctrl+C to stop.")
    print(f"Your list is saved in: {DATA_FILE}")
    webbrowser.open(url)
    server.serve_forever()
