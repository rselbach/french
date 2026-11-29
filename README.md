# French (QC) Translator

Personal Quebec French translation web app backed by DeepSeek Flash (`deepseek-flash`), with zero third-party dependencies.

## Run locally

```bash
export DEEPSEEK_API_KEY="sk-..."
python3 server.py
```

Open `http://127.0.0.1:8080`.

## Environment variables

| Variable | Default | Description |
| --- | --- | --- |
| `DEEPSEEK_API_KEY` | *(required)* | DeepSeek API key |
| `DEEPSEEK_MODEL` | `deepseek-flash` | Model passed to `/chat/completions` |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` | Upstream API base URL |
| `HOST` | `127.0.0.1` | Bind address (set to your Tailscale IP or `0.0.0.0` on a VM) |
| `PORT` | `8080` | Listening port |
| `BASE_PATH` | *(empty)* | Optional URL mount prefix, e.g. `/french` |

## Shortcuts

- **Translate (Quebec informal)**: `⌘↵` (`Ctrl+Enter`)
- **Formal**: `⇧⌘↵` (`Ctrl+Shift+Enter`)
- **Meta**: `⌥⌘↵` (`Alt+Enter`)
- **Copy output**: `⌘⇧C` (`Ctrl+Shift+C`)
- **Stop / close menu**: `Esc`

## PWA / iPhone Home Screen

The app includes a web app manifest (`/manifest.webmanifest`), iOS Home Screen icons, and a lightweight app-shell service worker (`/sw.js`). On a Tailscale VM, expose it over HTTPS with `tailscale serve` (e.g. `tailscale serve --bg 8080`) so Safari/Chrome enable full PWA installability and native Clipboard API support.

## Tests

```bash
python3 -m unittest test_server.py -v
```
