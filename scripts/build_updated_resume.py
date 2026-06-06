from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "黄梦晨_Agent开发_最新项目版.docx"

INK = "202124"
ACCENT = "1769AA"
MUTED = "555B65"
RULE = "B8C3CC"


def set_cell_margins(cell, top=35, start=50, bottom=35, end=50):
    tc = cell._tc
    tc_pr = tc.get_or_add_tcPr()
    tc_mar = tc_pr.first_child_found_in("w:tcMar")
    if tc_mar is None:
        tc_mar = OxmlElement("w:tcMar")
        tc_pr.append(tc_mar)
    for margin, value in (("top", top), ("start", start), ("bottom", bottom), ("end", end)):
        node = tc_mar.find(qn(f"w:{margin}"))
        if node is None:
            node = OxmlElement(f"w:{margin}")
            tc_mar.append(node)
        node.set(qn("w:w"), str(value))
        node.set(qn("w:type"), "dxa")


def set_repeat_table_header(row):
    tr_pr = row._tr.get_or_add_trPr()
    tbl_header = OxmlElement("w:tblHeader")
    tbl_header.set(qn("w:val"), "true")
    tr_pr.append(tbl_header)


def set_cell_shading(cell, fill):
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = tc_pr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        tc_pr.append(shd)
    shd.set(qn("w:fill"), fill)


def set_table_borders(table, color="D9E0E6", size="4"):
    tbl_pr = table._tbl.tblPr
    borders = tbl_pr.first_child_found_in("w:tblBorders")
    if borders is None:
        borders = OxmlElement("w:tblBorders")
        tbl_pr.append(borders)
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        tag = borders.find(qn(f"w:{edge}"))
        if tag is None:
            tag = OxmlElement(f"w:{edge}")
            borders.append(tag)
        tag.set(qn("w:val"), "single")
        tag.set(qn("w:sz"), size)
        tag.set(qn("w:space"), "0")
        tag.set(qn("w:color"), color)


def add_bottom_border(paragraph, color=RULE, size="8"):
    p_pr = paragraph._p.get_or_add_pPr()
    p_bdr = p_pr.find(qn("w:pBdr"))
    if p_bdr is None:
        p_bdr = OxmlElement("w:pBdr")
        p_pr.append(p_bdr)
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), size)
    bottom.set(qn("w:space"), "2")
    bottom.set(qn("w:color"), color)
    p_bdr.append(bottom)


def format_run(run, size=8.4, bold=False, color=INK, font="Microsoft YaHei"):
    run.font.name = font
    run._element.rPr.rFonts.set(qn("w:eastAsia"), font)
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = RGBColor.from_string(color)


def style_paragraph(paragraph, before=0, after=0, line=1.0, keep=False):
    fmt = paragraph.paragraph_format
    fmt.space_before = Pt(before)
    fmt.space_after = Pt(after)
    fmt.line_spacing = line
    fmt.keep_with_next = keep


def add_section_heading(doc, text):
    p = doc.add_paragraph()
    style_paragraph(p, before=2.5, after=1.5, keep=True)
    run = p.add_run(text)
    format_run(run, size=10, bold=True, color=ACCENT)
    add_bottom_border(p, color=ACCENT, size="9")
    return p


def add_project_heading(doc, title, meta):
    table = doc.add_table(rows=1, cols=2)
    table.autofit = False
    table.columns[0].width = Cm(13.6)
    table.columns[1].width = Cm(4.5)
    for cell in table.rows[0].cells:
        set_cell_margins(cell, 0, 0, 0, 0)
    left = table.cell(0, 0).paragraphs[0]
    right = table.cell(0, 1).paragraphs[0]
    style_paragraph(left, after=0, keep=True)
    style_paragraph(right, after=0, keep=True)
    right.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    format_run(left.add_run(title), size=9, bold=True)
    format_run(right.add_run(meta), size=8.2, bold=True, color=MUTED)


def add_summary(doc, text):
    p = doc.add_paragraph()
    style_paragraph(p, after=0.8, line=1.0)
    format_run(p.add_run(text), size=7.65, color=MUTED)


