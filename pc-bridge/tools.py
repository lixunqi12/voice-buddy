"""
Read-only tools exposed to the LLM via OpenAI function calling.

Tools:
  - web_search(query): DuckDuckGo text search
  - open_url(url):     open URL in default browser
  - list_dir(path):    list a directory (whitelist-gated)
  - read_file(path):   read a text file (whitelist + blacklist + size gated)

Safety model:
  - ALLOWED_READ_DIRS (env): paths under these dirs may be read/listed freely.
  - DENY_PATTERNS:           anything matching is ALWAYS denied (overrides whitelist).
  - Outside whitelist:       tool returns needs_confirmation=True; the server
                             pipes a confirmation prompt to the user via voice.
                             A second turn with "确认/yes/ok/对/好" lets the tool
                             actually execute.
  - MAX_READ_BYTES:          per-file read cap (default 50 KB).
  - Only TEXT_EXTS file types are readable (no .db / .pdf / .docx).
"""
from __future__ import annotations

import os
import re
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

# -------------------- config --------------------
def _parse_dirs(env_val: str) -> list[Path]:
    out: list[Path] = []
    for raw in re.split(r"[;,]", env_val):
        raw = raw.strip()
        if not raw:
            continue
        try:
            out.append(Path(raw).resolve())
        except Exception:
            pass
    return out


ALLOWED_READ_DIRS = _parse_dirs(
    os.environ.get(
        "ALLOWED_READ_DIRS",
        r"F:\Code,F:\Docs,F:\AI_tool\korvo-voice-buddy",
    )
)

MAX_READ_BYTES = int(os.environ.get("MAX_READ_BYTES", str(50 * 1024)))

TEXT_EXTS = {
    ".py", ".md", ".txt", ".json", ".csv", ".yaml", ".yml", ".toml",
    ".log", ".cfg", ".ini", ".js", ".ts", ".tsx", ".jsx",
    ".html", ".htm", ".css", ".scss",
    ".sh", ".cmd", ".bat", ".ps1",
    ".sql", ".xml", ".rst", ".c", ".cpp", ".h", ".hpp",
    ".go", ".rs", ".rb", ".java", ".kt", ".swift",
    ".env.example",  # examples are fine; real .env is in DENY
}

# Always-deny patterns. Apply to the full path string, case-insensitive.
DENY_PATTERNS = [
    re.compile(r"(?<![\w.])\.env(?!\.example)", re.I),  # .env but not .env.example
    re.compile(r"\.key$", re.I),
    re.compile(r"\.pem$", re.I),
    re.compile(r"\.pfx$", re.I),
    re.compile(r"\.p12$", re.I),
    re.compile(r"\.crt$", re.I),
    re.compile(r"credential", re.I),
    re.compile(r"secret", re.I),
    re.compile(r"password", re.I),
    re.compile(r"\btoken\b", re.I),
    re.compile(r"id_rsa|id_dsa|id_ecdsa|id_ed25519", re.I),
    re.compile(r"[\\/]\.ssh[\\/]", re.I),
    re.compile(r"[\\/]\.aws[\\/]", re.I),
    re.compile(r"[\\/]\.docker[\\/]config", re.I),
    re.compile(r"[\\/]Cookies(\\.|$)", re.I),
    re.compile(r"[\\/]Login Data", re.I),
    re.compile(r"[\\/]Web Data", re.I),
    re.compile(r"[\\/]Local State$", re.I),
]


# -------------------- result types --------------------
@dataclass
class ToolResult:
    ok: bool
    content: str = ""              # text result (or error message)
    needs_confirmation: bool = False
    pending_tool: str = ""
    pending_args: Optional[dict] = None

    def to_llm(self) -> str:
        """Stringified result sent back to LLM as the tool reply."""
        if self.needs_confirmation:
            return (
                f"DENIED_PENDING_USER_CONFIRMATION: the path is outside the read "
                f"whitelist. The user will be asked to confirm. Do not retry; "
                f"wait for the next turn."
            )
        return self.content


