# Screenshot Watchlist

Drop screenshots of comment sections (TikTok and similar) and get a watchlist of every anime, movie and TV series mentioned, with year, episodes, rating, genre, poster and country of origin.

- Runs **locally** on your PC. Screenshots are read by a local vision model through [Ollama](https://ollama.com) (free and private). Cloud AI is optional.
- Understands English, Arabic, Korean, Japanese and Chinese screenshots.
- Personal 👍/👎 rating, a 🎲 random pick from what you haven't watched, a detail card per title, and pause/resume.

Tested on Windows 11 with an RTX 4070 Ti (12 GB). Other setups may need tweaking.

## Install (Windows)

1. Install [Ollama](https://ollama.com) and keep it running.
2. Download a model (a vision model is needed for screenshots):

```powershell
ollama pull qwen2.5vl:7b
```

   Optional, for better Arabic: `ollama pull aya-expanse:8b` (its license is non-commercial).
3. Either download the release (`.zip`), unpack it and run `watchlist.exe`, **or** run from source with Python 3.8+:

```powershell
python watchlist_local.py
```

4. Open http://localhost:8765 (it opens by itself).
5. In **Settings** choose Reader = Auto and Refiner = Auto.

Your list and keys are saved **next to the program** (`watchlist.json`, `keys.json`). Copy the folder to move to another PC.

## API keys (all optional, all yours)

Add them in **Settings > API keys** (never share them or post them in an issue).

- **TMDB** (recommended, free): better movie/TV matches and ratings. Get one at https://www.themoviedb.org/settings/api
- **Gemini / OpenAI / OpenRouter / DeepSeek**: only if you want cloud AI instead of local models.

`keys.example.json` shows the format.

## Privacy and security

- Everything runs on your machine. Only title searches go to AniList, TMDB, TVmaze and similar sites.
- The app listens on `localhost` only. Do not expose it to the internet or run it on a shared computer.
- Keys are stored in plain text in `keys.json`. Keep that file private.

## Data sources and credits

This product uses the TMDB API but is not endorsed or certified by TMDB. Anime data comes from AniList (and MyAnimeList through Jikan when reachable), TV data from TVmaze, movies from TMDB or Apple iTunes. Those services have their own terms, and you use them with your own keys and connection.

Models are not included. Each model has its own license.

## License

Copyright (c) 2026 Tariq Adwan. Licensed under the [PolyForm Noncommercial License 1.0.0](LICENSE).

**Free for personal and other noncommercial use.** To sell it or use it in a business, contact the author for a commercial license.

## Build the Windows program (for the author)

```powershell
python -m pip install pyinstaller
.\build.ps1
```

This creates `dist\watchlist\` and a zip with a SHA-256 checksum.
