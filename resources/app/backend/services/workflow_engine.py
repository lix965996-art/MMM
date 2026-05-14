"""Workflow Engine — 工作流执行引擎

负责工作流的创建、执行、检查点管理和状态广播。
通过 Claude Code CLI 驱动各 skill 步骤的自动执行。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re as _re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

from config import SKILLS_DIR, WORKSPACES_DIR, TOOLS_DIR
from models.schemas import StepStatus, WorkflowStatus, TemplateType
from services.claude_runner import claude_runner
from services.state_store import get_db, create_workflow, update_workflow

log = logging.getLogger(__name__)


# ===========================================================================
# Data Classes
# ===========================================================================

@dataclass
class StepDef:
    """单个工作流步骤定义"""
    skill_name: str
    display_name: str
    has_checkpoint: bool = False
    checkpoint_type: Optional[str] = None
    primary_output: Optional[str] = None


@dataclass
class TemplateDef:
    """工作流模板定义"""
    name: str
    display_name: str
    description: str
    sub_steps: List[StepDef]
    pipeline_skill: Optional[str] = None


# ===========================================================================
# Template Step Helpers
# ===========================================================================

def _comp_zh_steps(first_skill: str = "comp-prob-analysis") -> List[StepDef]:
    """中文竞赛模板步骤列表。

    Args:
        first_skill: 第一步使用的 skill 名称，通常为 comp-prob-analysis
                     或 comp-stats-topic（统计建模竞赛）
    """
    return [
        StepDef(
            skill_name=first_skill,
            display_name="题目分析",
            primary_output="PROBLEM_ANALYSIS.md",
        ),
        StepDef(
            skill_name="comp-modeling",
            display_name="数学建模",
            has_checkpoint=True,
            checkpoint_type="review",
            primary_output="MODEL_REPORT.md",
        ),
        StepDef(
            skill_name="comp-code",
            display_name="代码实现",
            primary_output="code/",
        ),
        StepDef(
            skill_name="comp-paper-zh",
            display_name="论文撰写",
            has_checkpoint=True,
            checkpoint_type="review",
            primary_output="paper/main.tex",
        ),
        StepDef(
            skill_name="comp-compile-zh",
            display_name="论文编译",
            primary_output="paper/main.pdf",
        ),
    ]


def _comp_en_steps() -> List[StepDef]:
    """英文竞赛模板步骤列表。"""
    return [
        StepDef(
            skill_name="comp-prob-analysis",
            display_name="Problem Analysis",
            primary_output="PROBLEM_ANALYSIS.md",
        ),
        StepDef(
            skill_name="comp-modeling",
            display_name="Mathematical Modeling",
            has_checkpoint=True,
            checkpoint_type="review",
            primary_output="MODEL_REPORT.md",
        ),
        StepDef(
            skill_name="comp-code",
            display_name="Code Implementation",
            primary_output="code/",
        ),
        StepDef(
            skill_name="comp-paper-en",
            display_name="Paper Writing",
            has_checkpoint=True,
            checkpoint_type="review",
            primary_output="paper/main.tex",
        ),
        StepDef(
            skill_name="comp-compile-en",
            display_name="Paper Compilation",
            primary_output="paper/main.pdf",
        ),
    ]


# ===========================================================================
# Template Definitions
# ===========================================================================

TEMPLATES: Dict[str, TemplateDef] = {
    # -----------------------------------------------------------------------
    # Research templates
    # -----------------------------------------------------------------------
    "idea_discovery": TemplateDef(
        name="idea_discovery",
        display_name="Idea Discovery Pipeline",
        description="从研究方向出发，完成文献调研、创意生成、新颖性验证到方案精炼的全流程",
        sub_steps=[
            StepDef("research-lit", "文献综述", primary_output="LITERATURE_REVIEW.md"),
            StepDef("idea-creator", "创意生成", primary_output="IDEA_REPORT.md"),
            StepDef("novelty-check", "新颖性检查", primary_output="NOVELTY_REPORT.md"),
            StepDef("research-review", "研究评审", primary_output="REVIEW_REPORT.md"),
            StepDef("research-refine-pipeline", "方案精炼", primary_output="refine-logs/FINAL_PROPOSAL.md"),
        ],
        pipeline_skill="idea-discovery",
    ),

    "experiment_bridge": TemplateDef(
        name="experiment_bridge",
        display_name="Experiment Bridge",
        description="从实验方案设计到运行实验、分析结果、提炼结论的完整实验流程",
        sub_steps=[
            StepDef("experiment-plan", "实验规划", primary_output="EXPERIMENT_PLAN.md"),
            StepDef("run-experiment", "运行实验", primary_output="experiment_results/"),
            StepDef("analyze-results", "分析结果", primary_output="ANALYSIS_REPORT.md"),
            StepDef("result-to-claim", "结论提炼", primary_output="CLAIM_REPORT.md"),
        ],
        pipeline_skill="experiment-bridge",
    ),

    "auto_review": TemplateDef(
        name="auto_review",
        display_name="Auto Review Loop",
        description="自动审稿循环：多轮 AI 审稿并自动修改论文",
        sub_steps=[
            StepDef(
                "auto-review-loop", "自动审稿循环",
                has_checkpoint=True, checkpoint_type="review",
                primary_output="paper/main.tex",
            ),
        ],
        pipeline_skill="auto-review-loop",
    ),

    "paper_writing": TemplateDef(
        name="paper_writing",
        display_name="Paper Writing (English)",
        description="英文论文撰写全流程：规划、撰写、图表、编译、流程图、海报、幻灯片",
        sub_steps=[
            StepDef("paper-plan", "论文规划", primary_output="paper/PAPER_PLAN.md"),
            StepDef("paper-write", "论文撰写", has_checkpoint=True, checkpoint_type="review", primary_output="paper/main.tex"),
            StepDef("paper-figure", "论文图表", primary_output="paper/figures/"),
            StepDef("paper-compile", "论文编译", primary_output="paper/main.pdf"),
            StepDef("paper-figure-drawio", "流程图绘制", primary_output="paper/figures/"),
            StepDef("paper-poster", "海报制作", primary_output="poster/"),
            StepDef("paper-slides", "幻灯片制作", primary_output="slides/"),
        ],
        pipeline_skill="paper-writing",
    ),

    "paper_writing_zh": TemplateDef(
        name="paper_writing_zh",
        display_name="论文撰写（中文）",
        description="中文论文撰写全流程：规划、撰写、图表、编译、流程图、海报、幻灯片",
        sub_steps=[
            StepDef("paper-plan-zh", "论文规划", primary_output="paper/PAPER_PLAN.md"),
            StepDef("paper-write-zh", "论文撰写", has_checkpoint=True, checkpoint_type="review", primary_output="paper/main.tex"),
            StepDef("paper-figure", "论文图表", primary_output="paper/figures/"),
            StepDef("paper-compile-zh", "论文编译", primary_output="paper/main.pdf"),
            StepDef("paper-figure-drawio", "流程图绘制", primary_output="paper/figures/"),
            StepDef("paper-poster", "海报制作", primary_output="poster/"),
            StepDef("paper-slides", "幻灯片制作", primary_output="slides/"),
        ],
        pipeline_skill="paper-writing",
    ),

    "nature_writing": TemplateDef(
        name="nature_writing",
        display_name="Nature Paper Writing",
        description="Nature 风格论文撰写：规划、撰写、图表、编译",
        sub_steps=[
            StepDef("paper-plan", "论文规划", primary_output="paper/PAPER_PLAN.md"),
            StepDef("paper-write-nature", "Nature 论文撰写", has_checkpoint=True, checkpoint_type="review", primary_output="paper/main.tex"),
            StepDef("nature-figure", "Nature 图表", primary_output="paper/figures/"),
            StepDef("paper-compile", "论文编译", primary_output="paper/main.pdf"),
        ],
    ),

    "full_pipeline": TemplateDef(
        name="full_pipeline",
        display_name="Full Research Pipeline",
        description="完整科研管线：文献调研 → 创意生成 → 验证 → 实验 → 论文撰写",
        sub_steps=[
            StepDef("research-lit", "文献综述", primary_output="LITERATURE_REVIEW.md"),
            StepDef("idea-creator", "创意生成", primary_output="IDEA_REPORT.md"),
            StepDef("novelty-check", "新颖性检查", primary_output="NOVELTY_REPORT.md"),
            StepDef("experiment-plan", "实验规划", primary_output="EXPERIMENT_PLAN.md"),
            StepDef("run-experiment", "运行实验", primary_output="experiment_results/"),
            StepDef("analyze-results", "分析结果", primary_output="ANALYSIS_REPORT.md"),
            StepDef("paper-plan", "论文规划", primary_output="paper/PAPER_PLAN.md"),
            StepDef("paper-write", "论文撰写", has_checkpoint=True, checkpoint_type="review", primary_output="paper/main.tex"),
            StepDef("paper-figure", "论文图表", primary_output="paper/figures/"),
            StepDef("paper-compile", "论文编译", primary_output="paper/main.pdf"),
            StepDef("paper-figure-drawio", "流程图绘制", primary_output="paper/figures/"),
        ],
    ),

    # -----------------------------------------------------------------------
    # Chinese competition templates
    # -----------------------------------------------------------------------
    "comp_cumcm": TemplateDef(
        name="comp_cumcm",
        display_name="全国大学生数学建模竞赛",
        description="全国大学生数学建模竞赛（CUMCM）全流程",
        sub_steps=_comp_zh_steps("comp-prob-analysis"),
    ),

    "comp_huawei": TemplateDef(
        name="comp_huawei",
        display_name="华为杯",
        description="华为杯数学建模竞赛全流程",
        sub_steps=_comp_zh_steps("comp-prob-analysis"),
    ),

    "comp_mathorcup": TemplateDef(
        name="comp_mathorcup",
        display_name="MathorCup",
        description="MathorCup 数学建模竞赛全流程",
        sub_steps=_comp_zh_steps("comp-prob-analysis"),
    ),

    "comp_apmcm": TemplateDef(
        name="comp_apmcm",
        display_name="APMCM 亚太杯",
        description="亚太地区大学生数学建模竞赛（APMCM）全流程",
        sub_steps=_comp_zh_steps("comp-prob-analysis"),
    ),

    "comp_stats": TemplateDef(
        name="comp_stats",
        display_name="统计建模竞赛",
        description="全国大学生统计建模竞赛全流程",
        sub_steps=_comp_zh_steps("comp-stats-topic"),
    ),

    "comp_teddy": TemplateDef(
        name="comp_teddy",
        display_name="泰迪杯",
        description="泰迪杯数据挖掘竞赛全流程",
        sub_steps=_comp_zh_steps("comp-prob-analysis"),
    ),

    "comp_certcup": TemplateDef(
        name="comp_certcup",
        display_name="认证杯",
        description="认证杯数学建模竞赛全流程",
        sub_steps=_comp_zh_steps("comp-prob-analysis"),
    ),

    "comp_huazhong": TemplateDef(
        name="comp_huazhong",
        display_name="华中杯",
        description="华中杯数学建模竞赛全流程",
        sub_steps=_comp_zh_steps("comp-prob-analysis"),
    ),

    "comp_huadong": TemplateDef(
        name="comp_huadong",
        display_name="华东杯",
        description="华东杯数学建模竞赛全流程",
        sub_steps=_comp_zh_steps("comp-prob-analysis"),
    ),

    "comp_wuyi": TemplateDef(
        name="comp_wuyi",
        display_name="五一杯",
        description="五一杯数学建模竞赛全流程",
        sub_steps=_comp_zh_steps("comp-prob-analysis"),
    ),

    "comp_shuwei": TemplateDef(
        name="comp_shuwei",
        display_name="数维杯",
        description="数维杯数学建模竞赛全流程",
        sub_steps=_comp_zh_steps("comp-prob-analysis"),
    ),

    "comp_zhongqing": TemplateDef(
        name="comp_zhongqing",
        display_name="中青杯",
        description="中青杯数学建模竞赛全流程",
        sub_steps=_comp_zh_steps("comp-prob-analysis"),
    ),

    "comp_yangtze": TemplateDef(
        name="comp_yangtze",
        display_name="长江杯",
        description="长江杯数学建模竞赛全流程",
        sub_steps=_comp_zh_steps("comp-prob-analysis"),
    ),

    "comp_diangong": TemplateDef(
        name="comp_diangong",
        display_name="电工杯",
        description="电工杯数学建模竞赛全流程",
        sub_steps=_comp_zh_steps("comp-prob-analysis"),
    ),

    "comp_liaoning": TemplateDef(
        name="comp_liaoning",
        display_name="辽宁杯",
        description="辽宁省数学建模竞赛全流程",
        sub_steps=_comp_zh_steps("comp-prob-analysis"),
    ),

    "comp_shenzhen": TemplateDef(
        name="comp_shenzhen",
        display_name="深圳杯",
        description="深圳杯数学建模竞赛全流程",
        sub_steps=_comp_zh_steps("comp-prob-analysis"),
    ),

    "comp_huashu": TemplateDef(
        name="comp_huashu",
        display_name="华数杯",
        description="华数杯数学建模竞赛全流程",
        sub_steps=_comp_zh_steps("comp-prob-analysis"),
    ),

    "comp_tianfu": TemplateDef(
        name="comp_tianfu",
        display_name="天府杯",
        description="天府杯数学建模竞赛全流程",
        sub_steps=_comp_zh_steps("comp-prob-analysis"),
    ),

    # -----------------------------------------------------------------------
    # English competition templates
    # -----------------------------------------------------------------------
    "comp_mcm": TemplateDef(
        name="comp_mcm",
        display_name="MCM/ICM",
        description="MCM/ICM Mathematical Contest in Modeling",
        sub_steps=_comp_en_steps(),
    ),

    "comp_certcup_en": TemplateDef(
        name="comp_certcup_en",
        display_name="CERT Cup (English)",
        description="CERT Cup Mathematical Modeling Competition (English)",
        sub_steps=_comp_en_steps(),
    ),

    "comp_shuwei_en": TemplateDef(
        name="comp_shuwei_en",
        display_name="Shuwei Cup (English)",
        description="Shuwei Cup Mathematical Modeling Competition (English)",
        sub_steps=_comp_en_steps(),
    ),
}


# ===========================================================================
# Module-level State
# ===========================================================================

_broadcast: Optional[Callable] = None
_checkpoint_events: dict = {}       # workflow_id -> asyncio.Event
_checkpoint_responses: dict = {}    # workflow_id -> dict with action/data
_image_descriptions: dict = {}      # path -> description


# ===========================================================================
# Broadcast / Notification
# ===========================================================================

def set_broadcast(fn):
    """设置 WebSocket 广播回调函数。由 main.py 在启动时注入。"""
    global _broadcast
    _broadcast = fn


async def _notify(workflow_id: str, event: dict):
    """通过广播回调发送事件到前端。静默忽略发送失败。"""
    if _broadcast:
        try:
            await _broadcast(workflow_id, event)
        except Exception:
            pass


# ===========================================================================
# Checkpoint Management
# ===========================================================================

async def wait_checkpoint(workflow_id: str, timeout: int = 3600) -> dict:
    """等待人工检查点响应。

    在 run_workflow 中调用，阻塞当前协程直到用户通过 API 提交响应
    或超时。

    Returns:
        dict: {"action": str, "data": dict}
    """
    if workflow_id not in _checkpoint_events:
        _checkpoint_events[workflow_id] = asyncio.Event()

    event = _checkpoint_events[workflow_id]
    event.clear()

    try:
        await asyncio.wait_for(event.wait(), timeout=timeout)
    except asyncio.TimeoutError:
        log.warning("Checkpoint timeout for workflow %s after %ds", workflow_id, timeout)
        return {"action": "timeout", "data": {}}

    return _checkpoint_responses.pop(workflow_id, {"action": "timeout", "data": {}})


async def resolve_checkpoint(workflow_id: str, response):
    """解析用户提交的检查点响应，唤醒等待中的工作流。

    支持两种调用方式:
        resolve_checkpoint(wf_id, "approve", {"key": "value"})  # from checkpoints router
        resolve_checkpoint(wf_id, {"action": "approve", "data": {}})  # from workflows router

    Args:
        workflow_id: 工作流 ID
        response: 操作字符串或包含 action/data 的字典
        data: 当 response 为字符串时的附加数据
    """
    if isinstance(response, str):
        action = response
        data = {}
    elif isinstance(response, dict):
        action = response.get("action", "approve")
        data = response.get("data", {})
    else:
        action = getattr(response, "action", "approve")
        data = getattr(response, "data", {}) or {}

    _checkpoint_responses[workflow_id] = {"action": action, "data": data}

    event = _checkpoint_events.get(workflow_id)
    if event is not None:
        event.set()

    log.info("Checkpoint resolved for workflow %s: action=%s", workflow_id, action)


# ===========================================================================
# Workspace Utilities
# ===========================================================================

# 文件类型过滤：只扫描这些扩展名
_SCAN_EXTENSIONS = {".tex", ".md", ".py", ".bib", ".json", ".yaml", ".yml", ".txt", ".sh", ".r", ".jl", ".m"}


def _scan_workspace(workspace: Path) -> List[str]:
    """扫描工作区，返回相对路径的源文件列表。

    仅包含 .tex / .md / .py / .bib 等文本文件，
    排除隐藏目录和 __pycache__ 等。
    """
    if not workspace.exists() or not workspace.is_dir():
        return []

    files: List[str] = []
    try:
        for p in sorted(workspace.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(workspace)
            parts = rel.parts

            # 跳过隐藏目录
            if any(part.startswith(".") for part in parts):
                continue
            # 跳过缓存
            if "__pycache__" in parts or "node_modules" in parts:
                continue
            # 跳过二进制 / 临时
            if p.suffix.lower() not in _SCAN_EXTENSIONS:
                continue
            # 跳过过大的文件（> 500KB）
            try:
                if p.stat().st_size > 512000:
                    continue
            except OSError:
                continue

            files.append(rel.as_posix())
    except Exception as e:
        log.warning("Error scanning workspace %s: %s", workspace, e)

    return files


def _build_context_summary(workspace: Path, files: List[str], max_chars: int = 80000) -> str:
    """构建工作区上下文摘要。

    读取工作区内已有文件的内容，生成一个 markdown 格式的摘要，
    供后续 skill 步骤参考。摘要会被截断到 max_chars 以内。

    Args:
        workspace: 工作区根目录
        files: 相对路径文件列表（由 _scan_workspace 返回）
        max_chars: 摘要最大字符数

    Returns:
        str: 格式化的上下文摘要
    """
    if not files:
        return ""

    parts: List[str] = []
    total_chars = 0
    per_file_budget = max_chars // max(len(files), 1)

    for rel_path in files:
        abs_path = workspace / rel_path
        try:
            content = abs_path.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue

        # 计算此文件可用的字符预算
        remaining = max_chars - total_chars
        if remaining <= 200:
            break

        file_budget = min(per_file_budget, remaining - 200)

        # 根据文件类型添加语言标识
        suffix = abs_path.suffix.lower()
        lang_map = {
            ".tex": "latex", ".md": "markdown", ".py": "python",
            ".bib": "bibtex", ".json": "json", ".yaml": "yaml",
            ".yml": "yaml", ".sh": "bash", ".r": "r", ".jl": "julia",
            ".m": "matlab", ".txt": "",
        }
        lang = lang_map.get(suffix, "")

        # 截断过长的内容
        truncated = False
        if len(content) > file_budget:
            content = content[:file_budget]
            truncated = True

        # 尝试在合理的位置截断（行尾）
        if truncated:
            last_newline = content.rfind("\n")
            if last_newline > file_budget * 0.8:
                content = content[:last_newline]

        block = f"### `{rel_path}`\n```{lang}\n{content}\n```"
        if truncated:
            block += "\n\n*(内容已截断，请使用 Read 工具查看完整文件)*"

        parts.append(block)
        total_chars += len(block)

    if not parts:
        return ""

    header = "## 工作区已有文件\n\n以下文件已存在于工作区中（来自之前的步骤），请阅读并基于这些文件继续工作：\n\n"
    summary = header + "\n\n".join(parts)

    # 最终截断
    if len(summary) > max_chars:
        summary = summary[:max_chars] + "\n\n... (上下文已截断)"

    return summary


# ===========================================================================
# CLAUDE.md Generation
# ===========================================================================

def _generate_claude_md(workspace: Path, title: str, template: str, params: dict):
    """为工作区生成 CLAUDE.md 文件。

    CLAUDE.md 是 Claude Code CLI 读取的项目上下文文件，
    包含项目信息、模板指令、文件结构说明等。

    Args:
        workspace: 工作区目录
        title: 项目标题
        template: 模板名称
        params: 用户参数
    """
    tmpl_def = TEMPLATES.get(template)
    lines: List[str] = []

    # --- Header ---
    lines.append(f"# {title}")
    lines.append("")
    if tmpl_def:
        lines.append(f"**Workflow**: {tmpl_def.display_name}")
        lines.append(f"**Description**: {tmpl_def.description}")
    lines.append("")

    # --- User parameters ---
    if params:
        lines.append("## Project Parameters")
        lines.append("")
        for key, value in params.items():
            if isinstance(value, str):
                lines.append(f"- **{key}**: {value}")
            else:
                lines.append(f"- **{key}**: `{json.dumps(value, ensure_ascii=False)}`")
        lines.append("")

    # --- Template-specific instructions ---
    if template in ("idea_discovery",):
        lines.append("## Workflow Instructions")
        lines.append("")
        lines.append("This is an Idea Discovery pipeline. Follow these phases:")
        lines.append("1. **Literature Review** — Survey the field, find gaps, build bibliography")
        lines.append("2. **Idea Generation** — Brainstorm novel research directions")
        lines.append("3. **Novelty Check** — Verify ideas are truly novel via literature search")
        lines.append("4. **Research Review** — Get critical feedback on top ideas")
        lines.append("5. **Refinement** — Refine the best idea into a concrete proposal")
        lines.append("")
        lines.append("Each phase builds on the previous one's output.")
        lines.append("")

    elif template in ("experiment_bridge",):
        lines.append("## Workflow Instructions")
        lines.append("")
        lines.append("This is an Experiment Bridge pipeline:")
        lines.append("1. **Experiment Plan** — Design experiments to validate your claims")
        lines.append("2. **Run Experiment** — Execute experiments, collect data")
        lines.append("3. **Analyze Results** — Statistical analysis, visualization")
        lines.append("4. **Result to Claim** — Map results back to paper claims")
        lines.append("")

    elif template in ("paper_writing", "paper_writing_zh", "nature_writing"):
        is_zh = "zh" in template
        is_nature = "nature" in template
        lines.append("## Workflow Instructions")
        lines.append("")
        if is_zh:
            lines.append("这是中文论文撰写流程。请遵循以下步骤：")
            lines.append("1. **论文规划** — 确定论文结构、章节安排")
            lines.append("2. **论文撰写** — 撰写完整论文（LaTeX 格式）")
            lines.append("3. **论文图表** — 生成高质量学术图表")
            lines.append("4. **论文编译** — 编译 LaTeX，生成 PDF")
            lines.append("5. **流程图** — 绘制技术路线图（DrawIO/TikZ）")
            lines.append("6. **海报** — 制作学术海报")
            lines.append("7. **幻灯片** — 制作答辩幻灯片")
        elif is_nature:
            lines.append("This is a Nature-style paper writing workflow:")
            lines.append("1. **Paper Plan** — Structure for Nature/Science format")
            lines.append("2. **Nature Writing** — Concise, high-impact writing")
            lines.append("3. **Nature Figures** — Publication-quality figures")
            lines.append("4. **Compile** — LaTeX compilation")
        else:
            lines.append("This is a paper writing workflow:")
            lines.append("1. **Paper Plan** — Outline and structure")
            lines.append("2. **Paper Writing** — Full LaTeX manuscript")
            lines.append("3. **Figures** — Academic-quality figures")
            lines.append("4. **Compile** — LaTeX to PDF")
            lines.append("5. **Flowcharts** — Technical roadmap (DrawIO/TikZ)")
            lines.append("6. **Poster** — Conference poster")
            lines.append("7. **Slides** — Presentation slides")
        lines.append("")

    elif template.startswith("comp_"):
        is_zh = not template.endswith("_en")
        lines.append("## Competition Workflow Instructions")
        lines.append("")
        if is_zh:
            lines.append("这是数学建模竞赛全流程。请遵循以下步骤：")
            lines.append("1. **题目分析** — 仔细阅读题目，明确问题要求")
            lines.append("2. **数学建模** — 建立数学模型，推导求解")
            lines.append("3. **代码实现** — 编写求解代码，运行计算")
            lines.append("4. **论文撰写** — 撰写竞赛论文（中文 LaTeX）")
            lines.append("5. **论文编译** — 编译 LaTeX，生成提交 PDF")
            lines.append("")
            lines.append("### 竞赛论文要求")
            lines.append("- 使用 ctex 宏包支持中文")
            lines.append("- 使用 xelatex 编译")
            lines.append("- 论文结构：摘要 → 问题重述 → 模型假设 → 符号说明 → 模型建立 → 模型求解 → 灵敏度分析 → 模型评价 → 参考文献")
        else:
            lines.append("This is a math modeling competition workflow:")
            lines.append("1. **Problem Analysis** — Read problem carefully, clarify requirements")
            lines.append("2. **Mathematical Modeling** — Build mathematical models")
            lines.append("3. **Code Implementation** — Write solver code, run computations")
            lines.append("4. **Paper Writing** — Write competition paper (English LaTeX)")
            lines.append("5. **Paper Compilation** — Compile LaTeX to PDF")
        lines.append("")

    elif template == "full_pipeline":
        lines.append("## Full Research Pipeline")
        lines.append("")
        lines.append("This is a complete research pipeline from idea to paper:")
        lines.append("1. Literature survey and idea generation")
        lines.append("2. Novelty verification and review")
        lines.append("3. Experiment design and execution")
        lines.append("4. Result analysis and paper writing")
        lines.append("")

    # --- Workspace structure guidelines ---
    lines.append("## Workspace Structure")
    lines.append("")
    lines.append("Expected directory layout:")
    lines.append("```")
    lines.append("workspace/")
    if template.startswith("comp_"):
        lines.append("  PROBLEM_ANALYSIS.md   # Problem analysis")
        lines.append("  MODEL_REPORT.md       # Mathematical model")
        lines.append("  code/                 # Solver code")
        lines.append("  paper/")
        lines.append("    main.tex            # Competition paper")
        lines.append("    references.bib      # Bibliography")
        lines.append("    figures/            # Figures")
    else:
        lines.append("  LITERATURE_REVIEW.md  # Literature survey")
        lines.append("  IDEA_REPORT.md        # Research ideas")
        lines.append("  paper/")
        lines.append("    main.tex            # Paper manuscript")
        lines.append("    references.bib      # Bibliography")
        lines.append("    figures/            # Figures")
        lines.append("  code/                 # Experiment code")
        lines.append("  experiment_results/   # Experiment outputs")
    lines.append("```")
    lines.append("")

    # --- Quality guidelines ---
    lines.append("## Quality Guidelines")
    lines.append("")
    lines.append("- All LaTeX must compile without errors")
    lines.append("- All figures must be publication quality")
    lines.append("- Use real citations (via Scholar tool), never fabricate references")
    lines.append("- Code must be runnable and well-documented")
    lines.append("")

    # --- Write file ---
    md_content = "\n".join(lines)
    md_path = workspace / "CLAUDE.md"
    try:
        md_path.write_text(md_content, encoding="utf-8")
        log.info("Generated CLAUDE.md for workspace %s (%d chars)", workspace, len(md_content))
    except Exception as e:
        log.error("Failed to write CLAUDE.md to %s: %s", workspace, e)


def _compress_claude_md(workspace: Path):
    """压缩 CLAUDE.md 文件，防止超过 Claude CLI 的上下文限制。

    如果文件超过阈值，通过截断长段落和移除冗余内容来压缩。
    """
    md_path = workspace / "CLAUDE.md"
    if not md_path.exists():
        return

    try:
        content = md_path.read_text(encoding="utf-8")
    except Exception:
        return

    # 阈值：80KB
    MAX_SIZE = 80000
    if len(content) <= MAX_SIZE:
        return

    log.info("Compressing CLAUDE.md (%d chars) in %s", len(content), workspace)

    lines = content.split("\n")
    result: List[str] = []
    total = 0
    in_code_block = False
    code_block_chars = 0

    for line in lines:
        line_len = len(line) + 1  # +1 for newline

        # 跟踪代码块
        if line.strip().startswith("```"):
            in_code_block = not in_code_block
            if not in_code_block:
                code_block_chars = 0
            result.append(line)
            total += line_len
            continue

        # 在代码块内：限制单个代码块的长度
        if in_code_block:
            code_block_chars += line_len
            if code_block_chars > 3000:
                result.append("... (代码已截断)")
                # 跳过代码块剩余内容直到闭合
                while lines and not lines[0].strip().startswith("```"):
                    lines.pop(0)
                continue
            result.append(line)
            total += line_len
            continue

        # 非代码块：正常添加
        if total + line_len > MAX_SIZE:
            result.append("\n... (CLAUDE.md 已压缩，部分内容已省略)")
            break

        result.append(line)
        total += line_len

    compressed = "\n".join(result)
    try:
        md_path.write_text(compressed, encoding="utf-8")
        log.info("Compressed CLAUDE.md: %d -> %d chars", len(content), len(compressed))
    except Exception as e:
        log.error("Failed to write compressed CLAUDE.md: %s", e)


# ===========================================================================
# Content Extraction
# ===========================================================================

async def _extract_pdf_with_vision(workspace: Path, workflow_id: str) -> str:
    """使用视觉 LLM 提取工作区内 PDF 文件的内容。

    扫描工作区中的 PDF 文件，通过 Claude 的视觉能力
    逐页提取文本内容，返回汇总的文本。

    Args:
        workspace: 工作区目录
        workflow_id: 工作流 ID（用于日志和进程管理）

    Returns:
        str: 提取的文本内容
    """
    pdf_files = list(workspace.rglob("*.pdf"))
    if not pdf_files:
        return ""

    # 跳过过大的 PDF（> 50MB）
    valid_pdfs = []
    for pdf in pdf_files:
        try:
            size = pdf.stat().st_size
            if size > 50 * 1024 * 1024:
                log.warning("Skipping large PDF (%d MB): %s", size // (1024 * 1024), pdf.name)
                continue
            valid_pdfs.append(pdf)
        except OSError:
            continue

    if not valid_pdfs:
        return ""

    extracted_parts: List[str] = []

    for pdf_path in valid_pdfs[:3]:  # 最多处理 3 个 PDF
        rel_path = pdf_path.relative_to(workspace)
        log.info("Extracting PDF content: %s (workflow=%s)", rel_path, workflow_id)

        try:
            # 尝试使用 PyMuPDF 提取文本
            text = _extract_pdf_text_fallback(pdf_path)
            if text and len(text.strip()) > 100:
                extracted_parts.append(f"### PDF: `{rel_path}`\n\n{text[:20000]}")
                continue

            # 如果 fallback 效果不好，使用 LLM 视觉提取
            from services.llm_client import llm_client
            vision_text = await _vision_extract_pdf(pdf_path, workflow_id)
            if vision_text:
                extracted_parts.append(f"### PDF: `{rel_path}` (vision extracted)\n\n{vision_text[:20000]}")

        except Exception as e:
            log.warning("Failed to extract PDF %s: %s", rel_path, e)

    return "\n\n".join(extracted_parts)


def _extract_pdf_text_fallback(pdf_path: Path) -> str:
    """使用 PyMuPDF 或 pdfplumber 提取 PDF 文本（同步 fallback）。"""
    text_parts: List[str] = []

    # 尝试 PyMuPDF (fitz)
    try:
        import fitz  # type: ignore
        doc = fitz.open(str(pdf_path))
        for page_num in range(min(len(doc), 50)):  # 最多 50 页
            page = doc[page_num]
            text = page.get_text()
            if text.strip():
                text_parts.append(text)
        doc.close()
        if text_parts:
            return "\n\n".join(text_parts)
    except ImportError:
        pass
    except Exception:
        pass

    # 尝试 pdfplumber
    try:
        import pdfplumber  # type: ignore
        with pdfplumber.open(str(pdf_path)) as pdf:
            for page in pdf.pages[:50]:
                text = page.extract_text()
                if text:
                    text_parts.append(text)
        if text_parts:
            return "\n\n".join(text_parts)
    except ImportError:
        pass
    except Exception:
        pass

    return ""


async def _vision_extract_pdf(pdf_path: Path, workflow_id: str) -> str:
    """通过 Claude 视觉能力逐页提取 PDF 内容。"""
    try:
        import fitz  # type: ignore
        doc = fitz.open(str(pdf_path))
        pages_text: List[str] = []

        for page_num in range(min(len(doc), 20)):  # 最多 20 页
            page = doc[page_num]
            pix = page.get_pixmap(dpi=150)
            img_data = pix.tobytes("png")

            # 使用 LLM 客户端进行视觉提取
            import base64
            img_b64 = base64.b64encode(img_data).decode("utf-8")

            from services.llm_client import llm_client
            prompt = f"Extract all text content from this PDF page (page {page_num + 1}). Include equations, tables, and figure captions. Output only the extracted text."
            result = await llm_client.vision_completion(
                prompt=prompt,
                image_b64=img_b64,
                workflow_id=workflow_id,
            )
            if result:
                pages_text.append(f"--- Page {page_num + 1} ---\n{result}")

        doc.close()
        return "\n\n".join(pages_text)

    except ImportError:
        log.warning("PyMuPDF not available for vision PDF extraction")
        return ""
    except Exception as e:
        log.warning("Vision PDF extraction failed: %s", e)
        return ""


async def _describe_workspace_images(workspace: Path, content: str) -> str:
    """描述工作区中的图片文件。

    使用视觉 LLM 为工作区中的图片生成文字描述，
    存储在 _image_descriptions 中并返回汇总文本。

    Args:
        workspace: 工作区目录
        content: 当前上下文内容（用于提供描述背景）

    Returns:
        str: 图片描述汇总
    """
    image_extensions = {".png", ".jpg", ".jpeg", ".svg", ".gif", ".bmp", ".webp"}
    image_files: List[Path] = []

    for p in workspace.rglob("*"):
        if p.is_file() and p.suffix.lower() in image_extensions:
            # 跳过隐藏目录
            rel = p.relative_to(workspace)
            if any(part.startswith(".") for part in rel.parts):
                continue
            # 跳过过大的图片（> 10MB）
            try:
                if p.stat().st_size > 10 * 1024 * 1024:
                    continue
            except OSError:
                continue
            image_files.append(p)

    if not image_files:
        return ""

    descriptions: List[str] = []
    max_images = 10  # 最多描述 10 张图片

    for img_path in image_files[:max_images]:
        rel_path = img_path.relative_to(workspace)
        cache_key = str(rel_path)

        # 检查缓存
        if cache_key in _image_descriptions:
            descriptions.append(f"- `{rel_path}`: {_image_descriptions[cache_key]}")
            continue

        try:
            import base64
            img_data = img_path.read_bytes()
            img_b64 = base64.b64encode(img_data).decode("utf-8")

            from services.llm_client import llm_client
            prompt = (
                "Describe this image briefly (1-2 sentences). "
                "If it's a chart/figure, describe the type, axes, and key findings. "
                "If it's a diagram, describe the structure. "
                "Keep the description concise and factual."
            )
            desc = await llm_client.vision_completion(
                prompt=prompt,
                image_b64=img_b64,
            )
            if desc:
                desc = desc.strip().split("\n")[0][:200]  # 只取第一行，限 200 字符
                _image_descriptions[cache_key] = desc
                descriptions.append(f"- `{rel_path}`: {desc}")
            else:
                descriptions.append(f"- `{rel_path}`: (无法描述)")

        except Exception as e:
            log.debug("Failed to describe image %s: %s", rel_path, e)
            descriptions.append(f"- `{rel_path}`: (描述失败)")

    if not descriptions:
        return ""

    return "## 工作区图片描述\n\n" + "\n".join(descriptions)


# ===========================================================================
# Workflow Creation
# ===========================================================================

async def create_new_workflow(template: str, title: str, params: dict, enable_checkpoints: bool) -> str:
    """创建新工作流。

    生成工作流 ID，创建工作区目录，将工作流和步骤信息写入数据库。

    Args:
        template: 模板名称（对应 TemplateType 的值）
        title: 项目标题
        params: 用户参数
        enable_checkpoints: 是否启用人工检查点

    Returns:
        str: 新工作流 ID

    Raises:
        ValueError: 模板不存在
    """
    tmpl_def = TEMPLATES.get(template)
    if tmpl_def is None:
        raise ValueError(f"Unknown template: {template}")

    # 生成工作流 ID
    wf_id = uuid.uuid4().hex[:12]

    # 创建工作区目录
    workspace = WORKSPACES_DIR / wf_id
    workspace.mkdir(parents=True, exist_ok=True)

    # 准备工作流数据
    now = __import__("datetime").datetime.utcnow().isoformat()
    wf_data = {
        "id": wf_id,
        "template": template,
        "title": title,
        "params": params,
        "status": "pending",
        "enable_checkpoints": enable_checkpoints,
        "created_at": now,
        "updated_at": now,
    }

    # 写入数据库
    async for db in get_db():
        await create_workflow(db, wf_data)

        # 写入步骤
        for i, step_def in enumerate(tmpl_def.sub_steps):
            await db.execute(
                """INSERT INTO workflow_steps
                   (workflow_id, skill_name, display_name, step_order, status,
                    has_checkpoint, checkpoint_type, output_files)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    wf_id,
                    step_def.skill_name,
                    step_def.display_name,
                    i,
                    "pending",
                    1 if step_def.has_checkpoint else 0,
                    step_def.checkpoint_type,
                    json.dumps([]),
                ),
            )
        await db.commit()
        await db.close()

    log.info("Created workflow %s: template=%s title=%s steps=%d",
             wf_id, template, title, len(tmpl_def.sub_steps))

    return wf_id


