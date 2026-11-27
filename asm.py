import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class SourceLine:
    text: str
    path: Path
    line_no: int


@dataclass(frozen=True)
class FieldSpec:
    kind: str       # "lit", "u", "s", "rel"
    width: int
    value: int = 0  # kind == "lit" 时使用


@dataclass
class InsnSpec:
    mnemonic: str
    params: list[str]
    fields: list[FieldSpec]
    exprs: list[str]
    total_bits: int
    native: bool = False


@dataclass
class WordEntry:
    addr: int
    word: int
    comment: str
    native_text: str | None = None
    skip_in_exdat: bool = False


def strip_comment(line: str) -> str:
    # 同时支持 ; 和 # 注释
    return re.split(r"[;#]", line, maxsplit=1)[0].strip()


def split_csv_list(text: str) -> list[str]:
    s = text.strip()
    if not s or s in {"-", "."}:
        return []
    return [item.strip() for item in s.split(",") if item.strip()]


INCLUDE_RE = re.compile(r"^\s*(?:\.|%)?include\s+(.*)$", re.IGNORECASE)


def resolve_include_path(
    name: str, current_dir: Path, include_dirs: list[Path], ctx: str
) -> Path:
    target = Path(name)
    if target.is_absolute():
        candidates = [target]
    else:
        candidates = [current_dir / name]
        candidates.extend(d / name for d in include_dirs)

    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()

    searched = ", ".join(str(c) for c in candidates)
    raise ValueError(f"{ctx}: include file '{name}' not found (searched: {searched})")


def expand_includes(
    path: Path, include_dirs: list[Path], stack: tuple[Path, ...]
) -> list[SourceLine]:
    path = path.resolve()
    if path in stack:
        chain = " -> ".join(str(p) for p in (*stack, path))
        raise ValueError(f"Include cycle detected: {chain}")

    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"Cannot read source file '{path}': {exc}") from exc

    lines: list[SourceLine] = []
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        ctx = f"{path}:{line_no}"
        code = strip_comment(raw_line)
        m = INCLUDE_RE.match(code)
        if m:
            rest = m.group(1).strip()
            quoted = re.fullmatch(r'"([^"]+)"|\'([^\']+)\'|(\S+)', rest)
            if not quoted:
                raise ValueError(f"{ctx}: malformed include directive: '{raw_line.strip()}'")
            name = quoted.group(1) or quoted.group(2) or quoted.group(3)
            inc_path = resolve_include_path(name, path.parent, include_dirs, ctx)
            lines.extend(expand_includes(inc_path, include_dirs, (*stack, path)))
        else:
            lines.append(SourceLine(raw_line, path, line_no))

    return lines


def load_source_lines(path: Path, include_dirs: list[Path]) -> list[SourceLine]:
    return expand_includes(path, include_dirs, ())


def parse_bit_template(tmpl: str, expr_count: int, line_no: int) -> list[FieldSpec]:
    tokens = re.findall(r"\[[^\]]+\]|xxxx|[01]+", tmpl)
    fields: list[FieldSpec] = []

    for tok in tokens:
        if re.fullmatch(r"[01]+", tok):
            fields.append(FieldSpec("lit", len(tok), int(tok, 2)))
        elif tok == "xxxx":
            fields.append(FieldSpec("lit", 4, 0))
        elif re.fullmatch(r"\[u\d+\]", tok):
            fields.append(FieldSpec("u", int(tok[2:-1])))
        elif re.fullmatch(r"\[s\d+\]", tok):
            fields.append(FieldSpec("s", int(tok[2:-1])))
        elif re.fullmatch(r"\[rel\d+\]", tok):
            fields.append(FieldSpec("rel", int(tok[4:-1])))
        elif re.fullmatch(r"\[\d+\]", tok):
            # 兼容纯数字位宽写法，按有符号处理
            fields.append(FieldSpec("s", int(tok[1:-1])))
        else:
            raise ValueError(f"Rules line {line_no}: unsupported bit token '{tok}'")

    dynamic_count = sum(1 for f in fields if f.kind != "lit")
    if dynamic_count != expr_count:
        raise ValueError(
            f"Rules line {line_no}: field count ({dynamic_count}) != expr count ({expr_count})"
        )
    return fields


