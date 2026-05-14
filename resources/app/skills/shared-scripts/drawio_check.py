#!/usr/bin/env python3
"""drawio_check.py — DrawIO 技术路线图/求解流程图结构自检
用法: python3 _utils/drawio_check.py figures/fig_roadmap.drawio roadmap
      python3 _utils/drawio_check.py figures/fig_flow_q1.drawio flow
"""
import re, sys

def check_roadmap(content, filename):
    """检查技术路线图是否符合模板 A 三栏布局"""
    issues = []
    
    # 1. 必须有顶部标题栏（研究框架/研究内容/研究方法）
    has_header = bool(re.search(r'研究框架|研究内容|研究方法', content))
    if not has_header:
        issues.append("CRITICAL: 缺少顶部三栏标题（研究框架/研究内容/研究方法）— 不符合模板 A")
    
    # 2. 必须有左栏阶段标签（竖排文字如"提出问题"/"分析问题"等）
    stage_labels = re.findall(r'提.*?出.*?问.*?题|分.*?析.*?问.*?题|解.*?决.*?问.*?题|研.*?究.*?结.*?论|数.*?据.*?处.*?理|模.*?型.*?构.*?建|稳.*?健.*?检.*?验|结.*?论.*?建.*?议', content)
    if len(stage_labels) < 2:
        issues.append("CRITICAL: 左栏阶段标签不足（至少需要 2 个竖排阶段标签如'提出问题''解决问题'）")
    
    # 3. 必须有右栏研究方法
    has_right_col = bool(re.search(r'文献计量|熵权法|TOPSIS|NSGA|PyTorch|Gurobi|蒙特卡洛|可视化|Matplotlib|LaTeX|CiteSpace|Pandas|随机森林|XGBoost', content))
    if not has_right_col:
        issues.append("WARNING: 可能缺少右栏研究方法卡片（应有具体工具/方法名称）")
    
    # 4. 节点必须有双行（主标题+副标题）
    nodes_with_br = len(re.findall(r'&lt;br&gt;|<br>', content))
    total_nodes = len(re.findall(r'vertex="1"', content))
    if total_nodes > 5 and nodes_with_br < total_nodes * 0.3:
        issues.append("WARNING: 大部分节点只有单行文字，应有双行（主标题+灰色副标题）")
    
    # 5. 必须有虚线框容器
    has_dashed = bool(re.search(r'dashed=1|dashPattern', content))
    if not has_dashed:
        issues.append("WARNING: 没有虚线框容器 — 模板 A 中栏应使用虚线框分组")
    
    # 6. 必须有渐变色
    has_gradient = bool(re.search(r'gradientColor', content))
    if not has_gradient:
        issues.append("WARNING: 没有渐变色填充 — 建议使用 gradientColor 增加层次感")
    
    # 7. 不能有图内标题
    has_title_node = bool(re.search(r'技术路线图|整体求解思路|研究技术路线', content))
    if has_title_node:
        issues.append("CRITICAL: 图内有标题文字 — 违反零容忍规则第 11 条（标题由 LaTeX caption 管理）")
    
    # 8. 检查是否只是简单的 swimlane 横排（没有三栏结构）
    swimlanes = re.findall(r'swimlane', content)
    # 如果有 swimlane 但没有左栏标签和右栏方法，说明是错误的布局
    if len(swimlanes) >= 2 and not has_header and not has_right_col:
        issues.append("CRITICAL: 技术路线图使用了简单 swimlane 横排布局，缺少三栏结构 — 必须参考 example_roadmap.drawio")
    
    # 9. 居中检测 — 检查容器内子节点是否居中分布
    # 找所有 vertex 节点的 x 坐标和宽度，按 parent 分组
    containers = {}  # parent_id -> [(x, width)]
    for m in re.finditer(r'<mxCell[^>]*id="([^"]*)"[^>]*parent="([^"]*)"[^>]*vertex="1"[^>]*>.*?<mxGeometry[^>]*x="(\d+\.?\d*)"[^>]*width="(\d+\.?\d*)"', content, re.DOTALL):
        cell_id, parent_id, x, w = m.group(1), m.group(2), float(m.group(3)), float(m.group(4))
        if parent_id not in ("0", "1"):  # 只检查容器内的子节点
            if parent_id not in containers:
                containers[parent_id] = []
            containers[parent_id].append((x, w))
    
    off_center_count = 0
    for parent_id, children in containers.items():
        if len(children) < 2:
            continue
        # 计算子节点的左边界和右边界
        lefts = [x for x, w in children]
        rights = [x + w for x, w in children]
        min_left = min(lefts)
        max_right = max(rights)
        content_center = (min_left + max_right) / 2
        # 找容器宽度
        container_match = re.search(r'<mxCell[^>]*id="' + re.escape(parent_id) + r'"[^>]*>.*?<mxGeometry[^>]*width="(\d+\.?\d*)"', content, re.DOTALL)
        if container_match:
            container_width = float(container_match.group(1))
            container_center = container_width / 2
            offset = abs(content_center - container_center)
            if offset > 40:  # 偏移超过 40px 视为未居中
                off_center_count += 1
    
    if off_center_count > 0:
        issues.append("CRITICAL: %d 个容器内的子节点未居中（偏移 >40px）— 必须调整子节点 x 坐标使其在容器内居中分布" % off_center_count)
    
    return issues

