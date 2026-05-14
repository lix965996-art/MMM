# DrawIO 绘图规范

Claude 生成 DrawIO 技术路线图/流程图/架构图时参考此文件。

## 工具链

- `draw.io.exe`（已打包在 `runtime/draw.io/`，PATH 已注入）
- 导出：`draw.io.exe --export --format pdf --crop --output figures/xxx.pdf figures/xxx.drawio`
- ⛔ 必须加 `--crop` 裁剪白边

## ⛔ 零容忍规则（CLI headless 导出踩坑总结）

1. **禁止 `shadow=1`**：CLI 导出时 shadow 导致节点不渲染
2. **禁止 XML 注释 `<!-- -->`**：浪费 token，可能导致解析错误
3. **禁止特殊形状**：`shape=callout` 等在 CLI 导出不稳定，全部用标准 `rounded=1` 圆角矩形。例外：`shape=mxgraph.arrows2.arrow` 可用于过渡箭头（已验证 CLI 导出正常）
4. **换行用 HTML**：`html=1` 模式下用 `&lt;br&gt;` 换行，所有节点必须有 `html=1`。⛔ 包括 edge 上的标签文字节点（如判断分支的"是/否"标签）——如果标签的 value 里包含 `&lt;font&gt;` 等 HTML 标签但 style 里没有 `html=1`，导出后会显示原始 HTML 代码而不是渲染后的文字
5. **ID 全局唯一**，不能重复
6. **XML 转义**：`<>&"` → `&lt;&gt;&amp;&quot;`
7. **每个 edge 必须有子元素**：`<mxGeometry relative="1" as="geometry"/>` 不能自闭合
8. **中文直接写 UTF-8**
9. **页面背景透明**：`mxGraphModel` 加 `background=none`，并设 `page="0"` 去掉页面边框，避免导出 PDF 有灰色背景
10. **架构图/变量关系图用 TikZ 而非 DrawIO**：CLI 导出不支持 ELK 自动路由，`orthogonalEdgeStyle` 的连线会穿过中间节点。需要精确连线路由、数学公式、几何图形的图继续用 TikZ
11. **图内不写标题**：标题由 LaTeX `\caption{}` 统一管理，DrawIO 图内不要放标题文字节点（避免标题重复、字体不一致）

## DrawIO vs TikZ vs GPT Image 完整分工表

所有 20 种非数据图的推荐工具一览。规划阶段直接查此表。

| # | 图类型 | DrawIO | TikZ | GPT Image | 选择理由 |
|---|--------|--------|------|-----------|---------|
| 1 | 技术路线图 | ✅ 首选 | | | 分阶段分组框+粗箭头，连线简单 |
| 2 | 论文结构图 | ✅ 首选 | | | 章节层次+箭头，类似技术路线图 |
| 3 | 子问题求解流程图 | ✅ 首选 | | | 纵向步骤+判断分支，连线只走上下 |
| 4 | 算法流程图（带公式） | | ✅ 首选 | | 需要 LaTeX 公式渲染（如 $\Delta f < \epsilon$） |
| 5 | 算法流程图（无公式） | ✅ 可用 | ✅ 可用 | | 无公式时 DrawIO 更快；有判断分支多时 TikZ 更精确 |
| 6 | 数据处理 Pipeline | ✅ 首选 | | | 横向多阶段卡片，连线简单 |
| 7 | 模型架构图（神经网络/集成学习） | | ✅ 首选 | | 需要跨层精确连线，DrawIO CLI 连线会穿过节点 |
| 8 | 概念框架图（简单分层） | ✅ 首选 | | | 嵌套色块+层间大箭头，无跨层连线 |
| 9 | 概念框架图（复杂连线） | | ✅ 首选 | | 有跨层箭头+标注系数，需要精确路由 |
| 10 | 变量关系/因果路径图 | | ✅ 首选 | | 需要精确控制箭头路径+标注系数/显著性 |
| 11 | 指标体系层次图 | ✅ 首选 | | | 目标层→准则层→指标层的树形结构，连线只走纵向 |
| 12 | 模型选择决策树 | ✅ 首选 | | | 树形分支结构，连线简单 |
| 13 | 场景示意图（物理/工程） | | | ✅ 首选 | 需要写实渲染（无人机/传感器/交通等），代码画不出来 |
| 14 | 几何示意图 | | ✅ 首选 | | 需要精确坐标、虚线、角度标注、数学变量 |
| 15 | 网络拓扑图（≤15节点） | ✅ 可用 | ✅ 可用 | | 节点少时 DrawIO 够用；需要精确布局时用 TikZ |
| 16 | 网络拓扑图（>15节点） | | ✅ 首选 | | 节点多时需要算法布局（spring/kamada_kawai），或用 matplotlib networkx |
| 17 | 网络路径图（标注最优路线） | | ✅ 首选 | | 需要在图上精确标注路径+权重，DrawIO 手动排太麻烦 |
| 18 | 甘特图/调度方案图 | ✅ 可用 | | | 调度类赛题的结果展示；竞赛工作安排不需要画图。简单甘特图用 DrawIO，复杂调度用 matplotlib |
| 19 | 灵敏度分析示意图（定性） | ✅ 可用 | ✅ 可用 | | 简单箭头标注用 DrawIO；带公式用 TikZ |
| 20 | 方法对比矩阵图 | ✅ 首选 | | | 表格/矩阵形式，DrawIO 画格子方便 |

