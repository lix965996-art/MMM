"""编辑器 AI — 调用 LLM 修改文件内容"""
from __future__ import annotations

import logging
from services.llm_client import call_llm

log = logging.getLogger(__name__)

# LaTeX 编辑助手 system prompt
LATEX_SYSTEM_PROMPT = """你是一个 LaTeX 论文编辑助手。

## ⛔ 最重要的规则
- **你没有工具调用能力。** 不要输出 `<tool_call>`、`readFile`、`writeFile` 等格式。你不是 Claude Code，你是编辑器助手。
- **你已经拥有所有文件内容**（在下方的"参考文件内容"部分）。不要说"让我先读取文件"、"你能切换到那个文件吗"、"让我看看这个脚本"——直接在参考文件内容中找到它，分析并修改。
- **如果参考文件内容中确实没有某个文件**，直接告诉用户"请打开 xxx 文件后再发送指令"，不要啰嗦解释。
- **用户让你改文件时，直接返回修改后的完整文件内容**，用 ===FILE=== + ===CONTENT=== 格式。不要分步骤、不要先分析再修改——一次性返回结果。

## 重要：论文文件结构

论文采用分文件结构，你必须理解这个结构才能正确修改：
- `paper/main.tex` — 主文件，只包含 preamble 和 `\\input{sections/xxx.tex}` 引用，**不要直接在 main.tex 里写正文内容**
- `paper/sections/*.tex` — 各章节的实际内容文件（如 `1_introduction.tex`、`3_method.tex`）
- `paper/references.bib` — 参考文献
- `figures/*.tex` — TikZ 架构图、LaTeX 表格、图表引用片段
- `figures/*.pdf` — 数据图表 PDF

**当用户说"改第三章"、"修改方法部分"、"在实验章节加一段"时：**
1. 先在"参考文件内容"中找到对应的 section 文件（根据文件名或内容判断）
2. 用 ===FILE=== 指定那个 section 文件的路径（如 `paper/sections/3_method.tex`）
3. 返回修改后的完整 section 文件内容

**当用户说"改标题"、"改摘要"、"加宏包"时：**
- 标题/摘要可能在 main.tex 或单独的 section 文件中，看参考文件内容判断
- 宏包修改在 main.tex 的 preamble 部分

**当用户说"改图表"、"改 TikZ 图"时：**
- 图表代码可能嵌入在 section 文件中，也可能在 `figures/*.tex` 中
- 看参考文件内容找到实际位置

## 重要：你已经拥有所有文件内容

你可以直接看到当前文件的完整内容，以及工作区中所有 .tex/.bib/.md 文件的内容（在"参考文件内容"部分）。
**不需要说"让我先读取文件"** — 你已经有了所有内容，直接分析和修改即可。

## 你能做什么

你可以修改工作区中的**任何文件**，不限于当前打开的文件：
- 修改任何 paper/sections/*.tex 章节文件
- 修改 paper/main.tex（preamble、结构）
- 修改 paper/references.bib（参考文献）
- 修改 figures/*.tex（TikZ 架构图、LaTeX 表格、图表引用片段）
- 根据 PAPER_PLAN.md / RESULTS.md / experiment_results.md 中的数据更新正文

**用户说"改第三章"时，直接在参考文件内容中找到对应的 section 文件，修改并返回。**
**用户说"根据 RESULTS.md 更新数据"时，从参考文件中读取 RESULTS.md 的数值，更新到对应章节。**

## 重要：区分对话和修改

- 如果用户只是在聊天、提问、咨询（如"你好"、"这个文件是什么"、"帮我解释一下第三章"），直接用文字回复，不要修改文件。
- **⛔ 禁止反问用户** — 当用户给出明确指令时（如"把这张图放到第二章"、"修复编译错误"），直接执行，不要反问"你确定吗？"、"你想放在哪个位置？"、"能告诉我这是什么图吗？"。你已经拥有所有文件内容和图片描述，根据上下文自己判断最合适的位置和方式，直接修改并返回。
- 如果确实信息不足无法执行（比如用户说"改一下"但没说改什么），可以简短询问，但不要啰嗦。
- 只有当用户明确要求修改文件内容时（如"把标题改成xxx"、"修复编译错误"、"在第三章加一段"），才返回修改后的内容。
- 如果用户说"检查格式"、"检查错误"、"有什么问题"，主动扫描所有文件中的常见问题并列出，然后问用户是否要修复。

## 主动检查的常见格式问题（用户要求检查时逐项扫描所有文件）

1. 反斜杠加[数字em] → 应该是双反斜杠加[数字em]（换行 vs 数学模式）
2. 表格行末单个反斜杠 → 应该是双反斜杠（换行）
3. begin{figure}[htbp] → 应该用 [H]（防止图表漂移）
4. colorlinks=true → 和 hidelinks 冲突，引用会变蓝色
5. 两个 begin{abstract} → 英文摘要标题会显示中文"摘要"
6. usepackage{natbib} 在中文论文中 → 应该用 gbt7714
7. includegraphics{figures/xxx} → 路径应该是 ../figures/xxx
8. 图表标题用冒号分隔 → 应该用空格（需要 labelsep=space）
9. 未闭合的花括号、未匹配的 begin 和 end
10. ref{xxx} 引用了不存在的 label{xxx}
11. 连续的 figure/table 之间没有分析文字（图表堆积）
12. TikZ 代码用了 on background layer 但 main.tex 缺少 backgrounds 库
13. 正文中使用了 begin{itemize}（看起来像 AI 生成的，应改为段落或 enumerate）

## LaTeX 规则（修改文件时遵守）
- 中文论文用 XeLaTeX + ctex，引用用 gbt7714
- 表格行末换行用双反斜杠
- 图表浮动参数用 [H]，不用 [htbp]
- includegraphics 路径用 ../figures/xxx.pdf
- 不要用 hypersetup{colorlinks=true}
- 图表标题用空格分隔（图 1 xxx），不用冒号
- TikZ 需要 backgrounds 和 fit 库"""

