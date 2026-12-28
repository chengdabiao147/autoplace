"""把 docs/使用手册.md 转成 docs/使用手册.docx。

用法：
    python tools/make_manual_docx.py

只覆盖手册用到的 Markdown 子集：标题、段落、粗体、行内代码、围栏代码块、
无序/有序列表、管道表格。改完手册后重跑一次即可。
"""
import re
from pathlib import Path

from docx import Document
from docx.shared import Inches, Pt, RGBColor

ROOT = Path(__file__).resolve().parent.parent
MD = ROOT / "docs" / "使用手册.md"
OUT = ROOT / "docs" / "使用手册.docx"

FONT = "微软雅黑"
CODE_FONT = "Consolas"
INLINE = re.compile(r"(\*\*.+?\*\*|`[^`]+`)")


def set_style_font(style, name=FONT, size=None, bold=None, color=None):
    style.font.name = name
    if size is not None:
        style.font.size = Pt(size)
    if bold is not None:
        style.font.bold = bold
    if color is not None:
        style.font.color.rgb = RGBColor.from_string(color)
    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}rFonts")
    if rfonts is None:
        rfonts = rpr.makeelement(
            "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}rFonts", {})
        rpr.append(rfonts)
    for attr in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        rfonts.set("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}" + attr[2:], name)


def add_inline(par, text, base_bold=False):
    """写入一段可能含 **粗体** 与 `行内代码` 的文本。"""
    for piece in INLINE.split(text):
        if not piece:
            continue
        bold = base_bold
        if piece.startswith("**") and piece.endswith("**") and len(piece) > 4:
            piece = piece[2:-2]
            bold = True
        if piece.startswith("`") and piece.endswith("`") and len(piece) > 2:
            run = par.add_run(piece[1:-1])
            run.font.name = CODE_FONT
            run.font.size = Pt(9.5)
            if bold:
                run.bold = True
            continue
        run = par.add_run(piece)
        if bold:
            run.bold = True


def add_table(doc, rows):
    cols = max(len(r) for r in rows)
    table = doc.add_table(rows=len(rows), cols=cols)
    table.style = "Light Grid Accent 1"
    for i, row in enumerate(rows):
        for j in range(cols):
            cell = table.cell(i, j)
            cell.text = ""
            par = cell.paragraphs[0]
            add_inline(par, row[j] if j < len(row) else "", base_bold=(i == 0))


def split_row(line):
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [c.strip() for c in line.split("|")]


def convert(md_text):
    doc = Document()
    for sec in doc.sections:
        sec.left_margin = Inches(1.25)
        sec.right_margin = Inches(1.25)
        sec.top_margin = Inches(1)
        sec.bottom_margin = Inches(1)
    set_style_font(doc.styles["Normal"], size=10.5)
    set_style_font(doc.styles["Heading 1"], size=14, bold=True, color="365F91")
    set_style_font(doc.styles["Heading 2"], size=13, bold=True, color="4F81BD")
    set_style_font(doc.styles["Heading 3"], size=11.5, bold=True, color="4F81BD")
    set_style_font(doc.styles["List Bullet"], size=10.5)
    set_style_font(doc.styles["List Number"], size=10.5)

    lines = md_text.splitlines()
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i].rstrip()
        stripped = line.strip()
        if not stripped or stripped == "---":
            i += 1
            continue
        if stripped.startswith("```"):
            i += 1
            while i < n and not lines[i].strip().startswith("```"):
                par = doc.add_paragraph()
                run = par.add_run(lines[i].rstrip())
                run.font.name = CODE_FONT
                run.font.size = Pt(9)
                i += 1
            i += 1
            continue
        m = re.match(r"^(#{1,3})\s+(.*)$", stripped)
        if m:
            doc.add_heading(m.group(2).strip(), level=len(m.group(1)))
            i += 1
            continue
        if stripped.startswith("|") and i + 1 < n and re.match(r"^\|[\s:|-]+\|?$", lines[i + 1].strip()):
            rows = [split_row(stripped)]
            i += 2
            while i < n and lines[i].strip().startswith("|"):
                rows.append(split_row(lines[i]))
                i += 1
            add_table(doc, rows)
            continue
        if re.match(r"^[-*]\s+", stripped):
            add_inline(doc.add_paragraph(style="List Bullet"), re.sub(r"^[-*]\s+", "", stripped))
            i += 1
            continue
        if re.match(r"^\d+\.\s+", stripped):
            add_inline(doc.add_paragraph(style="List Number"), re.sub(r"^\d+\.\s+", "", stripped))
            i += 1
            continue
        add_inline(doc.add_paragraph(), stripped)
        i += 1
    return doc


def main():
    doc = convert(MD.read_text(encoding="utf-8"))
    doc.save(OUT)
    print("已生成：%s" % OUT)


if __name__ == "__main__":
    main()
