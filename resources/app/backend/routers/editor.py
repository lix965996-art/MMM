"""LaTeX 在线编辑器 API — 文件读写 + 编译 + AI 辅助修改"""
from __future__ import annotations

import json
import logging
import subprocess
import shutil
from pathlib import Path

from fastapi import APIRouter, HTTPException, UploadFile, File
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from config import WORKSPACES_DIR

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/editor", tags=["editor"])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _ws(wf_id: str) -> Path:
    """获取工作流的工作区目录，不存在则 404。"""
    ws = WORKSPACES_DIR / wf_id
    if not ws.exists():
        raise HTTPException(404, "Workspace not found")
    return ws


def _safe(ws: Path, rel: str) -> Path:
    """在工作区内安全解析相对路径，防止路径穿越。"""
    target = (ws / rel).resolve()
    if not str(target).startswith(str(ws.resolve())):
        raise HTTPException(403, "Path traversal not allowed")
    return target


def _ftype(name: str) -> str:
    """根据文件扩展名判断类型。"""
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    m = {
        "tex": "latex", "bib": "bibtex", "pdf": "pdf",
        "png": "image", "jpg": "image", "jpeg": "image",
        "svg": "image", "gif": "image",
        "tif": "image", "tiff": "image", "bmp": "image", "webp": "image",
        "py": "python", "csv": "csv", "json": "json", "md": "markdown",
        "log": "log",
        **dict.fromkeys(["txt", "sh", "yml", "yaml", "toml", "cfg", "ini", "r", "m"], "text"),
    }
    binary = {
        "zip", "rar", "hdf5", "so", "dll", "feather", "db", "docx",
        "parquet", "npy", "mat", "7z", "gz", "dbf", "shp", "ppt",
        "npz", "pptx", "h5", "doc", "xls", "tar", "xlsx", "dta",
        "whl", "sqlite", "prj", "sav", "egg", "exe", "dylib", "pickle", "pkl", "cpg",
    }
    if ext in binary:
        return "binary"
    return m.get(ext, "other")


# ---------------------------------------------------------------------------
# File listing
# ---------------------------------------------------------------------------