# ===========================================================================
# Main Workflow Execution
# ===========================================================================

async def run_workflow(workflow_id: str):
    """执行工作流主循环。

    这是工作流引擎的核心函数。按模板定义的步骤顺序，
    依次调用 Claude Code CLI 执行每个 skill，处理检查点，
    管理状态和广播事件。

    Args:
        workflow_id: 工作流 ID
    """
    log.info("Starting workflow execution: %s", workflow_id)

    # -----------------------------------------------------------------------
    # 1. 从数据库获取工作流信息
    # -----------------------------------------------------------------------
    wf = None
    async for db in get_db():
        from services.state_store import get_workflow
        wf = await get_workflow(db, workflow_id)
        await db.close()

    if wf is None:
        log.error("Workflow %s not found", workflow_id)
        return

    template_name = wf.get("template", "")
    title = wf.get("title", "")
    params = wf.get("params", {})
    enable_checkpoints = wf.get("enable_checkpoints", False)
    steps = wf.get("steps", [])
    workspace_dir = wf.get("workspace_dir")

    # 获取模板定义
    tmpl_def = TEMPLATES.get(template_name)
    if tmpl_def is None:
        log.error("Unknown template %s for workflow %s", template_name, workflow_id)
        async for db in get_db():
            await update_workflow(db, workflow_id, status="failed")
            await db.close()
        await _notify(workflow_id, {"type": "workflow_error", "error": f"Unknown template: {template_name}"})
        return

    # -----------------------------------------------------------------------
    # 2. 验证并设置工作区
    # -----------------------------------------------------------------------
    if workspace_dir:
        workspace = Path(workspace_dir)
    else:
        workspace = WORKSPACES_DIR / workflow_id

    workspace.mkdir(parents=True, exist_ok=True)

    # 更新工作区路径到数据库
    async for db in get_db():
        await update_workflow(db, workflow_id, workspace_dir=str(workspace))
        await db.close()

    # -----------------------------------------------------------------------
    # 3. 更新状态为 running
    # -----------------------------------------------------------------------
    async for db in get_db():
        await update_workflow(db, workflow_id, status="running", updated_at=_now_iso())
        await db.close()

    await _notify(workflow_id, {"type": "workflow_start", "title": title, "template": template_name})

    # -----------------------------------------------------------------------
    # 4. 生成 CLAUDE.md
    # -----------------------------------------------------------------------
    claude_md_path = workspace / "CLAUDE.md"
    if not claude_md_path.exists():
        try:
            _generate_claude_md(workspace, title, template_name, params)
        except Exception as e:
            log.warning("Failed to generate CLAUDE.md: %s", e)

    # -----------------------------------------------------------------------
    # 5. 主步骤循环
    # -----------------------------------------------------------------------
    workflow_failed = False
    workflow_error_msg = ""

    for step_index, step_def in enumerate(tmpl_def.sub_steps):
        skill_name = step_def.skill_name
        display_name = step_def.display_name

        # 5.1 查找数据库中的步骤记录
        db_step = None
        for s in steps:
            if s.get("skill_name") == skill_name and s.get("step_order") == step_index:
                db_step = s
                break

        if db_step is None:
            # 通过 DB 直接查找
            async for db in get_db():
                cur = await db.execute(
                    "SELECT * FROM workflow_steps WHERE workflow_id=? AND skill_name=? AND step_order=?",
                    (workflow_id, skill_name, step_index),
                )
                row = await cur.fetchone()
                db_step = dict(row) if row else None
                await db.close()

        if db_step is None:
            log.warning("Step %s (order=%d) not found in DB for workflow %s", skill_name, step_index, workflow_id)
            continue

        # 5.2 跳过已完成的步骤
        step_status = db_step.get("status", "pending")
        if step_status == "completed":
            log.info("Skipping completed step: %s", skill_name)
            continue

        # 5.3 更新当前步骤
        async for db in get_db():
            await update_workflow(db, workflow_id, current_step=skill_name, updated_at=_now_iso())
            await db.close()

        # 5.4 广播步骤开始
        await _notify(workflow_id, {
            "type": "step_start",
            "step": skill_name,
            "display_name": display_name,
            "step_order": step_index,
            "total_steps": len(tmpl_def.sub_steps),
        })

        # 5.5 更新步骤状态为 running
        async for db in get_db():
            await db.execute(
                "UPDATE workflow_steps SET status='running', started_at=?, error_message=NULL "
                "WHERE workflow_id=? AND skill_name=? AND step_order=?",
                (_now_iso(), workflow_id, skill_name, step_index),
            )
            await db.commit()
            await db.close()

        # -------------------------------------------------------------------
        # 5.6 执行步骤
        # -------------------------------------------------------------------
        step_success = False
        step_output_files: List[str] = []
        step_error = ""

        try:
            # 5.6.1 扫描工作区文件
            existing_files = _scan_workspace(workspace)

            # 5.6.2 构建上下文摘要
            context_summary = ""
            if existing_files and step_index > 0:
                try:
                    context_summary = _build_context_summary(workspace, existing_files)
                except Exception as e:
                    log.warning("Failed to build context summary: %s", e)

            # 5.6.3 描述工作区图片（为后续步骤提供图片上下文）
            if step_index > 0 and context_summary:
                try:
                    img_desc = await _describe_workspace_images(workspace, context_summary)
                    if img_desc:
                        context_summary += "\n\n" + img_desc
                except Exception as e:
                    log.debug("Failed to describe images: %s", e)

            # 5.6.4 压缩 CLAUDE.md（如果太大）
            try:
                _compress_claude_md(workspace)
            except Exception as e:
                log.debug("Failed to compress CLAUDE.md: %s", e)

            # 5.6.5 构建 skill 参数
            skill_args = _build_skill_args(
                skill_name=skill_name,
                title=title,
                params=params,
                template_name=template_name,
                step_index=step_index,
                total_steps=len(tmpl_def.sub_steps),
                tmpl_def=tmpl_def,
            )

            # 5.6.6 设置输出回调
            async def _on_output(line: str, _sn=skill_name, _si=step_index):
                await _notify(workflow_id, {
                    "type": "step_output",
                    "step": _sn,
                    "step_order": _si,
                    "line": line,
                })

            # 5.6.7 设置额外参数
            extra_params = dict(params) if params else {}
            extra_params["workflow_id"] = workflow_id
            extra_params["step_order"] = step_index
            extra_params["workspace"] = str(workspace)

            # 5.6.8 调用 Claude Runner 执行 skill
            log.info("Running skill %s for workflow %s (step %d/%d)",
                     skill_name, workflow_id, step_index + 1, len(tmpl_def.sub_steps))

            result = await claude_runner.run_skill(
                skill_name=skill_name,
                arguments=skill_args,
                cwd=workspace,
                workflow_id=workflow_id,
                on_output=_on_output,
                extra_params=extra_params,
                workspace_files=existing_files if existing_files else None,
                context_summary=context_summary if context_summary else None,
            )

            # 5.6.9 处理执行结果
            if result and isinstance(result, dict):
                step_success = result.get("success", True)
                step_output_files = result.get("files_created", [])
                if not step_success:
                    step_error = result.get("error", "Skill execution failed")
            else:
                step_success = True

            # 5.6.10 扫描新增的文件
            post_files = _scan_workspace(workspace)
            new_files = [f for f in post_files if f not in existing_files]
            if new_files:
                step_output_files.extend(new_files)

            # 去重
            step_output_files = list(dict.fromkeys(step_output_files))

        except asyncio.CancelledError:
            log.info("Workflow %s cancelled during step %s", workflow_id, skill_name)
            async for db in get_db():
                await db.execute(
                    "UPDATE workflow_steps SET status='failed', error_message=? "
                    "WHERE workflow_id=? AND skill_name=? AND step_order=?",
                    ("Cancelled", workflow_id, skill_name, step_index),
                )
                await db.commit()
                await update_workflow(db, workflow_id, status="paused", updated_at=_now_iso())
                await db.close()
            await _notify(workflow_id, {
                "type": "step_error",
                "step": skill_name,
                "step_order": step_index,
                "error": "Cancelled",
            })
            return

        except Exception as e:
            step_success = False
            step_error = str(e)
            log.error("Step %s failed for workflow %s: %s", skill_name, workflow_id, e, exc_info=True)

        # -------------------------------------------------------------------
        # 5.7 处理检查点
        # -------------------------------------------------------------------
        if step_success and step_def.has_checkpoint and enable_checkpoints:
            await _notify(workflow_id, {
                "type": "checkpoint",
                "step": skill_name,
                "display_name": display_name,
                "step_order": step_index,
                "checkpoint_type": step_def.checkpoint_type or "review",
                "output_files": step_output_files,
            })

            # 更新步骤状态为 waiting_checkpoint
            async for db in get_db():
                await db.execute(
                    "UPDATE workflow_steps SET status='waiting_checkpoint' "
                    "WHERE workflow_id=? AND skill_name=? AND step_order=?",
                    (workflow_id, skill_name, step_index),
                )
                await db.commit()
                await db.close()

            # 等待用户响应
            checkpoint_result = await wait_checkpoint(workflow_id, timeout=7200)  # 2 小时超时
            cp_action = checkpoint_result.get("action", "approve")
            cp_data = checkpoint_result.get("data", {})

            log.info("Checkpoint for %s: action=%s", skill_name, cp_action)

            if cp_action == "reject":
                # 用户拒绝：停止工作流
                async for db in get_db():
                    await db.execute(
                        "UPDATE workflow_steps SET status='failed', error_message=? "
                        "WHERE workflow_id=? AND skill_name=? AND step_order=?",
                        ("Rejected by user", workflow_id, skill_name, step_index),
                    )
                    await db.commit()
                    await update_workflow(db, workflow_id, status="failed", updated_at=_now_iso())
                    await db.close()
                await _notify(workflow_id, {
                    "type": "workflow_error",
                    "error": f"Step {display_name} rejected by user",
                })
                return

            elif cp_action == "retry":
                # 用户要求重试当前步骤
                log.info("User requested retry for step %s", skill_name)
                async for db in get_db():
                    await db.execute(
                        "UPDATE workflow_steps SET status='pending', error_message=NULL "
                        "WHERE workflow_id=? AND skill_name=? AND step_order=?",
                        (workflow_id, skill_name, step_index),
                    )
                    await db.commit()
                    await db.close()
                # 重试：回退 step_index
                # 注意：通过递归或重新循环实现，这里简化为继续（不回退）
                # 实际实现中可能需要更复杂的重试逻辑
                step_success = False
                step_error = "Retry requested"

            elif cp_action == "timeout":
                # 超时：自动继续
                log.warning("Checkpoint timeout for step %s, auto-continuing", skill_name)

            # else: approve — 继续执行

        # -------------------------------------------------------------------
        # 5.8 更新步骤状态
        # -------------------------------------------------------------------
        if step_success:
            async for db in get_db():
                await db.execute(
                    "UPDATE workflow_steps SET status='completed', completed_at=?, output_files=? "
                    "WHERE workflow_id=? AND skill_name=? AND step_order=?",
                    (_now_iso(), json.dumps(step_output_files), workflow_id, skill_name, step_index),
                )
                await db.commit()
                await db.close()

            await _notify(workflow_id, {
                "type": "step_complete",
                "step": skill_name,
                "display_name": display_name,
                "step_order": step_index,
                "output_files": step_output_files,
            })

            # 写入日志
            async for db in get_db():
                await db.execute(
                    "INSERT INTO workflow_logs (workflow_id, step_name, level, message, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (workflow_id, skill_name, "info",
                     f"Step '{display_name}' completed successfully", _now_iso()),
                )
                await db.commit()
                await db.close()
        else:
            async for db in get_db():
                await db.execute(
                    "UPDATE workflow_steps SET status='failed', error_message=?, completed_at=? "
                    "WHERE workflow_id=? AND skill_name=? AND step_order=?",
                    (step_error[:2000] if step_error else "Unknown error",
                     _now_iso(), workflow_id, skill_name, step_index),
                )
                await db.commit()
                await db.close()

            await _notify(workflow_id, {
                "type": "step_error",
                "step": skill_name,
                "display_name": display_name,
                "step_order": step_index,
                "error": step_error[:500] if step_error else "Unknown error",
            })

            # 写入日志
            async for db in get_db():
                await db.execute(
                    "INSERT INTO workflow_logs (workflow_id, step_name, level, message, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (workflow_id, skill_name, "error",
                     f"Step '{display_name}' failed: {step_error[:500]}", _now_iso()),
                )
                await db.commit()
                await db.close()

            # 步骤失败：标记工作流失败并退出
            workflow_failed = True
            workflow_error_msg = step_error or f"Step '{display_name}' failed"
            break

    # -----------------------------------------------------------------------
    # 6. 更新工作流最终状态
    # -----------------------------------------------------------------------
    final_status = "failed" if workflow_failed else "completed"

    async for db in get_db():
        await update_workflow(
            db, workflow_id,
            status=final_status,
            current_step=None,
            updated_at=_now_iso(),
        )
        await db.close()

    if workflow_failed:
        log.error("Workflow %s failed: %s", workflow_id, workflow_error_msg)
        await _notify(workflow_id, {
            "type": "workflow_error",
            "error": workflow_error_msg[:500],
        })
    else:
        log.info("Workflow %s completed successfully", workflow_id)
        await _notify(workflow_id, {
            "type": "workflow_complete",
            "workflow_id": workflow_id,
        })

        # 写入完成日志
        async for db in get_db():
            await db.execute(
                "INSERT INTO workflow_logs (workflow_id, step_name, level, message, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (workflow_id, None, "info", "Workflow completed successfully", _now_iso()),
            )
            await db.commit()
            await db.close()

    # 清理 checkpoint 状态
    _checkpoint_events.pop(workflow_id, None)
    _checkpoint_responses.pop(workflow_id, None)

    log.info("Workflow %s finished with status: %s", workflow_id, final_status)


