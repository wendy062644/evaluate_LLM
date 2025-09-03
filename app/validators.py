from __future__ import annotations
import re


PLACEHOLDER_PATTERNS = [
  r"%\d+", # %1 %2 %n
  r"\{[a-zA-Z0-9_]+\}",
  r"%[sd]", # %s %d (依需要擴充)
  r"<\/?[^>]+>", # HTML tags
]


_token_re = [re.compile(p) for p in PLACEHOLDER_PATTERNS]




def extract_tokens(s: str):
  toks = []
  for r in _token_re:
    toks += r.findall(s)
  return toks




def check_functionality(src: str, zh: str) -> list[str]:
  """回傳錯誤訊息列表。"""
  errs: list[str] = []
  s1, s2 = sorted(extract_tokens(src)), sorted(extract_tokens(zh))
  if s1 != s2:
    errs.append(f"Placeholders mismatch: {s1} vs {s2}")
  if "&" in src and "&" not in zh:
    errs.append("Missing mnemonic (&) in target")
  return errs