@router.get("/{wf_id}/files")
async def list_files(wf_id: str):
    """列出工作区文件树。"""
    ws = _ws(wf_id)
    tree = []
    skip = {".git", "_templates", "__pycache__", "_editor_sandbox", "_utils", "_editor_backup"}
    skip_names = {"_editor_chat_summary.txt", "_script_output.txt", "_editor_chat.json",
                  "_image_descriptions.json", "_editor_agent_log.jsonl"}
    for p in sorted(ws.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(ws)
        if any(part.startswith(".") or part in skip for part in rel.parts):
            continue
        if p.name in skip_names:
            continue
        tree.append({
            "path": str(rel).replace("\\", "/"),
            "name": p.name,
            "dir": str(rel.parent).replace("\\", "/") if rel.parent != Path(".") else "",
            "size": p.stat().st_size,
            "type": _ftype(p.name),
        })
    return tree


# ---------------------------------------------------------------------------
# Binary file preview
# ---------------------------------------------------------------------------

def _extract_binary_preview(fp: Path) -> str:
    """提取二进制文件的可读内容预览（xlsx→HTML表格, docx→HTML文本, 其他→文件信息）"""
    ext = fp.suffix.lower()
    size_kb = fp.stat().st_size / 1024

    # ---- XLS / XLSX ----
    if ext in (".xlsx", ".xls"):
        try:
            import openpyxl
            wb = openpyxl.load_workbook(str(fp), read_only=True, data_only=True)
            html_parts = [f'<div style="font-family:sans-serif;font-size:13px;padding:12px;">']
            for sheet_name in wb.sheetnames:
                ws = wb[sheet_name]
                html_parts.append(f'<h3 style="margin:16px 0 8px;color:#6366f1;">📊 {sheet_name}</h3>')
                html_parts.append('<table style="border-collapse:collapse;width:100%;margin-bottom:16px;">')
                row_count = 0
                for row in ws.iter_rows(values_only=True):
                    tag = "th" if row_count == 0 else "td"
                    bg = "#f8f9fa" if row_count % 2 == 0 else ("#fff" if row_count % 2 == 1 else "#fafbfc")
                    cells = []
                    for cell in row:
                        val = str(cell) if cell is not None else ""
                        if row_count == 0:
                            style = 'font-weight:bold;color:#374151;background:#f3f4f6;'
                        else:
                            style = 'padding:6px 10px;border:1px solid #e5e7eb;font-size:12px;white-space:nowrap;'
                        cells.append(f'<{tag} style="{style}">{val}</{tag}>')
                    html_parts.append(f'<tr style="background:{bg};">')
                    html_parts.append("".join(cells))
                    html_parts.append("</tr>")
                    row_count += 1
                html_parts.append("</table>")
            html_parts.append("</div>")
            wb.close()
            return "".join(html_parts)
        except ImportError:
            return f'<div style="padding:20px;color:#888;">Excel 文件: {fp.name} ({size_kb:.1f} KB)<br>需要 openpyxl 库来预览</div>'
        except Exception as e:
            return f'<div style="padding:20px;color:#888;">Excel 文件: {fp.name} ({size_kb:.1f} KB)<br>读取失败: {e}</div>'

    # ---- DOCX ----
    if ext == ".docx":
        try:
            import zipfile
            import xml.etree.ElementTree as ET

            if not fp.exists():
                return f'<div style="padding:20px;color:#888;">Word 文件格式异常</div>'

            ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

            def _run_to_html(r_elem):
                """将一个 <w:r> 元素转为 HTML 片段"""
                rpr = r_elem.find(f"{{{ns}}}rPr")
                bold = rpr.find(f"{{{ns}}}b") is not None if rpr is not None else False
                italic = rpr.find(f"{{{ns}}}i") is not None if rpr is not None else False
                underline = rpr.find(f"{{{ns}}}u") is not None if rpr is not None else False
                texts = []
                for t in r_elem.iter(f"{{{ns}}}t"):
                    txt = t.text or ""
                    txt = txt.replace("&", "&amp;").replace("<", "&lt;")
                    texts.append(txt)
                text = "".join(texts)
                if bold:
                    text = f"<b>{text}</b>"
                if italic:
                    text = f"<i>{text}</i>"
                if underline:
                    text = f"<u>{text}</u>"
                return text

            def _para_to_html(p_elem):
                """将一个 <w:p> 元素转为 HTML"""
                runs = []
                for r in p_elem.iter(f"{{{ns}}}r"):
                    text = _run_to_html(r)
                    if text:
                        runs.append(text)
                text = "".join(runs)
                if not text.strip():
                    return ""
                ppr = p_elem.find(f"{{{ns}}}pPr")
                if ppr is not None:
                    pstyle = ppr.find(f"{{{ns}}}pStyle")
                    if pstyle is not None:
                        val = pstyle.get(f"{{{ns}}}val", "")
                        if "Heading1" in val or "heading1" in val or val == "1":
                            return f'<h2 style="margin:18px 0 8px;color:#1f2937;border-bottom:1px solid #e5e7eb;padding-bottom:4px;">{text}</h2>'
                        if "Heading2" in val or "heading2" in val:
                            return f'<h3 style="margin:14px 0 6px;color:#374151;">{text}</h3>'
                        if "Heading" in val or "heading" in val:
                            return f'<h4 style="margin:10px 0 4px;color:#4b5563;">{text}</h4>'
                return f'<p style="margin:4px 0;">{text}</p>'

            def _table_to_html(tbl_elem):
                """将一个 <w:tbl> 元素转为 HTML 表格"""
                rows_html = []
                for tr in tbl_elem.iter(f"{{{ns}}}tr"):
                    cells_html = []
                    for tc in tr.iter(f"{{{ns}}}tc"):
                        cell_texts = []
                        for p in tc.iter(f"{{{ns}}}p"):
                            runs = []
                            for r in p.iter(f"{{{ns}}}r"):
                                runs.append(_run_to_html(r))
                            cell_content = "".join(runs)
                            if cell_content:
                                cell_texts.append(cell_content)
                        cells_html.append("<br>".join(cell_texts))
                    rows_html.append(cells_html)
                tbl_html = '<table style="border-collapse:collapse;width:100%;margin:12px 0;">'
                for ri, row_cells in enumerate(rows_html):
                    tag = "th" if ri == 0 else "td"
                    bg = "#f3f4f6" if ri % 2 == 0 else ("#fff" if ri % 2 == 1 else "#fafbfc")
                    tbl_html += f'<tr style="background:{bg};">'
                    for cell in row_cells:
                        if ri == 0:
                            style = 'font-weight:bold;color:#374151;background:#f3f4f6;'
                        else:
                            style = 'padding:6px 10px;border:1px solid #e5e7eb;font-size:12px;white-space:nowrap;'
                        tbl_html += f'<{tag} style="{style}">{cell}</{tag}>'
                    tbl_html += "</tr>"
                tbl_html += "</table>"
                return tbl_html

            with zipfile.ZipFile(str(fp)) as z:
                if "word/document.xml" not in z.namelist():
                    return '<div style="padding:20px;color:#888;">Word 文件格式异常</div>'
                xml_content = z.read("word/document.xml")

            root = ET.fromstring(xml_content)
            body = root.find(f"{{{ns}}}body")
            html_parts = ['<div style="font-family:sans-serif;font-size:13px;padding:16px;line-height:1.8;">']
            for child in body:
                tag = child.tag.split("}")[-1] if "}" in child.tag else child.tag
                if tag == "p":
                    h = _para_to_html(child)
                    if h:
                        html_parts.append(h)
                elif tag == "tbl":
                    html_parts.append(_table_to_html(child))
            html_parts.append("</div>")
            result = "".join(html_parts)
            if len(result) < 100:
                return '<p style="color:#888;">（文档为空）</p>'
            return result
        except Exception as e:
            return f'<div style="padding:20px;color:#888;">Word 文件: {fp.name} ({size_kb:.1f} KB)<br>读取失败: {e}</div>'

    # ---- 其他二进制 ----
    return f'<div style="padding:20px;color:#888;">二进制文件: {fp.name} ({size_kb:.1f} KB)<br>此格式暂不支持预览，可点击下载获取原始文件。</div>'


# ---------------------------------------------------------------------------
# Read file
# ---------------------------------------------------------------------------

@router.get("/{wf_id}/file")
async def read_file(wf_id: str, path: str):
    """读取文件内容（文本返回 JSON，二进制返回 FileResponse）。"""
    ws = _ws(wf_id)
    fp = _safe(ws, path)

    if not fp.exists():
        raise HTTPException(404, "File not found: " + path)

    ft = _ftype(fp.name)
    mt = {
        "pdf": "application/pdf",
        "image": {
            ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".svg": "image/svg+xml", ".gif": "image/gif",
            ".bmp": "image/bmp", ".webp": "image/webp",
            ".tif": "image/tiff", ".tiff": "image/tiff",
        }.get(fp.suffix.lower(), "image/png"),
    }

    if ft == "pdf":
        return FileResponse(str(fp), media_type="application/pdf")
    if ft == "image":
        return FileResponse(str(fp), media_type=mt.get("image", "image/png"))
    if ft == "binary":
        preview = _extract_binary_preview(fp)
        return {"path": path, "content": preview, "type": "binary"}

    # Text files: try multiple encodings
    raw = fp.read_bytes()
    content = None
    for enc in ("utf-8", "utf-8-sig", "gbk", "gb2312", "gb18030", "latin-1"):
        try:
            content = raw.decode(enc)
            break
        except (UnicodeDecodeError, LookupError):
            continue
    if content is None:
        content = raw.decode("latin-1")
    return {"path": path, "content": content, "type": ft}


# ---------------------------------------------------------------------------
# Save file
# ---------------------------------------------------------------------------

class SaveRequest(BaseModel):
    path: str
    content: str


@router.put("/{wf_id}/file")
async def save_file(wf_id: str, req: SaveRequest):
    """保存（覆盖）文件内容。"""
    ws = _ws(wf_id)
    fp = _safe(ws, req.path)
    fp.parent.mkdir(parents=True, exist_ok=True)
    fp.write_text(req.content, encoding="utf-8")
    return {"ok": True, "path": req.path, "size": fp.stat().st_size}


# ---------------------------------------------------------------------------
# Upload file
# ---------------------------------------------------------------------------

@router.post("/{wf_id}/upload")
async def upload_file(wf_id: str, path: str, file: UploadFile = File(...)):
    """上传文件到工作区。"""
    ws = _ws(wf_id)
    fp = _safe(ws, path)
    fp.parent.mkdir(parents=True, exist_ok=True)
    content = await file.read()
    fp.write_bytes(content)

    # 自动描述上传的图片
    img_exts = {".jpeg", ".tiff", ".webp", ".bmp", ".png", ".gif", ".jpg", ".tif"}
    if fp.suffix.lower() in img_exts:
        try:
            from services.llm_client import describe_image
            desc = await describe_image(str(fp), context="论文图表文件: " + fp.name)
            if desc:
                _save_image_description(ws, path, desc)
                log.info("Auto-described uploaded image %s (%d chars)", fp.name, len(desc))
        except Exception as e:
            log.warning("Failed to describe uploaded image %s: %s", fp.name, e)

    return {"ok": True, "path": path, "size": fp.stat().st_size}


# ---------------------------------------------------------------------------
# Create file
# ---------------------------------------------------------------------------

class CreateFileRequest(BaseModel):
    path: str
    content: str = ""


@router.post("/{wf_id}/create-file")
async def create_file(wf_id: str, req: CreateFileRequest):
    """创建新文件。"""
    ws = _ws(wf_id)
    fp = _safe(ws, req.path)
    if fp.exists():
        raise HTTPException(409, "File already exists: " + req.path)
    fp.parent.mkdir(parents=True, exist_ok=True)
    fp.write_text(req.content, encoding="utf-8")
    return {"ok": True, "path": req.path, "size": fp.stat().st_size}


# ---------------------------------------------------------------------------
# Delete file
# ---------------------------------------------------------------------------

@router.delete("/{wf_id}/file")
async def delete_file(wf_id: str, path: str):
    """删除文件。"""
    ws = _ws(wf_id)
    fp = _safe(ws, path)
    if not fp.exists():
        raise HTTPException(404, "File not found: " + path)

    # 保护关键文件
    protected = {"paper/main.tex", "paper/references.bib"}
    rel = str(fp.relative_to(ws)).replace("\\", "/")
    if rel in protected:
        raise HTTPException(403, "Cannot delete protected file: " + rel)

    fp.unlink()
    return {"ok": True, "path": path}


# ---------------------------------------------------------------------------
# Download file
# ---------------------------------------------------------------------------

@router.get("/{wf_id}/download")
async def download_file(wf_id: str, path: str):
    """下载文件。"""
    ws = _ws(wf_id)
    fp = _safe(ws, path)
    if not fp.exists():
        raise HTTPException(404, "File not found: " + path)
    return FileResponse(str(fp), filename=fp.name, media_type="application/octet-stream")


# ---------------------------------------------------------------------------
# Draw.io export
# ---------------------------------------------------------------------------

class DrawioExportRequest(BaseModel):
    path: str


@router.post("/{wf_id}/drawio-export")
async def drawio_export(wf_id: str, req: DrawioExportRequest):
    """调用 draw.io CLI 导出 .drawio → .pdf"""
    import asyncio

    ws = _ws(wf_id)
    drawio_file = _safe(ws, req.path)
    if not drawio_file.exists():
        raise HTTPException(404, "文件不存在: " + req.path)
    if not req.path.endswith(".drawio"):
        raise HTTPException(400, "只能导出 .drawio 文件")

    from config import RUNTIME_DRAWIO
    drawio_exe = Path(str(RUNTIME_DRAWIO)) / "draw.io.exe"
    if not drawio_exe.exists():
        drawio_exe = shutil.which("draw.io")
    if not drawio_exe:
        raise HTTPException(500, "draw.io.exe 未找到，请确认桌面版已安装")

    pdf_path = drawio_file.with_suffix(".pdf")

    async def _do_export():
        try:
            r = subprocess.run(
                [str(drawio_exe), "--export", "--format", "pdf", "--crop",
                 "--output", str(pdf_path), str(drawio_file)],
                capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace",
            )
            return r
        except subprocess.TimeoutExpired:
            return None

    try:
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(None, lambda: asyncio.run(_do_export()))
        if result is None:
            raise HTTPException(300, "导出超时（60秒）")
        if not pdf_path.exists():
            raise HTTPException(500, "导出失败，PDF 未生成。stderr: " + (result.stderr or ""))
        rel_pdf = str(pdf_path.relative_to(ws)).replace("\\", "/")
        return {"ok": True, "pdf_path": rel_pdf, "size": pdf_path.stat().st_size}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, "导出失败: " + str(e))


# ---------------------------------------------------------------------------
# Generate image (GPT Image)
# ---------------------------------------------------------------------------

class GenerateImageRequest(BaseModel):
    prompt: str
    lang: str = "zh"
    aspect_ratio: str = "3:2"
    filename: str = ""


@router.get("/{wf_id}/image-check")
async def image_check(wf_id: str):
    """检查 GPT Image API 是否已配置"""
    from services.state_store import get_all_settings
    settings = await get_all_settings()
    api_key = settings.get("gpt_image_api_key", "")
    return {"available": bool(api_key)}


