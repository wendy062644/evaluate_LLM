from __future__ import annotations
import argparse, sys
from typing import Optional, Tuple, List, Dict

# ---- 嘗試相容匯入（package 內或同資料夾執行皆可）
try:
    from .db import engine, get_session
    from .models import Project, Segment, Hypothesis, GoldRef
    from .validators import check_functionality
except Exception:
    from db import engine, get_session
    from models import Project, Segment, Hypothesis, GoldRef
    from validators import check_functionality

# ---- 3rd-party
try:
    import sacrebleu
except Exception as e:
    sacrebleu = None
    print(f"[WARN] sacrebleu 未安裝：{e}", file=sys.stderr)

# ---- COMET 延遲載入（參考型）
_comet_ref = None
def load_comet_ref():
    global _comet_ref
    if _comet_ref is not None:
        return _comet_ref
    try:
        from comet import download_model, load_from_checkpoint
        for name in ["Unbabel/wmt22-comet-da", "Unbabel/wmt21-comet-da", "Unbabel/wmt20-comet-da"]:
            try:
                ckpt = download_model(name)
                _comet_ref = load_from_checkpoint(ckpt)
                print(f"[INFO] 參考型 COMET 使用：{name}")
                return _comet_ref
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
    has_reference: Mapped[int] = mapped_column(Integer, default=1)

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

def _sacre_chrf_bleu(ref: str, hyp: str) -> Tuple[Optional[float], Optional[float]]:
    if sacrebleu is None:
        return None, None
    chrf = bleu = None
    try:
        chrf = sacrebleu.corpus_chrf([hyp], [[ref]]).score
    except Exception as e:
        print(f"[WARN] chrF++ 計算失敗：{e}", file=sys.stderr)
    try:
        bleu = sacrebleu.corpus_bleu([hyp], [[ref]]).score
    except Exception as e:
        print(f"[WARN] BLEU 計算失敗：{e}", file=sys.stderr)
    return chrf, bleu

def _functionality_penalty(src: str, tgt: str) -> Tuple[float, List[str]]:
    errs = check_functionality(src, tgt)  # 由你的 validators.py 提供
    penalty = min(40.0, 20.0 * len(errs))  # 每類 -20，最多 -40
    return penalty, errs

def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--project", help="只處理指定專案名稱")
    g.add_argument("--all", action="store_true", help="處理所有專案")
    args = ap.parse_args()

    comet_ref = load_comet_ref()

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
            # 取 Gold 參考譯文，沒有就跳過
            ref_row = db.execute(select(GoldRef.text).where(GoldRef.segment_id == seg.id)).first()
            if not ref_row or not (ref_row[0] or "").strip():
                continue
            ref = ref_row[0]
            total += 1

            # 功能性懲罰
            func_penalty, func_errs = _functionality_penalty(seg.src, hyp.hyp)

            # COMET(參考型)
            comet_score = None
            if comet_ref is not None:
                try:
                    data = [{"src": seg.src, "ref": ref, "mt": hyp.hyp}]
                    out = comet_ref.predict(data, batch_size=8, gpus=0)
                    comet_score = float(out["scores"][0])
                except Exception as e:
                    print(f"[WARN] COMET 失敗 (seg {seg.id}): {e}", file=sys.stderr)

            # chrF++/BLEU
            chrf, bleu = _sacre_chrf_bleu(ref, hyp.hyp)

            # 綜合分（可改）
            c01 = _normalize_comet_to_0_100(comet_score) if comet_score is not None else None
            if c01 is not None and chrf is not None:
                base = 0.7 * c01 + 0.3 * chrf
            elif c01 is not None:
                base = c01
            elif chrf is not None:
                base = chrf
            else:
                base = 0.0
            final_score = max(0.0, min(100.0, base - func_penalty))

            # 寫入/覆蓋 auto_metrics
            db.execute(delete(AutoMetric).where(AutoMetric.hyp_id == hyp.id))
            db.add(AutoMetric(
                hyp_id=hyp.id,
                segment_id=seg.id,
                system_name=hyp.system_name or "",
                has_reference=1,
                comet=comet_score,
                comet_qe=None,
                chrf=chrf,
                bleu=bleu,
                func_penalty=func_penalty,
                final_score=final_score,
                detail_json={"func_errors": func_errs},
            ))
            db.commit()
            updated += 1
            per_system_scores.setdefault(hyp.system_name or "", []).append(final_score)

    print(f"[DONE] 有參考譯文：處理 {total} 筆，寫入/覆蓋 {updated} 筆。")
    if per_system_scores:
        print("系統級平均分：")
        for sysname, arr in per_system_scores.items():
            avg = sum(arr)/len(arr)
            print(f"  - {sysname or '(未命名系統)'} : {avg:.2f}")

if __name__ == "__main__":
    main()