# ===========================================================================
# Single Step Execution
# ===========================================================================

async def run_single_step(workflow_id: str, skill_name: str):
    """执行工作流中的单个步骤。

    用于重新执行失败的步骤或手动触发某个步骤。
    与 run_workflow 中的单步逻辑类似，但只执行指定步骤。

    Args:
        workflow_id: 工作流 ID
        skill_name: 要执行的 skill 名称
    """
    log.info("Running single step %s for workflow %s", skill_name, workflow_id)

    # -----------------------------------------------------------------------
    # 1. 获取工作流和步骤信息
    # -----------------------------------------------------------------------
    wf = None
    async for db in get_db():
        from services.state_store import get_workflow
        wf = await get_workflow(db, workflow_id)
        await db.close()

    if wf is None:
        log.error("Workflow %s not found", workflow_id)
        return

    # 查找步骤
    step_data = None
    step_order = -1
    for i, s in enumerate(wf.get("steps", [])):
        if s.get("skill_name") == skill_name:
            step_data = s
            step_order = i
            break

    if step_data is None:
        log.error("Step %s not found in workflow %s", skill_name, workflow_id)
        return

    template_name = wf.get("template", "")
    title = wf.get("title", "")
    params = wf.get("params", {})
    workspace_dir = wf.get("workspace_dir")
    tmpl_def = TEMPLATES.get(template_name)

    # 获取步骤定义
    step_def = None
    if tmpl_def and 0 <= step_order < len(tmpl_def.sub_steps):
        step_def = tmpl_def.sub_steps[step_order]
    else:
        step_def = StepDef(
            skill_name=skill_name,
            display_name=step_data.get("display_name", skill_name),
        )

    # -----------------------------------------------------------------------
    # 2. 设置工作区
    # -----------------------------------------------------------------------
    workspace = Path(workspace_dir) if workspace_dir else (WORKSPACES_DIR / workflow_id)
    workspace.mkdir(parents=True, exist_ok=True)

    # -----------------------------------------------------------------------
    # 3. 更新状态
    # -----------------------------------------------------------------------
    async for db in get_db():
        await update_workflow(db, workflow_id, status="running", current_step=skill_name, updated_at=_now_iso())
        await db.execute(
            "UPDATE workflow_steps SET status='running', started_at=?, error_message=NULL "
            "WHERE workflow_id=? AND skill_name=?",
            (_now_iso(), workflow_id, skill_name),
        )
        await db.commit()
        await db.close()

    await _notify(workflow_id, {
        "type": "step_start",
        "step": skill_name,
        "display_name": step_def.display_name,
        "step_order": step_order,
        "total_steps": len(tmpl_def.sub_steps) if tmpl_def else 1,
    })

    # -----------------------------------------------------------------------
    # 4. 执行步骤
    # -----------------------------------------------------------------------
    step_success = False
    step_output_files: List[str] = []
    step_error = ""

    try:
        # 扫描现有文件
        existing_files = _scan_workspace(workspace)

        # 构建上下文
        context_summary = ""
        if existing_files:
            try:
                context_summary = _build_context_summary(workspace, existing_files)
            except Exception as e:
                log.warning("Failed to build context summary: %s", e)

        # 压缩 CLAUDE.md
        try:
            _compress_claude_md(workspace)
        except Exception:
            pass

        # 构建参数
        skill_args = _build_skill_args(
            skill_name=skill_name,
            title=title,
            params=params,
            template_name=template_name,
            step_index=step_order,
            total_steps=len(tmpl_def.sub_steps) if tmpl_def else 1,
            tmpl_def=tmpl_def,
        )

        # 输出回调
        async def _on_output(line: str):
            await _notify(workflow_id, {
                "type": "step_output",
                "step": skill_name,
                "step_order": step_order,
                "line": line,
            })

        # 额外参数
        extra_params = dict(params) if params else {}
        extra_params["workflow_id"] = workflow_id
        extra_params["step_order"] = step_order
        extra_params["workspace"] = str(workspace)
        extra_params["rerun"] = True

        # 执行
        log.info("Running single step %s for workflow %s", skill_name, workflow_id)

        result = await claude_runner.run_skill(
            skill_name=skill_name,
            arguments=skill_args,
            cwd=workspace,
            workflow_id=workflow_id,
            on_output=_on_output,
            extra_params=extra_params,
            workspace_files=existing_files if existing_files else None,
            context_summary=context_summary if context_summary else None,
        )

        # 处理结果
        if result and isinstance(result, dict):
            step_success = result.get("success", True)
            step_output_files = result.get("files_created", [])
            if not step_success:
                step_error = result.get("error", "Skill execution failed")
        else:
            step_success = True

        # 扫描新增文件
        post_files = _scan_workspace(workspace)
        new_files = [f for f in post_files if f not in existing_files]
        if new_files:
            step_output_files.extend(new_files)
        step_output_files = list(dict.fromkeys(step_output_files))

    except asyncio.CancelledError:
        log.info("Single step %s cancelled for workflow %s", skill_name, workflow_id)
        async for db in get_db():
            await db.execute(
                "UPDATE workflow_steps SET status='failed', error_message='Cancelled' "
                "WHERE workflow_id=? AND skill_name=?",
                (workflow_id, skill_name),
            )
            await db.commit()
            await update_workflow(db, workflow_id, status="paused", updated_at=_now_iso())
            await db.close()
        return

    except Exception as e:
        step_success = False
        step_error = str(e)
        log.error("Single step %s failed for workflow %s: %s", skill_name, workflow_id, e, exc_info=True)

    # -----------------------------------------------------------------------
    # 5. 更新状态
    # -----------------------------------------------------------------------
    if step_success:
        async for db in get_db():
            await db.execute(
                "UPDATE workflow_steps SET status='completed', completed_at=?, output_files=? "
                "WHERE workflow_id=? AND skill_name=?",
                (_now_iso(), json.dumps(step_output_files), workflow_id, skill_name),
            )
            await db.commit()
            await db.close()

        await _notify(workflow_id, {
            "type": "step_complete",
            "step": skill_name,
            "display_name": step_def.display_name,
            "step_order": step_order,
            "output_files": step_output_files,
        })

        # 检查是否所有步骤都完成了
        all_done = True
        async for db in get_db():
            cur = await db.execute(
                "SELECT status FROM workflow_steps WHERE workflow_id=? AND status != 'completed' AND status != 'skipped'",
                (workflow_id,),
            )
            remaining = await cur.fetchall()
            all_done = len(remaining) == 0
            await db.close()

        if all_done:
            async for db in get_db():
                await update_workflow(db, workflow_id, status="completed", current_step=None, updated_at=_now_iso())
                await db.execute(
                    "INSERT INTO workflow_logs (workflow_id, step_name, level, message, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (workflow_id, None, "info", "All steps completed", _now_iso()),
                )
                await db.commit()
                await db.close()
            await _notify(workflow_id, {"type": "workflow_complete", "workflow_id": workflow_id})
        else:
            # 恢复为 pending 状态等待后续操作
            async for db in get_db():
                await update_workflow(db, workflow_id, status="pending", current_step=None, updated_at=_now_iso())
                await db.close()
    else:
        async for db in get_db():
            await db.execute(
                "UPDATE workflow_steps SET status='failed', error_message=?, completed_at=? "
                "WHERE workflow_id=? AND skill_name=?",
                (step_error[:2000] if step_error else "Unknown error", _now_iso(), workflow_id, skill_name),
            )
            await db.commit()
            await update_workflow(db, workflow_id, status="failed", updated_at=_now_iso())
            await db.close()

        await _notify(workflow_id, {
            "type": "step_error",
            "step": skill_name,
            "display_name": step_def.display_name,
            "step_order": step_order,
            "error": step_error[:500] if step_error else "Unknown error",
        })

        async for db in get_db():
            await db.execute(
                "INSERT INTO workflow_logs (workflow_id, step_name, level, message, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (workflow_id, skill_name, "error",
                 f"Step failed (rerun): {step_error[:500]}", _now_iso()),
            )
            await db.commit()
            await db.close()

    log.info("Single step %s finished for workflow %s: success=%s", skill_name, workflow_id, step_success)


