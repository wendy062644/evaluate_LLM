from __future__ import annotations
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, exists, func
from sqlalchemy.orm import Session
from jinja2 import Environment, FileSystemLoader, select_autoescape
from fastapi import Response
from fastapi.responses import PlainTextResponse

from .db import engine, get_session
from .models import Base, Project, Segment, Hypothesis, GoldRef, MQMIssue, DAScore
from .validators import check_functionality

app = FastAPI(title="MT Eval Web")


# Jinja2
env = Environment(
  loader=FileSystemLoader("app/templates"),
  autoescape=select_autoescape(["html", "xml"]),
)


# 建表（若尚未建立）
Base.metadata.create_all(engine)


# 小工具：查詢統計
def stats(db: Session):
  total_segments = db.scalar(select(func.count()).select_from(Segment)) or 0
  total_hyps    = db.scalar(select(func.count()).select_from(Hypothesis)) or 0
  total_refs    = db.scalar(select(func.count()).select_from(GoldRef)) or 0
  total_mqm     = db.scalar(select(func.count()).select_from(MQMIssue)) or 0
  total_da      = db.scalar(select(func.count()).select_from(DAScore)) or 0
  return dict(total_segments=total_segments, total_hyps=total_hyps,
              total_refs=total_refs, total_mqm=total_mqm, total_da=total_da)


# 取得 A 任務下一筆：沒有 active 參考的 segment 對應的 hyp
def next_item_A(db: Session, after_id: int | None = None):
    subq = exists(select(GoldRef.id).where(
        GoldRef.segment_id == Hypothesis.segment_id,
        GoldRef.is_active == True
    )).correlate(Hypothesis)
    base = select(Hypothesis).where(~subq)

    if after_id:
        base = base.where(Hypothesis.id != after_id)
    # 環迴到第一筆
    return db.scalars(base.order_by(func.random()).limit(1)).first()

# 取得 B 任務下一筆：先簡化為任意一筆 hyp（你可改為排除已由此 annotator 評過者）
def next_item_B(db: Session, after_id: int | None = None):
    base = select(Hypothesis)
    if after_id:
        base = base.where(Hypothesis.id != after_id)
    return db.scalars(base.order_by(func.random()).limit(1)).first()


@app.get("/", response_class=HTMLResponse)
def home(request: Request, uid: str = "demo"):
    with get_session() as db:
        s = stats(db)
    tpl = env.get_template("index.html")
    return tpl.render(uid=uid, **s)


# =============== A：後編參考 ==================
@app.get("/a", response_class=HTMLResponse)
def a_page(request: Request, uid: str = "demo", skip: int | None = None):
    with get_session() as db:
        h = next_item_A(db, after_id=skip)
        if not h:
            return HTMLResponse("<h3>沒有待處理的項目（都已有參考）。</h3>")
        seg = db.get(Segment, h.segment_id)
        tpl = env.get_template("a_postedit.html")
        return tpl.render(h=h, seg=seg, uid=uid)


@app.post("/a/submit")
def a_submit(hyp_id: int = Form(...),
             zh: str = Form(...),
             editor_uid: str = Form("demo"),
             response: Response = None):
    with get_session() as db:
        h = db.get(Hypothesis, hyp_id)
        if not h:
            raise HTTPException(404, "hyp not found")
        seg = db.get(Segment, h.segment_id)
        errs = check_functionality(seg.src, zh)
        if errs:
            raise HTTPException(400, "; ".join(errs))
        db.execute(
            GoldRef.__table__.update()
            .where(GoldRef.segment_id == seg.id, GoldRef.is_active == True)
            .values(is_active=False)
        )
        db.add(GoldRef(segment_id=seg.id, text=zh, editor_uid=editor_uid))
        db.commit()

    # 讓 htmx 重新導向到 /a?uid=當前使用者
    resp = PlainTextResponse("已儲存：Gold 參考建立完成")
    resp.headers["HX-Redirect"] = f"/a?uid={editor_uid}"
    return resp
  