@router.post("/{wf_id}/generate-image")
async def generate_image(wf_id: str, req: GenerateImageRequest):
    """手动调用 GPT Image 2 生成示意图，保存到 figures/"""
    import asyncio
    import sys
    from services.state_store import get_all_settings

    ws = _ws(wf_id)
    settings = await get_all_settings()
    if not settings.get("gpt_image_api_key", ""):
        raise HTTPException(400, "未配置 GPT Image API Key，请在设置页面配置")
    if not req.prompt.strip():
        raise HTTPException(400, "提示词不能为空")

    import time as _time
    filename = req.filename
    if not filename:
        filename = "fig_scene_" + str(int(_time.time() * 100000))
    filename = filename.replace(" ", "_")
    if not filename.startswith("fig_"):
        filename = "fig_" + filename

    figures_dir = ws / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)

    # 尝试导入 gpt_image 模块
    _gpt_image_mod = None
    try:
        _gpt_image_mod = __import__("gpt_image")
    except (ImportError, NameError):
        from config import TOOLS_DIR
        _tools_dir = TOOLS_DIR
        for src in ("gpt_image.py", "gpt_image.pyc"):
            p = _tools_dir / "_utils" / src
            if p.exists():
                sys.path.insert(0, str(_tools_dir / "_utils"))
                try:
                    _gpt_image_mod = __import__("gpt_image")
                    break
                except ImportError:
                    pass
    if _gpt_image_mod is None:
        raise HTTPException(500, "gpt_image.py 工具未找到")

    _png_path = figures_dir / (filename + ".png")

    async def _do_generate():
        try:
            img_bytes = _gpt_image_mod._call_gpt_image_api(
                req.prompt, aspect_ratio=req.aspect_ratio, timeout=180,
            )
            # 将 RGBA 转 RGB（PDF 不支持 alpha）
            try:
                from PIL import Image as _PILImage
                from io import BytesIO
                _img = _PILImage.open(BytesIO(img_bytes))
                if _img.mode == "RGBA":
                    _bg = _PILImage.new("RGB", _img.size, (255, 255, 255))
                    _bg.paste(_img, mask=_img.split()[3])
                    _img = _bg
                _img.save(str(_png_path), "PNG")
            except ImportError:
                _png_path.write_bytes(img_bytes)

            # PNG → PDF
            pdf_path = _png_path.with_suffix(".pdf")
            _gpt_image_mod._png_to_pdf(str(_png_path), str(pdf_path))
            return pdf_path
        except Exception as e:
            log.error("GPT Image generation failed: %s", e)
            return None

    try:
        loop = asyncio.get_event_loop()
        pdf_path = await loop.run_in_executor(None, lambda: asyncio.run(_do_generate()))
        if pdf_path is None or not pdf_path.exists():
            raise HTTPException(500, "图片生成失败: GPT Image API 返回空结果")

        rel_png = "figures/" + _png_path.name
        rel_pdf = "figures/" + pdf_path.name
        include_code = f"\\includegraphics[width=\\textwidth]{{../figures/{pdf_path.name}}}"
        return {
            "ok": True,
            "png_path": rel_png,
            "pdf_path": rel_pdf,
            "include_code": include_code,
            "size": pdf_path.stat().st_size,
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, "图片生成失败: " + str(e))


# ---------------------------------------------------------------------------
# Compile LaTeX
# ---------------------------------------------------------------------------

@router.post("/{wf_id}/compile")
async def compile_paper(wf_id: str):
    """编译 LaTeX 论文"""
    import asyncio

    ws = _ws(wf_id)
    if not (ws / "paper" / "main.tex").exists():
        raise HTTPException(400, "paper/main.tex not found")

    # 每个工作流一个锁，防止并发编译
    if not hasattr(compile_paper, "_locks"):
        compile_paper._locks = {}
    if wf_id not in compile_paper._locks:
        compile_paper._locks[wf_id] = asyncio.Lock()
    lock = compile_paper._locks[wf_id]
    if lock.locked():
        return {"success": False, "log": "编译正在进行中，请稍候...", "pdf_size": 0}

    async def _do_compile():
        paper_dir = ws / "paper"
        utils_sh = ws / "_utils" / "compile_utils.sh"

        # 如果有 bash 编译脚本，优先使用
        if utils_sh.exists():
            try:
                r = subprocess.run(
                    ["bash", str(utils_sh)], cwd=str(paper_dir),
                    capture_output=True, timeout=30,
                )
                main_tex = paper_dir / "main.tex"
                if main_tex.exists():
                    pass
            except Exception:
                pass

        # 读取 main.tex 判断是否需要 xelatex
        main_tex = paper_dir / "main.tex"
        use_xelatex = False
        try:
            tex_content = main_tex.read_text(encoding="utf-8", errors="ignore")
            use_xelatex = "ctex" in tex_content
        except Exception:
            pass

        # 选择引擎
        from services.claude_runner import _DETECTED_XELATEX
        if use_xelatex and _DETECTED_XELATEX:
            engine = _DETECTED_XELATEX
        else:
            engine = "xelatex" if use_xelatex else "pdflatex"

        bibtex = shutil.which("bibtex.exe") or shutil.which("bibtex") or "bibtex"

        # 编译步骤：pdflatex/xelatex → bibtex → pdflatex/xelatex × 2
        steps = [
            [engine, "-interaction=nonstopmode", "main"],
            [bibtex, "main"],
            [engine, "-interaction=nonstopmode", "main"],
            [engine, "-interaction=nonstopmode", "main"],
        ]

        full_log = ""
        for cmd in steps:
            try:
                r = subprocess.run(
                    cmd, cwd=str(paper_dir),
                    capture_output=True, text=True, timeout=1800,
                    encoding="utf-8", errors="replace",
                )
                full_log += f"\n=== {' '.join(cmd)} ===\n"
                full_log += r.stdout or ""
                full_log += r.stderr or ""
            except subprocess.TimeoutExpired:
                full_log += f"\n=== {' '.join(cmd)} === TIMEOUT\n"
            except FileNotFoundError as e:
                full_log += f"\n=== {' '.join(cmd)} === {e}\n"
                return {"success": False, "log": full_log, "pdf_size": 0}

        # 写日志
        log_file = paper_dir / "compile.log"
        log_file.write_text(full_log, encoding="utf-8")

        pdf_path = paper_dir / "main.pdf"
        success = pdf_path.exists()
        return {
            "success": success,
            "log": full_log[-5000:] if full_log else "",
            "pdf_size": pdf_path.stat().st_size if success else 0,
        }

    async with lock:
        try:
            loop = asyncio.get_event_loop()
            result = await loop.run_in_executor(None, lambda: asyncio.run(_do_compile()))
            return result
        except Exception as e:
            return {"success": False, "log": str(e), "pdf_size": 0}


# ---------------------------------------------------------------------------
# Get compiled PDF
# ---------------------------------------------------------------------------

@router.get("/{wf_id}/pdf")
async def get_pdf(wf_id: str):
    """返回编译好的 PDF"""
    ws = _ws(wf_id)
    pdf = ws / "paper" / "main.pdf"
    if not pdf.exists():
        raise HTTPException(404, "PDF not found. Compile first.")
    return FileResponse(
        str(pdf), media_type="application/pdf",
        headers={"Cache-Control": "no-cache"},
    )


# ---------------------------------------------------------------------------
# Word / character count
# ---------------------------------------------------------------------------

def _count_words(text: str) -> dict:
    """统计字数：中文按字符（排除标点），英文按单词。"""
    import re

    # 去掉 LaTeX 注释
    text_nocomment = re.sub(r"(?<!\\)%.*$", "", text, flags=re.MULTILINE)
    # 去掉 LaTeX 命令
    text_clean = re.sub(r"\\[a-zA-Z]+\*?(\[[^\]]*\])?(\{[^}]*\})?", "", text_nocomment)
    text_clean = re.sub(r"[{}]", "", text_clean)

    chinese = re.findall(r"[一-鿿]", text_clean)
    english = re.findall(r"[a-zA-Z]+", text_clean)
    return {"chinese": len(chinese), "english": len(english), "total": len(chinese) + len(english)}


