#!/usr/bin/env python3
"""
finalize_notes.py — приводит все сноски (примечания и комментарии) к виду, который Kindle показывает окошками.

Что делает с каждой сноской:
  * <div class="_idFootnote"> -> <aside epub:type="footnote" role="doc-footnote">
  * убирает номер-ссылку из начала; обратная ссылка «(к тексту)» уходит в конец
  * склеивает все абзацы сноски в ОДИН <p>, абзацы разделяет <br/> + красная строка (U+2003),
    стихи — строки через <br/>, первая строка строфы с красной строкой, картинка — inline.
    Идея: Kindle берёт в окошко только первый блок, а «страницы» внутри окошка листаются сами.
  Правила Kindle, выясненные опытом на реальном устройстве:
    1) в окошко попадает только первый <p> сноски (обёртка <div> вокруг нескольких <p> не помогает);
    2) любая пустая строка (<br/><br/>, даже <br/>&nbsp;<br/>) обрывает окошко — поэтому их нет совсем;
    3) начало сноски Kindle ищет по <aside epub:type="footnote">, при правильном namespace epub.
Плюс: исправляет namespace epub (https -> http), разводит дубли id (ссылка на примечание N и на
комментарий N в одном файле получали один и тот же id).

Использование: python3 finalize_notes.py in.epub out.epub
"""
import re, sys, zipfile
from collections import Counter
from xml.sax.saxutils import escape
from lxml import etree

WRAPPER_DIV = set()             # вариант «обёртка div» проверен на Kindle: окошко всё равно обрывается на первом <p>, не используем
NOTE_FILES = ("OPS/ch2.xhtml", "OPS/ch3.xhtml")
XHTML = "http://www.w3.org/1999/xhtml"
BACK_TEXT = "(к тексту)"
EM = " "                    # красная строка внутри склеенного абзаца
WS = re.compile(r"[ \t\r\n]+")   # не \s: иначе схлопнутся неразрывные пробелы
DIV = re.compile(r'<div id="footnote-([РA-Za-z]?\d+)" class="_idFootnote">.*?</div>(?=\s*<div id="footnote-|\s*</section>)', re.S)
OLD_NS, NEW_NS = 'xmlns:epub="https://www.idpf.org/2007/ops"', 'xmlns:epub="http://www.idpf.org/2007/ops"'


def local(e):
    return etree.QName(e).localname


def strip_ns(s):
    return re.sub(r' xmlns(?::\w+)?="[^"]*"', "", s)


def inner_xml(el):
    s = escape(el.text or "") + "".join(strip_ns(etree.tostring(c, encoding="unicode")) for c in el)
    return WS.sub(" ", s).strip()


def parse_note(div_xml):
    root = etree.fromstring(f'<r xmlns="{XHTML}" xmlns:epub="http://www.idpf.org/2007/ops">{div_xml}</r>'.encode("utf-8"))
    p = root[0][0]                                   # <p class="Footnote">
    assert local(p) == "p" and p.get("class") == "Footnote", "неожиданная обёртка сноски"
    a = p[0]
    assert local(a) == "a" and a.get("class") == "_idFootnoteAnchor"
    href = a.get("href")
    assert (a.tail or "").strip() == ""
    units = []
    for ch in list(p)[1:]:
        assert (ch.tail or "").strip() == "", "текст между блоками"
        tag, cls = local(ch), ch.get("class")
        if (tag == "p" and cls in ("p1", "subtitle")) or (tag == "div" and cls == "title5"):
            units.append(("par", inner_xml(ch)))
        elif tag == "p" and cls == "empty-line":
            units.append(("gap", None))
        elif tag == "div" and cls == "poem":
            for st in ch:
                assert local(st) == "div" and st.get("class") == "stanza"
                for v in st:
                    assert local(v) == "p" and v.get("class") == "v"
                    units.append(("verse", inner_xml(v)))
                units.append(("gap", None))          # конец строфы
        elif tag == "div" and cls == "image":
            units.append(("img", "".join(strip_ns(etree.tostring(c, encoding="unicode", with_tail=False)) for c in ch)))
        else:
            raise ValueError(f"неизвестный блок {tag}.{cls}")
    return href, units


