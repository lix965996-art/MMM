#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统计表格工具库 - 自动生成规范的三线表 LaTeX 代码。

使用方式：
    from _utils.stats_utils import regression_table, descriptive_table
    regression_table([model1, model2], ['OLS', 'Logistic'], 'figures/TABLE_reg.tex')
"""
import os
import numpy as np


def _stars(p):
    if p is None or (isinstance(p, float) and np.isnan(p)):
        return ''
    if p < 0.01: return '***'
    if p < 0.05: return '**'
    if p < 0.1: return '*'
    return ''


def _fmt(x, d=3):
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return ''
    if abs(x) >= 1000: return f'{x:,.0f}'
    return f'{x:.{d}f}'


def _write(lines, output):
    os.makedirs(os.path.dirname(output) if os.path.dirname(output) else '.', exist_ok=True)
    with open(output, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))
    print(f'Saved: {output}')


def regression_table(models, col_labels=None, output='figures/TABLE_regression.tex',
                     caption='回归结果', label='tab:regression',
                     note='括号内为标准误。*、**、*** 分别表示在 10\\%、5\\%、1\\% 水平上显著。'):
    """把 statsmodels 回归结果转成三线表 LaTeX。
    models: list of statsmodels results 或 list of dict。"""
    results = []
    for m in models:
        if isinstance(m, dict):
            results.append(m)
        else:
            results.append({
                'params': dict(m.params), 'bse': dict(m.bse), 'pvalues': dict(m.pvalues),
                'rsquared': getattr(m, 'rsquared', None),
                'rsquared_adj': getattr(m, 'rsquared_adj', None),
                'nobs': int(m.nobs),
            })
    if col_labels is None:
        col_labels = [f'({i+1})' for i in range(len(results))]
    all_vars = []
    seen = set()
    for r in results:
        for v in r['params']:
            if v not in seen and v not in ('const', 'Intercept'):
                all_vars.append(v); seen.add(v)
    for r in results:
        for v in ('const', 'Intercept'):
            if v in r['params'] and v not in seen:
                all_vars.append(v); seen.add(v)
    n_cols = len(results)
    L = []
    L.append('\\begin{table}[htbp]')
    L.append('\\centering')
    L.append(f'\\caption{{{caption}}}')
    L.append(f'\\label{{{label}}}')
    L.append('\\begin{tabular}{l' + 'c' * n_cols + '}')
    L.append('\\toprule')
    L.append(' & '.join([''] + col_labels) + ' \\\\')
    L.append('\\midrule')
    for var in all_vars:
        cells = []
        for r in results:
            if var in r['params']:
                cells.append(f'{_fmt(r["params"][var])}{_stars(r["pvalues"].get(var))}')
            else:
                cells.append('')
        L.append(f'{var.replace("_", chr(92)+"_")} & ' + ' & '.join(cells) + ' \\\\')
        se_cells = []
        for r in results:
            if var in r.get('bse', {}):
                se_cells.append(f'({_fmt(r["bse"][var])})')
            else:
                se_cells.append('')
        L.append(' & ' + ' & '.join(se_cells) + ' \\\\')
    L.append('\\midrule')
    L.append('$N$ & ' + ' & '.join([f'{int(r.get("nobs",0)):,}' for r in results]) + ' \\\\')
    r2 = [_fmt(r.get('rsquared'), 3) for r in results]
    if any(r2): L.append('$R^2$ & ' + ' & '.join(r2) + ' \\\\')
    L.append('\\bottomrule')
    L.append('\\end{tabular}')
    if note:
        L.append('\\\\[0.3em]')
        L.append(f'\\parbox{{\\textwidth}}{{\\small 注：{note}}}')
    L.append('\\end{table}')
    _write(L, output)


def descriptive_table(df, variables=None, output='figures/TABLE_descriptive.tex',
                      caption='描述性统计', label='tab:descriptive'):
    """描述性统计三线表。"""
    if variables is None:
        variables = df.select_dtypes(include='number').columns.tolist()
    L = []
    L.append('\\begin{table}[htbp]')
    L.append('\\centering')
    L.append(f'\\caption{{{caption}}}')
    L.append(f'\\label{{{label}}}')
    L.append('\\begin{tabular}{lccccc}')
    L.append('\\toprule')
    L.append('变量 & 观测数 & 均值 & 标准差 & 最小值 & 最大值 \\\\')
    L.append('\\midrule')
    for var in variables:
        col = df[var].dropna()
        dv = str(var).replace('_', '\\_')
        L.append(f'{dv} & {len(col):,} & {_fmt(col.mean())} & {_fmt(col.std())} & {_fmt(col.min())} & {_fmt(col.max())} \\\\')
    L.append('\\bottomrule')
    L.append('\\end{tabular}')
    L.append('\\end{table}')
    _write(L, output)


def correlation_table(df, variables=None, output='figures/TABLE_correlation.tex',
                      caption='相关系数矩阵', label='tab:correlation'):
    """相关系数矩阵三线表（下三角+显著性星号）。"""
    if variables is None:
        variables = df.select_dtypes(include='number').columns.tolist()
    sub = df[variables]
    corr = sub.corr()
    n = len(variables)
    try:
        from scipy import stats as sp
        pvals = np.zeros((n, n))
        for i in range(n):
            for j in range(n):
                if i != j:
                    _, p = sp.pearsonr(sub.iloc[:, i].dropna(), sub.iloc[:, j].dropna())
                    pvals[i, j] = p
    except ImportError:
        pvals = np.ones((n, n))
    L = []
    L.append('\\begin{table}[htbp]')
    L.append('\\centering')
    L.append(f'\\caption{{{caption}}}')
    L.append(f'\\label{{{label}}}')
    L.append('\\begin{tabular}{l' + 'c' * n + '}')
    L.append('\\toprule')
    short = [f'({i+1})' for i in range(n)]
    L.append(' & ' + ' & '.join(short) + ' \\\\')
    L.append('\\midrule')
    for i in range(n):
        dv = str(variables[i]).replace('_', '\\_')
        cells = [f'({i+1}) {dv}']
        for j in range(n):
            if j < i:
                cells.append(f'{corr.iloc[i,j]:.3f}{_stars(pvals[i,j])}')
            elif j == i:
                cells.append('1.000')
            else:
                cells.append('')
        L.append(' & '.join(cells) + ' \\\\')
    L.append('\\bottomrule')
    L.append('\\end{tabular}')
    L.append('\\\\[0.3em]')
    L.append('\\parbox{\\textwidth}{\\small 注：*、**、*** 分别表示在 10\\%、5\\%、1\\% 水平上显著。}')
    L.append('\\end{table}')
    _write(L, output)