@router.get("/{wf_id}/stats")
async def get_stats(wf_id: str, path: str = ""):
    """返回字数统计和 PDF 页数信息。

    - 不传 path: 返回全论文统计 + PDF 页数 + max_pages
    - 传 path: 返回该文件的字数统计
    """
    ws = _ws(wf_id)
    result = {}

    if path:
        safe_path = _safe(ws, path)
        if safe_path.exists() and safe_path.suffix.lower() in {".txt", ".tex", ".md"}:
            text = safe_path.read_text(encoding="utf-8", errors="replace")
            result["file_words"] = _count_words(text)
    else:
        # 全论文统计
        paper_dir = ws / "paper"
        total_words = {"chinese": 0, "english": 0, "total": 0}

        # sections 目录下的 .tex 文件
        sections_dir = paper_dir / "sections"
        if sections_dir.exists():
            for tex_file in sorted(sections_dir.glob("*.tex")):
                try:
                    w = _count_words(tex_file.read_text(encoding="utf-8", errors="replace"))
                    for k in ("chinese", "english", "total"):
                        total_words[k] += w[k]
                except Exception:
                    pass

        # main.tex
        main_tex = paper_dir / "main.tex"
        if main_tex.exists():
            try:
                total_words = _count_words(main_tex.read_text(encoding="utf-8", errors="replace"))
            except Exception:
                pass

        result["total_words"] = total_words

        # PDF 页数
        pdf_file = paper_dir / "main.pdf"
        if pdf_file.exists():
            try:
                from PyPDF2 import PdfReader
                reader = PdfReader(str(pdf_file))
                result["pdf_pages"] = len(reader.pages)
            except Exception as e:
                log.warning("Failed to read PDF pages: %s", e)

        # max_pages 从数据库获取
        try:
            from services.state_store import get_db
            db = await get_db()
            try:
                cur = await db.execute("SELECT params FROM workflows WHERE id=?", (wf_id,))
                row = await cur.fetchone()
                if row:
                    params = json.loads(row["params"])
                    result["max_pages"] = params.get("max_pages")
            finally:
                await db.close()
        except Exception:
            pass

    return result


# ---------------------------------------------------------------------------
# AI edit (LLM-based file editing)
# ---------------------------------------------------------------------------

class AiEditRequest(BaseModel):
    message: str
    current_file: str
    current_content: str
    workspace_files: str = ""
    compile_log: str = ""
    ref_file: str = ""
    extra_context: str = ""
    history: str = ""
    role: str = "latex"
    chat_summary: str = ""