def render_single_paragraph(units):
    # Никаких пустых строк: Kindle обрывает окошко на первой (проверено, в т. ч. с неразрывным пробелом между <br/>).
    # Новый абзац — перенос + красная строка. Строфа — перенос, и её первая строка начинается с красной строки.
    out, prev, new_stanza = [], None, True
    for kind, xml in units:
        if kind == "gap":
            new_stanza = True                      # конец строфы / пустая строка в оригинале — просто запоминаем
            continue
        if prev is not None:
            out.append("<br/>")
        if kind == "par" and prev is not None:
            out.append(EM)
        if kind == "verse" and prev is not None and (prev != "verse" or new_stanza):
            out.append(EM)
        out.append(xml)
        prev, new_stanza = kind, False
    return "".join(out), prev


def build_aside(n, href, units, wrapper):
    a_open = f'<a class="_idFootnoteAnchor" role="doc-backlink" href="{href}">'
    link = a_open + BACK_TEXT + "</a>"

    n_str = str(n)
    if n_str.startswith("Р"):
        n_str = "R" + n_str[1:]  # Р1 -> R1

    head = f'<aside id="footnote-{n_str}" class="_idFootnote" epub:type="footnote" role="doc-footnote">'

    if wrapper:
        pars = [x for k, x in units if k == "par"]
        assert all(k in ("par", "gap") for k, _ in units) and pars
        pars[-1] += " " + link
        return head + "<div>" + "".join(f'<p class="p1">{x}</p>' for x in pars) + "</div></aside>"

    body, prev = render_single_paragraph(units)
    return head + '<p class="p1">' + body + (" " if prev in ("par", None) else "<br/>") + link + "</p></aside>"

