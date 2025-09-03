from __future__ import annotations
import os, sys, hashlib
import xml.etree.ElementTree as ET
from sqlalchemy import select
from .db import engine, get_session
from .models import Base, Project, Segment, Hypothesis


# =============== Qt .ts 解析工具 ===============


def _text(el, name):
  ch = el.find(name)
  return ch.text if ch is not None and ch.text is not None else ""


def _make_key(context: str, source: str, msg_el) -> str:
  """優先使用 <message id=\"...\">；否則用 context+source 的 sha1 短鍵。"""
  mid = msg_el.get("id")
  if mid:
    return f"{context}.{mid}"
  h = hashlib.sha1((context + "||" + (source or "")).encode("utf-8")).hexdigest()[:8]
  return f"{context}.{h}"


def parse_qt_ts(ts_path: str):
  tree = ET.parse(ts_path)
  root = tree.getroot()
  language = root.attrib.get("language") or ""
  project_name = os.path.splitext(os.path.basename(ts_path))[0]
  items = [] # (seg_key, src, trans, meta)


  for ctx in root.findall("context"):
    ctx_name = _text(ctx, "name") or "default"
    for msg in ctx.findall("message"):
      src = _text(msg, "source").strip()
      if not src:
        continue
      trans_el = msg.find("translation")
      trans = ""
      if trans_el is not None:
        # 支援複數 <numerusform>
        nume = trans_el.findall("numerusform")
        if nume:
          # 取第一個變體；如需完整支援可另存成 JSON
          trans = (nume[0].text or "").strip()
        else:
          trans = (trans_el.text or "").strip()
        ttype = trans_el.attrib.get("type")
        if ttype in ("vanished", "obsolete"):
          # 這類通常是舊字串，略過
          continue
      seg_key = _make_key(ctx_name, src, msg)
      meta = {
        "context": ctx_name,
        "comment": _text(msg, "comment"),
        "extracomment": _text(msg, "extracomment"),
        "locations": [
        {"filename": loc.attrib.get("filename"), "line": loc.attrib.get("line")}
        for loc in msg.findall("location")
        ],
        "ts_file": os.path.basename(ts_path),
      }
      items.append((seg_key, src, trans, meta))
  return project_name, language, items


# =============== DB upsert ===============

def upsert_project(db, name: str, locale: str = "zh-Hant"):
  prj = db.scalar(select(Project).where(Project.name == name))
  if not prj:
    prj = Project(name=name, locale=locale or "zh-Hant")
    db.add(prj); db.flush()
  return prj


def upsert_segment(db, project_id: int, seg_key: str, src: str, meta: dict):
  seg = db.scalar(select(Segment).where(Segment.project_id == project_id, Segment.seg_key == seg_key))
  if not seg:
    seg = Segment(project_id=project_id, seg_key=seg_key, src=src, meta=meta)
    db.add(seg); db.flush()
  else:
    # 若原文或 meta 有更新，可同步（依需求可關閉）
    seg.src = src
    seg.meta = meta
  return seg

# =============== 預設示例（無參數時仍可用） ===============
SAMPLES = [
  ("app.file.open", "Open file…", "開啟檔案…"),
  ("menu.edit.copy", "Copy (&C)", "複製"),
  ("dlg.save.as", "Save As…", "另存新檔……"),
  ("msg.items.deleted", "%1 items were deleted", "已刪除 %1 個項目"),
  ("msg.user.greeting", "Hello, {name}!", "你好，{名稱}！"),
]


if __name__ == "__main__":
  # 若你的 get_session() 已 create_all，可省略下一行
  Base.metadata.create_all(engine)

  # 預設要找的檔名
  DEFAULT_TS_BASENAME = "qgis_zh-Hant.ts"

  def find_default_ts():
    here = os.path.dirname(__file__)
    candidates = [
      os.path.join(os.getcwd(), DEFAULT_TS_BASENAME),          # 專案根目錄
      os.path.join(here, DEFAULT_TS_BASENAME),                 # app/ 目錄
      os.path.join(here, "data", DEFAULT_TS_BASENAME),         # app/data/
    ]
    for p in candidates:
      if os.path.exists(p):
        return p
    return None

  # 參數：python -m app.seed [ts_path] [project_name] [system_name]
  ts_path = sys.argv[1] if len(sys.argv) >= 2 else find_default_ts()
  project_name_cli = sys.argv[2] if len(sys.argv) >= 3 else "QGIS"
  system_name = sys.argv[3] if len(sys.argv) >= 4 else "qgis-ts"

  with get_session() as db:
    if ts_path:
      if not (os.path.exists(ts_path) and ts_path.lower().endswith(".ts")):
        print(f"[ERROR] File not found or not a .ts file: {ts_path}")
        sys.exit(1)

      prj_name, lang, items = parse_qt_ts(ts_path)
      prj_name = project_name_cli or prj_name or "QGIS"
      prj = upsert_project(db, prj_name, lang or "zh-Hant")

      count = 0
      for seg_key, src, zh, meta in items:
        seg = upsert_segment(db, prj.id, seg_key, src, meta)
        db.add(Hypothesis(segment_id=seg.id, system_name=system_name, hyp=zh))
        count += 1

      db.commit()
      print(
        f"Imported {count} messages from {os.path.basename(ts_path)} "
        f"into Project={prj.name} (locale={prj.locale})."
      )
    else:
      # 找不到預設檔就直接報錯（不再塞 Demo，避免誤導）
      print(
        "[ERROR] Could not find 'qgis_zh-Hant.ts'.\n"
        "Place it in project root / app/ / app/data/ or pass a full path:\n"
        "  python -m app.seed C:\\path\\to\\qgis_zh-Hant.ts \"QGIS\" \"qgis-ts\""
      )
      sys.exit(1)