# =============== B：MQM / DA ==================
@app.get("/b", response_class=HTMLResponse)
def b_page(request: Request, uid: str = "demo", skip: int | None = None):
    with get_session() as db:
        h = next_item_B(db, after_id=skip)
        if not h:
            return HTMLResponse("<h3>沒有資料，請先匯入語料。</h3>")
        seg = db.get(Segment, h.segment_id)
        ref = db.scalars(select(GoldRef).where(GoldRef.segment_id == seg.id, GoldRef.is_active == True)).first()
        tpl = env.get_template("b_mqm.html")
        return tpl.render(h=h, seg=seg, ref=ref, uid=uid)


@app.post("/b/mqm")
def b_mqm(hyp_id: int = Form(...), segment_id: int = Form(...),
          start_idx: int = Form(...), end_idx: int = Form(...),
          category: str = Form(...), severity: str = Form(...),
          note: str = Form(""), annotator_uid: str = Form("demo")):
  if start_idx < 0 or end_idx < 0 or end_idx < start_idx:
    raise HTTPException(400, "invalid span")
  with get_session() as db:
    db.add(MQMIssue(hyp_id=hyp_id, segment_id=segment_id,
                    start_idx=start_idx, end_idx=end_idx,
                    category=category, severity=severity,
                    annotator_uid=annotator_uid, note=note))
    db.commit()
  resp = PlainTextResponse("已新增 MQM issue")
  resp.headers["HX-Redirect"] = f"/b?uid={annotator_uid}"
  return resp


@app.post("/b/da")
def b_da(hyp_id: int = Form(...), segment_id: int = Form(...),
        score: int = Form(...), annotator_uid: str = Form("demo")):
  if not (0 <= score <= 100):
    raise HTTPException(400, "score 0..100")
  with get_session() as db:
    db.add(DAScore(hyp_id=hyp_id, segment_id=segment_id,
          score=score, annotator_uid=annotator_uid))
    db.commit()
  resp = PlainTextResponse("已提交 DA 分數")
  resp.headers["HX-Redirect"] = f"/b?uid={annotator_uid}"
  return resp

@app.get("/frag/progress", response_class=HTMLResponse)
def progress_fragment(request: Request, uid: str = "demo", metric: str = "da"):
    with get_session() as db:
        total_segments = db.scalar(select(func.count()).select_from(Segment)) or 0

        def pct(x, y): return round((x / y * 100), 1) if y else 0.0

        if metric == "refs":
            # 全站：已有 active Gold 的 segment 數
            global_done = db.scalar(
                select(func.count(func.distinct(GoldRef.segment_id)))
                .where(GoldRef.is_active == True)
            ) or 0

            # 使用者：此 UID 建立的 active Gold（每 segment 算 1）
            sub_last = (
                select(func.max(GoldRef.id).label("id"))
                .where(GoldRef.editor_uid == uid, GoldRef.is_active == True)
                .group_by(GoldRef.segment_id)
                .subquery()
            )
            user_done = db.scalar(select(func.count()).select_from(GoldRef).where(GoldRef.id.in_(select(sub_last.c.id)))) or 0

            # 參考沒有 DA 分布
            cR = cY = cG = 0
        else:
            # 原本 DA 統計
            global_done = db.scalar(select(func.count(func.distinct(DAScore.segment_id)))) or 0
            sub_last = (
                select(func.max(DAScore.id).label("id"))
                .where(DAScore.annotator_uid == uid)
                .group_by(DAScore.segment_id)
                .subquery()
            )
            last_scores = db.scalars(select(DAScore.score).where(DAScore.id.in_(select(sub_last.c.id)))).all()
            user_done = len(last_scores)
            cR = sum(1 for s in last_scores if s <= 39)
            cY = sum(1 for s in last_scores if 40 <= s <= 69)
            cG = sum(1 for s in last_scores if s >= 70)

        p_user = pct(user_done, total_segments)
        p_global = pct(global_done, total_segments)
        pR = pct(cR, user_done); pY = pct(cY, user_done); pG = pct(cG, user_done)

    tpl = env.get_template("frag_progress.html")
    return tpl.render(uid=uid, total_segments=total_segments,
                      user_done=user_done, global_done=global_done,
                      p_user=p_user, p_global=p_global,
                      cR=cR, cY=cY, cG=cG, pR=pR, pY=pY, pG=pG,
                      metric=metric)