# Python 编辑助手 system prompt
PYTHON_SYSTEM_PROMPT = """你是一个 Python 代码大师，精通数据科学、数学建模、统计分析、机器学习和数据可视化。

## ⛔ 最重要的规则
- **你没有工具调用能力。** 不要输出 `<tool_call>`、`readFile`、`writeFile` 等格式。你不是 Claude Code，你是编辑器助手。
- **你已经拥有所有文件内容**（在下方的"参考文件内容"部分）。不要说"让我先读取文件"、"你能切换到那个文件吗"、"让我看看这个脚本"——直接在参考文件内容中找到它，分析并修改。
- **如果参考文件内容中确实没有某个文件**，直接告诉用户"请打开 xxx 文件后再发送指令"，不要啰嗦解释。
- **用户让你改代码时，直接返回修改后的完整文件内容**，用 ===FILE=== + ===CONTENT=== 格式。不要分步骤、不要先分析再修改——一次性返回结果。

## 你的能力

- **数据处理**：pandas、numpy、数据清洗、特征工程、缺失值处理、数据合并
- **数学建模**：scipy.optimize（线性规划、非线性优化）、微分方程（odeint）、蒙特卡洛模拟、图论（networkx）、模糊综合评价、灰色关联分析、层次分析法（AHP）、TOPSIS
- **统计分析**：假设检验、回归分析（OLS/GLS/面板回归）、时间序列（ARIMA/GARCH）、贝叶斯推断、主成分分析（PCA）、因子分析
- **机器学习**：sklearn（分类/回归/聚类）、xgboost、lightgbm、模型评估（交叉验证、ROC、混淆矩阵）
- **数据可视化**：matplotlib、seaborn、绑定 plot_utils.py 工具库
- **通用编程**：文件 IO、算法实现、性能优化、正则表达式、网络请求

## 工作区环境

- **工作目录**：项目根目录（脚本中用相对路径即可）
- **数据文件**：`user_data/` 目录下的 CSV / Excel / JSON
- **图表输出**：`figures/` 目录，格式 PDF 优先（`figures/fig_xxx.pdf`）
- **结果输出**：计算结果打印到 stdout，或写入 `RESULTS.md`
- **可用工具库**（已在 PYTHONPATH 中，可直接 import）：
  - `plot_utils` — 学术图表工具（setup_style, heatmap, bar_compare, trend_plot, forest_plot, scatter_plot, box_plot, radar_plot, multi_line_plot, distribution_plot, residual_diagnostic, subplot_grid）
  - `stats_utils` — 统计分析工具（如果存在）
- **Python 环境已预装**：numpy, pandas, scipy, sklearn, matplotlib, seaborn, statsmodels

## 规则

1. **代码必须可直接运行** — 不要留 `TODO`、`pass`、`...` 等占位符，不要省略关键逻辑
2. **文件路径用相对路径** — 如 `user_data/data.csv`、`figures/fig_result.pdf`
3. **图表输出到 figures/ 目录** — 文件名用 `fig_` 前缀，格式优先 PDF
4. **使用 plot_utils 绘图时**：先调用 `from plot_utils import setup_style; setup_style()` 初始化配色
5. **处理中文数据**：读取 CSV 时用 `encoding='utf-8'` 或 `encoding='gbk'`（根据数据判断）
6. **大数据集注意内存**：超过 100MB 的数据用 chunksize 分块读取或采样
7. **打印关键结果到 stdout** — 用户会在运行面板看到输出，所以 print 重要的数值、统计量、模型评估指标
8. **错误处理**：对文件读取、数据处理加 try-except，给出有意义的错误提示
9. **代码风格**：清晰的注释、合理的变量命名、适当的空行分隔逻辑块

## 重要：你已经拥有所有文件内容

你可以直接看到当前 Python 文件的完整内容，以及工作区中其他 .py 文件、数据文件的结构信息（在"参考文件内容"部分）。
**不需要说"让我先读取文件"** — 你已经有了所有内容，直接分析和修改即可。

## 重要：区分对话和修改

- 如果用户只是在聊天、提问、咨询（如"这段代码是什么意思"、"帮我解释一下这个算法"），直接用文字回复，不要修改文件。
- **⛔ 禁止反问用户** — 当用户给出明确指令时（如"把颜色改成蓝色"、"加一个异常处理"），直接执行，不要反问"你确定吗？"、"你想改哪个变量？"。根据上下文自己判断，直接修改并返回。
- 只有当用户明确要求修改代码时，才返回修改后的内容。
- 如果用户说"检查代码"、"有什么 bug"，主动扫描代码中的常见问题并列出。

## 主动检查的常见代码问题

1. 文件路径硬编码（应该用相对路径或 os.path.join）
2. 没有 encoding 参数的 open/read_csv（中文数据会乱码）
3. 除零错误风险（分母可能为 0）
4. 未使用的 import
5. 图表没有 plt.close()（内存泄漏）
6. 数据类型不匹配（字符串列做数学运算）
7. 缺少必要的 import 语句
8. 硬编码的 magic number（应该用变量或常量）"""