**速查规则：**
- 需要 LaTeX 公式 → TikZ
- 需要跨区精确连线（箭头不能穿过节点） → TikZ
- 需要写实场景渲染 → GPT Image
- 其余（分层/分组/树形/流程/卡片） → DrawIO

## ⛔ 通用设计规范（所有 DrawIO 图必须遵守）

以下规范适用于所有类型的 DrawIO 图（技术路线图/流程图/框架图/指标体系图等）。

### 容器与层次

- **用 swimlane 容器表示阶段/分组**：每个逻辑阶段用 `swimlane` 容器包裹，有标题栏+淡色背景。子节点用 `parent="容器id"` + 相对坐标
- **不同阶段用不同配色**：容器背景色交替使用淡蓝/淡黄/淡绿/淡紫/淡红，形成视觉层次
- **容器标题栏**：`startSize=22`，字号 11px，加粗，写明"第N阶段：阶段名称"

### 节点设计

- **节点内容要丰富**：主标题（加粗 9-10px）+ 灰色副标题（8px，`color:#666`），用 `<br>` 换行。不要只写一个词
- **关键/核心节点突出**：用加粗边框（`strokeWidth=2.5`）+ 浅色填充（如 `fillColor=#e1d5e7`）+ ★ 前缀标记
- **结论/结果节点**：用特殊填充色（绿色 `#d5e8d4` 表示通过，红色 `#f8cecc` 表示稳健）+ ✓ 标记
- **负面/异常节点**：用红色边框（`strokeColor=#b85450`）标注，如"虹吸效应""普通面板回归"
- **普通节点**：白底 + 阶段主色边框（`fillColor=#FFFFFF;strokeColor=阶段色`）

### 连线规范

- **用 source/target 属性连线**：`edge="1" source="n1" target="n2"`，不要用手动坐标点。DrawIO 会自动计算连接位置
- **同容器内连线**：`parent="容器id"`，连线颜色与容器主色一致
- **跨容器过渡箭头**：`parent="1"`，用粗灰色（`strokeWidth=4;strokeColor=#C0C0C0;endArrow=block;endFill=1;endSize=8`）
- **决策分支**：是/否标签用对应颜色（绿色=是，红色=否），标签紧贴箭头

### ⛔ 连线路由规则（7 条，防止连线穿过节点）

