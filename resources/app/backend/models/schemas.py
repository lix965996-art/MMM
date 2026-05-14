from __future__ import annotations
from datetime import datetime
from enum import Enum
from typing import Dict, List, Optional
from pydantic import BaseModel, Field


class WorkflowStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"


class StepStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    WAITING_CHECKPOINT = "waiting_checkpoint"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


class TemplateType(str, Enum):
    IDEA_DISCOVERY = "idea_discovery"
    EXPERIMENT_BRIDGE = "experiment_bridge"
    AUTO_REVIEW = "auto_review"
    PAPER_WRITING = "paper_writing"
    PAPER_WRITING_ZH = "paper_writing_zh"
    NATURE_WRITING = "nature_writing"
    FULL_PIPELINE = "full_pipeline"

    COMP_CUMCM = "comp_cumcm"
    COMP_MCM = "comp_mcm"
    COMP_HUAWEI = "comp_huawei"
    COMP_MATHORCUP = "comp_mathorcup"
    COMP_APMCM = "comp_apmcm"
    COMP_STATS = "comp_stats"

    COMP_TEDDY = "comp_teddy"
    COMP_CERTCUP = "comp_certcup"
    COMP_HUAZHONG = "comp_huazhong"
    COMP_HUADONG = "comp_huadong"
    COMP_WUYI = "comp_wuyi"
    COMP_SHUWEI = "comp_shuwei"
    COMP_ZHONGQING = "comp_zhongqing"
    COMP_YANGTZE = "comp_yangtze"
    COMP_DIANGONG = "comp_diangong"
    COMP_LIAONING = "comp_liaoning"
    COMP_SHENZHEN = "comp_shenzhen"
    COMP_HUASHU = "comp_huashu"
    COMP_TIANFU = "comp_tianfu"
    COMP_CERTCUP_EN = "comp_certcup_en"
    COMP_SHUWEI_EN = "comp_shuwei_en"


class WorkflowCreate(BaseModel):
    template: TemplateType
    title: str = Field(..., min_length=1, description="研究主题/项目")
    params: Dict = Field(default_factory=dict)
    enable_checkpoints: bool = Field(False, description="是否启用人工检查点（完成后暂停，等待确认）")


class StepInfo(BaseModel):
    skill_name: str
    display_name: str
    step_order: int
    status: StepStatus = StepStatus.PENDING
    has_checkpoint: bool = False
    checkpoint_type: Optional[str] = None
    output_files: List[str] = []
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    error_message: Optional[str] = None


class WorkflowInfo(BaseModel):
    id: str
    template: TemplateType
    title: str
    params: Dict = {}
    status: WorkflowStatus = WorkflowStatus.PENDING
    current_step: Optional[str] = None
    steps: List[StepInfo] = []
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class CheckpointData(BaseModel):
    checkpoint_type: str
    step_name: str
    data: Dict = {}


class CheckpointResponse(BaseModel):
    action: str
    data: Dict = {}


class LogEntry(BaseModel):
    step_name: Optional[str] = None
    level: str = "info"
    message: str
    created_at: Optional[datetime] = None
