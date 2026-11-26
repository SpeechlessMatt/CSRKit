import argparse
import re
from dataclasses import dataclass
from pathlib import Path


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


def strip_comment(line: str) -> str:
    # 同时支持 ; 和 # 注释
    return re.split(r"[;#]", line, maxsplit=1)[0].strip()


def split_csv_list(text: str) -> list[str]:
    s = text.strip()
    if not s or s in {"-", "."}:
        return []
    return [item.strip() for item in s.split(",") if item.strip()]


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


def eval_expr(expr: str, env: dict[str, int], ctx_label: str) -> int:
    cleaned = expr.strip()

    def repl(match: re.Match) -> str:
        ident = match.group(0)
        if ident in env:
            return str(env[ident])
        raise ValueError(f"{ctx_label}: undefined symbol '{ident}'")

    expr_with_vals = re.sub(
        r"(?<![A-Za-z0-9_@])[A-Za-z_@][A-Za-z0-9_@]*(?![A-Za-z0-9_@])",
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

        # 指令规则：助记符 参数 | 位模板 | 表达式
        parts = [p.strip() for p in line.split("|")]
        if len(parts) != 3:
            raise ValueError(
                f"Rules line {line_no}: expected 'MNEM params | bits | exprs', got '{line}'"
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


def assemble_source(
    source_text: str, specs: dict[str, InsnSpec], preset_symbols: dict[str, int]
) -> list[int]:
    symbols: dict[str, int] = dict(preset_symbols)
    items: list[tuple[int, int, str, list[str]]] = []
    pc = 0

    # 第一遍：收集源码中的常量和 Label 地址
    for line_no, raw_line in enumerate(source_text.splitlines(), start=1):
        ctx = f"Source line {line_no}"
        line = strip_comment(raw_line)
        if not line:
            continue

        m_const = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+)", line)
        if m_const:
            name, rhs = m_const.group(1), m_const.group(2)
            symbols[name] = eval_expr(rhs, symbols, ctx)
            continue

        while ":" in line:
            label, rest = line.split(":", 1)
            label = label.strip()
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", label):
                break
            symbols[label] = pc
            line = rest.strip()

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

        items.append((line_no, pc, mnem, args))
        pc += spec.total_bits // 16

    # 第二遍：计算表达式并生成 16-bit 字
    words: list[int] = []
    for line_no, cur_pc, mnem, args in items:
        ctx = f"Source line {line_no}"
        spec = specs[mnem]
        local_env = dict(symbols)
        local_env["@"] = cur_pc

        for pname, arg in zip(spec.params, args):
            local_env[pname] = eval_expr(arg, local_env, ctx)

        expr_iter = iter(spec.exprs)
        acc = 0
        for f in spec.fields:
            if f.kind == "lit":
                bits = pack_field(f.value, f, cur_pc, ctx)
            else:
                expr_str = next(expr_iter)
                val = eval_expr(expr_str, local_env, ctx)
                bits = pack_field(val, f, cur_pc, ctx)
            acc = (acc << f.width) | bits

        num_words = spec.total_bits // 16
        for shift in range((num_words - 1) * 16, -1, -16):
            words.append((acc >> shift) & 0xFFFF)

    return words


def write_output(words: list[int], out_path: Path, fmt: str) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "hex":
        # 每行一个 16-bit 十六进制字，方便 Verilog $readmemh 直接读取
        content = "\n".join(f"{w:04X}" for w in words) + ("\n" if words else "")
        out_path.write_text(content, encoding="utf-8")
    elif fmt == "bin":
        raw = bytearray()
        for w in words:
            raw.extend(((w >> 8) & 0xFF, w & 0xFF))
        out_path.write_bytes(raw)
    elif fmt == "dat":
        # 每行一个 16-bit 字，供目标汇编器的 DAT 伪指令读取
        content = "\n".join(f"DAT 0x{w:04X}" for w in words) + ("\n" if words else "")
        out_path.write_text(content, encoding="utf-8")
    else:
        raise ValueError(f"Unsupported format: {fmt}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Simple rule-driven 16-bit word assembler")
    parser.add_argument("-r", "--rules", required=True, type=Path, help="Path to rules file")
    parser.add_argument("-i", "--input", required=True, type=Path, help="Path to assembly source")
    parser.add_argument("-o", "--output", required=True, type=Path, help="Path to output file")
    parser.add_argument(
        "-f", "--format", choices=["hex", "bin", "dat"], default="hex",
        help="Output format (hex, bin or dat)"
    )
    args = parser.parse_args()

    specs, preset_symbols = load_rules(args.rules)
    source_text = args.input.read_text(encoding="utf-8")
    words = assemble_source(source_text, specs, preset_symbols)
    write_output(words, args.output, args.format)
    print(f"Done: {len(words)} words (16-bit) -> {args.output}")


if __name__ == "__main__":
    main()