@router.post("/{wf_id}/ai-edit")
async def ai_edit_endpoint(wf_id: str, req: AiEditRequest):
    """AI 辅助编辑文件"""
    from services.editor_ai import ai_edit

    ws = _ws(wf_id)

    # 收集工作区文件列表
    skip = {".git", "_templates", "__pycache__", "_utils"}
    ws_files = []
    for p in sorted(ws.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(ws)
        if any(part.startswith(".") or part in skip for part in rel.parts):
            continue
        ws_files.append(str(rel).replace("\\", "/"))

    # 如果指定了 ref_file，读取其内容作为额外上下文
    extra = ""
    if req.ref_file:
        ref_path = _safe(ws, req.ref_file)
        if ref_path.exists():
            try:
                extra = ref_path.read_text(encoding="utf-8")
            except Exception:
                pass

    # 根据角色构建上下文
    auto_ctx = ""
    try:
        if req.role == "python":
            auto_ctx = _build_python_context(ws, req.current_file)
        elif req.role == "latex":
            auto_ctx = _build_latex_context(ws, req.current_file)
        else:
            auto_ctx = _build_cross_context(ws, req.current_file, primary=req.role)
    except Exception:
        pass

    if auto_ctx and not extra:
        extra = auto_ctx

    # 加载对话历史和摘要
    history = _load_chat(ws)
    ai_summary = _load_chat_summary(ws)

    # 调用 AI
    result = await ai_edit(
        message=req.message,
        current_file=req.current_file,
        current_content=req.current_content,
        workspace_files=ws_files,
        compile_log=req.compile_log[-2000:],
        extra_context=extra,
        history=history[-10:] if history else None,
        role=req.role,
        chat_summary=ai_summary,
    )

    # 保存对话
    files_changed = []
    if result.get("multi_edit"):
        files_changed = [f.get("path", req.current_file) for f in result.get("files", [])]
    elif result.get("target_file"):
        files_changed = [result["target_file"]]
    elif result.get("modified_content"):
        files_changed = [req.current_file]

    history.append({"role": "user", "content": req.message})
    summary_parts = [result.get("summary", "")]
    if files_changed:
        summary_parts.append(f"\n[修改了 {len(files_changed)} 个文件: {', '.join(files_changed)}]")
    elif result.get("multi_edit"):
        paths = [f.get("path", req.current_file) for f in result.get("files", [])]
        summary_parts.append(f"\n[修改了 {len(paths)} 个文件: {', '.join(paths)}]")
    elif result.get("target_file"):
        summary_parts.append(f"\n[修改了文件: {result['target_file']}]")
    elif result.get("modified_content"):
        summary_parts.append(f"\n[修改了当前文件: {req.current_file}]")
    history.append({"role": "ai", "content": "".join(summary_parts)})

    try:
        _save_chat(ws, history[-_CHAT_WINDOW_SIZE:])
        if len(history) > _CHAT_WINDOW_SIZE:
            history = await _maybe_compact_chat(ws, history)
    except Exception as e:
        log.warning("Chat compaction failed: %s", e)

    return result


# ---------------------------------------------------------------------------
# AI Agent (Claude CLI)
# ---------------------------------------------------------------------------

class AiAgentRequest(BaseModel):
    message: str
    current_file: str = ""
    compile_log: str = ""


class AiAgentApplyRequest(BaseModel):
    paths: list[str]


@router.post("/{wf_id}/ai-agent")
async def ai_agent_endpoint(wf_id: str, req: AiAgentRequest):
    """Claude CLI Agent 模式：SSE 流式返回进度 + 最终 diff"""
    import asyncio
    from services.claude_runner import claude_runner

    ws = _ws(wf_id)

    # 每个工作流一个锁
    if not hasattr(ai_agent_endpoint, "_locks"):
        ai_agent_endpoint._locks = {}
    if wf_id not in ai_agent_endpoint._locks:
        ai_agent_endpoint._locks[wf_id] = asyncio.Lock()
    lock = ai_agent_endpoint._locks[wf_id]
    if lock.locked():
        async def _busy():
            yield f"data: {json.dumps({'type': 'error', 'message': 'Agent 正在执行中，请稍候...'})}\n\n"
        return StreamingResponse(_busy(), media_type="text/event-stream")

    sandbox = ws / "_editor_sandbox"

    async def _stream():
        import asyncio
        from services.claude_runner import claude_runner

        # 清理旧沙盒
        if sandbox.exists():
            shutil.rmtree(str(sandbox), ignore_errors=True)
        log.info("Creating sandbox for editor agent: %s", sandbox)

        # 复制工作区到沙盒
        _copy_workspace_to_sandbox(ws, sandbox)
        sandbox.mkdir(parents=True, exist_ok=True)

        # 复制工具文件
        from config import TOOLS_DIR
        for src in ("gpt_image.py", "gpt_image.pyc"):
            p = TOOLS_DIR / "_utils" / src
            if p.exists():
                dst = sandbox / "_utils"
                dst.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(p), str(dst / src))
                break

        yield f"data: {json.dumps({'type': 'progress', 'message': '沙盒已创建，正在启动 Agent...'})}\n\n"

        # 解密技能文件
        try:
            from services.skill_crypto import decrypt_skill_file_to_memory, get_decrypt_key
            if get_decrypt_key():
                for enc in (sandbox / "_templates").rglob("*.enc"):
                    decrypt_skill_file_to_memory(str(enc))
        except Exception:
            pass

        # 构建上下文
        chat_summary = _load_chat_summary(ws)
        recent_history = _load_chat(ws)[-10:]
        context_parts = []
        if chat_summary:
            context_parts.append(f"## 之前的对话摘要\n{chat_summary}")
        if recent_history:
            context_parts.append("## 最近的对话记录")
            for h in recent_history:
                role_label = "用户" if h.get("role") == "user" else "AI"
                content = h.get("content", "")
                if len(content) > 500:
                    content = content[:500] + "..."
                context_parts.append(f"{role_label}: {content}")

        user_msg = ""
        if req.current_file:
            user_msg += f"用户当前打开的文件: {req.current_file}\n"
        if req.compile_log:
            user_msg += f"最近编译错误日志:\n{req.compile_log[-2000:]}\n"
        user_msg += f"用户指令: {req.message}"

        # 检查是否有 GPT Image 工具可用
        _gpt_img_cfg = sandbox / "_gpt_image_config.json"
        if _gpt_img_cfg.exists():
            user_msg += f"""
## 可用工具：GPT Image 示意图生成
工作区有 `_utils/gpt_image.py` 工具，可以生成学术论文示意图（场景图、技术路线图等）。
调用方式：
```bash
PYTHON=$(command -v python3)"""

        # 写入指令文件
        instruction_file = sandbox / "_agent_instruction.txt"
        instruction = "\n".join(context_parts) + "\n\n" + user_msg
        instruction_file.write_text(instruction, encoding="utf-8")

        # 使用 Queue 收集输出
        queue = asyncio.Queue()

        def on_output_sse(line):
            lf = line
            try:
                with open(str(sandbox / "_editor_agent_log.jsonl"), "a", encoding="utf-8") as f:
                    f.write(lf + "\n")
            except Exception:
                pass
            if len(lf) > 500:
                lf = lf[:500] + "\n"
            queue.put_nowait(lf)

        async def _run_agent():
            max_attempts = 2
            for attempt in range(max_attempts):
                try:
                    result = await asyncio.wait_for(
                        claude_runner.run_skill(
                            skill_name="editor-agent",
                            arguments={"instruction": instruction},
                            cwd=str(sandbox),
                            workflow_id=wf_id,
                            on_output=on_output_sse,
                            inactivity_timeout=600,
                        ),
                        timeout=2400,
                    )
                    if result.get("return_code") == 1 and attempt < max_attempts - 1:
                        queue.put_nowait(json.dumps({"type": "progress", "message": f"⚠️ 第 {attempt + 1} 次执行失败，自动重试..."}))
                        if sandbox.exists():
                            shutil.rmtree(str(sandbox), ignore_errors=True)
                        _copy_workspace_to_sandbox(ws, sandbox)
                        continue
                    return result
                except asyncio.TimeoutError:
                    if attempt < max_attempts - 1:
                        queue.put_nowait(json.dumps({"type": "progress", "message": "⚠️ 执行超时（40分钟），自动重试..."}))
                        if sandbox.exists():
                            shutil.rmtree(str(sandbox), ignore_errors=True)
                        _copy_workspace_to_sandbox(ws, sandbox)
                        continue
                    return {"return_code": -1, "result": "执行超时（重试后仍失败），任务可能太复杂，建议拆分成小步骤"}
                except Exception as e:
                    return {"return_code": -1, "result": "执行失败: " + str(e)}
            return {"return_code": -1, "result": "执行失败: 达到最大重试次数"}

        agent_task = asyncio.create_task(_run_agent())

        try:
            while True:
                if agent_task.done():
                    # 排空队列
                    while not queue.empty():
                        try:
                            line = queue.get_nowait()
                            yield f"data: {line}\n\n"
                        except asyncio.QueueEmpty:
                            break
                    break
                try:
                    line = await asyncio.wait_for(queue.get(), timeout=5.0)
                    yield f"data: {line}\n\n"
                except asyncio.TimeoutError:
                    yield f"data: {json.dumps({'type': 'heartbeat'})}\n\n"
                    continue
                except asyncio.CancelledError:
                    break

            result = agent_task.result()

            # 计算 diff
            diffs = _diff_directories(ws, sandbox)
            success = result.get("return_code", -1) == 0
            summary = result.get("result", "")

            # 保存对话
            history = _load_chat(ws)
            history.append({"role": "user", "content": req.message})

            diff_details = []
            for d in diffs:
                before_text = d.get("before", "")
                after_text = d.get("after", "")
                before_lines = len(before_text.split("\n")) if before_text else 0
                after_lines = len(after_text.split("\n")) if after_text else 0
                action_icon = "🆕" if d["action"] == "created" else "✏️"
                line_delta = after_lines - before_lines
                delta_str = f"+{line_delta}" if line_delta > 0 else str(line_delta)
                change_desc = f"{action_icon} {d['path']} ({delta_str} 行, {len(after_text)} 字符)" if d["action"] == "modified" else f"{action_icon} {d['path']}"
                diff_details.append(change_desc)

            files_summary = "\n".join(diff_details) if diff_details else "\n[无文件变更]"
            history.append({"role": "ai", "content": f"{summary}\n\n修改详情:\n{files_summary}"})

            try:
                _save_chat(ws, history[-_CHAT_WINDOW_SIZE:])
                if len(history) > _CHAT_WINDOW_SIZE:
                    history = await _maybe_compact_chat(ws, history)
            except Exception as e:
                log.warning("Agent chat compaction failed: %s", e)

            # 计算 diff 元数据
            diffs_meta = []
            for d in diffs:
                diffs_meta.append({
                    "path": d["path"],
                    "before": d.get("before", "")[:1000],
                    "after": d.get("after", "")[:1000],
                    "action": d["action"],
                    "binary": d.get("binary", False),
                })

            # 自动应用小修改
            auto_applied = False
            if success and diffs and len(diffs) <= 10:
                backup_dir = ws / "_editor_backup"
                backup_dir.mkdir(parents=True, exist_ok=True)
                created_files = []

                for d in diffs:
                    if d["action"] == "created":
                        created_files.append(d["path"])
                    elif d["action"] == "modified":
                        orig_file = ws / d["path"]
                        if orig_file.exists():
                            backup_file = backup_dir / d["path"]
                            backup_file.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(str(orig_file), str(backup_file))

                # 复制沙盒文件到工作区
                for d in diffs:
                    src = sandbox / d["path"]
                    dst = ws / d["path"]
                    if src.exists():
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(str(src), str(dst))

                # 记录创建的文件
                if created_files:
                    (backup_dir / "_created_files.json").write_text(
                        json.dumps(created_files), encoding="utf-8",
                    )

                auto_applied = True
                log.info("Auto-applied %d files for %s", len(diffs), wf_id)

                # 保存系统消息
                history.append({
                    "role": "system",
                    "content": f"[已自动应用修改: {', '.join(d['path'] for d in diffs)}]",
                })
                _save_chat(ws, history[-_CHAT_WINDOW_SIZE:])

            # 如果自动应用了，清理沙盒
            if auto_applied and sandbox.exists():
                shutil.rmtree(str(sandbox), ignore_errors=True)
                log.info("Sandbox cleaned after auto-apply for %s", wf_id)

            # 自动编译（如果是 LaTeX 项目）
            auto_compiled = False
            if auto_applied and (ws / "paper" / "main.tex").exists():
                try:
                    compile_result = await compile_paper(wf_id)
                    auto_compiled = compile_result.get("success", False)
                except Exception:
                    pass

            # 写入 agent 日志
            _agent_log = []
            try:
                log_file = ws / "_editor_agent_log.jsonl"
                if log_file.exists():
                    all_lines = log_file.read_text(encoding="utf-8").splitlines()
                    _agent_log = all_lines[-30:]
            except Exception:
                pass

            yield f"data: {json.dumps({'type': 'success', 'summary': summary, 'diffs': diffs_meta, 'has_full_diffs': bool(diffs), 'auto_applied': auto_applied, 'auto_compiled': auto_compiled, 'logs': _agent_log})}\n\n"

        except Exception as exc:
            log.exception("Agent stream error")
            yield f"data: {json.dumps({'type': 'error', 'message': 'Agent 内部错误: ' + str(exc)})}\n\n"
            if sandbox.exists():
                shutil.rmtree(str(sandbox), ignore_errors=True)
            try:
                queue.put_nowait(None)
            except Exception:
                pass

    async with lock:
        return StreamingResponse(_stream(), media_type="text/event-stream")


# ---------------------------------------------------------------------------
# Agent apply / discard / undo / stop / check
# ---------------------------------------------------------------------------

@router.post("/{wf_id}/ai-agent-apply")
async def ai_agent_apply(wf_id: str, req: AiAgentApplyRequest):
    """用户确认后，把选中的文件从沙盒复制到真实目录"""
    ws = _ws(wf_id)
    sandbox = ws / "_editor_sandbox"
    if not sandbox.exists():
        raise HTTPException(400, "沙盒不存在，可能已过期。请重新执行 Agent。")

    applied = []
    for path in req.paths:
        file_path = _safe(ws, path)
        src = sandbox / path
        if src.exists():
            file_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(src), str(file_path))
            applied.append(path)

    # 保存对话
    history = _load_chat(ws)
    history.append({"role": "user", "content": f"[已应用 Agent 修改: {', '.join(applied)}]"})
    _save_chat(ws, history[-_CHAT_WINDOW_SIZE:])
    if len(history) > _CHAT_WINDOW_SIZE:
        await _maybe_compact_chat(ws, history)

    # 清理沙盒和日志
    try:
        shutil.rmtree(str(sandbox), ignore_errors=True)
    except Exception:
        pass
    try:
        (ws / "_editor_agent_log.jsonl").unlink(missing_ok=True)
    except Exception:
        pass

    return {"ok": True, "applied": applied}


@router.post("/{wf_id}/ai-agent-discard")
async def ai_agent_discard(wf_id: str):
    """用户放弃修改，清理沙盒 + 日志"""
    ws = _ws(wf_id)
    sandbox = ws / "_editor_sandbox"
    if sandbox.exists():
        shutil.rmtree(str(sandbox), ignore_errors=True)
    try:
        (ws / "_editor_agent_log.jsonl").unlink(missing_ok=True)
    except Exception:
        pass
    return {"ok": True}


