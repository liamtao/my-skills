#!/usr/bin/env python3
"""为「## AI 总结」skill 提供机械支撑：选择原文、探测区块状态、安全落地。

总结内容由调用方（LLM）生成，本脚本不产文字，只负责三件确定性的活：
  1. 优先提取图文讲义；旧笔记回退 transcript，普通文章读取正文；
  2. 探测笔记里「## AI 总结」区块的状态（缺失 / 空 / 已有内容）；
  3. 把总结文本安全写进该区块——缺失则在 frontmatter 后新建；已有内容则要求 --replace 才覆盖。

写进去的内容用一对 HTML 注释哨兵包裹（Obsidian 阅读视图里不可见），
这样重复总结时能精准替换我们自己写的那段，绝不误伤人工笔记正文。

子命令：
  inspect  <note>                    打印输入来源 + 区块状态（供 LLM 决策）
  source   <note>                    输出选中的完整原文（不含已有总结）
  write    <note> --summary-file <f> 把 <f> 的内容写进区块；已有内容时须加 --replace
  relocate <note> <S 路径>           把笔记 AI 总结搬进 S，笔记该节换成 ![[S#AI 总结]] 回链
                                     （intake 用；幂等：已回链 no-op，笔记该节为空则报错）
"""
import argparse
import re
import sys
from pathlib import Path

# `transcript` 指向"当前该用的那份"：优化过就是 transcripts-optimized/ 里的 -opt.txt，
# 没优化过就是 transcripts/ 里的原文。两个目录都要找。
TRANSCRIPT_DIRS = (
    "5_Extra/Attachments/transcripts",
    "5_Extra/Attachments/transcripts-optimized",
)
AI_HEADER = "## AI 总结"  # 新建区块时用库里主流写法（142/149 篇如此）
MARK_START = "<!-- ai-summary:start -->"
MARK_END = "<!-- ai-summary:end -->"
LECTURE_HEADER_RE = re.compile(r"^##[ \t]+图文讲义[ \t]*\r?$", re.MULTILINE)
LECTURE_START = "<!-- quantclass-lecture:start -->"
LECTURE_END = "<!-- quantclass-lecture:end -->"

# 探测已有区块：容忍 H1/H2/H3、AI 与"总结"之间有无空格（库里三种写法并存）
HEADER_RE = re.compile(r"^#{1,3}[ \t]*AI[ \t]*总结[ \t]*\r?$", re.MULTILINE)

# legacy 区块（无哨兵）向下延伸到这些锚点之一为止
# 「## AI 总结」内容区的下界锚点：Article 模板（## Highlight / # 全文）+ S 节点后续段
# （## 拆分工作区 / ## 评分理由 / ## 外部评价）。缺 S 段会让 legacy 区间冲到 EOF，
# --replace 时连删 S 的后三段。
LEGACY_STOP = re.compile(r"^(## 图文讲义|## Highlight|# 全文|# [^#]|## 拆分工作区|## 评分理由|## 外部评价)")


def read_text(p: Path) -> str:
    with p.open(encoding="utf-8", newline="") as f:
        return f.read()


def write_text(p: Path, text: str):
    with p.open("w", encoding="utf-8", newline="") as f:
        f.write(text)


def heading_text(text: str) -> str:
    """隐藏代码围栏内的示例标题，保持所有字符偏移不变。"""
    fence = None
    lines = []
    for line in text.splitlines(keepends=True):
        mark = re.match(r" {0,3}(`{3,}|~{3,})(.*)", line)
        hidden = fence is not None or mark is not None
        if mark:
            token, tail = mark.groups()
            if fence is None:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence) and not tail.strip():
                fence = None
        lines.append(re.sub(r"[^\r\n]", " ", line) if hidden else line)
    return "".join(lines)


def lecture_text(body: str):
    """图文讲义不存在时返回 None；存在但不完整时拒绝回退旧转录。"""
    headings = heading_text(body)
    headers = list(LECTURE_HEADER_RE.finditer(headings))
    if len(headers) > 1:
        raise ValueError("存在多个 ## 图文讲义，无法确定输入")
    if not headers:
        if LECTURE_START in body or LECTURE_END in body:
            raise ValueError("发现讲义哨兵但缺少 ## 图文讲义 标题")
        return None
    hm = headers[0]
    rest = body[hm.end():]
    boundary = re.search(r"^#{1,2}[ \t]+\S", headings[hm.end():], re.MULTILINE)
    section = rest[:boundary.start()] if boundary else rest
    if LECTURE_START in body or LECTURE_END in body:
        if body.count(LECTURE_START) != 1 or body.count(LECTURE_END) != 1:
            raise ValueError("图文讲义哨兵缺失或重复")
        if LECTURE_START not in section or LECTURE_END not in section:
            raise ValueError("图文讲义哨兵位于该节之外")
        start = section.index(LECTURE_START) + len(LECTURE_START)
        end = section.index(LECTURE_END)
        if end < start:
            raise ValueError("图文讲义哨兵顺序错误")
        section = section[start:end]
    section = re.sub(r"<!-- quantclass-artifact:.*?-->", "", section).strip()
    if not section or not re.sub(r"<!--.*?-->", "", section, flags=re.DOTALL).strip():
        raise ValueError("图文讲义为空，请先完成课程发布")
    return section