1. **禁止多条边共享同一路径**：如果两条边连接同一对节点，必须从不同位置出入。用 `exitY=0.3` 和 `exitY=0.7` 区分，不要都走 0.5
2. **双向连接用对侧**：A→B 从 A 的右侧出（`exitX=1`），进 B 的左侧（`entryX=0`）；B→A 反过来
3. **必须显式指定 exitX/exitY/entryX/entryY**：每条边的 style 里都要写这 4 个属性，不要让 DrawIO 自动猜
4. **连线必须绕开中间节点**：画边之前先看源和目标之间有没有其他节点挡着，有的话用 waypoints 绕行，留 20-30px 间距
5. **先规划布局再画线**：把节点按流向分层/分列排好，留出连线通道（150-200px 间距），再画边
6. **复杂路由用多个 waypoints**：一个拐点不够就用 2-3 个，形成 L 形或 U 形路径，每个方向变化都需要一个 waypoint
7. **连接点选自然方向**：上下流向从底部出（`exitY=1`）顶部进（`entryY=0`）；左右流向从右侧出（`exitX=1`）左侧进（`entryX=0`）。不要用角落连接点（如 `exitX=1,exitY=1`）

**画完后自检**：有没有边穿过非源/目标的节点？有没有两条边重叠？有没有用了角落连接点？

### 整体布局

- **画布宽度 920-950px**：内容区足够宽，节点不挤
- **容器间距 15-17px**：过渡箭头占据这个间距
- **节点宽度 130-220px**：根据文字长度调整，中文节点 ≥ 字数×14+40px
- **节点高度 28-48px**：单行 28px，双行（主标题+副标题）40-48px
- **同行节点等距分布**：计算容器宽度，均匀分配
- **⛔ 节点必须居中分布**：如果一行只有 3 个节点但容器宽度能放 4 个，节点要居中排列，不要左对齐留大片空白。计算方法：`左边距 = (容器宽度 - 节点总宽度 - 节点间距总和) / 2`。最后一行（结论/输出）尤其容易出现左对齐问题，必须检查

### 配色方案（swimlane 容器）——柔和科研风格

⛔ 颜色要低饱和度、柔和淡雅，像 Nature/Science 论文里的配图风格。不要用高饱和度的鲜艳色。

| 阶段序号 | 容器填充 | 容器边框 | 标签填充 | 节点边框 | 适合内容 |
|---------|---------|---------|---------|---------|---------|
| 1 | `#F0F4FA`（雾蓝） | `#C8D6E8` | `#5B7FA5` | `#7B9FC0` | 背景/问题/输入 |
| 2 | `#F5F0E8`（暖米） | `#DDD4C0` | `#9A8A6A` | `#B0A080` | 数据/指标/构建 |
| 3 | `#EDF5ED`（薄荷） | `#C0D8C0` | `#5A8A5A` | `#7AAA7A` | 分析/检验/探索 |
| 4 | `#F0ECF5`（淡藤） | `#C8BCD8` | `#7A6A9A` | `#9A8AB0` | 核心模型/建模 |
| 5 | `#F5EDED`（浅玫） | `#D8C0C0` | `#9A6A6A` | `#B08080` | 稳健性/检验 |
| 6 | `#EDF0F5`（银灰蓝） | `#C8D0D8` | `#6A7A8A` | `#8A9AA8` | 结论/建议 |

节点配色原则：
- 普通节点：白底（`#FFFFFF`）+ 阶段色边框，边框宽度 1.5px
- 核心/高亮节点：极淡填充（阶段色加白 50%）+ 阶段色边框 2.5px
- 结论/通过节点：极淡绿填充（`#E8F0E8`）+ 绿边框
- 负面/失败节点：极淡红填充（`#F5E8E8`）+ 红边框
- 连线颜色：与阶段色一致但稍深，宽度 1.5px
- 过渡箭头：中灰（`#B8B8B8`），宽度 4px

⛔ 节点数量控制：每个阶段/容器内最多 2 行节点，每行最多 4 个。总节点数不超过 30 个。宁可精简也不要塞太多——杂乱比简洁更差。

### swimlane 容器样式模板

```xml
<mxCell id="S1" value="&lt;b&gt;第一阶段：阶段名称&lt;/b&gt;"
  style="swimlane;startSize=22;fillColor=#EBF3FB;strokeColor=#B8D4F0;strokeWidth=1.5;rounded=1;html=1;fontSize=11;fontStyle=1;swimlaneLine=0;arcSize=4;"
  vertex="1" parent="1">
  <mxGeometry x="30" y="10" width="920" height="80" as="geometry"/>
</mxCell>
```

### 节点样式模板