def check_flow(content, filename):
    """检查求解流程图是否满足最低要求"""
    issues = []
    
    # 1. 必须有判断分支（菱形节点）
    has_diamond = bool(re.search(r'rhombus|shape=diamond', content))
    if not has_diamond:
        issues.append("CRITICAL: 没有判断分支（菱形节点）— 求解流程图必须至少有 1 个判断分支")
    
    # 2. 必须有是/否标签
    has_yes_no = bool(re.search(r'[是否]|Yes|No|yes|no', content))
    if has_diamond and not has_yes_no:
        issues.append("WARNING: 有判断分支但缺少是/否标签")
    
    # 3. 节点必须有双行（主标题+副标题）
    nodes_with_br = len(re.findall(r'&lt;br&gt;|<br>', content))
    total_nodes = len(re.findall(r'vertex="1"', content))
    if total_nodes > 3 and nodes_with_br < total_nodes * 0.3:
        issues.append("CRITICAL: 大部分节点只有单行文字 — 必须有双行（主标题+灰色副标题说明具体方法/参数）")
    
    # 4. 必须有颜色区分（fillColor + strokeColor 合计至少 3 种不同颜色）
    fills = set(re.findall(r'fillColor=#([A-Fa-f0-9]{6})', content))
    strokes = set(re.findall(r'strokeColor=#([A-Fa-f0-9]{6})', content))
    fills.discard('FFFFFF')
    strokes.discard('999999')  # 排除灰色连线
    strokes.discard('000000')
    all_colors = fills | strokes
    if len(all_colors) < 3:
        issues.append("CRITICAL: 颜色种类不足（只有 %d 种颜色）— 必须按步骤类型区分：输入蓝/处理绿/判断黄/检验紫/输出红" % len(all_colors))
    
    # 5. 不能有图内标题
    has_title = bool(re.search(r'求解流程|问题[一二三四五]求解', content))
    if has_title:
        issues.append("CRITICAL: 图内有标题文字 — 违反零容忍规则第 11 条")
    
    # 6. 检查是否只是一条直线（没有分叉）— 边数应该 > 节点数-1
    edges = len(re.findall(r'edge="1"', content))
    vertices = len(re.findall(r'vertex="1"', content))
    if vertices > 4 and edges <= vertices - 1:
        issues.append("WARNING: 流程图可能是纯线性链（无分叉/循环）— 建议增加并行分叉或循环反馈")
    
    # 7. 求解流程图不需要右侧工具栏（技术路线图才需要）
    # 如果有工具栏节点，提示可以去掉
    tool_nodes = re.findall(r'工具\s*\n|pandas|matplotlib|seaborn|scipy|numpy|sklearn|openpyxl|DEAP|Gurobi|PuLP', content)
    if len(tool_nodes) >= 3:
        issues.append("WARNING: 求解流程图不需要右侧工具/方法注释栏（技术路线图才需要）— 建议去掉工具节点，让流程图更简洁")
    
    # 8. 节点间距不能太大（y 间距 > 100px 说明太稀疏）
    y_coords = [float(m.group(1)) for m in re.finditer(r'<mxGeometry[^>]*y="(\d+\.?\d*)"', content)]
    if len(y_coords) >= 3:
        y_sorted = sorted(set(y_coords))
        gaps = [y_sorted[i+1] - y_sorted[i] for i in range(len(y_sorted)-1)]
        avg_gap = sum(gaps) / len(gaps) if gaps else 0
        if avg_gap > 100:
            issues.append("WARNING: 节点间距过大（平均 %.0fpx）— 建议缩小到 60-80px，图会更紧凑" % avg_gap)
    
    # 9. 字号不能太大
    large_fonts = re.findall(r'fontSize=(\d+)', content)
    if large_fonts and max(int(f) for f in large_fonts) > 12:
        issues.append("WARNING: 字号过大（最大 %spx）— 流程图建议 9-11px" % max(large_fonts))
    
    # 10. html=1 检查
    cells_without_html1 = 0
    for m in re.finditer(r'<mxCell[^>]*value="[^"]*&lt;[^>]*style="([^"]*)"', content):
        if 'html=1' not in m.group(1):
            cells_without_html1 += 1
    if cells_without_html1 > 0:
        issues.append("CRITICAL: %d 个含 HTML 标签的节点缺少 html=1 — 导出后会显示原始 HTML 代码" % cells_without_html1)
    
    # 11. 检查长距离循环箭头是否可能穿过节点
    # 找所有 edge 的 source/target 坐标，如果 y 跨度 > 300px 且没有 waypoints，可能穿过中间节点
    long_edges = []
    for m in re.finditer(r'<mxCell[^>]*edge="1"[^>]*>', content):
        cell_str = m.group(0)
        # 检查是否有 curved=1 但没有 mxPoint waypoints
        if 'curved=1' in cell_str or 'curved' in cell_str:
            # 找对应的 mxGeometry 里的 sourcePoint/targetPoint
            cell_end = content.find('</mxCell>', m.end())
            if cell_end > 0:
                geo_block = content[m.start():cell_end]
                src_y = re.findall(r'sourcePoint[^/]*y="(\d+\.?\d*)"', geo_block)
                tgt_y = re.findall(r'targetPoint[^/]*y="(\d+\.?\d*)"', geo_block)
                if src_y and tgt_y:
                    span = abs(float(src_y[0]) - float(tgt_y[0]))
                    has_waypoints = 'Array' in geo_block or geo_block.count('mxPoint') > 2
                    if span > 300 and not has_waypoints:
                        long_edges.append(span)
    if long_edges:
        issues.append("CRITICAL: %d 条长距离循环箭头（跨度 >300px）没有 waypoints — 可能穿过中间节点。必须添加 waypoints 让箭头走图的左侧或右侧边缘绕行" % len(long_edges))
    
    # 12. 检查 shape=line（fork/join 横线）— CLI 导出可能不稳定
    line_shapes = len(re.findall(r'shape=line', content))
    if line_shapes > 0:
        issues.append("WARNING: %d 个 shape=line 元素（fork/join 横线）— CLI 导出可能渲染不稳定，建议用细长矩形（height=2, fillColor=#333）替代" % line_shapes)
    
    return issues