def split_frontmatter(text: str):
    """返回 (frontmatter_含结尾换行, body)。无 frontmatter 时 frontmatter 为 ''。"""
    if not text.startswith("---\n") and not text.startswith("---\r\n"):
        return "", text
    lines = text.splitlines(keepends=True)
    for i in range(1, len(lines)):
        if lines[i].rstrip("\r\n") == "---":
            fm = "".join(lines[: i + 1])
            body = "".join(lines[i + 1 :])
            return fm, body
    return "", text  # frontmatter 未闭合，当作没有


def parse_transcript_link(frontmatter: str, key: str = "transcript"):
    """从 frontmatter 抽出 transcript 双链里的文件名，没有则 None。"""
    m = re.search(
        rf'^{re.escape(key)}:\s*"?\[\[([^\]|]+?)(?:\|[^\]]*)?\]\]"?\s*$',
        frontmatter,
        re.MULTILINE,
    )
    return m.group(1).strip() if m else None


def resolve_transcript(note: Path, filename: str):
    """按 vault 惯例定位 transcript 文件：先查标准目录，再向上递归兜底。"""
    for base in [note.parent, *note.parents]:
        for d in TRANSCRIPT_DIRS:
            cand = base / d / filename
            if cand.exists():
                return cand
    # 兜底：从含 .git / CLAUDE.md 的最近祖先开始递归搜文件名
    for base in [note.parent, *note.parents]:
        if (base / ".git").exists() or (base / "CLAUDE.md").exists():
            hits = list(base.rglob(filename))
            if hits:
                return hits[0]
            break
    return None


def locate_section(body: str):
    """定位 body 里的 AI 总结区块。

    返回 dict：
      state: 'absent' | 'managed_empty' | 'managed_filled' | 'legacy_filled'
      header_start, header_end: 「## AI 总结」标题行在 body 中的字符区间
      content_start, content_end: 我们该替换的内容区间（含/不含哨兵见 state）
    """
    headings = heading_text(body)
    hm = HEADER_RE.search(headings)
    if not hm:
        return {"state": "absent"}

    header_start, header_end = hm.start(), hm.end()
    rest = body[header_end:]
    lecture = LECTURE_HEADER_RE.search(headings[header_end:])
    if lecture:
        rest = rest[:lecture.start()]

    ms = re.search(re.escape(MARK_START), rest)
    me = re.search(re.escape(MARK_END), rest)
    if ms and me and me.start() > ms.start():
        inner = rest[ms.end() : me.start()].strip()
        return {
            "state": "managed_empty" if not inner else "managed_filled",
            "header_start": header_start,
            "header_end": header_end,
            # 替换范围 = 从哨兵起始到哨兵结束（含两枚哨兵）
            "content_start": header_end + ms.start(),
            "content_end": header_end + me.end(),
        }

    # 无哨兵：legacy。区块向下延伸到锚点或 EOF
    stop = None
    for m in re.finditer(r"^.*$", rest, re.MULTILINE):
        line = m.group(0)
        if LEGACY_STOP.match(line):
            stop = header_end + m.start()
            break
    content_end = stop if stop is not None else header_end + len(rest)
    inner = body[header_end:content_end].strip()
    return {
        "state": "legacy_filled" if inner else "managed_empty",
        "header_start": header_start,
        "header_end": header_end,
        "content_start": header_end,
        "content_end": content_end,
    }


def managed_block(summary: str) -> str:
    return f"{MARK_START}\n{summary.strip()}\n{MARK_END}"


def _splice(body: str, sec: dict, block: str) -> str:
    """把 block 放进 sec 圈定的 AI 总结内容区间，两侧规整空行；区间后无正文时只留单换行。"""
    before = body[: sec["header_end"]].rstrip("\n")
    after = body[sec["content_end"] :].lstrip("\n")
    out = before + "\n\n" + block
    return out + ("\n\n" + after if after.strip() else "\n")