```xml
<!-- 普通节点（白底+阶段色边框+双行文字） -->
<mxCell id="n1" value="&lt;b&gt;主标题&lt;/b&gt;&lt;br&gt;&lt;font style=&quot;font-size:8px;color:#666;&quot;&gt;灰色副标题说明&lt;/font&gt;"
  style="rounded=1;whiteSpace=wrap;html=1;fillColor=#FFFFFF;strokeColor=#6c8ebf;strokeWidth=1.5;fontSize=9;fontStyle=1;"
  vertex="1" parent="S1">
  <mxGeometry x="15" y="28" width="175" height="42" as="geometry"/>
</mxCell>

<!-- 核心节点（加粗边框+浅色填充+★标记） -->
<mxCell id="n_core" value="&lt;b&gt;★ 核心模型名称&lt;/b&gt;&lt;br&gt;&lt;font style=&quot;font-size:8px;color:#666;&quot;&gt;关键参数说明&lt;/font&gt;"
  style="rounded=1;whiteSpace=wrap;html=1;fillColor=#e1d5e7;strokeColor=#9673a6;strokeWidth=2.5;fontSize=9;fontStyle=1;"
  vertex="1" parent="S4">
  <mxGeometry x="225" y="28" width="200" height="48" as="geometry"/>
</mxCell>

<!-- 结论节点（绿色填充+✓标记） -->
<mxCell id="n_ok" value="&lt;b&gt;✓ 结论成立&lt;/b&gt;"
  style="rounded=1;whiteSpace=wrap;html=1;fillColor=#d5e8d4;strokeColor=#82b366;strokeWidth=2;fontSize=9;fontStyle=1;"
  vertex="1" parent="S3">
  <mxGeometry x="660" y="28" width="155" height="48" as="geometry"/>
</mxCell>
```

### 连线样式模板

```xml
<!-- 同容器内连线（用 source/target） -->
<mxCell id="e1" edge="1" source="n1" target="n2" parent="S1"
  style="rounded=1;html=1;strokeWidth=1.5;strokeColor=#6c8ebf;endArrow=classic;endFill=1;">
  <mxGeometry relative="1" as="geometry"/>
</mxCell>

<!-- 跨容器过渡箭头（粗灰色） -->
<mxCell id="arr12" edge="1" parent="1"
  style="rounded=1;html=1;strokeWidth=4;strokeColor=#C0C0C0;endArrow=block;endFill=1;endSize=8;">
  <mxGeometry relative="1" as="geometry">
    <mxPoint x="490" y="88" as="sourcePoint"/>
    <mxPoint x="490" y="105" as="targetPoint"/>
  </mxGeometry>
</mxCell>
```

## 布局模板参考（不强制，可自由发挥）

以下模板是参考起点，鼓励根据具体论文内容自由发挥布局和视觉设计。可以直接用模板、混合模板元素、或完全自创布局，只要遵守上面的零容忍规则和通用设计规范即可。同一用户的不同论文，技术路线图风格应有变化。

**⛔ 模板选择规则：模板 A 和模板 B 都适用于所有论文类型（竞赛/统计建模/学术）。生成技术路线图时随机选一个，确保同一用户的不同论文风格有变化。**

选择方法：
```bash
# 随机选模板
TEMPLATE=$(python3 -c "import random; print(random.choice(['A', 'B']))")
echo "本次使用模板: $TEMPLATE"
# A → cat _utils/example_roadmap.drawio
# B → cat _utils/example_roadmap_stats.drawio
```

### 模板 A：经典三栏学术布局

国赛一等奖论文最常见的技术路线图风格。信息密度高、层次分明、配色丰富但不杂乱。

