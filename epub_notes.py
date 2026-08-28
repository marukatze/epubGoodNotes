#!/usr/bin/env python3
import re, sys, zipfile, tempfile
from pathlib import Path

def main():
    if len(sys.argv) != 2:
        print('Usage: python epub_notes.py "book.epub"')
        return 2

    src = Path(sys.argv[1])
    if not src.is_file() or src.suffix.lower() != ".epub":
        print("Ошибка: укажи существующий .epub файл.")
        return 2

    out = src.with_name(src.stem + "_popup.epub")

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        with zipfile.ZipFile(src) as z:
            z.extractall(root)

        files = [p for p in root.rglob("*")
                 if p.is_file() and p.suffix.lower() in (".xhtml", ".html", ".htm")]

        # Старые ссылки: <a href="ch2.xhtml#id43" ...>[1]</a>
        link_re = re.compile(
            r'<a\b(?P<attrs>[^>]*?)\bhref\s*=\s*["\'](?P<href>[^"\']+#(?P<target>[^"\']+))["\'][^>]*>'
            r'(?P<body>.*?)</a>', re.I | re.S)

        refs = []
        ids = {}

        for p in files:
            rel = p.relative_to(root).as_posix()
            text = p.read_text(encoding="utf-8")
            for m in re.finditer(r'\bid\s*=\s*["\']([^"\']+)["\']', text, re.I):
                ids[(rel, m.group(1))] = True

        for p in files:
            rel = p.relative_to(root).as_posix()
            text = p.read_text(encoding="utf-8")
            for m in link_re.finditer(text):
                href = m.group("href")
                filepart, target_id = href.split("#", 1)
                target = (p.parent / filepart).resolve()
                try:
                    target_rel = target.relative_to(root.resolve()).as_posix()
                except ValueError:
                    continue

                if (target_rel, target_id) not in ids:
                    continue

                body = re.sub(r"<[^>]+>", "", m.group("body"))
                nm = re.search(r"\d+", body)
                if not nm:
                    continue

                refs.append({
                    "source": rel,
                    "start": m.start(),
                    "end": m.end(),
                    "target_file": target_rel,
                    "target_id": target_id,
                    "number": int(nm.group()),
                    "body": body.strip(),
                    "full": m.group(0),
                })

        if not refs:
            print("Ссылок на примечания не найдено.")
            return 1

        print(f"Найдено примечаний: {len(refs)}")

        # Один target = одно примечание.
        note_map = {}
        for r in refs:
            note_map[(r["target_file"], r["target_id"])] = r["number"]

        # Меняем ссылки в основном тексте.
        by_source = {}
        for r in refs:
            by_source.setdefault(r["source"], []).append(r)

        for rel, rs in by_source.items():
            p = root / rel
            text = p.read_text(encoding="utf-8")

            for r in sorted(rs, key=lambda x: x["start"], reverse=True):
                n = r["number"]
                fid = f"footnote-{n:03d}"
                bid = f"{fid}-backlink"
                display = re.sub(r"^\s*\[\s*|\s*]\s*$", "", r["body"])

                # Если исходная ссылка уже внутри <sup>, не создаём вложенный sup.
                before = text[max(0, r["start"]-100):r["start"]]
                has_sup = bool(re.search(r"<sup\b[^>]*>\s*$", before, re.I))

                new_a = (
                    f'<a id="{bid}" role="doc-noteref" epub:type="noteref" '
                    f'href="{Path(r["target_file"]).name}#{fid}">{display}</a>'
                )
                new = new_a if has_sup else f'<sup class="sup">{new_a}</sup>'

                text = text[:r["start"]] + new + text[r["end"]:]

            p.write_text(text, encoding="utf-8")

        # Меняем сами примечания.
        by_target = {}
        for r in refs:
            by_target.setdefault(r["target_file"], []).append(r)

        for rel, rs in by_target.items():
            p = root / rel
            text = p.read_text(encoding="utf-8")

            for r in rs:
                old_id = r["target_id"]
                n = r["number"]
                fid = f"footnote-{n:03d}"

                # Типичный старый вариант: <span id="id43">...</span>
                pat = re.compile(
                    r'<span\b(?=[^>]*\bid\s*=\s*["\']' + re.escape(old_id) +
                    r'["\'])[^>]*>(.*?)</span>', re.I | re.S)
                m = pat.search(text)
                if not m:
                    print(f"WARNING: не найден target {old_id} в {rel}")
                    continue

                body = m.group(1)

                # Убираем старый отдельный номер, если он есть.
                body = re.sub(
                    r'<div\b[^>]*class\s*=\s*["\'][^"\']*title1[^"\']*["\'][^>]*>\s*'
                    r'<p\b[^>]*>\s*' + str(n) + r'\s*</p>\s*</div>\s*',
                    '', body, flags=re.I | re.S)

                source = r["source"]
                backlink = (
                    f'<a class="_idFootnoteAnchor" role="doc-backlink" '
                    f'href="{Path(source).name}#{fid}-backlink">{n}.</a> '
                )

                new = (
                    f'<div id="{fid}" class="_idFootnote">'
                    f'<p class="Footnote">{backlink}{body.strip()}</p>'
                    f'</div>'
                )
                text = text[:m.start()] + new + text[m.end():]

            # Оборачиваем только блоки наших footnote в section.
            first = text.find('<div id="footnote-')
            if first != -1:
                end = text.lower().find("</body>", first)
                if end != -1:
                    block = text[first:end].rstrip()
                    section = (
                        '<section class="_idFootnotes" role="doc-endnotes" '
                        'epub:type="endnotes">\n' + block + '\n</section>\n'
                    )
                    text = text[:first] + section + text[end:]

            p.write_text(text, encoding="utf-8")

        # Добавляем epub namespace, если его нет.
        for p in files:
            text = p.read_text(encoding="utf-8")
            if "epub:type=" in text and "xmlns:epub=" not in text:
                text = re.sub(r"<html\b",
                              '<html xmlns:epub="https://www.idpf.org/2007/ops"',
                              text, count=1, flags=re.I)
                p.write_text(text, encoding="utf-8")

        # Собираем валидный EPUB: mimetype первым и без compression.
        with zipfile.ZipFile(out, "w") as z:
            mt = root / "mimetype"
            if mt.exists():
                z.write(mt, "mimetype", compress_type=zipfile.ZIP_STORED)
            for p in root.rglob("*"):
                if p.is_file() and p != mt:
                    z.write(p, p.relative_to(root).as_posix(),
                            compress_type=zipfile.ZIP_DEFLATED)

    print(f"Готово: {out}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