def resolve_local_label(
    token: str,
    cur_pc: int,
    local_labels: dict[str, list[int]],
    ctx_label: str,
) -> int | None:
    m = re.fullmatch(r"(\d+)([FfBb])", token)
    if not m:
        return None

    num, direction = m.group(1), m.group(2).upper()
    addrs = local_labels.get(num, [])

    if direction == "F":
        for addr in addrs:
            if addr > cur_pc:
                return addr
        raise ValueError(f"{ctx_label}: no forward local label '{num}:' after PC={cur_pc}")

    # direction == "B"
    for addr in reversed(addrs):
        if addr <= cur_pc:
            return addr
    raise ValueError(f"{ctx_label}: no backward local label '{num}:' before PC={cur_pc}")


def eval_expr(
    expr: str,
    env: dict[str, int],
    ctx_label: str,
    cur_pc: int = 0,
    local_labels: dict[str, list[int]] | None = None,
) -> int:
    cleaned = expr.strip()

    def repl(match: re.Match) -> str:
        ident = match.group(0)
        if local_labels is not None:
            resolved = resolve_local_label(ident, cur_pc, local_labels, ctx_label)
            if resolved is not None:
                return str(resolved)
        if ident in env:
            return str(env[ident])
        raise ValueError(f"{ctx_label}: undefined symbol '{ident}'")

    expr_with_vals = re.sub(
        r"(?<![A-Za-z0-9_@])(?:\d+[FfBb]|[A-Za-z_@][A-Za-z0-9_@]*)(?![A-Za-z0-9_@])",
        repl,
        cleaned,
    )
    if not re.fullmatch(r"[0-9a-fA-FxX+\-*/() \t~&|^%]+", expr_with_vals):
        raise ValueError(f"{ctx_label}: invalid expression '{expr}'")

    return int(eval(expr_with_vals, {"__builtins__": {}}, {}))


def load_rules(rules_path: Path) -> tuple[dict[str, InsnSpec], dict[str, int]]:
    specs: dict[str, InsnSpec] = {}
    preset_symbols: dict[str, int] = {}

    lines = rules_path.read_text(encoding="utf-8").splitlines()
    for line_no, raw_line in enumerate(lines, start=1):
        line = strip_comment(raw_line)
        if not line:
            continue

        # 常量定义：如 R0 = 0
        m_const = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+)", line)
        if m_const:
            name, rhs = m_const.group(1), m_const.group(2)
            preset_symbols[name] = eval_expr(rhs, preset_symbols, f"Rules line {line_no}")
            continue

        # 指令规则：助记符 参数 | 位模板 | 表达式 [| native]
        parts = [p.strip() for p in line.split("|")]
        if len(parts) not in {3, 4}:
            raise ValueError(
                f"Rules line {line_no}: expected "
                f"'MNEM params | bits | exprs [| native]', got '{line}'"
            )

        native = False
        if len(parts) == 4:
            flag = parts[3].strip().lower()
            if flag in {"1", "true", "yes", "native"}:
                native = True
            elif flag in {"", "0", "false", "no", "dat"}:
                native = False
            else:
                raise ValueError(
                    f"Rules line {line_no}: invalid native flag '{parts[3]}' "
                    f"(use native/true or dat/false)"
                )

        head_tokens = parts[0].split(None, 1)
        mnem = head_tokens[0].upper()
        params = split_csv_list(head_tokens[1]) if len(head_tokens) == 2 else []
        tmpl = parts[1].replace(" ", "")
        exprs = split_csv_list(parts[2])

        fields = parse_bit_template(tmpl, len(exprs), line_no)
        total_bits = sum(f.width for f in fields)
        if total_bits % 16 != 0:
            raise ValueError(
                f"Rules line {line_no}: {mnem} total bits ({total_bits}) is not a multiple of 16"
            )

        specs[mnem] = InsnSpec(
            mnemonic=mnem,
            params=params,
            fields=fields,
            exprs=exprs,
            total_bits=total_bits,
            native=native,
        )

    return specs, preset_symbols


