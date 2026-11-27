import argparse
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class FieldSpec:
    kind: str       # "lit", "u", "s", "rel"
    width: int
    value: int = 0
    is_dont_care: bool = False  # 来自 xxxx 时为 True


@dataclass
class InsnSpec:
    mnemonic: str
    params: list[str]
    fields: list[FieldSpec]
    exprs: list[str]
    total_bits: int


def strip_comment(line: str) -> str:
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
            fields.append(FieldSpec("lit", len(tok), int(tok, 2), is_dont_care=False))
        elif tok == "xxxx":
            fields.append(FieldSpec("lit", 4, 0, is_dont_care=True))
        elif re.fullmatch(r"\[u\d+\]", tok):
            fields.append(FieldSpec("u", int(tok[2:-1])))
        elif re.fullmatch(r"\[s\d+\]", tok):
            fields.append(FieldSpec("s", int(tok[2:-1])))
        elif re.fullmatch(r"\[rel\d+\]", tok):
            fields.append(FieldSpec("rel", int(tok[4:-1])))
        elif re.fullmatch(r"\[\d+\]", tok):
            fields.append(FieldSpec("s", int(tok[1:-1])))
        else:
            raise ValueError(f"Rules line {line_no}: unsupported bit token '{tok}'")

    dynamic_count = sum(1 for f in fields if f.kind != "lit")
    if dynamic_count != expr_count:
        raise ValueError(
            f"Rules line {line_no}: field count ({dynamic_count}) != expr count ({expr_count})"
        )
    return fields


def load_specs(rules_path: Path) -> dict[str, InsnSpec]:
    specs: dict[str, InsnSpec] = {}
    for line_no, raw_line in enumerate(rules_path.read_text(encoding="utf-8").splitlines(), start=1):
        line = strip_comment(raw_line)
        if not line or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*\s*=.+", line):
            continue

        parts = [p.strip() for p in line.split("|")]
        if len(parts) not in {3, 4}:
            raise ValueError(f"Rules line {line_no}: bad rule '{line}'")

        head_tokens = parts[0].split(None, 1)
        mnem = head_tokens[0].upper()
        params = split_csv_list(head_tokens[1]) if len(head_tokens) == 2 else []
        tmpl = parts[1].replace(" ", "")
        exprs = split_csv_list(parts[2])
        fields = parse_bit_template(tmpl, len(exprs), line_no)
        total_bits = sum(f.width for f in fields)
        if total_bits % 16 != 0:
            raise ValueError(f"Rules line {line_no}: {mnem} bits not multiple of 16")

        specs[mnem] = InsnSpec(mnem, params, fields, exprs, total_bits)
    return specs


def load_words(input_path: Path, fmt: str) -> list[int]:
    if fmt == "bin":
        data = input_path.read_bytes()
        if len(data) % 2 != 0:
            raise ValueError("Binary word count is odd")
        return [((data[i] << 8) | data[i + 1]) for i in range(0, len(data), 2)]

    # 支持 hex / dat / 纯 DAT 行；exdat 里的 native 指令行需要目标汇编器处理
    words: list[int] = []
    for line_no, raw_line in enumerate(input_path.read_text(encoding="utf-8").splitlines(), start=1):
        line = strip_comment(raw_line)
        if not line:
            continue
        # 匹配形如 "DAT 0x8140"、"0x8140" 或 "8140"
        m = re.fullmatch(r"(?:DAT\s+)?(?:0x)?([0-9A-Fa-f]{1,4})", line, re.IGNORECASE)
        if not m:
            hint = (
                " (native instruction lines in exdat are output-only for the target assembler)"
                if fmt == "exdat"
                else ""
            )
            raise ValueError(
                f"Input line {line_no}: expected 'DAT 0xXXXX' or a bare hex word{hint}"
            )
        words.append(int(m.group(1), 16) & 0xFFFF)
    return words


def sign_extend(val: int, width: int) -> int:
    sign_bit = 1 << (width - 1)
    val &= (1 << width) - 1
    return (val ^ sign_bit) - sign_bit


def decode_one(words: list[int], pc: int, specs: dict[str, InsnSpec]) -> tuple[str, int]:
    # 优先匹配较宽指令，避免前缀冲突
    candidates = sorted(specs.values(), key=lambda s: -s.total_bits)

    for spec in candidates:
        n_words = spec.total_bits // 16
        if pc + n_words > len(words):
            continue

        # 拼接高位在前的大整数
        bundle = 0
        for i in range(n_words):
            bundle = (bundle << 16) | words[pc + i]

        matched = True
        raw_vals: list[tuple[FieldSpec, int]] = []
        cursor = spec.total_bits

        for f in spec.fields:
            cursor -= f.width
            field_bits = (bundle >> cursor) & ((1 << f.width) - 1)
            if f.kind == "lit":
                if not f.is_dont_care and field_bits != f.value:
                    matched = False
                    break
            else:
                raw_vals.append((f, field_bits))

        if not matched:
            continue

        # 组装可读描述
        parts_desc: list[str] = []
        notes: list[str] = []
        for idx, (f, bits) in enumerate(raw_vals):
            pname = spec.params[idx] if idx < len(spec.params) else f"f{idx}"
            if f.kind == "u":
                parts_desc.append(f"{pname}=0x{bits:X}({bits})")
            elif f.kind == "s":
                sval = sign_extend(bits, f.width)
                parts_desc.append(f"{pname}={sval}(0x{bits:X})")
            elif f.kind == "rel":
                delta = sign_extend(bits, f.width)
                target = pc + 1 + delta
                parts_desc.append(f"{pname}->0x{target:04X}")
                notes.append(f"rel={delta:+d}")

        arg_str = ", ".join(parts_desc)
        note_str = f"  ; {', '.join(notes)}" if notes else ""
        return f"{spec.mnemonic:<6} {arg_str}".rstrip() + note_str, n_words

    # 没匹配上任何规则时，退化成裸数据字
    return f".WORD  0x{words[pc]:04X}  ; unknown/data", 1


def disassemble(words: list[int], specs: dict[str, InsnSpec]) -> list[str]:
    lines: list[str] = []
    pc = 0
    while pc < len(words):
        desc, step = decode_one(words, pc, specs)
        hex_chunk = " ".join(f"{words[pc + i]:04X}" for i in range(step))
        lines.append(f"0x{pc:04X}  [{hex_chunk:<9}]  {desc}")
        pc += step
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description="Rule-driven 16-bit word disassembler")
    parser.add_argument("-r", "--rules", required=True, type=Path, help="Path to rules file")
    parser.add_argument("-i", "--input", required=True, type=Path, help="Input hex/dat/exdat/bin file")
    parser.add_argument("-o", "--output", type=Path, help="Optional output text file")
    parser.add_argument(
        "-f", "--format", choices=["auto", "hex", "dat", "exdat", "bin"], default="auto"
    )
    args = parser.parse_args()

    fmt = args.format
    if fmt == "auto":
        ext = args.input.suffix.lower().lstrip(".")
        fmt = ext if ext in {"hex", "dat", "exdat", "bin"} else "hex"

    specs = load_specs(args.rules)
    words = load_words(args.input, fmt)
    out_lines = disassemble(words, specs)
    text = "\n".join(out_lines) + ("\n" if out_lines else "")

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
        print(f"Done: {len(words)} words -> {args.output}")
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
