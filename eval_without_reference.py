from __future__ import annotations
import argparse, sys
from typing import Optional, Tuple, List, Dict

# ---- 嘗試相容匯入
try:
    from .db import engine, get_session
    from .models import Project, Segment, Hypothesis, GoldRef
    from .validators import check_functionality
except Exception:
    from db import engine, get_session
    from models import Project, Segment, Hypothesis, GoldRef
    from validators import check_functionality

# ---- COMET-QE 延遲載入
_comet_qe = None
def load_comet_qe():
    global _comet_qe
    if _comet_qe is not None:
        return _comet_qe
    try:
        from comet import download_model, load_from_checkpoint
        for name in ["Unbabel/wmt22-cometkiwi-da", "Unbabel/wmt21-comet-qe-da", "Unbabel/wmt20-comet-qe-da"]:
            try:
                ckpt = download_model(name)
                _comet_qe = load_from_checkpoint(ckpt)
                print(f"[INFO] 無參考 COMET-QE 使用：{name}")
                return _comet_qe
            except Exception as e:
                print(f"[WARN] {name} 載入失敗：{e}", file=sys.stderr)
    except Exception as e:
        print(f"[WARN] 無法載入 COMET 套件：{e}", file=sys.stderr)
    return None

# ---- SQLAlchemy：建立 auto_metrics（若不存在）
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy import ForeignKey, Integer, Float, String, JSON as SAJSON, DateTime, func

class AutoBase(DeclarativeBase):
    pass

class AutoMetric(AutoBase):
    __tablename__ = "auto_metrics"
    id: Mapped[int] = mapped_column(primary_key=True)
    hyp_id: Mapped[int] = mapped_column(ForeignKey("hypotheses.id"), index=True)
    segment_id: Mapped[int] = mapped_column(ForeignKey("segments.id"), index=True)
    system_name: Mapped[str] = mapped_column(String, default="")
    has_reference: Mapped[int] = mapped_column(Integer, default=0)

    comet: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    comet_qe: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    chrf: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    bleu: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    func_penalty: Mapped[float] = mapped_column(Float, default=0.0)
    final_score: Mapped[float] = mapped_column(Float, default=0.0)

    detail_json: Mapped[dict] = mapped_column(SAJSON, default=dict)
    created_at: Mapped[str] = mapped_column(DateTime(timezone=True), server_default=func.now())

AutoBase.metadata.create_all(engine)

# ---- 小工具
def _normalize_comet_to_0_100(x: Optional[float]) -> Optional[float]:
    if x is None:
        return None
    return max(0.0, min(100.0, 50.0 * (x + 1.0)))  # 約 [-1,1] → [0,100]

def _functionality_penalty(src: str, tgt: str) -> Tuple[float, List[str]]:
    errs = check_functionality(src, tgt)
    penalty = min(40.0, 20.0 * len(errs))  # 每類 -20，最多 -40
    return penalty, errs

def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--project", help="只處理指定專案名稱")
    g.add_argument("--all", action="store_true", help="處理所有專案")
    ap.add_argument("--ignore-gold", action="store_true",
                    help="即使有 Gold 也忽略，全部用 QE 評分")
    args = ap.parse_args()

    comet_qe = load_comet_qe()

    total, updated = 0, 0
    per_system_scores: Dict[str, list] = {}

    from sqlalchemy import select, delete
    with get_session() as db:
        q = (
            select(Hypothesis, Segment)
            .join(Segment, Hypothesis.segment_id == Segment.id)
        )
        if args.project and not args.all:
            q = q.join(Project, Segment.project_id == Project.id).where(Project.name == args.project)

        for hyp, seg in db.execute(q).all():
            # 若未設 --ignore-gold，且此段已有 Gold，就跳過（此腳本專做「無參考」）
            if not args.ignore_gold:
                g = db.execute(select(GoldRef.id).where(GoldRef.segment_id == seg.id)).first()
                if g:
                    continue

            total += 1

            # 功能性懲罰
            func_penalty, func_errs = _functionality_penalty(seg.src, hyp.hyp)

            # COMET-QE
            qe_score = None
            if comet_qe is not None:
                try:
                    data = [{"src": seg.src, "mt": hyp.hyp}]
                    out = comet_qe.predict(data, batch_size=8, gpus=0)
                    qe_score = float(out["scores"][0])
                except Exception as e:
                    print(f"[WARN] COMET-QE 失敗 (seg {seg.id}): {e}", file=sys.stderr)

            # 綜合分（可改）
            q01 = _normalize_comet_to_0_100(qe_score) if qe_score is not None else 0.0
            final_score = max(0.0, min(100.0, q01 - func_penalty))

            # 寫入/覆蓋 auto_metrics
            db.execute(delete(AutoMetric).where(AutoMetric.hyp_id == hyp.id))
            db.add(AutoMetric(
                hyp_id=hyp.id,
                segment_id=seg.id,
                system_name=hyp.system_name or "",
                has_reference=0,
                comet=None,
                comet_qe=qe_score,
                chrf=None,
                bleu=None,
                func_penalty=func_penalty,
                final_score=final_score,
                detail_json={"func_errors": func_errs},
            ))
            db.commit()
            updated += 1
            per_system_scores.setdefault(hyp.system_name or "", []).append(final_score)

    print(f"[DONE] 無參考譯文：處理 {total} 筆，寫入/覆蓋 {updated} 筆。")
    if per_system_scores:
        print("系統級平均分：")
        for sysname, arr in per_system_scores.items():
            avg = sum(arr)/len(arr)
            print(f"  - {sysname or '(未命名系統)'} : {avg:.2f}")

if __name__ == "__main__":
    main()