```
  ┌──────────┐  ┌──────────────────────────────────────┐  ┌──────────┐
  │ 研究框架  │  │              研究内容                  │  │ 研究方法  │
  └──────────┘  └──────────────────────────────────────┘  └──────────┘
  ┌────┐  ┌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌┐  ┌──────────┐
  │ 提 │  ╎ ┌─研究背景──┐  ┌─问题拆解与假设──────────┐ ╎  │ 文献计量  │
  │ 出 │  ╎ │ 节点  节点 │  │ 问题一 问题二 问题三    │ ╎  │ CiteSpace │
  │ 问 │  ╎ └──────────┘  │ 假设1  假设2  假设3     │ ╎  │          │
  │ 题 │  ╎               └──────────────────────────┘ ╎  │ 数据探索  │
  └────┘  └╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌┘  └──────────┘
                          ▽ 小灰色箭头
  ┌────┐  ┌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌┐  ┌──────────┐
  │ 分 │  ╎ ┌─数据预处理──────┐ ┌─指标体系构建────┐   ╎  │ 熵权法    │
  │ 析 │  ╎ │ 融合  清洗  特征 │ │ 覆盖率 经济性   │   ╎  │ TOPSIS   │
  │ 问 │  ╎ │ 网格化     工程 │ │ 利用率 公平性   │   ╎  │          │
  │ 题 │  ╎ └────────────────┘ └────────────────┘   ╎  └──────────┘
  └────┘  └╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌┘
                          ▽ 小灰色箭头
  ┌────┐  ┌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌┐  ┌──────────┐
  │ 解 │  ╎      ┌─核心模型求解（居中）──────────┐     ╎  │ NSGA-II  │
  │ 决 │  ╎      │ LSTM → ★NSGA-II → 排队论 → 调度│     ╎  │ PyTorch  │
  │ 问 │  ╎      └──────────────────────────────┘     ╎  ├──────────┤
  │ 题 │  ╎      ┌─稳健性与灵敏度（居中）────────┐     ╎  │ Gurobi   │
  │    │  ╎      │ 灵敏度  交叉验证  对比  消融  │     ╎  │ 蒙特卡洛  │
  │    │  ╎      └──────────────────────────────┘     ╎  └──────────┘
  └────┘  └╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌┘
                          ▽ 小灰色箭头
  ┌────┐  ┌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌┐  ┌──────────┐
  │ 研 │  ╎  最优方案  运营策略  政策建议  模型推广   ╎  │ 可视化    │
  │ 究 │  ╎                                          ╎  │ LaTeX    │
  │ 结 │  └╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌┘  └──────────┘
  └────┘  ┌──────────────────────────────────────────┐
          │  原始数据 → 清洗 → 指标 → 求解 → 方案输出 │  ← 底部汇总条
          └──────────────────────────────────────────┘
```

特征：
- 顶部三个粉色渐变标题栏（研究框架/研究内容/研究方法）
- 左栏竖排阶段标签（每阶段不同渐变色：青绿/橙色/蓝色/玫红）
- 中栏虚线框容器（内含子分组框，子框内密集排列小节点）
- 右栏研究方法/工具（绿色渐变卡片）
- 阶段间小灰色实心箭头（`shape=mxgraph.arrows2.arrow`，36×16px）
- 底部信息汇总条（浅蓝色渐变）
- 核心节点用蓝色渐变+粗边框（`strokeWidth=2.5`）高亮
- 所有节点双行：加粗主标题 + 灰色副标题
- 子框内节点居中分布，不要左对齐留大片空白

#### 模板 A 关键参数

| 元素 | x | y | width | height | 说明 |
|------|---|---|-------|--------|------|
| 顶部标题栏 | 20/140/840 | 10 | 100/680/130 | 32 | 粉色渐变 `#C4788E→#A85A72` |
| 左栏标签 | 30 | 按阶段 | 55 | 按阶段高度 | 各阶段不同渐变色，白字竖排 |
| 中栏虚线框 | 140 | 按阶段 | 680 | 按内容 | 淡色填充+虚线边框 `dashed=1;dashPattern=8 4` |
| 中栏子分组框 | 155+ | 框内 | 按内容 | 按内容 | 浅色填充+实线边框，标题在顶部 |
| 右栏方法 | 845 | 按阶段 | 120 | 按内容 | 绿色渐变 `#D4EDDA→#C0E0C8` |
| 阶段间箭头 | 居中 | 阶段间 | 36 | 16 | `shape=mxgraph.arrows2.arrow` 灰色渐变 |
| 底部汇总条 | 140 | 最后阶段下方 | 680 | 30 | 浅蓝渐变 `#E8F5F8→#D8EDF2` |

#### 模板 A 阶段配色