@router.post("/{wf_id}/ai-agent-undo")
async def ai_agent_undo(wf_id: str):
    """撤回自动应用的修改，从 _editor_backup/ 恢复原文件，删除新建的文件"""
    ws = _ws(wf_id)
    backup_dir = ws / "_editor_backup"
    if not backup_dir.exists():
        raise HTTPException(400, "没有可撤回的修改（备份不存在）")

    restored = []

    # 删除新创建的文件
    created_list_file = backup_dir / "_created_files.json"
    if created_list_file.exists():
        try:
            created_files = json.loads(created_list_file.read_text(encoding="utf-8"))
            for f in created_files:
                target = ws / f
                if target.exists():
                    target.unlink()
                    restored.append(f"deleted: {f}")
        except Exception:
            pass

    # 恢复备份文件
    for backup_file in sorted(backup_dir.rglob("*")):
        if backup_file.is_file() and backup_file.name != "_created_files.json":
            rel = backup_file.relative_to(backup_dir)
            dst = ws / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(backup_file), str(dst))
            restored.append(str(rel).replace("\\", "/"))

    # 清理备份目录
    shutil.rmtree(str(backup_dir), ignore_errors=True)

    # 保存系统消息
    history = _load_chat(ws)
    history.append({"role": "system", "content": f"[用户撤回了修改: {', '.join(restored)}]"})
    _save_chat(ws, history)

    return {"ok": True, "restored": restored}


@router.post("/{wf_id}/ai-agent-stop")
async def ai_agent_stop(wf_id: str):
    """停止正在运行的 Agent"""
    from services.claude_runner import claude_runner
    claude_runner.cancel("editor_" + wf_id)
    return {"ok": True}


@router.get("/{wf_id}/ai-agent-check")
async def ai_agent_check(wf_id: str, log_offset: int = 0):
    """检查沙盒是否有未应用的 diff + 是否有可撤回的备份 + 返回增量日志"""
    ws = _ws(wf_id)
    sandbox = ws / "_editor_sandbox"
    backup_dir = ws / "_editor_backup"

    can_undo = backup_dir.exists()
    applied_files = []
    if backup_dir.exists():
        for bf in sorted(backup_dir.rglob("*")):
            if bf.is_file() and bf.name != "_created_files.json":
                rel = str(bf.relative_to(backup_dir)).replace("\\", "/")
                applied_files.append("✏️ " + rel)

    created_list = backup_dir / "_created_files.json" if backup_dir.exists() else None
    if created_list and created_list.exists():
        try:
            created = json.loads(created_list.read_text(encoding="utf-8"))
            for f in created:
                applied_files.append("🆕 " + f)
        except Exception:
            pass

    # 检查是否正在运行
    running = False
    if hasattr(ai_agent_endpoint, "_locks"):
        lock = ai_agent_endpoint._locks.get(wf_id)
        if lock and lock.locked():
            running = True

    # 增量日志
    logs = []
    new_offset = log_offset
    agent_log_file = ws / "_editor_agent_log.jsonl"
    if agent_log_file.exists():
        try:
            all_lines = agent_log_file.read_text(encoding="utf-8").splitlines()
            new_offset = len(all_lines)
            logs = all_lines[log_offset:]
            if len(logs) > 50:
                logs = logs[-50:]
        except Exception:
            pass

    diffs = []
    if sandbox.exists():
        diffs = _diff_directories(ws, sandbox)
        for d in diffs:
            d.pop("before", None)
            d.pop("after", None)

    return {
        "diffs": diffs,
        "running": running,
        "can_undo": can_undo,
        "applied_files": applied_files,
        "logs": logs,
        "log_offset": new_offset,
    }


# ---------------------------------------------------------------------------
# Sandbox helpers
# ---------------------------------------------------------------------------

def _copy_workspace_to_sandbox(ws: Path, sandbox: Path):
    """复制工作区到沙盒，跳过大文件和系统目录"""
    import time

    skip_names = {"_editor_sandbox", "node_modules", ".git", "_editor_backup", "__pycache__"}
    for src_file in sorted(ws.rglob("*")):
        if not src_file.is_file():
            continue
        rel = src_file.relative_to(ws)
        if any(part.startswith(".") or part in skip_names for part in rel.parts):
            continue
        if src_file.name in {"_editor_chat.json", "_editor_chat_summary.txt"}:
            continue
        # 跳过大文件
        if src_file.stat().st_size > 50000000:
            continue

        dst = sandbox / rel
        dst.parent.mkdir(parents=True, exist_ok=True)

        # 带重试的复制（Windows 文件锁问题）
        for attempt in range(3):
            try:
                shutil.copy2(str(src_file), str(dst))
                break
            except PermissionError:
                log.warning("Permission denied copying %s, retrying in 2s...", src_file)
                time.sleep(2)
            except Exception:
                log.error("Permission denied copying %s after 3 attempts, skipping", src_file)
                break


def _diff_directories(ws: Path, sandbox: Path) -> list[dict]:
    """对比原目录和沙盒，返回差异文件列表（文本文件比较内容，二进制文件比较存在性和大小）"""
    skip_exts = {".log", ".db", ".aux", ".toc", ".blg", ".pyo", ".dll", ".pyc",
                 ".exe", ".bbl", ".so", ".xdv", ".out", ".fdb_latexmk", ".synctex.gz"}
    binary_exts = {".xlsx", ".webp", ".png", ".gif", ".svg", ".jpg", ".xls", ".bmp", ".jpeg", ".pdf"}
    skip_dirs = {"_editor_sandbox", "_utils", "_templates", ".git", "__pycache__"}

    diffs = []
    for sandbox_file in sorted(sandbox.rglob("*")):
        if not sandbox_file.is_file():
            continue
        rel = sandbox_file.relative_to(sandbox)
        rel_str = str(rel).replace("\\", "/")
        if any(part.startswith(".") or part in skip_dirs for part in rel.parts):
            continue
        if sandbox_file.suffix.lower() in skip_exts:
            continue

        original = ws / rel

        # 二进制文件：只比较存在性和大小
        if sandbox_file.suffix.lower() in binary_exts:
            if not original.exists():
                diffs.append({"path": rel_str, "before": "", "after": f"[binary: {sandbox_file.stat().st_size} bytes]",
                              "action": "created", "binary": True})
            elif abs(original.stat().st_size - sandbox_file.stat().st_size) > 100:
                diffs.append({"path": rel_str, "before": f"[binary: {original.stat().st_size} bytes]",
                              "after": f"[binary: {sandbox_file.stat().st_size} bytes]",
                              "action": "modified", "binary": True})
            continue

        # 文本文件：比较内容
        if not original.exists():
            try:
                after_content = sandbox_file.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                after_content = ""
            diffs.append({"path": rel_str, "before": "", "after": after_content, "action": "created"})
            continue

        try:
            before_content = original.read_text(encoding="utf-8")
            after_content = sandbox_file.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue

        if before_content != after_content:
            diffs.append({"path": rel_str, "before": before_content, "after": after_content, "action": "modified"})

    return diffs


# ---------------------------------------------------------------------------
# Context builders
# ---------------------------------------------------------------------------