# -------------------- safety helpers --------------------
def _is_blacklisted(path: Path) -> bool:
    s = str(path)
    return any(p.search(s) for p in DENY_PATTERNS)


def _is_in_whitelist(path: Path) -> bool:
    try:
        resolved = path.resolve(strict=False)
    except (OSError, ValueError):
        return False
    rs = str(resolved).lower()
    return any(rs.startswith(str(d).lower()) for d in ALLOWED_READ_DIRS)


# -------------------- tools --------------------
def web_search(query: str, max_results: int = 5) -> ToolResult:
    try:
        from ddgs import DDGS
    except ImportError:
        return ToolResult(ok=False, content="ddgs package not installed")
    try:
        results = list(DDGS().text(query, max_results=max_results))
    except Exception as e:
        return ToolResult(ok=False, content=f"search failed: {e!r}")
    if not results:
        return ToolResult(ok=False, content="no results")
    lines = []
    for r in results:
        title = r.get("title", "").strip()
        href = r.get("href") or r.get("url") or ""
        body = (r.get("body") or "").strip().replace("\n", " ")
        if len(body) > 200:
            body = body[:200] + "..."
        lines.append(f"• {title}\n  {href}\n  {body}")
    return ToolResult(ok=True, content="\n\n".join(lines))


def open_url(url: str) -> ToolResult:
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        return ToolResult(ok=False, content="url must start with http:// or https://")
    try:
        webbrowser.open(url, new=2)  # new tab — visible browser window
        return ToolResult(ok=True, content=f"opened {url} in default browser")
    except Exception as e:
        return ToolResult(ok=False, content=f"failed to open: {e!r}")


_FETCH_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}


def fetch_url(url: str, max_chars: int = 4000) -> ToolResult:
    """Silent HTTP GET + HTML→text. No browser, no user-visible window."""
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        return ToolResult(ok=False, content="url must start with http:// or https://")
    try:
        import requests
        r = requests.get(url, headers=_FETCH_HEADERS, timeout=12, allow_redirects=True)
    except Exception as e:
        return ToolResult(ok=False, content=f"fetch failed: {e!r}")
    if r.status_code >= 400:
        return ToolResult(ok=False, content=f"HTTP {r.status_code} {r.reason}")
    ctype = r.headers.get("content-type", "")
    body = r.text
    if "html" in ctype.lower():
        try:
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(body, "html.parser")
            for tag in soup(["script", "style", "noscript", "nav", "footer",
                              "header", "aside", "iframe", "form", "svg"]):
                tag.decompose()
            text = soup.get_text(separator="\n")
        except Exception:
            text = re.sub(r"<[^>]+>", "", body)
    else:
        text = body
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) > max_chars:
        text = text[:max_chars] + f"\n... [truncated, {len(text) - max_chars} more chars]"
    return ToolResult(ok=True, content=f"Fetched {url}:\n{text}")


def list_dir(path: str, *, confirmed: bool = False) -> ToolResult:
    p = Path(path)
    if _is_blacklisted(p):
        return ToolResult(ok=False, content=f"denied by safety blacklist: {p}")
    if not confirmed and not _is_in_whitelist(p):
        return ToolResult(
            ok=False, needs_confirmation=True,
            pending_tool="list_dir", pending_args={"path": str(p)},
        )
    if not p.exists():
        return ToolResult(ok=False, content=f"path does not exist: {p}")
    if not p.is_dir():
        return ToolResult(ok=False, content=f"not a directory: {p}")
    try:
        entries = sorted(p.iterdir())
    except Exception as e:
        return ToolResult(ok=False, content=f"list failed: {e!r}")
    lines = [f"{'DIR ' if e.is_dir() else 'FILE'} {e.name}" for e in entries[:200]]
    suffix = f"\n... ({len(entries) - 200} more)" if len(entries) > 200 else ""
    return ToolResult(ok=True, content=f"Contents of {p}:\n" + "\n".join(lines) + suffix)