def main(src, dst):
    zin = zipfile.ZipFile(src)
    files = {i.filename: zin.read(i.filename) for i in zin.infolist()}
    order = [i.filename for i in zin.infolist()]

    # 1. дубли id: в файле с обычным текстом ссылка на примечание N и на комментарий N имели один id
    renames = {}                                       # (файл, старый id) -> новый id
    for name, data in files.items():
        if not name.endswith(".xhtml") or name in NOTE_FILES:
            continue
        t = data.decode("utf-8")
        dup = {k for k, v in Counter(re.findall(r'\bid="([^"]+)"', t)).items() if v > 1}
        for d in dup:
            new = "note-" + d[len("footnote-"):]
            pat = re.compile(r'(<a id=")' + re.escape(d) + r'(" role="doc-noteref" epub:type="noteref" href="ch2\.xhtml#)')
            t, k = pat.subn(r"\g<1>" + new + r"\2", t)
            if k:
                renames[(name.split("/", 1)[1], d)] = new
        files[name] = t.encode("utf-8")
    print("разведены дубли id:", renames)

    # 2. сноски
    stat = Counter()
    for name in NOTE_FILES:
        if name not in files:
            print(f"Предупреждение: файл {name} не найден, пропускаем.")
            continue
        t = files[name].decode("utf-8")

        def fix(m):
            n = m.group(1)
            href, units = parse_note(m.group(0))
            if name.endswith("ch2.xhtml"):             # обратные ссылки примечаний на переименованные id
                f, _, i = href.partition("#")
                if (f, i) in renames:
                    href = f + "#" + renames[(f, i)]
            wrapper = name.endswith("ch3.xhtml") and n in WRAPPER_DIV
            stat["wrapper" if wrapper else "single_p"] += 1
            return build_aside(n, href, units, wrapper)

        files[name] = DIV.sub(fix, t).encode("utf-8")
    print("сносок обработано:", dict(stat))

    # 2б. примечания в "плоском" формате (id351, title5, p1) — исторические Р1, Р2...
    # Ищем в файлах, где нет _idFootnote, но есть span id="idXXX" с title5 и p1
    flat_note_files = [n for n in files if n.endswith(".xhtml") and b'class="title5"' in files[n]]
    for name in flat_note_files:
        t = files[name].decode("utf-8")
        # Регулярка для блока: <span id="idXXX"><div class="title5"><p class="p">НОМЕР</p></div>ТЕКСТ</span>
        # НОМЕР может быть 1, 2, ... или Р1, Р2, ...
        pat = re.compile(
            r'<span id="(id\d+)"><div class="title5">\s*<p class="p">([РA-Za-z]?\d+)</p>\s*</div>(.*?)</span>',
            re.S
        )

        def flat_fix(m):
            anchor_id = m.group(1)  # id351
            num = m.group(2)  # Р1 или 1
            body = m.group(3).strip()  # <p class="p1">...</p><p class="p1">...</p>
            # Собираем все <p class="p1"> в один абзац через <br/> + красная строка
            ps = re.findall(r'<p class="p1">(.*?)</p>', body, re.S)
            if not ps:
                return m.group(0)
            content = ("<br/>" + EM).join(ps)

            # Если номер начинается на "Р", добавляем префикс "R", чтобы id не дублировался
            n_str = num
            if n_str.startswith("Р"):
                n_str = "R" + n_str[1:]

            # Возвращаем готовый <aside> с правильным уникальным id
            return (f'<aside id="footnote-{n_str}" class="_idFootnote" epub:type="footnote" role="doc-footnote">'
                    f'<p class="p1">{content}</p></aside>')
        t2, k = pat.subn(flat_fix, t)
        if k:
            files[name] = t2.encode("utf-8")
            print(f"плоских примечаний обработано в {name}: {k}")

    # 3. фигурные скобки в тексте ссылки: {12} -> 12, {Р1} -> Р1
    # Kindle не принимает {12} за номер сноски; с обычным числом или буквой окошко появляется.
    brace = re.compile(r'(<a\b[^>]*epub:type="noteref"[^>]*>)\{([РA-Za-z]?\d+)\}(</a>)')
    removed = 0
    for name, data in files.items():
        if name.endswith(".xhtml"):
            t, k = brace.subn(r"\1\2\3", data.decode("utf-8"))
            if k:
                files[name] = t.encode("utf-8")
                removed += k
    print("убрано фигурных скобок в ссылках:", removed)

    # 4. namespace
    fixed = 0
    for name, data in files.items():
        if name.endswith(".xhtml") and OLD_NS.encode() in data:
            files[name] = data.replace(OLD_NS.encode(), NEW_NS.encode())
            fixed += 1
    print("namespace исправлен в файлах:", fixed)

    # 5. ГЛОБАЛЬНОЕ РАЗВЕДЕНИЕ id: находим все aside, в тексте которых есть Р<цифра>,
    # переименовываем их id в footnote-R<цифра> и правим все ссылки на них.
    id_remap = {}  # old_id -> new_id
    for name, data in files.items():
        if not name.endswith(".xhtml"):
            continue
        t = data.decode("utf-8")
        # Ищем все <aside id="footnote-XXX" ...> ... </aside>
        for m in re.finditer(r'<aside\s+id="(footnote-[^"]+)"[^>]*>(.*?)</aside>', t, re.S):
            old_id = m.group(1)
            body = m.group(2)
            # Если внутри есть <p class="p">Р<цифра></p> — это историческое примечание
            if re.search(r'<p class="p">P\d+</p>', body):
                num = old_id[len("footnote-"):]  # например, "001"
                id_remap[old_id] = f"footnote-P{num}"

    # Применяем карту ко всем файлам: и к id, и к href
    if id_remap:
        for name, data in files.items():
            if not name.endswith(".xhtml"):
                continue
            t = data.decode("utf-8")
            for old_id, new_id in id_remap.items():
                # 1) меняем сам id в aside
                t = t.replace(f'id="{old_id}"', f'id="{new_id}"')
                # 2) меняем href="...#old_id" и href="...#old_id-backlink"
                t = re.sub(
                    rf'(href="[^"]*#){re.escape(old_id)}(-backlink)?"',
                    lambda mm: mm.group(1) + new_id + (mm.group(2) or "") + '"',
                    t
                )
            files[name] = t.encode("utf-8")
        print(f"разведены Р-id: {len(id_remap)} (пример: {list(id_remap.items())[:3]})")

    with zipfile.ZipFile(dst, "w") as zout:
        for name in order:
            zout.writestr(name, files[name],
                          compress_type=zipfile.ZIP_STORED if name == "mimetype" else zipfile.ZIP_DEFLATED)

if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
