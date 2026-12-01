"""输入选择与写回保留边界的回归检查。"""
import contextlib
import io
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

import summarize_note as s


LECTURE = ("## 图文讲义\n\n" + s.LECTURE_START + "\n"
           "<!-- quantclass-artifact: test/rev -->\n### 机制\n讲义正文\n"
           "![[5_Extra/Attachments/chart.jpg]]\n" + s.LECTURE_END + "\n")
FM = '---\ntitle: 测试\nAI-summarized:\nx: 保留\n---\n'


class SummaryTests(unittest.TestCase):
    def test_lecture_scope(self):
        body = "人工笔记\n" + LECTURE + "\n## 后记\n保留后记\n"
        source = s.lecture_text(body)
        self.assertIn("讲义正文", source)
        self.assertIn("![[5_Extra/Attachments/chart.jpg]]", source)
        for excluded in ("人工笔记", "保留后记", "quantclass-artifact"):
            self.assertNotIn(excluded, source)

    def test_unmanaged_lecture(self):
        self.assertEqual(s.lecture_text("## 图文讲义\n正文\n## 其它\n其它"), "正文")

    def test_code_examples_do_not_end_lecture(self):
        code = '```markdown\n## 图文讲义\n## AI 总结\n# 示例标题\n```\n'
        body = LECTURE.replace('### 机制\n', '### 机制\n' + code)
        self.assertIn(code, s.lecture_text(body))
        self.assertEqual(s.locate_section(body)['state'], 'absent')

    def test_invalid_lecture_stops(self):
        for body in ("## 图文讲义\n", LECTURE.replace(s.LECTURE_END, ""),
                     LECTURE + LECTURE, s.LECTURE_START + "孤立哨兵",
                     LECTURE + s.LECTURE_START,
                     "## 图文讲义\n正文\n## 后记\n" + s.LECTURE_START + s.LECTURE_END,
                     "## 图文讲义\n" + s.LECTURE_END + s.LECTURE_START,
                     LECTURE.replace(s.LECTURE_END, "## 下一节\n" + s.LECTURE_END)):
            with self.subTest(body=body), self.assertRaises(ValueError):
                s.lecture_text(body)

    def test_legacy_stops_before_lecture(self):
        body = "## AI 总结\n旧总结\n\n" + LECTURE
        sec = s.locate_section(body)
        self.assertEqual(s.extract_summary(body, sec), "旧总结")
        self.assertEqual(body[sec['content_end']:], LECTURE)

    def test_legacy_s_boundaries(self):
        for header in ("## 拆分工作区", "## 评分理由", "## 外部评价", "# 全文", "## Highlight"):
            body = "## AI 总结\n旧总结\n\n" + header + "\n后文"
            self.assertEqual(s.extract_summary(body, s.locate_section(body)), "旧总结")

    def run_write(self, body, replace=False):
        with tempfile.TemporaryDirectory() as d:
            note = Path(d)/'note.md'
            summary = Path(d)/'summary.md'
            note.write_text(FM + body)
            summary.write_text('**一句话概括**：新总结\n')
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                code = s.cmd_write(Namespace(note=str(note), summary_file=str(summary), replace=replace))
            return code, s.read_text(note)

    def test_new_summary_preserves_body_and_yaml(self):
        body = LECTURE + '\n## 人工笔记\n保留\n'
        code, out = self.run_write(body)
        fm, newbody = s.split_frontmatter(out)
        self.assertEqual(code, 0)
        self.assertEqual(fm, FM.replace('AI-summarized:', 'AI-summarized: true'))
        self.assertTrue(newbody.lstrip().startswith('## AI 总结'))
        sec = s.locate_section(newbody)
        self.assertEqual(newbody[sec['content_end']:].lstrip('\n'), body)

    def test_replace_requires_authorization(self):
        body = '## AI 总结\n旧总结\n\n' + LECTURE
        code, out = self.run_write(body)
        self.assertEqual(code, 3)
        self.assertEqual(out, FM + body)

    def test_replace_legacy_preserves_lecture(self):
        code, out = self.run_write('## AI 总结\n旧总结\n\n'+LECTURE, True)
        self.assertEqual(code, 0)
        self.assertTrue(out.endswith(LECTURE))
        self.assertNotIn('旧总结', out)

    def test_move_managed_summary_after_yaml(self):
        body = '人工前言\n\n'+LECTURE+'\n## AI 总结\n\n'+s.managed_block('旧总结')+'\n'
        code, out = self.run_write(body, True)
        self.assertEqual(code, 0)
        _, newbody = s.split_frontmatter(out)
        self.assertTrue(newbody.lstrip().startswith('## AI 总结'))
        self.assertIn('人工前言\n\n'+LECTURE, newbody)
        self.assertEqual(newbody.count(s.MARK_START), 1)

    def test_source_prefers_lecture_over_unresolved_transcript(self):
        with tempfile.TemporaryDirectory() as d:
            note = Path(d)/'note.md'
            note.write_text('---\ntranscript: "[[missing.txt]]"\n---\n## AI 总结\n旧总结\n\n'+LECTURE)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(s.cmd_source(Namespace(note=str(note))), 0)
            self.assertIn('讲义正文', output.getvalue())
            self.assertNotIn('旧总结', output.getvalue())

    def test_article_and_transcript_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root/'CLAUDE.md').touch()
            note = root/'note.md'
            note.write_text('---\ntranscript: "[[lecture.txt]]"\n---\n## AI 总结\n旧总结\n# 全文\n文章原文')
            (root/'lecture.txt').write_text('完整转录')
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                s.cmd_source(Namespace(note=str(note)))
            self.assertIn('完整转录', output.getvalue())
            self.assertIn('文章原文', output.getvalue())
            self.assertNotIn('旧总结', output.getvalue())
            note.write_text('## AI 总结\n旧总结\n# 全文\n文章原文')
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                s.cmd_source(Namespace(note=str(note)))
            self.assertIn('文章原文', output.getvalue())
            self.assertNotIn('旧总结', output.getvalue())

    def test_relocate_preserves_lecture_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as d:
            note, source = Path(d)/'note.md', Path(d)/'S-0001-test.md'
            note.write_text(FM+'## AI 总结\n\n'+s.managed_block('完整总结')+'\n\n'+LECTURE)
            source.write_text('---\nid: S-0001\n---\n## AI 总结\n\n## 拆分工作区\n保留\n')
            args = Namespace(note=str(note), s_path=str(source))
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(s.cmd_relocate(args), 0)
                first = note.read_bytes(), source.read_bytes()
                self.assertEqual(s.cmd_relocate(args), 0)
            self.assertEqual(first, (note.read_bytes(), source.read_bytes()))
            self.assertTrue(s.read_text(note).endswith(LECTURE))
            self.assertIn('完整总结', s.read_text(source))
            self.assertIn('## 拆分工作区\n保留', s.read_text(source))

    def test_crlf_source_is_not_normalized(self):
        with tempfile.TemporaryDirectory() as d:
            note = Path(d)/'note.md'
            note.write_bytes(LECTURE.replace('\n','\r\n').encode())
            self.assertEqual(s.read_text(note).encode(), note.read_bytes())
            self.assertIn('讲义正文', s.lecture_text(s.read_text(note)))


if __name__ == '__main__':
    unittest.main()