def add_bullet(doc, label, text):
    p = doc.add_paragraph()
    style_paragraph(p, after=0.45, line=1.0)
    p.paragraph_format.left_indent = Cm(0.38)
    p.paragraph_format.first_line_indent = Cm(-0.30)
    format_run(p.add_run("● "), size=6.8, bold=True, color=ACCENT)
    format_run(p.add_run(label), size=7.55, bold=True)
    format_run(p.add_run(text), size=7.55)
    return p


def build():
    doc = Document()
    section = doc.sections[0]
    section.page_width = Cm(21.0)
    section.page_height = Cm(29.7)
    section.top_margin = Cm(0.72)
    section.bottom_margin = Cm(0.65)
    section.left_margin = Cm(1.15)
    section.right_margin = Cm(1.15)
    section.header_distance = Cm(0.3)
    section.footer_distance = Cm(0.3)

    normal = doc.styles["Normal"]
    normal.font.name = "Microsoft YaHei"
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    normal.font.size = Pt(8.4)
    normal.font.color.rgb = RGBColor.from_string(INK)
    normal.paragraph_format.space_after = Pt(0)
    normal.paragraph_format.line_spacing = 1.0

    name = doc.add_paragraph()
    name.alignment = WD_ALIGN_PARAGRAPH.CENTER
    style_paragraph(name, after=0.8)
    format_run(name.add_run("黄 梦 晨"), size=17.5, bold=True, color=INK)

    contact = doc.add_paragraph()
    contact.alignment = WD_ALIGN_PARAGRAPH.CENTER
    style_paragraph(contact, after=1.2)
    format_run(
        contact.add_run(
            "电话：17362287801  |  邮箱：cmhh1211@163.com  |  GitHub：https://github.com/ccmmh113"
        ),
        size=8,
        color=MUTED,
    )

    intent = doc.add_paragraph()
    intent.alignment = WD_ALIGN_PARAGRAPH.CENTER
    style_paragraph(intent, after=1.8)
    format_run(intent.add_run("求职意向：Agent 开发 / 大模型应用开发"), size=8.5, bold=True, color=ACCENT)

    add_section_heading(doc, "项目经历")
    add_project_heading(doc, "本地 AI Coding Agent Harness", "个人项目  2026.03 - 至今")
    add_summary(
        doc,
        "独立设计并实现面向本地代码项目的 Agent Harness，覆盖模型接入、工具安全执行、上下文治理、状态恢复、可观测性与自动化评测闭环。",
    )
    add_bullet(
        doc,
        "Agent Runtime 与事件架构：",
        "统一封装 OpenAI、DeepSeek、Claude 调用链路，将 Agent 运行过程抽象为协议无关 RuntimeEvent 流，并以 Consumer 解耦 CLI/ACP 展示、Checkpoint 与 Trace 持久化。",
    )
    add_bullet(
        doc,
        "Tool Runtime 安全边界：",
        "基于 ToolRegistry 动态加载文件、Bash、Note、Skills、MCP 与 Subagent 工具；在 ToolRuntime 中实现 JSON Schema 参数校验、Policy/Observer、危险命令确认、Fresh-Read 写前校验、幂等回放及 Workspace Diff。",
    )
    add_bullet(
        doc,
        "上下文与状态治理：",
        "设计 Tool Result Budget、Snip、Micro-Compact、Context Collapse、Auto-Compact 五层压缩；保护活跃工具链并支持超大结果落盘。真实评测平均压缩率 43.42%，上下文 token 从 2099 降至 1170。",
    )
    add_bullet(
        doc,
        "记忆、恢复与 Subagent：",
        "实现 Markdown 长期记忆、Task Memory、Episode 与版本化 Checkpoint 校验恢复；通过 task 工具创建独立消息历史、受限工具白名单和独立 Runtime 的子 Agent，避免递归委派失控。",
    )
    add_bullet(
        doc,
        "Trace 与 Eval 闭环：",
        "构建 SQLite Trace、真实运行 events/manifest/badcase 导出及失败分类；实现 YAML Suite、可组合 Scorer、EvalRunReport 和真实多模型 Benchmark，并通过 agent_run_id 关联评测结果与执行链路。",
    )
    add_bullet(
        doc,
        "量化验证与工程质量：",
        "设计 memory-on/off A/B 对照，任务通过率由 29.63% 提升至 96.30%，read_file 调用减少 50%，总 token 下降 15.59%；当前覆盖 380 项自动化测试。",
    )

    add_project_heading(doc, "TinyRAG：面向长文档的多策略检索增强生成系统", "个人项目  2026.01 - 至今")
    add_summary(
        doc,
        "围绕混合检索、查询路由、长上下文治理、结构化记忆与检索质量评测，构建可配置的长文档 RAG 系统。",
    )
    add_bullet(
        doc,
        "Pipeline 与策略路由：",
        "设计 9 步 RAG Pipeline，支持 7 类 Embedding、4 类 LLM、4 种路由策略、3 种检索器和 3 种压缩策略；根据语言、长度与关键词特征动态选择检索路径。",
    )
    add_bullet(
        doc,
        "混合检索与重排序：",
        "融合 Dense、BM25、RRF 与加权召回，接入 BGE-Reranker 交叉编码器重排序；Precision@10 从 0.6778 提升至 0.7136，MRR 从 0.8981 提升至 0.9413。",
    )
    add_bullet(
        doc,
        "长上下文与记忆：",
        "采用 Markdown 语义切割、Parent-Child 两级分块、token 预算裁剪与语义去重；设计短期/长期双层记忆，支持用户偏好与笔记的语义召回。",
    )
    add_bullet(
        doc,
        "评测与复盘：",
        "构建覆盖精确匹配、语义问答、多跳、代码理解和对比问题的自动化评测集，统计 Precision、Recall、Hit@K、MRR、Latency，并按 trace_id 复盘执行链路。",
    )

    add_section_heading(doc, "教育背景")
    edu = doc.add_table(rows=2, cols=3)
    edu.autofit = False
    widths = [Cm(4.2), Cm(7.7), Cm(6.2)]
    edu_data = [
        ("2025.09 - 2028.07", "北京交通大学  通信工程", "硕士在读"),
        ("2021.09 - 2025.07", "河北科技大学  电子信息工程", "本科  GPA：3.8/4.0"),
    ]
    for row_idx, row in enumerate(edu.rows):
        for idx, cell in enumerate(row.cells):
            cell.width = widths[idx]
            set_cell_margins(cell, 20, 0, 20, 0)
            p = cell.paragraphs[0]
            style_paragraph(p)
            if idx == 2:
                p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            format_run(p.add_run(edu_data[row_idx][idx]), size=7.9, bold=(idx == 1))
    awards = doc.add_paragraph()
    style_paragraph(awards, after=0.5)
    format_run(
        awards.add_run(
            "主修：生成式人工智能原理与应用、大模型原理与应用、数字图像处理  |  全国大学生电子设计竞赛国家二等奖、飞行器设计大赛国家一等奖"
        ),
        size=7.45,
        color=MUTED,
    )

    add_section_heading(doc, "专业技能")
    skills = [
        (
            "Agent / 大模型：",
            "熟悉 Transformer、Prompt Engineering、Function Calling、Structured Output；掌握 Agent Harness、Tool Runtime、上下文压缩、Memory、Checkpoint、Subagent、MCP 与 Skills 设计。",
        ),
        (
            "RAG / 评测：",
            "熟悉 Dense/BM25 混合检索、Reranker、向量数据库、RAGAS、YAML Eval Suite、A/B 实验、Trace/Badcase 复盘与多模型 Benchmark。",
        ),
        (
            "工程能力：",
            "熟悉 Python、Pytest、AsyncIO、Pydantic、SQLite、FastAPI、Vue3、Linux、Git、MySQL、Redis，具备模块化架构设计与自动化测试能力。",
        ),
    ]
    for label, text in skills:
        add_bullet(doc, label, text)

    for paragraph in doc.paragraphs:
        paragraph.paragraph_format.widow_control = True

    doc.save(OUTPUT)
    print(OUTPUT)


if __name__ == "__main__":
    build()