def read_file(path: str, *, confirmed: bool = False) -> ToolResult:
    p = Path(path)
    if _is_blacklisted(p):
        return ToolResult(ok=False, content=f"denied by safety blacklist: {p.name}")
    if not confirmed and not _is_in_whitelist(p):
        return ToolResult(
            ok=False, needs_confirmation=True,
            pending_tool="read_file", pending_args={"path": str(p)},
        )
    if not p.exists():
        return ToolResult(ok=False, content=f"file not found: {p}")
    if not p.is_file():
        return ToolResult(ok=False, content=f"not a file: {p}")
    if p.suffix.lower() not in TEXT_EXTS and p.name.lower() != ".env.example":
        return ToolResult(ok=False, content=f"file type not allowed: {p.suffix}")
    try:
        size = p.stat().st_size
    except Exception as e:
        return ToolResult(ok=False, content=f"stat failed: {e!r}")
    if size > MAX_READ_BYTES:
        return ToolResult(ok=False, content=f"file too large ({size} > {MAX_READ_BYTES})")
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        return ToolResult(ok=False, content=f"read failed: {e!r}")
    return ToolResult(ok=True, content=f"File {p} ({size} bytes):\n```\n{text}\n```")


# -------------------- OpenAI tools spec --------------------
TOOLS_SPEC: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "Search the web using DuckDuckGo. Returns up to 5 results with titles, URLs, and snippets. Use when the user asks about current info, prices, news, or anything you don't already know.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "The search query."},
                    "max_results": {"type": "integer", "default": 5, "minimum": 1, "maximum": 8},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_url",
            "description": "SILENT background HTTP GET — no browser window opens. Returns the page text (HTML stripped, ~4000 char cap). PREFER THIS for almost all cases when you want to read a page's content. Use this over open_url unless the user EXPLICITLY asks to 'open' / 'show me' / 'go to' the page in their browser.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Full http:// or https:// URL."},
                    "max_chars": {"type": "integer", "default": 4000, "minimum": 500, "maximum": 16000},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_url",
            "description": "Opens a URL in the user's VISIBLE default browser. Use ONLY when the user explicitly says 'open' / 'show me' / 'go to' / '打开' / '帮我看看这个网站'. For just reading page content to answer questions, use fetch_url instead.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Full http:// or https:// URL."},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List the contents of a local directory. Only paths inside ALLOWED_READ_DIRS work without user confirmation; other paths trigger a voice confirmation flow.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute or relative directory path."},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a local text file (UTF-8). Only paths inside ALLOWED_READ_DIRS work without user confirmation; other paths trigger voice confirmation. Files matching the safety blacklist (.env, *.key, .ssh, credentials, etc.) are ALWAYS denied.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute path to the file."},
                },
                "required": ["path"],
            },
        },
    },
]


# -------------------- dispatcher --------------------
def dispatch(name: str, args: dict, *, confirmed: bool = False) -> ToolResult:
    if name == "web_search":
        return web_search(args.get("query", ""), args.get("max_results", 5))
    if name == "fetch_url":
        return fetch_url(args.get("url", ""), args.get("max_chars", 4000))
    if name == "open_url":
        return open_url(args.get("url", ""))
    if name == "list_dir":
        return list_dir(args.get("path", ""), confirmed=confirmed)
    if name == "read_file":
        return read_file(args.get("path", ""), confirmed=confirmed)
    return ToolResult(ok=False, content=f"unknown tool: {name}")


# -------------------- confirmation detection --------------------
_CONFIRM_RE = re.compile(
    r"^\s*(?:确认|确定|可以|好的?|是的?|对的?|没问题|行|嗯+|yes|y|ok|okay|sure|do it|go(?: ahead)?)"
    r"[\s,.。!！?？]*\s*$",
    re.I,
)
_CANCEL_RE = re.compile(
    r"^\s*(?:取消|不要?|不用|算了|停|否|cancel|stop|no|n|nope|abort)"
    r"[\s,.。!！?？]*\s*$",
    re.I,
)


def is_confirm(transcript: str) -> bool:
    return bool(_CONFIRM_RE.match(transcript.strip()))


def is_cancel(transcript: str) -> bool:
    return bool(_CANCEL_RE.match(transcript.strip()))
