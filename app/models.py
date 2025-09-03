from __future__ import annotations
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.orm import relationship
from sqlalchemy import ForeignKey, String, Text, Integer, Boolean, JSON, DateTime, func


class Base(DeclarativeBase):
  pass


class Project(Base):
  __tablename__ = "projects"
  id: Mapped[int] = mapped_column(primary_key=True)
  name: Mapped[str] = mapped_column(String)
  locale: Mapped[str] = mapped_column(String, default="zh-Hant")


class Segment(Base):
  __tablename__ = "segments"
  id: Mapped[int] = mapped_column(primary_key=True)
  project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
  seg_key: Mapped[str] = mapped_column(String)
  src: Mapped[str] = mapped_column(Text)
  meta: Mapped[dict] = mapped_column(JSON, default={})


class Hypothesis(Base):
  __tablename__ = "hypotheses"
  id: Mapped[int] = mapped_column(primary_key=True)
  segment_id: Mapped[int] = mapped_column(ForeignKey("segments.id"))
  system_name: Mapped[str] = mapped_column(String)
  hyp: Mapped[str] = mapped_column(Text)
  created_at: Mapped[str] = mapped_column(DateTime(timezone=True), server_default=func.now())


class GoldRef(Base):
  __tablename__ = "references_gold"
  id: Mapped[int] = mapped_column(primary_key=True)
  segment_id: Mapped[int] = mapped_column(ForeignKey("segments.id"))
  text: Mapped[str] = mapped_column(Text)
  editor_uid: Mapped[str] = mapped_column(String)
  guideline_version: Mapped[str] = mapped_column(String, default="v1")
  is_active: Mapped[bool] = mapped_column(Boolean, default=True)
  created_at: Mapped[str] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MQMIssue(Base):
  __tablename__ = "mqm_issues"
  id: Mapped[int] = mapped_column(primary_key=True)
  segment_id: Mapped[int] = mapped_column(ForeignKey("segments.id"))
  hyp_id: Mapped[int] = mapped_column(ForeignKey("hypotheses.id"))
  annotator_uid: Mapped[str] = mapped_column(String)
  category: Mapped[str] = mapped_column(String) # Accuracy/Fluency/Style/Functionality
  severity: Mapped[str] = mapped_column(String) # Minor/Major/Critical
  start_idx: Mapped[int] = mapped_column(Integer)
  end_idx: Mapped[int] = mapped_column(Integer)
  note: Mapped[str] = mapped_column(Text, default="")
  created_at: Mapped[str] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DAScore(Base):
  __tablename__ = "da_scores"
  id: Mapped[int] = mapped_column(primary_key=True)
  segment_id: Mapped[int] = mapped_column(ForeignKey("segments.id"))
  hyp_id: Mapped[int] = mapped_column(ForeignKey("hypotheses.id"))
  annotator_uid: Mapped[str] = mapped_column(String)
  score: Mapped[int] = mapped_column(Integer) # 0..100
  guideline_version: Mapped[str] = mapped_column(String, default="v1")
  created_at: Mapped[str] = mapped_column(DateTime(timezone=True), server_default=func.now())