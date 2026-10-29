#!/usr/bin/env python3
"""
merge_note_files.py — склеивает «одна сноска = один файл» в один файл.

Зачем: в книге 811 комментариев лежат в отдельных ch3-1.xhtml … ch3-811.xhtml
(каждый — отдельная единица spine и отдельная строка в оглавлении), а 70 примечаний
лежат одним файлом ch2.xhtml. Примечания на Kindle открываются окошком, комментарии —
обычной ссылкой. Скрипт делает комментарии устроенными так же, как примечания.

Что делает:
  1. находит в spine файлы, тело которых — ровно одна сноска
     (<section epub:type="endnotes"> с одним <div class="_idFootnote">);
  2. переносит все такие сноски по порядку в родительский файл <stem>.xhtml
     (для ch3-N это ch3.xhtml, где сейчас лежит только заголовок «Комментарии»);
  3. переписывает ссылки ch3-N.xhtml#… -> ch3.xhtml#… во всех файлах книги;
  4. убирает лишние файлы из manifest, spine и toc.ncx (строки «1», «2» … «811»);
  5. собирает EPUB заново: mimetype первым и без сжатия.

Использование:  python3 merge_note_files.py книга.epub результат.epub
"""
import re
import sys
import tempfile
import zipfile
from pathlib import Path

# Тот же namespace, что уже стоит в остальных файлах книги (чтобы не менять сразу два параметра).
NS_EPUB = 'xmlns:epub="https://www.idpf.org/2007/ops"'

BODY_RE = re.compile(r"<body[^>]*>(.*)</body>", re.S)
ONE_NOTE_RE = re.compile(
    r'\s*<section\b[^>]*epub:type="endnotes"[^>]*>\s*'
    r'(<div id="[^"]+" class="_idFootnote">.*</div>)\s*</section>\s*',
    re.S,
)
NUMBERED_RE = re.compile(r"(?P<stem>.+)-(?P<n>\d+)\.xhtml")


def read(p: Path) -> str:
    # newline="" — не превращать CRLF в LF, файлы должны отличаться только тем, что мы меняем
    with p.open(encoding="utf-8", newline="") as f:
        return f.read()


def write(p: Path, text: str) -> None:
    with p.open("w", encoding="utf-8", newline="") as f:
        f.write(text)


def main(src: Path, dst: Path) -> int:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        with zipfile.ZipFile(src) as z:
            original_order = [i.filename for i in z.infolist() if not i.is_dir()]
            z.extractall(root)

        # --- где лежит OPF
        container = read(root / "META-INF" / "container.xml")
        opf_path = root / re.search(r'full-path="([^"]+)"', container).group(1)
        base = opf_path.parent
        opf = read(opf_path)

        # --- manifest: href <-> id, spine: порядок id
        items = {}
        for tag in re.findall(r"<item\b[^>]*/>", opf):
            href = re.search(r'href="([^"]+)"', tag).group(1)
            iid = re.search(r'\bid="([^"]+)"', tag).group(1)
            items[iid] = href
        spine_ids = re.findall(r'<itemref\b[^>]*idref="([^"]+)"', opf)

        # --- 1. кандидаты: файлы из spine, где тело = одна сноска
        groups = {}  # stem -> [(href, div_html)]
        for iid in spine_ids:
            href = items[iid]
            m = NUMBERED_RE.fullmatch(href)
            if not m:
                continue
            body = BODY_RE.search(read(base / href))
            note = ONE_NOTE_RE.fullmatch(body.group(1)) if body else None
            if note:
                groups.setdefault(m["stem"], []).append((href, note.group(1)))

        if not groups:
            print("Файлов вида «одна сноска — один файл» не найдено, ничего не делаю.")
            return 1

        # --- 2. склеиваем в родителя
        mapping = {}  # ch3-N.xhtml -> ch3.xhtml
        for stem, notes in groups.items():
            parent_href = f"{stem}.xhtml"
            parent = base / parent_href
            if not parent.exists():
                print(f"Нет родительского файла {parent_href}, пропускаю группу {stem}-N")
                continue
            text = read(parent)
            if "xmlns:epub=" not in text:
                text = text.replace("<html ", f"<html {NS_EPUB} ", 1)
            section = (
                '<section class="_idFootnotes" role="doc-endnotes" epub:type="endnotes">\n'
                + "\n".join(div for _, div in notes)
                + "\n</section>\n"
            )
            text = text.replace("</body>", section + "</body>", 1)
            write(parent, text)
            for href, _ in notes:
                mapping[href] = parent_href
            print(f"{stem}: склеено сносок — {len(notes)} -> {parent_href}")

        # --- 3. переписываем ссылки во всех xhtml
        link_re = re.compile(r'(href=")([^"#]+)(#[^"]*")')
        replaced = 0

        def fix(m):
            nonlocal replaced
            new = mapping.get(m.group(2))
            if new is None:
                return m.group(0)
            replaced += 1
            return m.group(1) + new + m.group(3)

        for p in base.rglob("*.xhtml"):
            if p.relative_to(base).as_posix() in mapping:
                continue  # эти файлы сейчас удалим
            t = read(p)
            n = link_re.sub(fix, t)
            if n != t:
                write(p, n)
        print(f"Переписано ссылок: {replaced}")

        # --- 4. manifest, spine, toc.ncx
        removed_ids = {i for i, h in items.items() if h in mapping}

        def drop_item(m):
            href = re.search(r'href="([^"]+)"', m.group(0)).group(1)
            return "" if href in mapping else m.group(0)

        def drop_itemref(m):
            return "" if re.search(r'idref="([^"]+)"', m.group(0)).group(1) in removed_ids else m.group(0)

        opf = re.sub(r"<item\b[^>]*/>[ \t]*\n?", drop_item, opf)
        opf = re.sub(r"<itemref\b[^>]*/>[ \t]*\n?", drop_itemref, opf)
        write(opf_path, opf)

        toc_removed = 0
        ncx_id = re.search(r'<spine\b[^>]*toc="([^"]+)"', opf)
        if ncx_id and ncx_id.group(1) in items:
            ncx_path = base / items[ncx_id.group(1)]
            ncx = read(ncx_path)
            # только листья вида <navPoint><navLabel><text>…</text></navLabel><content src=…/></navPoint>
            leaf_re = re.compile(
                r"<navPoint\b[^>]*>\s*<navLabel>\s*<text>[^<]*</text>\s*</navLabel>\s*"
                r'<content src="([^"#]+)[^"]*"\s*/>\s*</navPoint>\s*'
            )

            def drop_nav(m):
                nonlocal toc_removed
                if m.group(1) in mapping:
                    toc_removed += 1
                    return ""
                return m.group(0)

            ncx = leaf_re.sub(drop_nav, ncx)
            write(ncx_path, ncx)
        print(f"Убрано записей оглавления: {toc_removed}")

        # --- удаляем сами файлы
        for href in mapping:
            (base / href).unlink()

        # --- 5. собираем EPUB
        removed_paths = {(base / h).relative_to(root).as_posix() for h in mapping}
        with zipfile.ZipFile(dst, "w") as z:
            mt = root / "mimetype"
            if mt.exists():
                z.write(mt, "mimetype", compress_type=zipfile.ZIP_STORED)
            for name in original_order:
                if name == "mimetype" or name in removed_paths:
                    continue
                z.write(root / name, name, compress_type=zipfile.ZIP_DEFLATED)
        print(f"Готово: {dst}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("Использование: python3 merge_note_files.py книга.epub результат.epub")
        raise SystemExit(2)
    raise SystemExit(main(Path(sys.argv[1]), Path(sys.argv[2])))