def main():
    if len(sys.argv) < 3:
        print("用法: python3 drawio_check.py <file.drawio> <roadmap|flow>")
        sys.exit(0)
    
    filepath = sys.argv[1]
    check_type = sys.argv[2]
    
    try:
        with open(filepath, 'r', encoding='utf-8', errors='ignore') as f:
            content = f.read()
    except FileNotFoundError:
        print(f"文件不存在: {filepath}")
        sys.exit(0)
    
    if check_type == 'roadmap':
        issues = check_roadmap(content, filepath)
    elif check_type == 'flow':
        issues = check_flow(content, filepath)
    else:
        print(f"未知检查类型: {check_type}，支持 roadmap 或 flow")
        sys.exit(0)
    
    critical = sum(1 for i in issues if i.startswith('CRITICAL'))
    warning = sum(1 for i in issues if i.startswith('WARNING'))
    
    print(f"=== DrawIO 结构自检: {filepath} ({check_type}) ===")
    for issue in issues:
        print(f"  {issue}")
    
    if not issues:
        print(f"  ✅ 通过（{check_type} 结构检查无问题）")
    else:
        print(f"\n  {critical} CRITICAL, {warning} WARNING")
        if critical > 0:
            print(f"  ⛔ 必须修复所有 CRITICAL 后重新导出")
    
    sys.exit(1 if critical > 0 else 0)

if __name__ == '__main__':
    main()