def _build_latex_context(ws: Path, current_file: str) -> str:
    """构建 LaTeX 模式的上下文（.tex/.bib 文件）— 带总长度限制防止 prompt 过大"""
    import re

    ctx = ""
    MAX_CTX = 80000

    # 加入图片描述
    img_descs = _load_image_descriptions(ws)
    if img_descs:
        ctx += "\n## 图片内容描述（由 vision AI 识别，你已经知道这些图片的内容）\n"
        for img_path, desc in img_descs.items():
            ctx += f"\n--- {img_path} ---\n{desc}\n"

    # 加入最近的脚本运行结果
    script_output = ws / "_script_output.txt"
    if script_output.exists():
        try:
            so_text = script_output.read_text(encoding="utf-8")
            ctx += f"\n--- 最近脚本运行结果 ---\n{so_text[:3000]}\n"
            if len(so_text) > 3000:
                ctx += "\n... (truncated)\n"
        except Exception:
            pass

    # 论文章节结构映射
    sections_dir = ws / "paper" / "sections"
    if sections_dir.exists():
        ctx += "\n## 论文文件结构映射\n"
        ctx += "main.tex 通过 \\input{} 引用以下章节文件：\n"
        section_map = {}
        for tex in sorted(sections_dir.glob("*.tex")):
            rel = str(tex.relative_to(ws)).replace("\\", "/")
            try:
                head = tex.read_text(encoding="utf-8", errors="ignore")[:500]
                title_match = re.search(r"\\(?:chapter|section)\{([^}]+)\}", head)
                title = title_match.group(1) if title_match else "(未找到标题)"
            except Exception:
                title = "(读取失败)"
            chars = tex.stat().st_size
            section_map[rel] = title
            ctx += f"- `{rel}` → {title} ({chars} 字符)\n"

    # 优先级文件：main.tex, references.bib, 当前文件, 各 section
    priority_files = ["paper/main.tex", "paper/references.bib"]
    if current_file and current_file not in priority_files:
        priority_files.append(current_file)

    for subpath in priority_files:
        fp = ws / subpath
        if fp.exists() and fp.suffix.lower() in (".tex", ".bib", ".md"):
            try:
                file_text = fp.read_text(encoding="utf-8", errors="ignore")
                ctx += f"\n## {subpath}\n"
                ctx += file_text[:200] + "\n... (上下文已截断，请用 Read 工具查看完整内容)\n" if len(file_text) > 200 else file_text + "\n"
            except Exception:
                pass

    # 各 section 文件内容（截断到合理长度）
    if sections_dir.exists():
        remaining = MAX_CTX - len(ctx)
        for tex_file in sorted(sections_dir.glob("*.tex")):
            rel = str(tex_file.relative_to(ws)).replace("\\", "/")
            if rel == current_file:
                continue  # 当前文件已在上面读取
            try:
                file_text = tex_file.read_text(encoding="utf-8", errors="ignore")
                ctx += f"\n## {rel}\n{file_text}\n"
                if len(ctx) > MAX_CTX:
                    ctx = ctx[:MAX_CTX] + "\n... (后续章节已省略，请用 Read 工具按需查看)\n"
                    break
            except Exception:
                pass

    # 参考文献
    bib_file = ws / "paper" / "references.bib"
    if bib_file.exists():
        try:
            bib_text = bib_file.read_text(encoding="utf-8", errors="ignore")
            ctx += f"\n## paper/references.bib\n{bib_text[:200]}\n"
            if len(bib_text) > 200:
                ctx += "\n... (已截断)\n"
        except Exception:
            pass

    # figures 目录下的 .tex 文件
    figures_dir = ws / "figures"
    if figures_dir.exists():
        for ctx_file in sorted(figures_dir.glob("*.tex")):
            if len(ctx) > MAX_CTX:
                break
            try:
                ctx_text = ctx_file.read_text(encoding="utf-8", errors="ignore")
                rel = str(ctx_file.relative_to(ws)).replace("\\", "/")
                ctx += f"\n## {rel}\n{ctx_text}\n"
            except Exception:
                pass

    # 特殊 JSON 文件
    for jf in ("PAPER_PLAN.md", "RESULTS.md", "experiment_results.md", "PROBLEM_ANALYSIS.md",
                "user_data", "figures"):
        jpath = ws / jf
        if jpath.exists() and jpath.suffix == ".json":
            try:
                jcontent = jpath.read_text(encoding="utf-8", errors="ignore")
                ctx += f"\n## {jf}\n{jcontent[:2000]}\n"
            except Exception:
                pass

    return ctx


def _build_python_context(ws: Path, current_file: str) -> str:
    """构建 Python 模式的上下文 — 带总长度限制"""
    ctx = ""
    MAX_CTX = 60000

    # 工具库
    utils_dir = ws / "_utils"
    if utils_dir.exists():
        for util_name in ("plot_utils.py", "stats_utils.py"):
            util_file = utils_dir / util_name
            if util_file.exists():
                try:
                    src = util_file.read_text(encoding="utf-8")
                    ctx += f"\n--- 可用工具库: {util_name} ---\n{src}\n"
                except Exception:
                    pass

    # 当前 Python 文件
    if current_file and current_file.endswith(".py"):
        py_file = ws / current_file
        if py_file.exists():
            try:
                rel = str(py_file.relative_to(ws)).replace("\\", "/")
                ctx += f"\n## {rel}\n{py_file.read_text(encoding='utf-8', errors='ignore')}\n"
            except Exception:
                pass

    # 其他 .py 文件（排除 __pycache__ 和 _templates）
    for py_file in sorted(ws.rglob("*.py")):
        if len(ctx) > MAX_CTX:
            ctx += "\n... (后续 .py 文件已省略)\n"
            break
        rel = str(py_file.relative_to(ws)).replace("\\", "/")
        if "__pycache__" in rel or "_templates" in rel:
            continue
        if rel == current_file:
            continue
        try:
            ctx += f"\n## {rel}\n{py_file.read_text(encoding='utf-8', errors='ignore')}\n"
        except Exception:
            pass

    # 数据文件预览
    user_data_dir = ws / "user_data"
    if user_data_dir.exists():
        ctx += "\n## 数据文件预览\n"
        for data_file in sorted(user_data_dir.iterdir()):
            if not data_file.is_file():
                continue
            ext = data_file.suffix.lower()
            try:
                if ext == ".csv":
                    lines = data_file.read_text(encoding="utf-8", errors="ignore").split("\n")
                    content = "\n".join(lines[:6])  # header + 5 rows
                    ctx += f"\n--- {data_file.name} (前5行) ---\n{content}\n"
                elif ext == ".json":
                    content = data_file.read_text(encoding="utf-8", errors="ignore")
                    ctx += f"\n--- {data_file.name} (前2000字符) ---\n{content[:2000]}\n"
                elif ext in (".xlsx", ".xls"):
                    ctx += f"\n--- {data_file.name} (Excel文件, {data_file.stat().st_size} bytes) ---\n"
            except Exception:
                ctx += f"\n--- {data_file.name} ({data_file.stat().st_size} bytes) ---\n"

    # figures 目录下的 JSON 文件
    figures_dir = ws / "figures"
    if figures_dir.exists():
        for jf in sorted(figures_dir.glob("*.json")):
            if len(ctx) > MAX_CTX:
                break
            try:
                ctx += f"\n--- {jf.name} ---\n{jf.read_text(encoding='utf-8', errors='ignore')[:3000]}\n"
            except Exception:
                pass

    # 特殊 md 文件
    for md_name in ("RESULTS.md", "MODELING_REPORT.md", "PROBLEM_ANALYSIS.md"):
        md_file = ws / md_name
        if md_file.exists():
            try:
                ctx += f"\n## {md_name}\n{md_file.read_text(encoding='utf-8', errors='ignore')}\n"
            except Exception:
                pass

    return ctx


def _build_cross_context(ws: Path, current_file: str, primary: str) -> str:
    """构建跨角色的轻量上下文 — 只给关键 .md 文件和文件名列表，不给完整源码。

    Python 主角色时：补充论文结构信息（section 文件名和标题）
    LaTeX 主角色时：补充 Python 脚本文件名列表
    """
    ctx = ""

    if primary == "python":
        # LaTeX 概览
        sections_dir = ws / "paper" / "sections"
        if sections_dir.exists():
            ctx += "\n## 论文章节概览（只读参考，详细内容请切换到 LaTeX 模式）\n"
            for tex in sorted(sections_dir.glob("*.tex")):
                rel = str(tex.relative_to(ws)).replace("\\", "/")
                try:
                    head = tex.read_text(encoding="utf-8", errors="ignore")[:300]
                    import re
                    title_match = re.search(r"\\(?:chapter|section)\{([^}]+)\}", head)
                    title = title_match.group(1) if title_match else ""
                    ctx += f"- `{rel}` → {title}\n" if title else f"- `{rel}`\n"
                except Exception:
                    pass

    elif primary == "latex":
        # Python 脚本概览
        py_files = sorted(ws.glob("*.py"))
        if py_files:
            ctx += "\n## 可用 Python 脚本（只读参考，详细内容请切换到 Python 模式）\n"
            for py in py_files:
                if "__pycache__" in str(py) or "_templates" in str(py):
                    continue
                ctx += f"- `{py.name}` ({py.stat().st_size} bytes)\n"

    # 数据文件
    user_data_dir = ws / "user_data"
    if user_data_dir.exists():
        ctx += "\n## 数据文件\n"
        for f in sorted(user_data_dir.iterdir()):
            if f.is_file():
                ctx += f"- `{f.name}`\n"

    return ctx


# ---------------------------------------------------------------------------
# Run Python script
# ---------------------------------------------------------------------------

class RunScriptRequest(BaseModel):
    path: str


