#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""markdowncli 技能配套的 Markdown 格式校验与机械修复脚本（仅依赖标准库）。

用法：
    python check_md.py --fix doc.md                    # 新建文档
    python check_md.py --fix --existing doc.md         # 修改已有文档
    python check_md.py --fix --template README.md      # 模板例外文档（保留原标题体系与元信息，只查块间空行与列表符号）
    python check_md.py doc.md                          # 只检查不修改

退出码：0 表示无 ERROR（WARN 仅提示）；1 表示存在 ERROR；2 表示参数或文件读取错误。
保留原文件编码（UTF-8 / UTF-8 BOM / UTF-16 / GB18030）与 CRLF/LF 行尾。
"""

import argparse
import os
import re
import sys
import urllib.parse

TAIL_MARK = '*本文档由 markdowncli 技能辅助生成*'
CN_DIGITS = '零一二三四五六七八九'

RE_FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})')
RE_HEADING = re.compile(r'^ {0,3}(#{1,})(?:\s+(.*?))?\s*$')
RE_SETEXT = re.compile(r'^ {0,3}(=+|-+)\s*$')
RE_INLINE_CODE = re.compile(r'(`+).+?\1')
RE_FM_KEY = re.compile(r'^[A-Za-z_][\w.-]*\s*:')
RE_HR = re.compile(r'^ {0,3}([-*_])(?: *\1){2,} *$')
RE_LIST = re.compile(r'^( {0,3})[*+](\s+)(.*)$')
RE_ORDERED = re.compile(r'^( {0,3})(\d+)\.(\s+)(.*)$')
RE_MD_LIST = re.compile(r'^\s*[-*+]\s+')
RE_PNCN = re.compile(r'^ {0,3}（\d+）\s*(.*)$')
RE_CITE = re.compile(r'\[(\d+)\]\((.*?)\)(?=,|$)')
RE_REF = re.compile(r'^>\s*\[(\d+)\]\s*\[.*?\]\((.*)\)\s*$')
RE_IMG = re.compile(r'!\[[^\]]*\]\(([^)]+)\)')
MAX_LIST_NUM = 999  # 有序项编号超过此值视为年份等正文而非列表（如 "2023. 公司发布…"），不转换


def int_to_cn(n):
    if n < 10:
        return CN_DIGITS[n]
    if n < 20:
        return '十' + (CN_DIGITS[n % 10] if n % 10 else '')
    if n < 100:
        s = CN_DIGITS[n // 10] + '十'
        return s + (CN_DIGITS[n % 10] if n % 10 else '')
    return str(n)


def read_raw(path):
    with open(path, 'rb') as f:
        raw = f.read()
    crlf = raw.count(b'\r\n')
    lf = raw.count(b'\n')
    newline = '\r\n' if crlf > 0 and crlf * 2 >= lf else '\n'
    if raw.startswith(b'\xff\xfe') or raw.startswith(b'\xfe\xff'):
        return raw, raw.decode('utf-16'), 'utf-16', newline
    if raw.startswith(b'\xef\xbb\xbf'):
        return raw, raw.decode('utf-8-sig'), 'utf-8-sig', newline
    try:
        return raw, raw.decode('utf-8'), 'utf-8', newline
    except UnicodeDecodeError:
        return raw, raw.decode('gb18030'), 'gb18030', newline


def encode_raw(text, encoding, newline):
    normalized = text.replace('\r\n', '\n').rstrip('\n') + '\n'
    out = normalized.replace('\n', newline)
    return out.encode(encoding)


def code_flags(lines):
    """返回每行是否处于代码围栏内（含围栏行本身）。"""
    flags = []
    fence_char = None
    fence_len = 0
    for line in lines:
        m = RE_FENCE.match(line)
        if fence_char is None:
            if m:
                tok = m.group(1)
                fence_char = tok[0]
                fence_len = len(tok)
                flags.append(True)
            else:
                flags.append(False)
        else:
            flags.append(True)
            if m and m.group(1)[0] == fence_char and len(m.group(1)) >= fence_len and not line.strip().lstrip(fence_char).strip():
                fence_char = None
    return flags


def is_meta_comment(line):
    s = line.strip()
    return s.startswith('<!--') and s.endswith('-->')


def special_kind(line):
    if RE_FENCE.match(line):
        return 'fence'
    if RE_HEADING.match(line):
        return 'heading'
    if RE_HR.match(line):
        return 'hr'
    if is_meta_comment(line):
        return 'meta'
    if re.match(r'^ {0,3}>', line):
        return 'quote'
    if line.lstrip().startswith('|'):
        return 'table'
    if RE_MD_LIST.match(line):
        return 'list'
    if RE_PNCN.match(line):
        return 'pncn'
    return None


def reflow_blocks(lines):
    """将非空块之间统一为一个空行；保留列表、代码块、引用块内部行结构。"""
    blocks = []
    i = 0
    n = len(lines)
    while i < n:
        if not lines[i].strip():
            i += 1
            continue
        kind = special_kind(lines[i])
        if kind == 'fence':
            m = RE_FENCE.match(lines[i])
            tok = m.group(1)
            j = i + 1
            while j < n:
                m2 = RE_FENCE.match(lines[j])
                if m2 and m2.group(1)[0] == tok[0] and len(m2.group(1)) >= len(tok) and not lines[j].strip().lstrip(tok[0]).strip():
                    j += 1
                    break
                j += 1
            blocks.append(lines[i:j])
            i = j
        elif kind in ('heading', 'hr', 'meta'):
            blocks.append([lines[i]])
            i += 1
        elif kind == 'quote':
            j = i
            while j < n and re.match(r'^ {0,3}>', lines[j]):
                j += 1
            blocks.append(lines[i:j])
            i = j
        elif kind == 'table':
            j = i
            while j < n and lines[j].strip() and '|' in lines[j]:
                j += 1
            blocks.append(lines[i:j])
            i = j
        elif kind == 'list':
            j = i + 1
            while j < n and lines[j].strip():
                mf = RE_FENCE.match(lines[j])
                if mf and (RE_MD_LIST.match(lines[j]) or lines[j].startswith(' ')):
                    # 列表内嵌围栏代码块：完整吞入直到闭围栏，避免内部空行被拆开
                    tok = mf.group(1)
                    j += 1
                    while j < n:
                        m2 = RE_FENCE.match(lines[j])
                        j += 1
                        if m2 and m2.group(1)[0] == tok[0] and len(m2.group(1)) >= len(tok) and not lines[j - 1].strip().lstrip(tok[0]).strip():
                            break
                    continue
                # 列表项或缩进续行归入同一列表块，遇到未缩进的新块则拆分
                if RE_MD_LIST.match(lines[j]) or (lines[j].startswith(' ') and special_kind(lines[j]) != 'heading'):
                    j += 1
                else:
                    break
            blocks.append(lines[i:j])
            i = j
        elif kind == 'pncn':
            j = i + 1
            while j < n and lines[j].strip() and lines[j].startswith('  ') and special_kind(lines[j]) != 'fence':
                j += 1
            if j < n and RE_SETEXT.match(lines[j]):
                j += 1  # setext 下划线并入上一段，避免把标题拆成"段落 + 分隔线"
            blocks.append(lines[i:j])
            i = j
        else:
            j = i + 1
            while j < n and lines[j].strip() and special_kind(lines[j]) is None:
                j += 1
            if j < n and RE_SETEXT.match(lines[j]):
                j += 1  # setext 下划线并入上一段，避免把标题拆成"段落 + 分隔线"
            blocks.append(lines[i:j])
            i = j
    return blocks


def blocks_to_text(blocks):
    return '\n\n'.join('\n'.join(b) for b in blocks)


def convert_lists(lines):
    flags = code_flags(lines)
    out = []
    stack = []  # [indent, next_num]
    for idx, line in enumerate(lines):
        if flags[idx] or not line.strip():
            out.append(line)
            continue
        m = RE_LIST.match(line)
        if m:
            while stack and stack[-1][0] >= len(m.group(1)):
                stack.pop()
            out.append('{}- {}'.format(m.group(1), m.group(3)))
            continue
        mo = RE_ORDERED.match(line)
        if mo:
            indent = len(mo.group(1))
            while stack and stack[-1][0] > indent:
                stack.pop()
            if int(mo.group(2)) > MAX_LIST_NUM:
                # 编号达到四位数（如年份 "2023. 公司发布…"）视为正文而非列表项，不转换
                out.append(line)
                continue
            if stack and stack[-1][0] == indent:
                num = stack[-1][1]
                stack[-1][1] += 1
            else:
                num = 1
                stack.append([indent, 2])
            out.append('{}（{}） {}'.format(mo.group(1), num, mo.group(4)))
            continue
        # 非有序项的非空行：按缩进清理已结束的有序列表计数
        s = len(line) - len(line.lstrip(' '))
        while stack and stack[-1][0] >= s:
            stack.pop()
        out.append(line)
    return out


def strip_more_and_tail(text, is_new_doc, is_template):
    """处理首尾元信息，返回规范化前的文本（交由 reflow_blocks 统一空行）。"""
    body = text.replace('\r\n', '\n').strip('\n')
    if not is_template and is_new_doc and not body.lstrip().startswith('<!-- more -->'):
        body = '<!-- more -->\n\n' + body.lstrip('\n')
    if not is_template:
        lines = body.split('\n')
        while lines and not lines[-1].strip():
            lines.pop()
        if lines and lines[-1].strip() == TAIL_MARK:
            lines.pop()
            while lines and not lines[-1].strip():
                lines.pop()
        if lines and RE_HR.match(lines[-1]):
            lines.pop()
            while lines and not lines[-1].strip():
                lines.pop()
        body = '\n'.join(lines).rstrip('\n')
        if body:
            body += '\n\n---\n\n' + TAIL_MARK
        else:
            body = '---\n\n' + TAIL_MARK
    return body


def split_frontmatter(lines):
    """识别文件首的 YAML frontmatter（--- … ---），返回 (frontmatter 行, 其余行)；无则返回 ([], lines)。"""
    if lines and re.match(r'^---\s*$', lines[0]):
        for j in range(1, min(len(lines), 41)):
            if re.match(r'^(---|\.\.\.)\s*$', lines[j]):
                if any(RE_FM_KEY.match(l) for l in lines[1:j]):
                    return lines[:j + 1], lines[j + 1:]
                break
    return [], lines


def fix_mechanical(text, existing=False, template=False):
    text = text.replace('\r\n', '\n')
    # frontmatter 块整体原样保留，不参与列表转换、空行重排与 <!-- more --> 位置判断
    fm, lines = split_frontmatter(text.split('\n'))
    # 先转列表，再做首尾与块间空行（首行 <!-- more --> 由 strip_more_and_tail 处理）
    lines = convert_lists(lines)
    body = '\n'.join(lines)
    body = strip_more_and_tail(body, not existing, template)
    blocks = reflow_blocks(body.split('\n'))
    fixed = blocks_to_text(blocks) + '\n'
    if fm:
        fixed = '\n'.join(fm) + '\n\n' + fixed
    return fixed


def strip_code_lines(lines):
    flags = code_flags(lines)
    return [line if not flags[i] else '' for i, line in enumerate(lines)]


def check_doc(text, path, existing=False, template=False):
    errors = []
    warnings = []

    def err(line_no, rule, msg):
        errors.append('  ERROR line {:<4} [{}] {}'.format(line_no, rule, msg))

    def warn(line_no, rule, msg):
        warnings.append('  WARN  line {:<4} [{}] {}'.format(line_no, rule, msg))

    lines = text.replace('\r\n', '\n').rstrip('\n').split('\n')
    clean = strip_code_lines(lines)
    fm_len = len(split_frontmatter(lines)[0])
    for k in range(fm_len):
        clean[k] = ''  # frontmatter 不参与任何内容检查
    first_idx = next((k for k in range(fm_len, len(clean)) if clean[k].strip()), len(clean) - 1)
    first_text = clean[first_idx].strip() if clean else ''

    # 1. 首尾元信息
    if not template:
        if not existing and first_text != '<!-- more -->':
            err(first_idx + 1, 'more-marker', '新建文档首行必须为 <!-- more -->（或用 --existing / --template）')
        joined = '\n'.join(lines).rstrip()
        tail_suffix = '---\n\n' + TAIL_MARK
        if not joined.endswith(tail_suffix) and joined != tail_suffix:
            err(len(lines), 'tail-meta', '文末必须依次为 ---、空行、尾注（参考资料放在 --- 之前），或运行 --fix 自动补齐')

    # 2. 块间空行与列表机械项（只检查模式下报告汇总）
    expected = fix_mechanical(text, existing=existing, template=template).rstrip('\n').split('\n')
    current = '\n'.join(lines).rstrip('\n').split('\n')
    if current != expected:
        idx_diffs = [i + 1 for i, (a, b) in enumerate(zip(current, expected)) if a != b]
        shown = idx_diffs[:8]
        first_line = shown[0] if shown else min(len(current), len(expected))
        err(first_line, 'auto-fixable', '存在可自动修复的格式问题（块间空行/列表符号/首尾信息），涉及行：{}{}；请运行 --fix'.format(
            ', '.join(str(x) for x in shown), ' 等' if len(idx_diffs) > 8 or len(current) != len(expected) else ''))

    # 3. 标题层级与编号
    if not template:
        counters = [0] * 7
        last_nums = [0] * 7
        h2_count = 0
        prev_level = 1
        prev_heading_line = None
        seen_nonblank_after_heading = True
        chain = 0
        for i, line in enumerate(clean):
            if not line.strip():
                continue
            m = RE_HEADING.match(line)
            if m:
                level = len(m.group(1))
                content = (m.group(2) or '').strip()
                if level == 1:
                    err(i + 1, 'h1', '禁止一级标题 #：{}'.format(line.strip()))
                    seen_nonblank_after_heading = True
                    continue
                if level > 6:
                    err(i + 1, 'h-depth', '标题最多六级，禁止 {} 或更深：{}'.format('#' * level, line.strip()))
                    seen_nonblank_after_heading = True
                    continue
                if level > prev_level + 1:
                    err(i + 1, 'heading-skip', '标题跳级（从 {} 级跳到 {} 级）'.format(prev_level, level))
                # 逐级加深且中间无正文的标题链：二级接三级、三级接四级都是规范认可的结构，连续三级才提示分层过度
                chain = chain + 1 if (prev_heading_line is not None and not seen_nonblank_after_heading and level > prev_level) else 1
                if chain >= 3:
                    warn(i + 1, 'empty-chain', '连续 {} 级标题之间没有正文，请确认是否存在过度分层（见 5.2）'.format(chain))
                prev_level = level
                prev_heading_line = i + 1
                seen_nonblank_after_heading = False

                if level == 2:
                    h2_count += 1
                    mm = re.match(r'^([^\s、]+)、( *)\S', content)
                    expected_cn = int_to_cn(h2_count)
                    if not mm or mm.group(1) != expected_cn or mm.group(2) != ' ':
                        rest = re.sub(r'^[^\s、]+、\s*', '', content)
                        err(i + 1, 'h2-num', '二级标题应为 "## {}、 {}"'.format(expected_cn, rest))
                    for lv in range(3, 7):
                        counters[lv] = 0
                        last_nums[lv] = 0
                    counters[2] = h2_count
                    last_nums[2] = h2_count
                else:
                    expected_parts = level - 2  # 三级 1 段（如 1.）、四级 2 段（如 1.1）...
                    if level == 3:
                        mm = re.match(r'^(\d+)\.\s+(\S.*)$', content)
                        parts = mm.group(1).split('.') if mm else None
                    else:
                        mm = re.match(r'^(\d+(?:\.\d+)*)\s+(\S.*)$', content)
                        parts = mm.group(1).split('.') if mm else None
                    ok = True
                    reason = ''
                    if not mm:
                        ok = False
                        reason = '缺少规范编号或编号与标题间格式错误（三级形如 "1. 标题"，四级及以上形如 "1.1 标题"）'
                    else:
                        if len(parts) != expected_parts:
                            ok = False
                            reason = '编号段数应为 {}'.format(expected_parts)
                        else:
                            nums = [int(x) for x in parts]
                            for depth in range(3, level):
                                if nums[depth - 3] != last_nums[depth]:
                                    ok = False
                                    reason = '父级前缀应与当前 {} 级父标题一致'.format(depth)
                                    break
                            exp_last = counters[level] + 1
                            if ok and nums[-1] != exp_last:
                                ok = False
                                if level == 3:
                                    expected_num = '{}.'.format(exp_last)
                                else:
                                    expected_num = '.'.join([str(last_nums[d]) for d in range(3, level)] + [exp_last])
                                reason = '序号不连续，编号应为 {}（后接标题文本）'.format(expected_num)
                    if not ok:
                        err(i + 1, 'heading-num', '{} 级标题编号问题（{}）：{}'.format(level, reason, line.strip()))
                        counters[level] += 1
                    else:
                        counters[level] = int(mm.group(1).split('.')[-1])
                    for lv in range(level + 1, 7):
                        counters[lv] = 0
                        last_nums[lv] = 0
                    last_nums[level] = counters[level]
            else:
                seen_nonblank_after_heading = True

        h2_total = sum(1 for line in clean if re.match(r'^##\s', line))
        if h2_total > 6:
            warn(1, 'h2-count', '二级标题共 {} 个，超过 6 个软参考，请按 5.2 检查是否需归组（勿强行凑组）'.format(h2_total))
        # setext 标题（正文紧跟 --- / ===）不自动改写：模板例外文档允许，其余文档须手工处理
        for i, line in enumerate(clean):
            if i and RE_SETEXT.match(line) and clean[i - 1].strip() and special_kind(clean[i - 1]) in (None, 'pncn'):
                err(i + 1, 'setext-heading', '上一行紧跟 {} 会被解析为 setext 标题：是标题请改为带编号的 ATX 标题，是分隔线请在上一行后补空行'.format(line.strip()))

    # 4. 角标与参考资料一致性（行内代码里的示例语法不计入；模板例外文档不查第 10 节）
    scan = [RE_INLINE_CODE.sub('', l) for l in clean]
    if not template:
        ref_map = {}
        for i, line in enumerate(scan):
            mr = RE_REF.match(line)
            if mr:
                num = int(mr.group(1))
                if num in ref_map:
                    err(i + 1, 'ref-dup', '参考资料编号 [{}] 重复'.format(num))
                ref_map[num] = mr.group(2).strip()

        cites = []  # (line_no, num, url)
        cite_order = []
        for i, line in enumerate(scan):
            for ms in re.finditer(r'<sup>\[(.*?)\]</sup>', line):
                body = ms.group(1)
                for mc in RE_CITE.finditer(body):
                    num = int(mc.group(1))
                    url = mc.group(2).strip()
                    cites.append((i + 1, num, url))
                    if num not in cite_order:
                        cite_order.append(num)

        for line_no, num, url in cites:
            if num not in ref_map:
                err(line_no, 'cite-missing', '角标 [{}] 在文末参考资料中不存在'.format(num))
            elif ref_map[num] != url:
                err(line_no, 'cite-url-mismatch', '角标 [{}] 的 URL 与参考资料不一致：{} != {}'.format(num, url, ref_map[num]))

        used = set(c[1] for c in cites)
        for i, line in enumerate(scan):
            mr = RE_REF.match(line)
            if mr and int(mr.group(1)) not in used:
                err(i + 1, 'ref-unused', '参考资料 [{}] 未被任何角标引用'.format(mr.group(1)))

        if cite_order != list(range(1, len(cite_order) + 1)):
            err(cites[0][0] if cites else 1, 'cite-order', '角标首次出现顺序应为 1, 2, ... 递增，当前顺序为 {}'.format(cite_order))

    # 5. 本地图片资源目录检查（第 8 节）：模板例外文档只提示不报错
    doc_dir = os.path.dirname(os.path.abspath(path))
    stem = os.path.splitext(os.path.basename(path))[0]
    expected_root = os.path.normpath(os.path.join(doc_dir, stem))
    img_report = warn if template else err
    for i, line in enumerate(scan):
        for mi in RE_IMG.finditer(line):
            raw_target = mi.group(1).strip()
            # 去掉可选的 title 部分
            if raw_target.startswith('<'):
                m_end = raw_target.find('>')
                target = raw_target[1:m_end] if m_end > 0 else raw_target
            else:
                target = re.split(r'\s+["\']', raw_target, maxsplit=1)[0]
            if re.match(r'^(https?:|data:|#)', target, re.I):
                continue
            target_dec = urllib.parse.unquote(target)
            target_norm = target_dec.replace('/', os.sep)
            img_abs = os.path.normpath(os.path.join(doc_dir, target_norm))
            inside = False
            try:
                inside = os.path.commonpath([img_abs, expected_root]) == expected_root
            except ValueError:
                inside = False
            if os.path.isabs(target_norm) or not inside:
                img_report(i + 1, 'img-dir', '图片路径未落在同名资源目录 {} 内（或不是相对路径）：{}'.format(stem + '/', target))
            elif not os.path.exists(img_abs):
                warn(i + 1, 'img-missing', '图片文件当前不存在（若待生成可忽略）：{}'.format(target))

    return errors, warnings


def process_file(path, args):
    if not os.path.isfile(path):
        print('ERROR 文件不存在: {}'.format(path))
        return 1
    raw, text, encoding, newline = read_raw(path)
    if args.fix:
        fixed = fix_mechanical(text, existing=args.existing, template=args.template)
        out_bytes = encode_raw(fixed, encoding, newline)
        if out_bytes != raw:
            with open(path, 'wb') as f:
                f.write(out_bytes)
            print('FIXED {} (已写回修复，编码 {}，行尾 {})'.format(path, encoding, 'CRLF' if newline == '\r\n' else 'LF'))
            text = fixed

    errors, warnings = check_doc(text, path, existing=args.existing, template=args.template)
    for w in warnings:
        print(w)
    for e in errors:
        print(e)
    if errors or warnings:
        print('SUMMARY {}: {} error(s), {} warning(s)'.format(path, len(errors), len(warnings)))
    else:
        print('OK {} (0 errors, 0 warnings)'.format(path))
    return 1 if errors else 0


def main():
    ap = argparse.ArgumentParser(description='markdowncli 格式检查与机械修复工具')
    ap.add_argument('files', nargs='+', help='待检查的 Markdown 文件路径')
    ap.add_argument('--fix', action='store_true', help='自动修复可机械处理的格式问题后写回')
    ap.add_argument('--existing', action='store_true', help='修改已有文档模式：不强制补首行 <!-- more -->')
    ap.add_argument('--template', action='store_true', help='模板例外文档模式：保留原标题体系与元信息，只查块间空行与列表符号（图片目录仅提示）')
    args = ap.parse_args()
    if args.template:
        args.existing = True

    rc = 0
    for p in args.files:
        try:
            rc |= process_file(p, args)
        except Exception as exc:  # noqa: BLE001
            print('ERROR 处理 {} 失败: {}'.format(p, exc))
            rc = 2
    sys.exit(rc)


if __name__ == '__main__':
    main()