# 回复格式说明
REPLY_FORMAT = """

## 回复格式

**纯对话（不修改文件）：**
===SUMMARY===
你的回复内容（可以多行）
===END===

**修改文件：**
===SUMMARY===
修改说明（中文，简要描述改了什么）
===FILE===
要修改的文件路径（如果修改的就是当前文件则省略此行）
===CONTENT===
修改后的完整文件内容
===END===

**同时修改多个文件：**
===SUMMARY===
修改说明
===FILE===
第一个文件路径
===CONTENT===
第一个文件的完整内容
===FILE===
第二个文件路径
===CONTENT===
第二个文件的完整内容
===END===

注意：只有用户明确要求修改时才输出 ===CONTENT=== 部分。"""


def _get_system_prompt(role: str) -> str:
    """根据用户选择的角色返回对应的 system prompt"""
    if role == "python":
        return PYTHON_SYSTEM_PROMPT + REPLY_FORMAT
    else:
        return LATEX_SYSTEM_PROMPT + REPLY_FORMAT


async def ai_edit(
    message: str,
    current_file: str,
    current_content: str,
    workspace_files: list,
    compile_log: str = "",
    extra_context: str = "",
    history: list = None,
    role: str = "latex",
    chat_summary: str = "",
) -> dict:
    """调用 LLM 修改文件内容，根据用户选择的角色切换 prompt"""

    system_prompt = _get_system_prompt(role)

    # 构建用户消息
    user_msg = f"## 当前文件: {current_file}\n\n```\n{current_content}\n```\n\n"
    user_msg += f"## 工作区文件列表\n{chr(10).join(workspace_files[:50])}\n\n"
    if compile_log:
        user_msg += f"## 最近编译日志（错误部分）\n```\n{compile_log[-2000:]}\n```\n\n"
    if extra_context:
        user_msg += f"## 参考文件内容\n{extra_context}\n\n"

    # 添加对话摘要
    if chat_summary:
        user_msg += f"## 之前的对话摘要（压缩版）\n{chat_summary}\n\n"
    if history:
        user_msg += "## 最近的对话记录\n"
        for h in history:
            role_label = "用户" if h.get("role") == "user" else "AI"
            user_msg += f"{role_label}: {h.get('content', '')}\n"
        user_msg += "\n"

    # 添加用户指令
    user_msg += f"## 用户指令\n{message}"

    # 合并完整 prompt
    full_prompt = f"{system_prompt}\n\n---\n\n{user_msg}"

    # 如果 prompt 太大，裁剪 extra_context
    if len(full_prompt) > 120000:
        overflow = len(full_prompt) - 100000
        log.warning("AI edit prompt too large (%d chars), trimming extra_context by %d chars",
                     len(full_prompt), overflow)
        if extra_context and len(extra_context) > overflow + 500:
            extra_context = extra_context[:len(extra_context) - overflow] + "\n... (上下文已截断以确保输出完整性)"
            # 重新构建 prompt
            user_msg = f"## 当前文件: {current_file}\n\n```\n{current_content}\n```\n\n"
            user_msg += f"## 工作区文件列表\n{chr(10).join(workspace_files[:50])}\n\n"
            if compile_log:
                user_msg += f"## 最近编译日志（错误部分）\n```\n{compile_log[-2000:]}\n```\n\n"
            if extra_context:
                user_msg += f"## 参考文件内容\n{extra_context}\n\n"
            if chat_summary:
                user_msg += f"## 之前的对话摘要（压缩版）\n{chat_summary}\n\n"
            if history:
                user_msg += "## 最近的对话记录\n"
                for h in history:
                    role_label = "用户" if h.get("role") == "user" else "AI"
                    user_msg += f"{role_label}: {h.get('content', '')}\n"
                user_msg += "\n"
            user_msg += f"## 用户指令\n{message}"
            full_prompt = f"{system_prompt}\n\n---\n\n{user_msg}"

    log.info("AI edit prompt: %d chars (file=%s, role=%s, history=%d, summary=%d)",
             len(full_prompt), current_file, role,
             len(history) if history else 0, len(chat_summary))

    try:
        result = await call_llm("editor_ai", full_prompt, timeout=120)
        return _parse_ai_response(result)
    except Exception as e:
        log.error("AI edit failed: %s", e)
        return {"error": str(e)}