def pack_field(val: int, spec: FieldSpec, cur_pc: int, ctx_label: str) -> int:
    if spec.kind == "lit":
        return spec.value

    actual = (val - (cur_pc + 1)) if spec.kind == "rel" else val

    if spec.kind == "u":
        max_val = (1 << spec.width) - 1
        if not (0 <= actual <= max_val):
            raise ValueError(
                f"{ctx_label}: unsigned {spec.width}-bit overflow for value {actual}"
            )
        return actual

    # "s" 和 "rel" 都按有符号补码校验与截断
    min_val = -(1 << (spec.width - 1))
    max_val = (1 << (spec.width - 1)) - 1
    if not (min_val <= actual <= max_val):
        raise ValueError(
            f"{ctx_label}: signed {spec.width}-bit overflow for value {actual} "
            f"(allowed {min_val}..{max_val})"
        )
    return actual & ((1 << spec.width) - 1)


def format_native_operand(value: int, field: FieldSpec) -> str:
    # exdat 里的原生指令使用解析后的数字操作数，避免依赖源码里的标号
    if field.kind == "s" and value < 0:
        return str(value)
    if field.kind == "rel" or field.width > 8:
        return f"0x{value & 0xFFFF:04X}"
    return str(value)


def assemble_source(
    source_lines: list[SourceLine], specs: dict[str, InsnSpec], preset_symbols: dict[str, int]
) -> list[WordEntry]:
    symbols: dict[str, int] = dict(preset_symbols)
    local_labels: dict[str, list[int]] = {}
    # (ctx, pc, mnem, args, src_snippet)
    items: list[tuple[str, int, str, list[str], str]] = []
    pc = 0

    # 第一遍：收集源码中的常量、普通 Label、数字局部 Label（如 1:）和指令项
    for source_line in source_lines:
        raw_line = source_line.text
        ctx = f"{source_line.path}:{source_line.line_no}"
        line = strip_comment(raw_line)
        if not line:
            continue

        m_const = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+)", line)
        if m_const:
            name, rhs = m_const.group(1), m_const.group(2)
            symbols[name] = eval_expr(rhs, symbols, ctx, cur_pc=pc, local_labels=local_labels)
            continue

        while ":" in line:
            label, rest = line.split(":", 1)
            label = label.strip()
            if re.fullmatch(r"\d+", label):
                local_labels.setdefault(label, []).append(pc)
                line = rest.strip()
            elif re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", label):
                if label in symbols:
                    raise ValueError(
                        f"{ctx}: duplicate label '{label}' "
                        f"(already defined as 0x{symbols[label]:04X})"
                    )
                symbols[label] = pc
                line = rest.strip()
            else:
                break

        if not line:
            continue

        head = line.split(None, 1)
        mnem = head[0].upper()
        if mnem not in specs:
            raise ValueError(f"{ctx}: unknown mnemonic '{mnem}'")

        args = split_csv_list(head[1]) if len(head) == 2 else []
        spec = specs[mnem]
        if len(args) != len(spec.params):
            raise ValueError(
                f"{ctx}: {mnem} expects {len(spec.params)} args ({spec.params}), got {len(args)}"
            )

        items.append((ctx, pc, mnem, args, line))
        pc += spec.total_bits // 16

    # 第二遍：计算表达式并生成带注释的 16-bit 字条目
    entries: list[WordEntry] = []
    for ctx, cur_pc, mnem, args, src_snippet in items:
        spec = specs[mnem]
        local_env = dict(symbols)
        local_env["@"] = cur_pc

        for pname, arg in zip(spec.params, args):
            local_env[pname] = eval_expr(
                arg, local_env, ctx, cur_pc=cur_pc, local_labels=local_labels
            )

        param_values = [local_env[pname] for pname in spec.params]
        native_text: str | None = None
        if spec.native:
            dynamic_fields = [f for f in spec.fields if f.kind != "lit"]
            operands = [
                format_native_operand(value, field)
                for value, field in zip(param_values, dynamic_fields)
            ]
            native_text = spec.mnemonic + (f" {', '.join(operands)}" if operands else "")

        expr_iter = iter(spec.exprs)
        acc = 0
        for f in spec.fields:
            if f.kind == "lit":
                bits = pack_field(f.value, f, cur_pc, ctx)
            else:
                expr_str = next(expr_iter)
                val = eval_expr(expr_str, local_env, ctx, cur_pc=cur_pc, local_labels=local_labels)
                bits = pack_field(val, f, cur_pc, ctx)
            acc = (acc << f.width) | bits

        num_words = spec.total_bits // 16
        shifts = list(range((num_words - 1) * 16, -1, -16))
        for idx, shift in enumerate(shifts):
            w = (acc >> shift) & 0xFFFF
            if num_words == 1:
                tag = ""
            elif idx == 0:
                tag = " [hi16]"
            elif idx == num_words - 1:
                tag = " [lo16]"
            else:
                tag = f" [w{idx}]"
            entries.append(
                WordEntry(
                    addr=cur_pc + idx,
                    word=w,
                    comment=f"0x{cur_pc + idx:04X}: {src_snippet}{tag}",
                    native_text=native_text if idx == 0 else None,
                    skip_in_exdat=spec.native and idx > 0,
                )
            )

    return entries