def extract_summary(body: str, sec: dict) -> str:
    """从已填充的 AI 总结区块抽出纯总结文本（去掉哨兵）。"""
    seg = body[sec["content_start"] : sec["content_end"]]
    return seg.replace(MARK_START, "").replace(MARK_END, "").strip()


# 回链透视：![[...#AI 总结]]（用于 relocate 幂等判定：笔记该节已是回链就不再搬）
_TRANSCLUDE_RE = re.compile(r"!\[\[[^\]]*#\s*AI[ \t]*总结")
_ID_RE = re.compile(r"^id:\s*(\S+)", re.MULTILINE)


def s_display_id(s_fm: str, s_path: Path) -> str:
    """取 S 的展示 id（回链 [[文件名|id]] 里的 id）：优先 frontmatter 的 id，兜底文件名前缀。"""
    m = _ID_RE.search(s_fm)
    if m:
        return m.group(1).strip()
    m2 = re.match(r"(S-\d{4})", s_path.stem)
    return m2.group(1) if m2 else s_path.stem


def cmd_inspect(args):
    note = Path(args.note).resolve()
    if not note.exists():
        print(f"ERROR: note not found: {note}", file=sys.stderr)
        return 2
    text = read_text(note)
    fm, body = split_frontmatter(text)

    try:
        lecture = lecture_text(body)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 4
    if lecture is not None:
        print("SOURCE: lecture")
        print(f"LECTURE: present ({len(lecture)} characters)")
        print("TRANSCRIPT: SKIPPED (图文讲义优先)")
        print(f"SECTION: {locate_section(body)['state']}")
        return 0

    tfile = parse_transcript_link(fm) if fm else None
    print("SOURCE: transcript" if tfile else "SOURCE: article")
    print("LECTURE: absent")
    if tfile:
        tpath = resolve_transcript(note, tfile)
        if tpath:
            # 优化过的笔记 transcript 指向 -opt.txt；原文另存 transcript-source
            kind = "optimized" if tpath.stem.endswith("-opt") else "raw"
            print(f"TRANSCRIPT: {tpath}")
            print(f"TRANSCRIPT_KIND: {kind}")
        else:
            # 产物被删了也不该卡死：退回 transcript-source 的 ASR 原文
            sfile = parse_transcript_link(fm, "transcript-source")
            spath = resolve_transcript(note, sfile) if sfile else None
            if spath:
                print(f"TRANSCRIPT: {spath}")
                print("TRANSCRIPT_KIND: raw (transcript 指向的产物不在，已回退 transcript-source)")
            else:
                print(f"TRANSCRIPT: UNRESOLVED ({tfile})")
    else:
        print("TRANSCRIPT: NONE")

    print(f"SECTION: {locate_section(body)['state']}")
    return 0


def cmd_source(args):
    note = Path(args.note).resolve()
    fm, body = split_frontmatter(read_text(note))
    lecture = lecture_text(body)
    if lecture is not None:
        print(lecture)
        return 0
    sec = locate_section(body)
    if sec["state"] != "absent":
        body = body[:sec["header_start"]] + body[sec["content_end"]:]
    tfile = parse_transcript_link(fm)
    if tfile:
        tpath = resolve_transcript(note, tfile)
        if tpath is None:
            sfile = parse_transcript_link(fm, "transcript-source")
            tpath = resolve_transcript(note, sfile) if sfile else None
        if tpath is None:
            raise ValueError(f"transcript 无法定位：{tfile}")
        body += "\n\n" + read_text(tpath)
    print(body.strip())
    return 0


def set_ai_summarized(fm: str) -> str:
    """在 frontmatter 中将 AI-summarized 设为 true。"""
    if not fm:
        return fm
    if re.search(r"^AI-summarized:[ \t]*.*$", fm, re.MULTILINE):
        return re.sub(
            r"^AI-summarized:[ \t]*[^\r\n]*", "AI-summarized: true", fm, flags=re.MULTILINE
        )
    else:
        # 在结尾的 --- 之前插入
        lines = fm.splitlines(keepends=True)
        if len(lines) >= 2 and lines[-1].rstrip("\r\n") == "---":
            return "".join(lines[:-1]) + "AI-summarized: true\n" + lines[-1]
        return fm