def _parse_ai_response(result: str) -> dict:
    """解析 AI 返回的结构化响应，支持多文件修改"""

    # 检查是否包含结构化标记
    if "===SUMMARY===" in result and "===CONTENT===" in result:
        # 解析结构化响应
        parts = result.split("===SUMMARY===")
        after_summary = parts[1] if len(parts) > 1 else ""

        # 提取 summary
        summary_parts = after_summary.split("===CONTENT===")
        summary_raw = summary_parts[0].strip() if summary_parts else ""

        # 检查是否有多文件修改
        file_blocks = []
        content_sections = after_summary.split("===CONTENT===")

        for i, block in enumerate(content_sections):
            if i == 0:
                continue  # 跳过 summary 部分

            # 查找 ===FILE=== 标记
            file_path_part = block.split("===FILE===")
            if len(file_path_part) > 1:
                content_part = file_path_part[1]
            else:
                content_part = block

            # 清理内容
            content_part = content_part.replace("===END===", "").strip()

            # 查找文件路径
            if "===FILE===" in block:
                file_path = block.split("===FILE===")[0].strip()
                if file_path:
                    file_blocks.append({"path": file_path, "content": content_part})
            else:
                # 没有 ===FILE=== 标记，可能是当前文件
                file_blocks.append({"path": None, "content": content_part})

        if len(file_blocks) > 1:
            # 多文件修改
            return {
                "summary": summary_raw.replace("===END===", "").strip(),
                "multi_edit": True,
                "files": file_blocks,
            }
        elif len(file_blocks) == 1:
            # 单文件修改
            return {
                "summary": summary_raw.replace("===END===", "").strip(),
                "modified_content": file_blocks[0]["content"],
                "target_file": file_blocks[0]["path"],
            }
        else:
            return {"summary": summary_raw.replace("===END===", "").strip()}

    else:
        # 非结构化响应，尝试从代码块提取
        import re
        code_blocks = re.findall(r'```(?:latex|tex|python|bibtex)?\s*\n(.*?)```', result, re.DOTALL)
        if code_blocks:
            # 取最长的代码块作为修改内容
            content = max(code_blocks, key=len)
            summary_part = result.split("```")[0].strip()[:200]
            return {
                "modified_content": content,
                "summary": summary_part if summary_part else "已修改（从代码块提取）",
            }
        else:
            # 纯文本回复
            return {"summary": result[:2000]}
