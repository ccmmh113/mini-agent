from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    HRFlowable,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "黄梦晨_Agent开发_最新项目版.pdf"

pdfmetrics.registerFont(TTFont("YaHei", r"C:\Windows\Fonts\msyh.ttc"))
pdfmetrics.registerFont(TTFont("YaHeiBold", r"C:\Windows\Fonts\msyhbd.ttc"))

INK = colors.HexColor("#202124")
ACCENT = colors.HexColor("#1769AA")
MUTED = colors.HexColor("#555B65")
RULE = colors.HexColor("#B8C3CC")


def styles():
    return {
        "name": ParagraphStyle(
            "name", fontName="YaHeiBold", fontSize=17, leading=19, alignment=TA_CENTER,
            textColor=INK, spaceAfter=1.8 * mm,
        ),
        "contact": ParagraphStyle(
            "contact", fontName="YaHei", fontSize=7.5, leading=9, alignment=TA_CENTER,
            textColor=MUTED, spaceAfter=0.8 * mm,
        ),
        "intent": ParagraphStyle(
            "intent", fontName="YaHeiBold", fontSize=8, leading=9.5, alignment=TA_CENTER,
            textColor=ACCENT, spaceAfter=1.4 * mm,
        ),
        "section": ParagraphStyle(
            "section", fontName="YaHeiBold", fontSize=9.4, leading=10.6, textColor=ACCENT,
            spaceBefore=1.4 * mm, spaceAfter=0.6 * mm,
        ),
        "project": ParagraphStyle(
            "project", fontName="YaHeiBold", fontSize=8.35, leading=9.4, textColor=INK,
        ),
        "meta": ParagraphStyle(
            "meta", fontName="YaHeiBold", fontSize=7.3, leading=9.4, alignment=TA_RIGHT,
            textColor=MUTED,
        ),
        "summary": ParagraphStyle(
            "summary", fontName="YaHei", fontSize=7.05, leading=8.2, textColor=MUTED,
            spaceAfter=0.55 * mm,
        ),
        "bullet": ParagraphStyle(
            "bullet", fontName="YaHei", fontSize=6.95, leading=8.25, textColor=INK,
            leftIndent=3.4 * mm, firstLineIndent=-3.4 * mm, spaceAfter=0.25 * mm,
            splitLongWords=False, wordWrap="CJK",
        ),
        "edu": ParagraphStyle(
            "edu", fontName="YaHei", fontSize=7.25, leading=8.4, textColor=INK,
        ),
        "edu_bold": ParagraphStyle(
            "edu_bold", fontName="YaHeiBold", fontSize=7.35, leading=8.4, textColor=INK,
        ),
        "edu_right": ParagraphStyle(
            "edu_right", fontName="YaHei", fontSize=7.25, leading=8.4, alignment=TA_RIGHT,
            textColor=INK,
        ),
        "award": ParagraphStyle(
            "award", fontName="YaHei", fontSize=6.8, leading=8, textColor=MUTED,
        ),
    }


def section(story, text, s):
    story.append(Paragraph(text, s["section"]))
    story.append(HRFlowable(width="100%", thickness=0.8, color=ACCENT, spaceAfter=0.8 * mm))


def project_heading(story, title, meta, s):
    table = Table(
        [[Paragraph(title, s["project"]), Paragraph(meta, s["meta"])]],
        colWidths=[132 * mm, 53 * mm],
        hAlign="LEFT",
    )
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    story.append(table)


def bullet(story, label, text, s):
    story.append(Paragraph(f'<font color="#1769AA">●</font> <b>{label}</b>{text}', s["bullet"]))


