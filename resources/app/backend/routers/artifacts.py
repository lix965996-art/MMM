"""模块级文件读取 + 用户文件上传 + 在线编辑"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, HTTPException, UploadFile, File, Form
from fastapi.responses import FileResponse
from pydantic import BaseModel

from services.state_store import get_db

log = logging.getLogger(__name__)


class ArtifactUpdateBody(BaseModel):
    content: str


def _extract_text_from_file(file_path: Path) -> Optional[str]:
    """Extract text content from PDF, DOCX, or image files."""
    ext = file_path.suffix.lower()

    if ext == '.pdf':
        # Try PyPDF2 first
        try:
            from PyPDF2 import PdfReader
            reader = PdfReader(str(file_path))
            text = "\n".join(page.extract_text() or '' for page in reader.pages)
            if text.strip():
                return text.strip()
        except ImportError:
            pass
        # Fallback to pdftotext CLI
        try:
            import subprocess
            result = subprocess.run(
                ['pdftotext', str(file_path), '-'],
                capture_output=True, text=True, timeout=30
            )
            if result.returncode == 0 and result.stdout.strip():
                return result.stdout.strip()
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass
        return None

    if ext in ('.docx', '.doc'):
        try:
            from docx import Document
            from docx.opc.constants import RELATIONSHIP_TYPE as RT
            doc = Document(str(file_path))
            parts = []

            for para in doc.paragraphs:
                text = para.text.strip()
                # Check if paragraph contains images
                has_image = any(
                    run.element.findall('.//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}drawing')
                    or run.element.findall('.//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}pict')
                    for run in para.runs
                )
                if text:
                    parts.append(text)
                if has_image:
                    parts.append('[图片]')

            for table in doc.tables:
                rows = []
                for row in table.rows:
                    cells = [cell.text.strip() for cell in row.cells]
                    rows.append(' | '.join(cells))
                if rows:
                    parts.append('\n'.join(rows))
            text = '\n\n'.join(parts)
            if text.strip():
                return text.strip()
        except ImportError:
            log.warning('python-docx not installed, cannot extract text from %s', file_path.name)
        except Exception as e:
            log.warning('Failed to extract text from %s: %s', file_path.name, e)
        return None

    if ext in ('.txt', '.md'):
        try:
            return file_path.read_text(encoding='utf-8', errors='replace').strip() or None
        except Exception as e:
            log.warning('Text extraction failed for %s: %s', file_path.name, e)
        return None

    return None


router = APIRouter(prefix="/api/workflows/{wf_id}/artifacts", tags=["artifacts"])

ALLOWED_EXTENSIONS = frozenset({
    '.tar', '.mat', '.svg', '.sqlite', '.jpg', '.tiff', '.webp', '.nc',
    '.ppt', '.7z', '.txt', '.gz', '.h5', '.npz', '.db', '.tex', '.json',
    '.pkl', '.rda', '.xls', '.npy', '.gif', '.docx', '.rtf', '.rds',
    '.xml', '.md', '.jpeg', '.feather', '.kml', '.pptx', '.dta', '.sqlite3',
    '.bib', '.shx', '.grib', '.bmp', '.toml', '.bat', '.geojson', '.R',
    '.ipynb', '.eps', '.dbf', '.pdf', '.kmz', '.prj', '.ico', '.yaml',
    '.sh', '.png', '.dat', '.py', '.tif', '.xlsx', '.tsv', '.parquet',
    '.csv', '.sas7bdat', '.sav', '.shp', '.hdf5', '.html', '.r', '.yml',
    '.doc', '.rar', '.zip', '.do', '.m', '.sty', '.cls',
})

MAX_UPLOAD_SIZE = 50 * 1024 * 1024  # 50MB


async def _get_workspace(wf_id: str) -> Path:
    db = await get_db()
    try:
        cur = await db.execute('SELECT workspace_dir FROM workflows WHERE id=?', (wf_id,))
        row = await cur.fetchone()
        if not row:
            raise HTTPException(404, 'Workflow not found')
        return Path(row['workspace_dir'])
    finally:
        await db.close()


@router.get('')
async def list_artifacts(wf_id: str):
    workspace = await _get_workspace(wf_id)
    if not workspace.exists():
        return []
    files = []
    skip_names = frozenset({'CLAUDE.md', 'EXECUTION_SUMMARY.txt', 'EXECUTION_SUMMARY.md'})
    skip_dirs = frozenset({
        'paper_backup', '_templates', '__pycache__', '_editor_sandbox',
        'paper-backup', '_tmp', '_references', 'node_modules', '_utils',
    })
    for p in sorted(workspace.rglob('*')):
        rel = p.relative_to(workspace)
        # Skip hidden files/dirs
        if any(part.startswith('.') for part in rel.parts):
            continue
        # Skip known directories
        if any(part in skip_dirs or part.startswith('paper_backup') or part.startswith('paper-backup')
               for part in rel.parts):
            continue
        if p.name in skip_names:
            continue
        if p.is_file():
            files.append({
                'path': str(rel).replace('\\', '/'),
                'size': p.stat().st_size,
                'modified': p.stat().st_mtime,
                'type': _file_type(p),
            })
    return files


@router.post('/upload')
async def upload_files(
    wf_id: str,
    files: List[UploadFile] = File(...),
    target_dir: Optional[str] = Form('user_data'),
):
    """上传用户文件（数据、图表、参考文献等）。
    target_dir 可选值：'user_data'（默认）、''（根目录）、'paper'、'figures'
    """
    workspace = await _get_workspace(wf_id)

    allowed_dirs = frozenset({'', 'paper', 'user_data', 'figures'})
    if target_dir not in allowed_dirs:
        raise HTTPException(400, f'无效的目标目录: {target_dir}，允许: {", ".join(sorted(allowed_dirs))}')

    upload_dir = workspace / target_dir if target_dir else workspace
    upload_dir.mkdir(parents=True, exist_ok=True)

    uploaded = []
    for f in files:
        # Sanitize filename
        name = Path(f.filename).name
        ext = Path(name).suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            raise HTTPException(400, f'不支持的文件类型: {ext}，允许: {", ".join(sorted(ALLOWED_EXTENSIONS))}')

        content = await f.read()
        if len(content) > MAX_UPLOAD_SIZE:
            raise HTTPException(400, f'文件 {name} 超过 50MB 限制')

        dest = upload_dir / name
        dest.write_bytes(content)
        rel_path = f'{target_dir}/{name}' if target_dir else name

        # Extract text from binary documents for searchability
        extracted_text = None
        if ext in ('.pdf', '.docx', '.doc'):
            extracted_text = _extract_text_from_file(dest)
            if extracted_text:
                txt_name = Path(name).stem + '_extracted.txt'
                txt_path = upload_dir / txt_name
                txt_path.write_text(extracted_text, encoding='utf-8')
                log.info('Extracted %d chars from %s -> %s', len(extracted_text), name, txt_name)

        uploaded.append({
            'path': rel_path,
            'size': len(content),
            'type': _file_type(dest),
        })

    return {'uploaded': uploaded, 'count': len(uploaded)}


EDITABLE_EXTENSIONS = frozenset({
    '.bib', '.csv', '.md', '.yml', '.json', '.txt', '.tex', '.yaml', '.py',
})


@router.put('/{path:path}')
async def update_artifact(wf_id: str, path: str, body: ArtifactUpdateBody):
    """更新（或创建）工作区中的文本文件。主要用于用户或在线编辑器保存的文本文件。"""
    workspace = await _get_workspace(wf_id)
    file_path = workspace / path

    # Path traversal protection
    try:
        file_path.resolve().relative_to(workspace.resolve())
    except ValueError:
        raise HTTPException(403, 'Access denied')

    ext = file_path.suffix.lower()
    if ext not in EDITABLE_EXTENSIONS:
        raise HTTPException(400, '只能编辑文本文件，' + f'当前支持: {ext}，' +
                            f'允许: {", ".join(sorted(EDITABLE_EXTENSIONS))}')

    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(body.content, encoding='utf-8')
    return {
        'path': path,
        'size': file_path.stat().st_size,
        'type': _file_type(file_path),
    }


@router.get('/export')
async def export_workspace(wf_id: str):
    """将工作区导出为 zip 文件，只包含用户需要的文件。"""
    import zipfile
    import tempfile

    workspace = await _get_workspace(wf_id)
    if not workspace.exists():
        raise HTTPException(404, 'Workspace not found')

    # Directories to include
    include_dirs = frozenset({'user_data', 'paper', 'code', 'figures'})
    include_root_exts = frozenset({'.json', '.xlsx', '.md', '.txt', '.csv', '.pdf'})
    skip_dirs = frozenset({
        'paper_backup', '__pycache__', '.git', 'paper-backup',
        '_tmp', '_references', '_utils', 'node_modules', '_templates',
    })
    skip_exts = frozenset({
        '.fls', '.pyc', '.blg', '.aux', '.out', '.fdb_latexmk',
        '.synctex.gz', '.lof', '.xdv', '.log', '.toc', '.lot',
    })
    skip_names = frozenset({
        'CLAUDE.md', 'EXECUTION_SUMMARY.txt', 'EXECUTION_SUMMARY.md',
        'ANALYSIS_SUMMARY.txt', 'MODELING_SUMMARY.txt',
    })

    # Create temp zip file
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix='.zip')
    with zipfile.ZipFile(tmp.name, 'w', zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(workspace.rglob('*')):
            if not p.is_file():
                continue
            rel = p.relative_to(workspace)
            parts = rel.parts

            # Skip directories
            if any(part in skip_dirs or part.startswith('paper_backup') or part.startswith('paper-backup')
                   for part in parts):
                continue

            # Skip specific files
            if p.name in skip_names:
                continue

            # Skip extensions
            if p.suffix.lower() in skip_exts:
                continue

            # Root-level files: only include specific extensions
            if len(parts) == 1:
                if p.suffix.lower() in include_root_exts:
                    zf.write(p, str(rel))
                continue

            # Files in subdirectories: only include if top dir is in include_dirs
            top_dir = parts[0]
            if top_dir in include_dirs:
                zf.write(p, str(rel))

    return FileResponse(
        tmp.name,
        filename=f'workspace_{wf_id}.zip',
        media_type='application/zip',
    )


@router.get('/{path:path}')
async def read_artifact(wf_id: str, path: str, raw: bool = False):
    """读取工作区中的文件。加 ?raw=true 返回原始文件。"""
    workspace = await _get_workspace(wf_id)

    # Support /raw suffix for raw file access
    if path.endswith('/raw'):
        path = path[:-4]
        raw = True

    file_path = workspace / path

    # Path traversal protection
    try:
        file_path.resolve().relative_to(workspace.resolve())
    except ValueError:
        raise HTTPException(403, 'Access denied')

    if not file_path.exists():
        raise HTTPException(404, 'File not found')

    # Raw file download
    if raw:
        return FileResponse(file_path, filename=file_path.name)

    ext = file_path.suffix.lower()
    if ext == '.pdf':
        return FileResponse(file_path, media_type='application/pdf')
    if ext in ('.png', '.jpg', '.jpeg', '.svg'):
        media = {
            'png': 'image/png',
            'jpg': 'image/jpeg',
            'jpeg': 'image/jpeg',
            'svg': 'image/svg+xml',
        }
        return FileResponse(file_path, media_type=media.get(ext.lstrip('.'), 'application/octet-stream'))
    if ext == '.json':
        try:
            content = file_path.read_text(encoding='utf-8')
            parsed = json.loads(content)
            return {'type': 'json', 'content': json.dumps(parsed, indent=2, ensure_ascii=False)}
        except (json.JSONDecodeError, ValueError):
            content = file_path.read_text(encoding='utf-8', errors='replace')
            return {'type': 'text', 'content': content}

    # Determine file type
    ft = _file_type(file_path)
    if ft == 'binary':
        from routers.editor import _extract_binary_preview
        preview = _extract_binary_preview(file_path)
        return {'type': 'binary', 'content': preview}

    # Text files: try multiple encodings
    raw_bytes = file_path.read_bytes()
    content = None
    for enc in ('utf-8', 'utf-8-sig', 'gbk', 'gb2312', 'gb18030', 'latin-1'):
        try:
            content = raw_bytes.decode(enc)
            break
        except (UnicodeDecodeError, LookupError):
            continue
    if content is None:
        content = raw_bytes.decode('latin-1')
    return {'type': ft, 'content': content}


def _file_type(p: Path) -> str:
    ext = p.suffix.lower()
    mapping = {
        '.md': 'markdown',
        '.tex': 'latex',
        '.json': 'json',
        '.pdf': 'pdf',
        '.py': 'python',
        '.txt': 'text',
        '.png': 'image',
        '.jpg': 'image',
        '.jpeg': 'image',
        '.svg': 'image',
        '.gif': 'image',
        '.bmp': 'image',
        '.webp': 'image',
        '.tif': 'image',
        '.tiff': 'image',
        '.bib': 'bibtex',
        '.csv': 'csv',
        **dict.fromkeys(
            ('.log', '.sh', '.yml', '.yaml', '.toml', '.r', '.m', '.cfg', '.ini'),
            'text',
        ),
    }
    binary_exts = frozenset({
        '.zip', '.rar', '.hdf5', '.so', '.dll', '.feather', '.db', '.docx',
        '.parquet', '.npy', '.doc', '.dbf', '.sqlite', '.gz', '.exe', '.whl',
        '.sav', '.pptx', '.mat', '.ppt', '.tar', '.h5', '.pkl', '.dta',
        '.pickle', '.shp', '.xls', '.npz', '.7z', '.xlsx',
    })
    if ext in binary_exts:
        return 'binary'
    return mapping.get(ext, 'text')
