#!/usr/bin/env python3
import re, sys, zipfile
from collections import Counter
from xml.sax.saxutils import escape
from lxml import etree

NOTE_FILES = ("OPS/ch2.xhtml", "OPS/ch3.xhtml")
XHTML = "http://www.w3.org/1999/xhtml"
BACK_TEXT = "(к тексту)"
EM = " "
WS = re.compile(r"[ \t\r\n]+")

OLD_NS = 'xmlns:epub="https://www.idpf.org/2007/ops"'
NEW_NS = 'xmlns:epub="http://www.idpf.org/2007/ops"'


def local(e):
    return etree.QName(e).localname


def strip_ns(s):
    return re.sub(r' xmlns(?::\w+)?="[^"]*"', "", s)


def inner_xml(el):
    s = escape(el.text or "") + "".join(strip_ns(etree.tostring(c, encoding="unicode")) for c in el)
    return WS.sub(" ", s).strip()


def main(src, dst):
    zin = zipfile.ZipFile(src)
    files = {i.filename: zin.read(i.filename) for i in zin.infolist()}
    order = [i.filename for i in zin.infolist()]

    pat = re.compile(r'<(span|div)\s+id="([^"]+)"[^>]*>(.*?)</\1>', re.S)

    total_processed = 0
    for name in NOTE_FILES:
        if name not in files: continue
        t = files[name].decode("utf-8")

        def fix(m):
            nonlocal total_processed
            tag = m.group(1)
            anchor_id = m.group(2)  # Наш родной id (id351, id192, footnote-001 и т.д.)
            inner_html = m.group(3)

            # Проверяем, есть ли внутри title5. Если нет — это не сноска, пропускаем.
            if 'class="title5"' not in inner_html:
                return m.group(0)

            try:
                # Парсим весь блок через lxml
                root = etree.fromstring(
                    f'<r xmlns="{XHTML}"><{tag} id="{anchor_id}">{inner_html}</{tag}></r>'.encode("utf-8"))
                node = root[0]

                back_href = ""
                units = []

                # Проходим по всем элементам внутри сноски
                for ch in node.iter():
                    if ch is node: continue

                    c_tag = local(ch)
                    c_cls = ch.get("class", "")

                    # Ищем обратную ссылку
                    if c_tag == "a" and c_cls == "_idFootnoteAnchor":
                        back_href = ch.get("href", "")
                        continue

                    # Игнорируем заголовок с номером (чтобы не было дублей)
                    if c_cls == "title5" or c_cls == "Footnote":
                        continue

                    # Собираем сам текст
                    if c_tag == "p" and c_cls in ("p1", "subtitle"):
                        text = inner_xml(ch)
                        if text: units.append(("par", text))
                    elif c_tag == "p" and c_cls == "empty-line":
                        units.append(("gap", None))

                # Склеиваем абзацы
                out, prev, new_stanza = [], None, True
                for kind, xml in units:
                    if kind == "gap":
                        new_stanza = True
                        continue
                    if prev is not None:
                        out.append("<br/>")
                    if kind == "par" and prev is not None:
                        out.append(EM)
                    out.append(xml)
                    prev, new_stanza = kind, False

                body = "".join(out)
                link = f' <a class="_idFootnoteAnchor" role="doc-backlink" href="{back_href}">{BACK_TEXT}</a>' if back_href else ""

                total_processed += 1
                return f'<aside id="{anchor_id}" class="_idFootnote" epub:type="footnote" role="doc-footnote"><p class="p1">{body}{link}</p></aside>'

            except Exception as e:
                print(f"Ошибка парсинга {anchor_id}: {e}")
                return m.group(0)

        files[name] = pat.sub(fix, t).encode("utf-8")

    print(f"Успешно обработано сносок: {total_processed}")

    # Namespace
    for name, data in files.items():
        if name.endswith(".xhtml") and OLD_NS.encode() in data:
            files[name] = data.replace(OLD_NS.encode(), NEW_NS.encode())

    with zipfile.ZipFile(dst, "w") as zout:
        for name in order:
            zout.writestr(name, files[name],
                          compress_type=zipfile.ZIP_STORED if name == "mimetype" else zipfile.ZIP_DEFLATED)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])