def build():
    s = styles()
    doc = BaseDocTemplate(
        str(OUTPUT),
        pagesize=A4,
        leftMargin=12 * mm,
        rightMargin=12 * mm,
        topMargin=7 * mm,
        bottomMargin=6 * mm,
        title="黄梦晨 - Agent开发简历",
        author="黄梦晨",
    )
    frame = Frame(doc.leftMargin, doc.bottomMargin, doc.width, doc.height, id="resume")
    doc.addPageTemplates([PageTemplate(id="resume", frames=[frame])])
    story = [
        Paragraph("黄 梦 晨", s["name"]),
        Paragraph(
            "电话：17362287801&nbsp;&nbsp; | &nbsp;&nbsp;邮箱：cmhh1211@163.com&nbsp;&nbsp; | &nbsp;&nbsp;"
            "GitHub：https://github.com/ccmmh113",
            s["contact"],
        ),
        Paragraph("求职意向：Agent 开发 / 大模型应用开发", s["intent"]),
    ]

    section(story, "项目经历", s)
    project_heading(story, "本地 AI Coding Agent Harness", "个人项目  2026.03 - 至今", s)
    story.append(Paragraph(
        "独立设计并实现面向本地代码项目的 Agent Harness，覆盖模型接入、工具安全执行、上下文治理、状态恢复、可观测性与自动化评测闭环。",
        s["summary"],
    ))
    bullet(story, "Agent Runtime 与事件架构：",
           "统一封装 OpenAI、DeepSeek、Claude 调用链路，将 Agent 运行过程抽象为协议无关 RuntimeEvent 流，并以 Consumer 解耦 CLI/ACP 展示、Checkpoint 与 Trace 持久化。", s)
    bullet(story, "Tool Runtime 安全边界：",
           "基于 ToolRegistry 动态加载文件、Bash、Note、Skills、MCP 与 Subagent 工具；在 ToolRuntime 中实现 JSON Schema 参数校验、Policy/Observer、危险命令确认、Fresh-Read 写前校验、幂等回放及 Workspace Diff。", s)
    bullet(story, "上下文与状态治理：",
           "设计 Tool Result Budget、Snip、Micro-Compact、Context Collapse、Auto-Compact 五层压缩；保护活跃工具链并支持超大结果落盘。真实评测平均压缩率 43.42%，上下文 token 从 2099 降至 1170。", s)
    bullet(story, "记忆、恢复与 Subagent：",
           "实现 Markdown 长期记忆、Task Memory、Episode 与版本化 Checkpoint 校验恢复；通过 task 工具创建独立消息历史、受限工具白名单和独立 Runtime 的子 Agent，避免递归委派失控。", s)
    bullet(story, "Trace 与 Eval 闭环：",
           "构建 SQLite Trace、真实运行 events/manifest/badcase 导出及失败分类；实现 YAML Suite、可组合 Scorer、EvalRunReport 和真实多模型 Benchmark，并通过 agent_run_id 关联评测结果与执行链路。", s)
    bullet(story, "量化验证与工程质量：",
           "设计 memory-on/off A/B 对照，任务通过率由 29.63% 提升至 96.30%，read_file 调用减少 50%，总 token 下降 15.59%；当前覆盖 380 项自动化测试。", s)
    story.append(Spacer(1, 0.6 * mm))

    project_heading(story, "TinyRAG：面向长文档的多策略检索增强生成系统", "个人项目  2026.01 - 至今", s)
    story.append(Paragraph(
        "围绕混合检索、查询路由、长上下文治理、结构化记忆与检索质量评测，构建可配置的长文档 RAG 系统。",
        s["summary"],
    ))
    bullet(story, "Pipeline 与策略路由：",
           "设计 9 步 RAG Pipeline，支持 7 类 Embedding、4 类 LLM、4 种路由策略、3 种检索器和 3 种压缩策略；根据语言、长度与关键词特征动态选择检索路径。", s)
    bullet(story, "混合检索与重排序：",
           "融合 Dense、BM25、RRF 与加权召回，接入 BGE-Reranker 交叉编码器重排序；Precision@10 从 0.6778 提升至 0.7136，MRR 从 0.8981 提升至 0.9413。", s)
    bullet(story, "长上下文与记忆：",
           "采用 Markdown 语义切割、Parent-Child 两级分块、token 预算裁剪与语义去重；设计短期/长期双层记忆，支持用户偏好与笔记的语义召回。", s)
    bullet(story, "评测与复盘：",
           "构建覆盖精确匹配、语义问答、多跳、代码理解和对比问题的自动化评测集，统计 Precision、Recall、Hit@K、MRR、Latency，并按 trace_id 复盘执行链路。", s)

    section(story, "教育背景", s)
    edu = Table([
        [Paragraph("2025.09 - 2028.07", s["edu"]), Paragraph("北京交通大学  通信工程", s["edu_bold"]), Paragraph("硕士在读", s["edu_right"])],
        [Paragraph("2021.09 - 2025.07", s["edu"]), Paragraph("河北科技大学  电子信息工程", s["edu_bold"]), Paragraph("本科  GPA：3.8/4.0", s["edu_right"])],
    ], colWidths=[43 * mm, 88 * mm, 54 * mm])
    edu.setStyle(TableStyle([
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0.4 * mm), ("BOTTOMPADDING", (0, 0), (-1, -1), 0.4 * mm),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    story.append(edu)
    story.append(Paragraph(
        "主修：生成式人工智能原理与应用、大模型原理与应用、数字图像处理&nbsp;&nbsp; | &nbsp;&nbsp;"
        "全国大学生电子设计竞赛国家二等奖、飞行器设计大赛国家一等奖",
        s["award"],
    ))

    section(story, "专业技能", s)
    bullet(story, "Agent / 大模型：",
           "熟悉 Transformer、Prompt Engineering、Function Calling、Structured Output；掌握 Agent Harness、Tool Runtime、上下文压缩、Memory、Checkpoint、Subagent、MCP 与 Skills 设计。", s)
    bullet(story, "RAG / 评测：",
           "熟悉 Dense/BM25 混合检索、Reranker、向量数据库、RAGAS、YAML Eval Suite、A/B 实验、Trace/Badcase 复盘与多模型 Benchmark。", s)
    bullet(story, "工程能力：",
           "熟悉 Python、Pytest、AsyncIO、Pydantic、SQLite、FastAPI、Vue3、Linux、Git、MySQL、Redis，具备模块化架构设计与自动化测试能力。", s)

    doc.build(story)
    print(OUTPUT)


if __name__ == "__main__":
    build()