@router.post("/{wf_id}/run-script")
async def run_script(wf_id: str, req: RunScriptRequest):
    """运行 Python 脚本"""
    import asyncio
    import os
    import time

    ws = _ws(wf_id)
    if not req.path.endswith(".py"):
        raise HTTPException(400, "只能运行 .py 文件")

    fp = _safe(ws, req.path)
    if not fp.exists():
        raise HTTPException(404, "文件不存在: " + req.path)

    # 每个工作流一个锁
    if not hasattr(run_script, "_locks"):
        run_script._locks = {}
    if wf_id not in run_script._locks:
        run_script._locks[wf_id] = asyncio.Lock()
    lock = run_script._locks[wf_id]
    if lock.locked():
        return {"exit_code": -1, "stdout": "", "stderr": "", "duration_ms": 0, "changed_files": [],
                "message": "已有脚本正在运行，请稍候..."}

    async def _do_run():
        from services.claude_runner import _detect_python

        python_bin = _detect_python()
        if not python_bin:
            return {"exit_code": -1, "stdout": "", "stderr": "未找到 Python 环境。请安装 Python 或在设置中配置路径。",
                    "duration_ms": 0, "changed_files": []}

        # 构建环境变量
        env = os.environ.copy()
        utils_dir = ws / "_utils"
        if utils_dir.exists():
            existing = env.get("PYTHONPATH", "")
            env["PYTHONPATH"] = str(utils_dir) + (env.get("pathsep", ";") if existing else "") + existing
        env["MPLBACKEND"] = "Agg"

        figures_dir = ws / "figures"
        figures_dir.mkdir(parents=True, exist_ok=True)

        # 记录 figures 目录的修改时间
        before_mtimes = {}
        if figures_dir.exists():
            for f in figures_dir.iterdir():
                if f.is_file():
                    before_mtimes[f.name] = f.stat().st_mtime

        start = time.time()
        try:
            r = subprocess.run(
                [python_bin, str(fp)], cwd=str(ws),
                capture_output=True, text=True, timeout=1800,
                encoding="utf-8", errors="replace", env=env,
            )
            duration_ms = int((time.time() - start) * 1000)
            stdout = r.stdout or ""
            stderr = r.stderr or ""
            exit_code = r.returncode
        except subprocess.TimeoutExpired:
            duration_ms = 1800000
            return {"exit_code": -1, "stdout": "", "stderr": "脚本执行超时（1800秒限制）",
                    "duration_ms": duration_ms, "changed_files": []}
        except FileNotFoundError:
            return {"exit_code": -1, "stdout": "", "stderr": f"Python 不存在: {python_bin}",
                    "duration_ms": 0, "changed_files": []}

        # 检测新增/修改的文件
        changed_files = []
        if figures_dir.exists():
            for f in figures_dir.iterdir():
                if f.is_file():
                    old_mtime = before_mtimes.get(f.name, 0)
                    if f.stat().st_mtime > old_mtime:
                        changed_files.append("figures/" + f.name)

        # 构建脚本运行日志
        script_log = f"=== {req.path} 运行结果 ===\n"
        script_log += f"退出码: {exit_code} | 耗时: {duration_ms}ms\n\n"
        script_log += "--- stdout ---\n"
        script_log += stdout[-5000:] if len(stdout) > 5000 else stdout
        script_log += "\n"
        if stderr:
            script_log += "\n--- stderr ---\n"
            script_log += stderr[-2000:] if len(stderr) > 2000 else stderr
            script_log += "\n"
        if changed_files:
            script_log += "\n--- 生成文件 ---\n"
            script_log += "\n".join(changed_files)

        # 保存脚本输出到文件（供 AI edit 参考）
        try:
            (ws / "_script_output.txt").write_text(script_log[-3000:], encoding="utf-8")
        except Exception:
            pass

        return {"exit_code": exit_code, "stdout": stdout, "stderr": stderr,
                "duration_ms": duration_ms, "changed_files": changed_files}

    async with lock:
        try:
            loop = asyncio.get_event_loop()
            result = await loop.run_in_executor(None, lambda: asyncio.run(_do_run()))
            return result
        except Exception as e:
            return {"exit_code": -1, "stdout": "", "stderr": str(e), "duration_ms": 0, "changed_files": []}


# ---------------------------------------------------------------------------
# Image descriptions
# ---------------------------------------------------------------------------

def _load_image_descriptions(ws: Path) -> dict:
    f = ws / "_image_descriptions.json"
    if f.exists():
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _save_image_description(ws: Path, path: str, description: str):
    descs = _load_image_descriptions(ws)
    descs[path] = description
    (ws / "_image_descriptions.json").write_text(
        json.dumps(descs, ensure_ascii=False, indent=2), encoding="utf-8",
    )


@router.post("/{wf_id}/describe-image")
async def describe_image_endpoint(wf_id: str, path: str):
    """手动触发图片描述（用于已有图片或 PDF 转图片）"""
    ws = _ws(wf_id)
    fp = _safe(ws, path)
    if not fp.exists():
        raise HTTPException(404, "File not found: " + path)

    try:
        from services.llm_client import describe_image
        desc = await describe_image(str(fp), context="论文图表文件: " + fp.name)
        if desc:
            _save_image_description(ws, path, desc)
            return {"ok": True, "path": path, "description": desc}
        return {"ok": False, "message": "Vision API 未返回描述，请检查 editor_ai 的 API 配置是否支持多模态"}
    except Exception as e:
        return {"ok": True, "path": path, "description": str(e)}


# ---------------------------------------------------------------------------
# Chat history (persisted per workspace)
# ---------------------------------------------------------------------------

_CHAT_WINDOW_SIZE = 20


def _load_chat(ws: Path) -> list:
    """加载最近的对话记录（滑动窗口内的原始消息）"""
    f = ws / "_editor_chat.json"
    if f.exists():
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            pass
    return []


def _load_chat_summary(ws: Path) -> str:
    """加载对话压缩摘要"""
    f = ws / "_editor_chat_summary.txt"
    if f.exists():
        try:
            return f.read_text(encoding="utf-8").strip()
        except Exception:
            pass
    return ""


def _save_chat(ws: Path, history: list):
    """保存对话记录，超过窗口大小时触发压缩"""
    (ws / "_editor_chat.json").write_text(
        json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8",
    )


def _save_chat_summary(ws: Path, summary: str):
    (ws / "_editor_chat_summary.txt").write_text(summary, encoding="utf-8")


async def _maybe_compact_chat(ws: Path, history: list) -> list:
    """如果对话历史超过窗口大小，压缩旧消息为摘要，只保留最近的。

    策略：类似 Claude Code 的 compaction —
    - 最近 N 条消息保留原样
    - 更早的消息压缩成摘要
    """
    if len(history) <= _CHAT_WINDOW_SIZE:
        return history

    old_messages = history[:-_CHAT_WINDOW_SIZE]
    recent_messages = history[-_CHAT_WINDOW_SIZE:]

    # 构建旧消息的文本
    old_text = ""
    for h in old_messages:
        role_label = "用户" if h.get("role") == "user" else "AI"
        content = h.get("content", "")
        if len(content) > 500:
            content = content[:500] + "..."
        old_text += f"{role_label}: {content}\n"

    existing_summary = _load_chat_summary(ws)

    compress_prompt = "你是一个对话压缩助手。请将以下对话历史压缩成一段简洁的摘要（中文，300-500字）。\n保留：用户的关键修改指令、AI 做了哪些文件修改、重要的决策和偏好。\n丢弃：闲聊、重复内容、错误信息。\n"
    if existing_summary:
        compress_prompt += f"## 之前的摘要\n{existing_summary}\n\n"
    compress_prompt += f"## 需要压缩的新对话\n{old_text}\n"
    compress_prompt += "请输出更新后的完整摘要（合并之前的摘要和新对话的关键信息）："

    try:
        from services.llm_client import call_llm
        new_summary = await call_llm("editor_ai", compress_prompt, timeout=30)

        if len(new_summary) > 1500:
            new_summary = new_summary[:1500]
        _save_chat_summary(ws, new_summary)
        log.info("Chat compacted: %d old messages -> summary (%d chars), keeping %d recent",
                 len(old_messages), len(new_summary), len(recent_messages))
    except Exception as e:
        log.warning("Chat compaction failed (non-fatal): %s", e)

    _save_chat(ws, recent_messages)
    return recent_messages


@router.get("/{wf_id}/chat-history")
async def get_chat_history(wf_id: str):
    """获取对话历史"""
    ws = _ws(wf_id)
    history = _load_chat(ws)

    # 加入摘要作为第一条
    summary = _load_chat_summary(ws)
    if summary:
        history = [{"role": "system", "content": f"📋 之前的对话摘要：\n{summary}"}] + history

    return history


@router.delete("/{wf_id}/chat-history")
async def clear_chat_history(wf_id: str):
    """清空对话历史"""
    ws = _ws(wf_id)
    for fname in ("_editor_chat.json", "_editor_chat_summary.txt"):
        f = ws / fname
        if f.exists():
            f.unlink()
    return {"ok": True}