# ===========================================================================
# Internal Helpers
# ===========================================================================

def _build_skill_args(
    skill_name: str,
    title: str,
    params: dict,
    template_name: str,
    step_index: int,
    total_steps: int,
    tmpl_def: Optional[TemplateDef] = None,
) -> str:
    """构建传递给 skill 的参数字符串。

    根据 skill 类型和上下文，组装合适的参数格式。

    Args:
        skill_name: skill 名称
        title: 项目标题
        params: 用户参数
        template_name: 模板名称
        step_index: 当前步骤索引
        total_steps: 总步骤数
        tmpl_def: 模板定义（可选）

    Returns:
        str: 参数字符串，将替换 SKILL.md 中的 $ARGUMENTS
    """
    parts: List[str] = []

    # 基本参数：项目标题
    if title:
        parts.append(f"Topic: {title}")

    # 从 params 中提取关键信息
    research_direction = params.get("research_direction") or params.get("direction") or params.get("topic", "")
    if research_direction and research_direction != title:
        parts.append(f"Research direction: {research_direction}")

    competition = params.get("competition") or params.get("contest", "")
    if competition:
        parts.append(f"Competition: {competition}")

    problem = params.get("problem") or params.get("question", "")
    if problem:
        parts.append(f"Problem: {problem}")

    language = params.get("language", "")
    if language:
        parts.append(f"Language: {language}")

    # 步骤上下文
    if tmpl_def:
        step_names = [s.skill_name for s in tmpl_def.sub_steps]
        if step_index > 0:
            prev_steps = step_names[:step_index]
            parts.append(f"Previous steps: {', '.join(prev_steps)}")
        if step_index < total_steps - 1:
            next_steps = step_names[step_index + 1:]
            parts.append(f"Next steps: {', '.join(next_steps[:3])}")

    # 其他参数
    for key, value in params.items():
        if key in ("research_direction", "direction", "topic", "competition",
                    "contest", "problem", "question", "language"):
            continue  # 已经处理过
        if isinstance(value, str) and value:
            parts.append(f"{key}: {value}")

    return "\n".join(parts) if parts else title


def _now_iso() -> str:
    """返回当前 UTC 时间的 ISO 格式字符串。"""
    from datetime import datetime
    return datetime.utcnow().isoformat()