def write_output(entries: list[WordEntry], out_path: Path, fmt: str) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "hex":
        # 每行一个 16-bit 十六进制字，方便 Verilog $readmemh 直接读取
        content = "\n".join(f"{e.word:04X}" for e in entries) + ("\n" if entries else "")
        out_path.write_text(content, encoding="utf-8")
    elif fmt == "bin":
        raw = bytearray()
        for e in entries:
            raw.extend(((e.word >> 8) & 0xFF, e.word & 0xFF))
        out_path.write_bytes(raw)
    elif fmt == "dat":
        # 纯净无注释的 DAT 格式
        content = "\n".join(f"DAT 0x{e.word:04X}" for e in entries) + ("\n" if entries else "")
        out_path.write_text(content, encoding="utf-8")
    elif fmt == "exdat":
        # 末尾附带地址与源码注释；标记为 native 的指令直接输出原生助记符
        rows: list[tuple[str, str]] = []
        for e in entries:
            if e.skip_in_exdat:
                continue
            if e.native_text is not None:
                comment = re.sub(r" \[(?:hi16|lo16|w\d+)\]$", "", e.comment)
                rows.append((e.native_text, comment))
            else:
                rows.append((f"DAT 0x{e.word:04X}", e.comment))

        width = max((len(left) for left, _ in rows), default=0)
        content = "\n".join(f"{left:<{width}}    ; {comment}" for left, comment in rows)
        content += "\n" if rows else ""
        out_path.write_text(content, encoding="utf-8")
    else:
        raise ValueError(f"Unsupported format: {fmt}")


def resolve_format(output_path: Path, fmt: str) -> str:
    if fmt != "auto":
        return fmt
    ext = output_path.suffix.lower().lstrip(".")
    return ext if ext in {"hex", "bin", "dat", "exdat"} else "hex"


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Simple rule-driven 16-bit word assembler",
        epilog=(
            'Use INCLUDE "file.asm" (also .include / %include) to merge source files. '
            "Relative paths are searched from the including file's directory, then -I dirs."
        ),
    )
    parser.add_argument("-r", "--rules", required=True, type=Path, help="Path to rules file")
    parser.add_argument("-i", "--input", required=True, type=Path, help="Path to assembly source")
    parser.add_argument("-o", "--output", required=True, type=Path, help="Path to output file")
    parser.add_argument(
        "-f",
        "--format",
        choices=["auto", "hex", "bin", "dat", "exdat"],
        default="auto",
        help="Output format (auto, hex, bin, dat or exdat); auto uses the output suffix",
    )
    parser.add_argument(
        "-I",
        "--include-dir",
        action="append",
        default=[],
        type=Path,
        metavar="DIR",
        help="Add a directory to the INCLUDE search path (can be repeated)",
    )
    args = parser.parse_args()

    include_dirs = [p.resolve() for p in args.include_dir]
    try:
        specs, preset_symbols = load_rules(args.rules)
        source_lines = load_source_lines(args.input, include_dirs)
        entries = assemble_source(source_lines, specs, preset_symbols)
        write_output(entries, args.output, resolve_format(args.output, args.format))
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1)

    print(f"Done: {len(entries)} words (16-bit) -> {args.output}")


if __name__ == "__main__":
    main()
