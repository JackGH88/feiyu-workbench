"""Bounded portable skill import, never executes imported code."""
import hashlib
import io
import re
import stat
import zipfile
from pathlib import Path, PurePosixPath

LIMIT = 24 * 1024 * 1024


def decode_skill(name, raw):
    if len(raw) > LIMIT: raise ValueError('Skill 文件不能超过 24 MB。')
    if name.lower().endswith('.md'):
        files = {'SKILL.md': raw}
    elif name.lower().endswith('.zip'):
        files = {}
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                infos = z.infolist()
                if len(infos)>512 or sum(i.file_size for i in infos)>64*1024*1024:
                    raise ValueError('Skill 文件数或解压大小超出限制。')
                seen = set()
                for item in infos:
                    p = PurePosixPath(item.filename)
                    if p.is_absolute() or '\\' in item.filename or any(x in ('..','.') or ':' in x for x in p.parts) or stat.S_ISLNK(item.external_attr>>16) or item.flag_bits&1:
                        raise ValueError('Skill 包含不安全路径、链接或加密文件。')
                    # Finder adds metadata that is not part of the skill. Never
                    # extract it, but still enforce path/link/encryption safety.
                    if '__MACOSX' in p.parts or p.name == '.DS_Store' or p.name.startswith('._'):
                        continue
                    if item.is_dir(): continue
                    if str(p).casefold() in seen:
                        raise ValueError('Skill 包含重复文件。')
                    seen.add(str(p).casefold()); files[str(p)] = z.read(item)
        except zipfile.BadZipFile: raise ValueError('无法读取 Skill ZIP。') from None
        # Accept Skill.md case-insensitively; retain user resources unchanged.
        files = {str(PurePosixPath(n).with_name('SKILL.md')) if PurePosixPath(n).name.casefold() == 'skill.md' else n: v for n, v in files.items()}
        # Accept root SKILL.md or one enclosing folder.
        if 'SKILL.md' not in files:
            roots = [n for n in files if n.endswith('/SKILL.md') and n.count('/') == 1]
            if len(roots)!=1: raise ValueError('请提供包含根目录 SKILL.md 的完整技能包。')
            prefix = roots[0].rsplit('/',1)[0]+'/'
            if any(not n.startswith(prefix) for n in files): raise ValueError('ZIP 中只能包含一个 Skill。')
            files = {n[len(prefix):]:v for n,v in files.items()}
    else: raise ValueError('请选择 Skill ZIP 或 Markdown 文件。')
    if 'SKILL.md' not in files: raise ValueError('Skill 缺少 SKILL.md。')
    # Read only for the display name; do not validate user workflows or links.
    text = files['SKILL.md'].decode('utf-8', errors='replace')
    title = re.search(r'^name:\s*[\"\']?([^\n\"\']+)', text, re.M)
    heading = re.search(r'^#\s+(.+)', text, re.M)
    display = (heading.group(1) if heading else title.group(1) if title else Path(name).stem).strip()[:100]
    digest = hashlib.sha256(b''.join(n.encode()+b'\0'+v for n,v in sorted(files.items()))).hexdigest()
    return files, display, digest