def cmd_write(args):
    note = Path(args.note).resolve()
    if not note.exists():
        print(f"ERROR: note not found: {note}", file=sys.stderr)
        return 2
    summary = read_text(Path(args.summary_file))
    text = read_text(note)
    fm, body = split_frontmatter(text)
    sec = locate_section(body)

    if sec["state"] in ("managed_filled", "legacy_filled") and not args.replace:
        print(
            "ERROR: 「## AI 总结」已有内容。请先向用户确认，确认覆盖后加 --replace 重跑。",
            file=sys.stderr,
        )
        return 3

    block = managed_block(summary)

    # 总结固定紧随 YAML；已有总结位于后方时只移动总结，保留其余正文顺序。
    if sec["state"] != "absent":
        body = body[:sec["header_start"]] + body[sec["content_end"]:]
    prefix = "\n" if fm else ""
    remaining = body.lstrip("\r\n")
    new_body = f"{prefix}{AI_HEADER}\n\n{block}\n\n{remaining}"

    fm = set_ai_summarized(fm)
    out = fm + new_body if fm else new_body
    write_text(note, out)
    print(f"WROTE: {note}  (previous state: {sec['state']})")
    return 0


def cmd_relocate(args):
    note = Path(args.note).resolve()
    spath = Path(args.s_path).resolve()
    if not note.exists():
        print(f"ERROR: note not found: {note}", file=sys.stderr)
        return 2
    if not spath.exists():
        print(f"ERROR: S not found: {spath}", file=sys.stderr)
        return 2

    ntext = read_text(note)
    nfm, nbody = split_frontmatter(ntext)
    nsec = locate_section(nbody)

    # 幂等：笔记该节已是 ![[S#AI 总结]] 回链 → 无需搬运
    if nsec["state"] in ("managed_filled", "legacy_filled"):
        seg = nbody[nsec["content_start"] : nsec["content_end"]]
        if _TRANSCLUDE_RE.search(seg):
            print(f"SKIP: 已回链，无需搬运: {note}")
            return 0

    # 空区块 → 没总结可搬，不猜；提示先跑 xbx-quant-summarize
    if nsec["state"] in ("absent", "managed_empty"):
        print(
            "ERROR: 笔记「## AI 总结」为空——请先跑 xbx-quant-summarize 生成，再 relocate。",
            file=sys.stderr,
        )
        return 3

    summary = extract_summary(nbody, nsec)
    if not summary:
        print("ERROR: 笔记「## AI 总结」抽不出正文。", file=sys.stderr)
        return 3

    # 写进 S：relocate 独占落笔 S 的 AI 总结（S 已填则覆盖，幂等）
    stext = read_text(spath)
    sfm, sbody = split_frontmatter(stext)
    ssec = locate_section(sbody)
    if ssec["state"] == "absent":
        print(f"ERROR: S 缺「## AI 总结」区块: {spath}", file=sys.stderr)
        return 4
    new_sbody = _splice(sbody, ssec, managed_block(summary))
    write_text(spath, (sfm + new_sbody) if sfm else new_sbody)

    # 笔记该节换成回链块（沿用现有 course 格式）
    s_name = spath.stem
    s_id = s_display_id(sfm, spath)
    link = (
        f"已引入经验知识库，权威总结见 [[{s_name}|{s_id}]]：\n\n"
        f"![[{s_name}#AI 总结]]"
    )
    new_nbody = _splice(nbody, nsec, link)
    write_text(note, (nfm + new_nbody) if nfm else new_nbody)

    print(f"RELOCATED: {note}  ->  {s_id}  ({spath.name})")
    return 0


def main():
    ap = argparse.ArgumentParser(description="AI 总结区块的定位与落地支撑脚本")
    sub = ap.add_subparsers(dest="cmd", required=True)

    pi = sub.add_parser("inspect", help="打印输入来源 + 区块状态")
    pi.add_argument("note")
    pi.set_defaults(func=cmd_inspect)

    ps = sub.add_parser("source", help="输出选中的原文，不含已有 AI 总结")
    ps.add_argument("note")
    ps.set_defaults(func=cmd_source)

    pw = sub.add_parser("write", help="把总结写进 AI 总结区块")
    pw.add_argument("note")
    pw.add_argument("--summary-file", required=True, help="含总结正文的文件（不含标题/哨兵）")
    pw.add_argument("--replace", action="store_true", help="覆盖区块里已有的内容")
    pw.set_defaults(func=cmd_write)

    pr = sub.add_parser(
        "relocate", help="把笔记 AI 总结搬进 S，笔记该节换成 ![[S#AI 总结]] 回链"
    )
    pr.add_argument("note")
    pr.add_argument("s_path", help="目标 S 笔记路径")
    pr.set_defaults(func=cmd_relocate)

    args = ap.parse_args()
    try:
        return args.func(args)
    except (ValueError, OSError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 4


if __name__ == "__main__":
    sys.exit(main())
