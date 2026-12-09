import io
import re
import xml.etree.ElementTree as ET
import zipfile
from difflib import unified_diff


W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
ET.register_namespace("w", W)
HEADINGS = {"个人信息", "个人简介", "教育背景", "教育经历", "工作经历", "实习经历", "项目经历",
            "专业技能", "技能", "获奖经历", "获奖情况", "荣誉奖项", "自我评价", "岗位相关经历"}
MD_HEADING = re.compile(r"^(#{1,6})\s+(.+)$")
BULLET = re.compile(r"^(?:[-*+]\s+|•\s*)(.+)$")
XML_CONTROLS = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F\uFFFE\uFFFF]")


def node(parent, tag, **attributes):
    qualified = {f"{{{W}}}{key}": str(value) for key, value in attributes.items()}
    return ET.SubElement(parent, f"{{{W}}}{tag}", qualified)


def resume_paragraphs(original, selected):
    parts = []
    for raw in original.splitlines():
        line = XML_CONTROLS.sub("", raw).strip()
        if not line:
            continue
        markdown = MD_HEADING.match(line)
        bullet = BULLET.match(line)
        if markdown:
            line = markdown[2]
        if line.rstrip("：:") in HEADINGS:
            parts.append(("Heading1", line.rstrip("：:")))
        elif not parts and not bullet and len(line) <= 45:
            parts.append(("Title", line))
        elif markdown:
            parts.append(("Heading1", line))
        elif bullet:
            parts.append(("ListBullet", bullet[1]))
        else:
            parts.append(("Normal", line))

    known = {" ".join(text.split()).casefold() for _, text in parts}
    additions = []
    for text in selected:
        text = XML_CONTROLS.sub("", text).strip()
        key = " ".join(text.split()).casefold()
        if key and key not in known:
            known.add(key)
            additions.append(("ListBullet", text))
    if not parts:
        parts.append(("Title", "简历要点"))
    if additions:
        targeted = next((i for i, part in enumerate(parts) if part == ("Heading1", "岗位相关经历")), None)
        if targeted is None:
            first_section = next((i for i, (style, _) in enumerate(parts) if style == "Heading1"), len(parts))
            parts[first_section:first_section] = [("Heading1", "岗位相关经历"), *additions]
        else:
            after = next((i for i in range(targeted + 1, len(parts)) if parts[i][0] == "Heading1"), len(parts))
            parts[after:after] = additions
    return parts


def styles_xml():
    root = ET.Element(f"{{{W}}}styles")
    for style_id, label, size, bold, color in [
        ("Normal", "Normal", 22, False, "243445"), ("Title", "Title", 38, True, "152D43"),
        ("Heading1", "heading 1", 25, True, "203D55"), ("ListBullet", "List Bullet", 22, False, "243445"),
    ]:
        attributes = {"type": "paragraph", "styleId": style_id}
        if style_id == "Normal":
            attributes["default"] = 1
        style = node(root, "style", **attributes)
        node(style, "name", val=label)
        if style_id != "Normal":
            node(style, "basedOn", val="Normal")
            node(style, "next", val="Normal")
        props = node(style, "pPr")
        if style_id in {"Title", "Heading1"}:
            node(props, "keepNext")
        if style_id == "ListBullet":
            numbering = node(props, "numPr")
            node(numbering, "ilvl", val=0)
            node(numbering, "numId", val=1)
        node(props, "spacing", before=160 if style_id == "Heading1" else 0, after=90, line=285, lineRule="auto")
        if style_id == "Heading1":
            node(props, "outlineLvl", val=0)
        font = node(style, "rPr")
        node(font, "rFonts", ascii="Times New Roman", hAnsi="Times New Roman", eastAsia="微软雅黑", cs="Times New Roman")
        if bold:
            node(font, "b")
        node(font, "color", val=color)
        node(font, "sz", val=size)
        node(font, "szCs", val=size)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def document_xml(parts):
    root = ET.Element(f"{{{W}}}document")
    body = node(root, "body")
    for style, content in parts:
        paragraph = node(body, "p")
        props = node(paragraph, "pPr")
        node(props, "pStyle", val=style)
        run = node(paragraph, "r")
        node(run, "t").text = content
    section = node(body, "sectPr")
    node(section, "pgSz", w=11906, h=16838)
    node(section, "pgMar", top=1080, bottom=1080, left=1320, right=1320, header=450, footer=450, gutter=0)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


CONTENT_TYPES = """<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
<Override PartName="/word/numbering.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>
</Types>"""
REL = "http://schemas.openxmlformats.org/package/2006/relationships"
DOC_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NUMBERING = f"""<w:numbering xmlns:w="{W}">
<w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="singleLevel"/><w:lvl w:ilvl="0">
<w:start w:val="1"/><w:numFmt w:val="bullet"/><w:lvlText w:val="•"/><w:lvlJc w:val="left"/>
<w:pPr><w:tabs><w:tab w:val="num" w:pos="350"/></w:tabs><w:ind w:left="350" w:hanging="230"/></w:pPr>
</w:lvl></w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>"""


def resume_files(original, selected=()):
    parts = resume_paragraphs(original, selected)
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr("[Content_Types].xml", CONTENT_TYPES)
        package.writestr("_rels/.rels", f'<Relationships xmlns="{REL}"><Relationship Id="rId1" Type="{DOC_REL}/officeDocument" Target="word/document.xml"/></Relationships>')
        package.writestr("word/_rels/document.xml.rels", f'<Relationships xmlns="{REL}"><Relationship Id="rId1" Type="{DOC_REL}/styles" Target="styles.xml"/><Relationship Id="rId2" Type="{DOC_REL}/numbering" Target="numbering.xml"/></Relationships>')
        package.writestr("word/styles.xml", styles_xml())
        package.writestr("word/numbering.xml", NUMBERING)
        package.writestr("word/document.xml", document_xml(parts))

    name = "定向简历.docx" if original.strip() and selected else "复用简历.docx" if original.strip() else "简历要点.docx"
    files = {name: stream.getvalue()}
    if original.strip() and selected:
        formatted = [f"- {text}" if style == "ListBullet" else text for style, text in parts]
        diff = list(unified_diff(original.splitlines(), formatted, "原简历", "Word 投递稿", lineterm=""))
        if diff:
            files["简历对照.diff"] = "\n".join(diff) + "\n"
    return files
