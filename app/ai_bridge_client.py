"""Minimal text-only call to the AI (cloud first, local second). Shared by planner."""
import json, os, urllib.request
from common import cfg
os.environ.setdefault("SSL_CERT_FILE", "/etc/ssl/certs/cacert.pem")
KEY_FILE = "/data/tsukue/secrets/anthropic_key"

def ask(prompt, max_tokens=1000):
    key = open(KEY_FILE).read().strip() if os.path.exists(KEY_FILE) else ""
    if key:
        body = {"model": cfg("AI_MODEL", "claude-sonnet-5-5"), "max_tokens": max_tokens,
                "messages": [{"role": "user", "content": prompt}]}
        req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=json.dumps(body).encode(),
              headers={"content-type": "application/json", "x-api-key": key, "anthropic-version": "2023-06-01"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return "".join(b.get("text", "") for b in json.load(r)["content"] if b.get("type") == "text")
    url = cfg("LOCAL_LLM_URL", "")
    if url:
        body = {"model": cfg("LOCAL_LLM_MODEL", "qwen2.5vl"), "max_tokens": max_tokens,
                "messages": [{"role": "user", "content": prompt}]}
        req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)["choices"][0]["message"]["content"]
    raise RuntimeError("no AI available")