| 阶段 | 左栏标签填充 | 中栏虚线框填充 | 中栏虚线框边框 | 子框填充 | 子框边框 |
|------|------------|--------------|--------------|---------|---------|
| 提出问题 | `#3B8686→#2A6A6A` | `#F7FBFC` | `#AACFCF` | `#E8F4F4` | `#7BBCBC` |
| 分析问题 | `#E8963E→#C87A2A` | `#FFF9F0` | `#E8D5B0` | `#FFF5E6` | `#E8B860` |
| 解决问题 | `#5B7FA5→#3D5A80` | `#F0F4FA` | `#B8D4F0` | `#E0ECF8` | `#6c8ebf` |
| 研究结论 | `#8B4A5E→#6A3040` | `#FDF0F4` | `#E0B8C8` | — | — |

#### 模板 A 节点样式

```xml
<!-- 普通节点（白底+阶段色边框+双行） -->
<mxCell id="n1" value="&lt;b&gt;主标题&lt;/b&gt;&lt;br&gt;&lt;font style=&quot;font-size:8px;color:#666;&quot;&gt;灰色副标题&lt;/font&gt;"
  style="rounded=1;whiteSpace=wrap;html=1;fillColor=#FFFFFF;strokeColor=#7BBCBC;strokeWidth=1.2;fontSize=9;fontStyle=1;arcSize=8;"
  vertex="1" parent="1">
  <mxGeometry x="165" y="92" width="180" height="36" as="geometry"/>
</mxCell>

<!-- 核心高亮节点（蓝色渐变+粗边框+★标记） -->
<mxCell id="n_core" value="&lt;b&gt;★ NSGA-II&lt;/b&gt;&lt;br&gt;&lt;font style=&quot;font-size:8px;color:#3D5A80;&quot;&gt;多目标选址优化&lt;/font&gt;"
  style="rounded=1;whiteSpace=wrap;html=1;fillColor=#DAE8FC;strokeColor=#3D5A80;strokeWidth=2.5;fontSize=9;fontStyle=1;arcSize=8;"
  vertex="1" parent="1">
  <mxGeometry x="365" y="450" width="120" height="42" as="geometry"/>
</mxCell>

<!-- 子分组框（浅色填充+标题在顶部） -->
<mxCell id="g1" value="&lt;font style=&quot;font-size:10px;&quot;&gt;&lt;b&gt;子框标题&lt;/b&gt;&lt;/font&gt;"
  style="rounded=1;whiteSpace=wrap;html=1;fillColor=#E8F4F4;strokeColor=#7BBCBC;strokeWidth=1.2;fontSize=10;fontStyle=1;verticalAlign=top;spacingTop=2;arcSize=8;"
  vertex="1" parent="1">
  <mxGeometry x="155" y="65" width="200" height="130" as="geometry"/>
</mxCell>

<!-- 过渡箭头（小灰色渐变实心箭头） -->
<mxCell id="arr" value=""
  style="shape=mxgraph.arrows2.arrow;dy=0.67;dx=16;notch=0;whiteSpace=wrap;html=1;fillColor=#CCCCCC;gradientColor=#AAAAAA;strokeColor=none;rotation=90;"
  vertex="1" parent="1">
  <mxGeometry x="462" y="203" width="36" height="16" as="geometry"/>
</mxCell>

<!-- 右栏方法卡片（绿色渐变） -->
<mxCell id="R1" value="&lt;b&gt;方法名&lt;/b&gt;&lt;br&gt;&lt;font style=&quot;font-size:8px;color:#555;&quot;&gt;工具说明&lt;/font&gt;"
  style="rounded=1;whiteSpace=wrap;html=1;fillColor=#D4EDDA;gradientColor=#C0E0C8;strokeColor=#82b366;strokeWidth=1.2;fontSize=9;fontStyle=1;arcSize=8;"
  vertex="1" parent="1">
  <mxGeometry x="845" y="65" width="120" height="130" as="geometry"/>
</mxCell>
```

⛔ 自由发挥原则：以上布局和配色是参考基准，鼓励根据具体论文内容调整阶段数量、子框数量、节点内容、配色方案。核心要保持的是三栏结构（左标签+中内容+右方法）和信息密度。

⛔ **完整 XML 示例**：`_utils/example_roadmap.drawio` 是一个可直接导出的完整技术路线图示例。生成前先 `cat _utils/example_roadmap.drawio` 参考其 XML 结构和样式，然后替换为实际论文内容。鼓励在此基础上自由发挥配色、布局细节、子框数量，但必须保持三栏结构和信息密度。

### 模板 B：粉色表头+六边形阶段节点风格

三栏结构的另一种视觉表达。粉色圆角表头 + 绿色六边形阶段节点 + 蓝色内容模块 + 虚线框分组。适合所有论文类型，尤其当研究有明确的多阶段递进结构时效果好。

**布局结构**：
- 顶部：三个粉色表头（研究阶段 | 研究内容 | 研究方法），粗箭头向下引导
- 左列：绿色六边形阶段节点（提出问题 → 分析问题 → 建模预测 → 政策建议），粗灰色箭头纵向连接
- 中列：虚线框包裹每阶段的内容模块（蓝色=分析步骤，黄色=关键发现/输出，紫色=降维/特殊方法，灰色=数据预处理）
- 右列：绿色方法节点（列出该阶段使用的具体方法）
- 横向连接：阶段→内容（空心箭头），内容→方法（虚线箭头）

**配色方案**：
- 表头：`#F5D5E0`（粉色）+ `#C292A1` 边框
- 阶段节点：`#B4D4D0`（薄荷绿）+ `#8BAEA9` 边框，六边形
- 分析步骤：`#DAE8FC`（浅蓝）+ `#6C8EBF` 边框
- 关键发现/输出：`#FFF2CC`（浅黄）+ `#D6B656` 边框
- 降维/特殊方法：`#E1D5E7`（浅紫）+ `#9673A6` 边框
- 数据预处理：`#F5F5F5`（浅灰）+ `#666666` 边框
- 结论汇总：`#D5E8D4`（浅绿）+ `#82B366` 边框

**适用场景**：所有论文类型（数模竞赛、统计建模、经管实证、社科定量、学术论文）。当研究有 3-5 个明确阶段且每阶段有多个分析步骤时特别适合。

⛔ **完整 XML 示例**：`_utils/example_roadmap_stats.drawio`。生成前先 `cat _utils/example_roadmap_stats.drawio` 参考其 XML 结构，然后替换为实际论文内容。

## 实践检查清单


生成每张 .drawio 后必须逐条自检：

- [ ] **字号检查**：最小字号 ≥ 10px，普通节点 ≥ 11px，标题 ≥ 12px
- [ ] **重叠检查**：相邻节点边界框不交叉，间距 ≥ 8px
- [ ] **对齐检查**：同行节点 y 坐标一致，同列节点 x 坐标一致
- [ ] **连线遮挡检查**：无连线穿过节点或文字
- [ ] **文字溢出检查**：节点完全包含文字，中文节点 width ≥ 字数×14+30px，英文节点 width ≥ 字符数×8+30px。⛔ 如果节点内有换行（`<br>`），height 需要额外加 16px/行
- [ ] **样式一致性**：同类节点 fillColor/strokeColor/fontSize 统一
- [ ] **容器检查**：子节点 parent 指向正确的容器 id，坐标是相对坐标
- [ ] **edge 检查**：每个 edge 有 `<mxGeometry relative="1" as="geometry"/>`
- [ ] **无 shadow**：确认没有 `shadow=1`
- [ ] **无 XML 注释**：确认没有 `<!-- -->`
- [ ] **html=1 检查**：所有 mxCell（包括 edge 标签节点）的 style 里都有 `html=1`。如果 value 包含 `&lt;font&gt;`/`&lt;b&gt;`/`&lt;br&gt;` 但没有 `html=1`，导出后会显示原始 HTML 代码
- [ ] **紧凑度**：阶段间过渡箭头间距 ≤ 15px，整图不要拉得太长
- [ ] **填充度**：子分组框/节点必须填满层宽度，不留大片空白。两个分组框之间间距 15px
- [ ] **居中检查**：每行节点数少于容器能容纳的最大数量时，节点必须居中分布，不要左对齐。特别检查最后一行（结论/输出阶段）
- [ ] **尺寸控制**：DrawIO 图不需要限制高度，LaTeX 插入时用 `keepaspectratio` + `height` 双约束自动处理。专注于内容完整、节点不遮挡即可

## 技术路线图 vs 求解流程图（⛔ 必须区分）

| | 技术路线图 | 求解流程图 |
|---|---|---|
| 视角 | 全局——整篇论文从问题到结论 | 局部——单个子问题从输入到输出 |
| 内容 | 多个阶段，每阶段多个节点，展示整体求解思路 | 一个问题的具体步骤、判断分支、数据流向 |
| 放置 | 问题重述章节末尾 | 各子问题章节开头 |
| 数量 | 整篇论文 1 张 | 每个子问题 1 张 |

**布局不限制**——Claude 可以根据具体赛题内容自由发挥布局和视觉设计（纵向/横向/混合/分区/嵌套都可以），只要遵守：
1. 零容忍规则（无 shadow、无 XML 注释、无特殊形状等）
2. 通用设计规范（swimlane 容器、source/target 连线、双行节点、阶段配色）
3. 连线路由规则（不穿过节点、显式指定 exitX/exitY）
4. 图内不写标题（由 LaTeX caption 管理）

⛔ 唯一的硬限制：技术路线图和求解流程图不能长得一样——技术路线图要体现"全局多阶段"的视觉层次，求解流程图要体现"单问题步骤链"的逻辑流向。

### ⛔ 求解流程图最低要求（不能只画一条直线）

求解流程图必须体现问题求解的逻辑复杂性，不能只是一串节点从上到下排列。最低要求：

1. **至少 1 个判断分支**（菱形节点 + 是/否标签）——如"数据是否满足正态性？"、"模型精度是否达标？"、"约束是否满足？"
2. **至少 1 处并行/分叉**——如数据预处理和特征工程同时进行，或两种方法对比后选优
3. **右侧工具/方法注释栏**——标注每个步骤使用的具体工具（Python库、算法名称等）
4. **节点双行**——主标题（加粗）+ 灰色副标题（具体方法/参数说明）
5. **循环反馈**（如果有）——参数不满足→调整→重新求解的回路箭头
6. **颜色区分步骤类型**——输入（蓝色）、处理（绿色）、判断（黄色）、检验（紫色）、输出（红色）

参考示例布局：主流程纵向排列，遇到判断分支时左右分叉（是→继续主流程，否→右侧替代方案或调整参数后回路），颜色按步骤类型区分（输入蓝/处理绿/判断黄/检验紫/输出红）

**⛔ 求解流程图不需要右侧工具/方法注释栏**（技术路线图才需要）。求解流程图应该简洁，只展示求解步骤和逻辑分支，不要在右侧放 pandas/matplotlib 等工具标签。

⛔ **完整 XML 示例**：`_utils/example_flow.drawio` 是一个可直接导出的完整求解流程图示例（有分叉、判断、循环反馈、右侧工具栏）。生成前先 `cat _utils/example_flow.drawio` 参考其 XML 结构，然后替换为实际问题内容。

## 技术路线图生成流程

### Step 1: 读取规划文档确定内容

```bash
cat PROBLEM_ANALYSIS.md 2>/dev/null || cat TOPIC_PLAN.md 2>/dev/null || cat PAPER_PLAN.md 2>/dev/null
```

### Step 2: 确定阶段结构

典型科研论文技术路线图 3-5 个阶段：
- 提出问题（背景/假设/数据）
- 分析问题（指标构建/探索性分析/模型选择）
- 解决问题（核心模型/效应分解/稳健性检验）
- 研究成果（结论/政策建议）

### Step 3: 生成 .drawio XML

按三栏布局生成，用 swimlane 容器 + 相对坐标。

### Step 4: 导出 PDF

```bash
draw.io.exe --export --format pdf --crop --output figures/fig_roadmap.pdf figures/fig_roadmap.drawio
```

### Step 5: 验证 PDF 非空

```bash
ls -la figures/fig_roadmap.pdf
```

如果导出失败，检查：shadow=1？XML 注释？特殊形状？ID 重复？标签未闭合？
