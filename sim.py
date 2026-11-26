import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import asm as assembler
import disasm as disassembler

MEM_SIZE = 0x10000


@dataclass
class DecodedInsn:
    spec: disassembler.InsnSpec
    operands: list[int]
    size: int


class CPU:
    def __init__(self, mem: list[int], pc: int, specs: dict[str, disassembler.InsnSpec]):
        self.mem = mem
        self.pc = pc
        self.specs = specs
        self.candidates = sorted(specs.values(), key=lambda s: -s.total_bits)

        self.regs = [0] * 16
        self.c = 0
        self.z = 0
        self.v = 0
        self.s = 0
        self.steps = 0

    @staticmethod
    def _signed(value: int) -> int:
        return value - 0x10000 if value & 0x8000 else value

    def _set_zns(self, result: int, c: int | None = None, v: int | None = None) -> int:
        result &= 0xFFFF
        self.z = 1 if result == 0 else 0
        self.s = (result >> 15) & 1
        if c is not None:
            self.c = c
        if v is not None:
            self.v = v
        return result

    def _add(self, a: int, b: int, carry: int = 0) -> int:
        full = a + b + carry
        result = full & 0xFFFF
        signed_full = self._signed(a) + self._signed(b) + carry
        v = 1 if not (-0x8000 <= signed_full <= 0x7FFF) else 0
        return self._set_zns(result, 1 if full > 0xFFFF else 0, v)

    def _sub(self, a: int, b: int, borrow: int = 0) -> int:
        full = a - b - borrow
        result = full & 0xFFFF
        signed_full = self._signed(a) - self._signed(b) - borrow
        v = 1 if not (-0x8000 <= signed_full <= 0x7FFF) else 0
        return self._set_zns(result, 1 if full < 0 else 0, v)

    def decode(self, pc: int) -> DecodedInsn | None:
        for spec in self.candidates:
            n_words = spec.total_bits // 16
            if pc + n_words > MEM_SIZE:
                continue

            bundle = 0
            for i in range(n_words):
                bundle = (bundle << 16) | (self.mem[pc + i] & 0xFFFF)

            cursor = spec.total_bits
            raw_vals: list[tuple[disassembler.FieldSpec, int]] = []
            matched = True
            for field in spec.fields:
                cursor -= field.width
                bits = (bundle >> cursor) & ((1 << field.width) - 1)
                if field.kind == "lit":
                    if not field.is_dont_care and bits != field.value:
                        matched = False
                        break
                else:
                    raw_vals.append((field, bits))

            if not matched:
                continue

            operands: list[int] = []
            for field, bits in raw_vals:
                if field.kind == "u":
                    operands.append(bits)
                else:
                    operands.append(disassembler.sign_extend(bits, field.width))

            return DecodedInsn(spec, operands, n_words)

        return None

    def step(self, trace: bool = False) -> None:
        pc = self.pc
        insn = self.decode(pc)
        if insn is None:
            raise ValueError(f"PC=0x{pc:04X}: cannot decode instruction 0x{self.mem[pc]:04X}")

        if trace:
            desc, _ = disassembler.decode_one(self.mem, pc, self.specs)
            print(f"{self.steps:6d}  0x{pc:04X}  {desc}")

        spec = insn.spec
        op = insn.operands
        mnem = spec.mnemonic
        next_pc = (pc + insn.size) & 0xFFFF

        if mnem == "ADD":
            self.regs[op[0]] = self._add(self.regs[op[0]], self.regs[op[1]])
        elif mnem == "ADC":
            self.regs[op[0]] = self._add(self.regs[op[0]], self.regs[op[1]], self.c)
        elif mnem == "SUB":
            self.regs[op[0]] = self._sub(self.regs[op[0]], self.regs[op[1]])
        elif mnem == "SBB":
            self.regs[op[0]] = self._sub(self.regs[op[0]], self.regs[op[1]], self.c)
        elif mnem == "CMP":
            self._sub(self.regs[op[0]], self.regs[op[1]])
        elif mnem == "AND":
            self.regs[op[0]] = self._set_zns(self.regs[op[0]] & self.regs[op[1]], 0, 0)
        elif mnem == "TEST":
            self._set_zns(self.regs[op[0]] & self.regs[op[1]], 0, 0)
        elif mnem == "OR":
            self.regs[op[0]] = self._set_zns(self.regs[op[0]] | self.regs[op[1]], 0, 0)
        elif mnem == "XOR":
            self.regs[op[0]] = self._set_zns(self.regs[op[0]] ^ self.regs[op[1]], 0, 0)
        elif mnem == "NOT":
            self.regs[op[0]] = self._set_zns((~self.regs[op[0]]) & 0xFFFF, 0, 0)
        elif mnem == "MVRR":
            self.regs[op[0]] = self.regs[op[1]]
        elif mnem == "MVRD":
            self.regs[op[0]] = op[1] & 0xFFFF
        elif mnem == "INC":
            self.regs[op[0]] = self._add(self.regs[op[0]], 1)
        elif mnem == "DEC":
            self.regs[op[0]] = self._sub(self.regs[op[0]], 1)
        elif mnem == "SHL" or mnem == "SAL":
            old = self.regs[op[0]]
            self.regs[op[0]] = self._set_zns((old << 1) & 0xFFFF, (old >> 15) & 1, 0)
        elif mnem == "SHR":
            old = self.regs[op[0]]
            self.regs[op[0]] = self._set_zns(old >> 1, old & 1, 0)
        elif mnem == "SAR":
            old = self.regs[op[0]]
            self.regs[op[0]] = self._set_zns((old >> 1) | (old & 0x8000), old & 1, 0)
        elif mnem == "ROL":
            old = self.regs[op[0]]
            result = ((old << 1) | (old >> 15)) & 0xFFFF
            self.regs[op[0]] = self._set_zns(result, (old >> 15) & 1, 0)
        elif mnem == "ROR":
            old = self.regs[op[0]]
            result = ((old >> 1) | ((old & 1) << 15)) & 0xFFFF
            self.regs[op[0]] = self._set_zns(result, old & 1, 0)
        elif mnem == "JR":
            next_pc = (pc + 1 + op[0]) & 0xFFFF
        elif mnem in {"JRC", "JRNC", "JRZ", "JRNZ", "JRS", "JRNS"}:
            taken = {
                "JRC": self.c == 1,
                "JRNC": self.c == 0,
                "JRZ": self.z == 1,
                "JRNZ": self.z == 0,
                "JRS": self.s == 1,
                "JRNS": self.s == 0,
            }[mnem]
            if taken:
                next_pc = (pc + 1 + op[0]) & 0xFFFF
        elif mnem == "JMPA":
            next_pc = op[0] & 0xFFFF
        elif mnem == "CLC":
            self.c = 0
        elif mnem == "STC":
            self.c = 1
        elif mnem == "LDRR":
            self.regs[op[0]] = self.mem[self.regs[op[1]] & 0xFFFF]
        elif mnem == "STRR":
            self.mem[self.regs[op[0]] & 0xFFFF] = self.regs[op[1]] & 0xFFFF
        elif mnem == "LDRD":
            self.regs[op[0]] = self.mem[op[1] & 0xFFFF]
        elif mnem == "STRD":
            self.mem[op[1] & 0xFFFF] = self.regs[op[0]] & 0xFFFF
        elif mnem == "LDRX":
            addr = (self.regs[op[1]] + op[2]) & 0xFFFF
            self.regs[op[0]] = self.mem[addr]
        elif mnem == "PUSH":
            sp = (self.regs[15] - 1) & 0xFFFF
            self.regs[15] = sp
            self.mem[sp] = self.regs[op[0]] & 0xFFFF
        elif mnem == "POP":
            sp = self.regs[15] & 0xFFFF
            self.regs[op[0]] = self.mem[sp]
            self.regs[15] = (sp + 1) & 0xFFFF
        else:
            raise ValueError(f"PC=0x{pc:04X}: no simulator semantics for '{mnem}'")

        self.pc = next_pc
        self.steps += 1


def parse_reg_index(text: str) -> int:
    name = text.strip().upper()
    if name == "SP":
        return 15
    m = re.fullmatch(r"R(\d+)", name)
    if not m:
        raise ValueError(f"invalid register name '{text}'")
    index = int(m.group(1))
    if not 0 <= index <= 15:
        raise ValueError(f"register index out of range: {text}")
    return index


def parse_assignment(text: str, what: str) -> tuple[str, int]:
    if "=" not in text:
        raise ValueError(f"expected {what}=VALUE, got '{text}'")
    lhs, rhs = text.split("=", 1)
    return lhs.strip(), parse_int(rhs)


def load_program(
    args: argparse.Namespace, include_dirs: list[Path]
) -> tuple[list[int], int, int, dict[str, disassembler.InsnSpec]]:
    specs = disassembler.load_specs(args.rules)
    mem = [0] * MEM_SIZE

    if args.input.suffix.lower() == ".asm":
        asm_specs, preset_symbols = assembler.load_rules(args.rules)
        source_lines = assembler.load_source_lines(args.input, include_dirs)
        entries = assembler.assemble_source(source_lines, asm_specs, preset_symbols)
        program_end = 0
        for entry in entries:
            if not 0 <= entry.addr < MEM_SIZE:
                raise ValueError(f"address 0x{entry.addr:X} is outside 16-bit memory")
            mem[entry.addr] = entry.word & 0xFFFF
            program_end = max(program_end, entry.addr + 1)
        return mem, 0, program_end, specs

    fmt = args.format
    if fmt == "auto":
        ext = args.input.suffix.lower().lstrip(".")
        fmt = ext if ext in {"hex", "dat", "exdat", "bin"} else "hex"

    words = disassembler.load_words(args.input, fmt)
    if len(words) > MEM_SIZE:
        raise ValueError(f"input has {len(words)} words, more than 16-bit address space")
    for i, word in enumerate(words):
        mem[i] = word & 0xFFFF
    return mem, 0, len(words), specs


def parse_memory_range(text: str) -> tuple[int, int]:
    if ":" not in text:
        raise ValueError(f"expected START:END, got '{text}'")
    start_text, end_text = text.split(":", 1)
    start, end = parse_int(start_text), parse_int(end_text)
    if not 0 <= start <= end <= MEM_SIZE:
        raise ValueError(f"invalid memory range '{text}' (allowed 0..0x10000)")
    return start, end


def dump_memory(mem: list[int], start: int, end: int) -> None:
    for base in range(start, end, 8):
        chunk = " ".join(f"{mem[i]:04X}" for i in range(base, min(base + 8, end)))
        print(f"0x{base:04X}: {chunk}")


def parse_int(text: str) -> int:
    text = text.strip()
    try:
        return int(text, 0)
    except ValueError:
        # 允许直接写 0006 这种纯十六进制地址
        if re.fullmatch(r"[0-9A-Fa-f]+", text):
            return int(text, 16)
        raise ValueError(f"invalid number '{text}'")


def status_line(cpu: CPU, reason: str | None = None) -> str:
    line = (
        f"PC=0x{cpu.pc:04X}  steps={cpu.steps}  "
        f"C={cpu.c} Z={cpu.z} V={cpu.v} S={cpu.s}"
    )
    return f"{line}  ({reason})" if reason else line


def format_instruction_line(cpu: CPU, addr: int) -> str:
    if not 0 <= addr < MEM_SIZE:
        return f"0x{addr:04X}  <out of memory>"
    insn = cpu.decode(addr)
    if insn is None:
        return f"0x{addr:04X}  .WORD 0x{cpu.mem[addr]:04X}"
    desc, n_words = disassembler.decode_one(cpu.mem, addr, cpu.specs)
    hex_chunk = " ".join(f"{cpu.mem[addr + i]:04X}" for i in range(n_words))
    return f"0x{addr:04X}  [{hex_chunk:<9}]  {desc}"


def print_registers(cpu: CPU) -> None:
    print(status_line(cpu))
    for base in range(0, 16, 4):
        print("  ".join(f"R{i}=0x{cpu.regs[i]:04X}" for i in range(base, base + 4)))


class Debugger:
    def __init__(self, cpu: CPU, program_end: int, max_steps: int, trace: bool):
        self.cpu = cpu
        self.program_end = program_end
        self.max_steps = max_steps
        self.trace = trace
        self.breakpoints: set[int] = set()
        self.ignore_current_breakpoint = False

        self.initial_mem = list(cpu.mem)
        self.initial_regs = list(cpu.regs)
        self.initial_pc = cpu.pc
        self.initial_flags = (cpu.c, cpu.z, cpu.v, cpu.s)

    def restart(self) -> None:
        self.cpu.mem[:] = self.initial_mem
        self.cpu.regs[:] = self.initial_regs
        self.cpu.pc = self.initial_pc
        self.cpu.c, self.cpu.z, self.cpu.v, self.cpu.s = self.initial_flags
        self.cpu.steps = 0
        self.ignore_current_breakpoint = False

    def print_current(self) -> None:
        if self.cpu.pc >= self.program_end:
            print(f"PC=0x{self.cpu.pc:04X} is outside the program (halted).")
        else:
            print(format_instruction_line(self.cpu, self.cpu.pc))

    def do_help(self) -> None:
        print(
            "Commands:\n"
            "  s, step [N]          单步执行 N 条指令（默认 1）\n"
            "  n, next [N]          同 step（本 ISA 没有函数调用）\n"
            "  c, continue          继续运行，直到断点/程序结束/本次上限\n"
            "  b, break [ADDR]      设置断点；不带参数则列出断点\n"
            "  delete [ADDR|*]      删除断点，'delete' 或 'delete *' 清空\n"
            "  r, regs              查看寄存器和标志\n"
            "  x [/N] [ADDR]        查看内存（默认 8 个字）\n"
            "  d, disasm [ADDR] [N] 反汇编（默认从 PC 开始 8 条）\n"
            "  p, print REG         查看单个寄存器\n"
            "  set REG=VALUE        修改寄存器，如 set R0=1\n"
            "  set mem[ADDR]=VALUE  修改内存\n"
            "  set PC=ADDR          修改 PC\n"
            "  run                  重置并继续运行\n"
            "  restart              重置到初始状态\n"
            "  trace                开关指令跟踪\n"
            "  q, quit              退出"
        )

    def do_step(self, rest: str) -> None:
        count = parse_int(rest) if rest.strip() else 1
        if count <= 0:
            raise ValueError("step count must be positive")

        self.ignore_current_breakpoint = False
        for _ in range(count):
            if self.cpu.pc >= self.program_end:
                break
            self.cpu.step(trace=self.trace)

        print(status_line(self.cpu))
        self.print_current()

    def do_continue(self) -> None:
        executed = 0
        # 从断点处继续时，先执行当前这条，避免原地卡住
        skip_current = self.ignore_current_breakpoint and self.cpu.pc in self.breakpoints
        self.ignore_current_breakpoint = False
        reason: str

        while True:
            if self.cpu.pc >= self.program_end:
                reason = "pc left program"
                break
            if not skip_current and self.cpu.pc in self.breakpoints:
                self.ignore_current_breakpoint = True
                reason = f"breakpoint at 0x{self.cpu.pc:04X}"
                break
            skip_current = False
            if executed >= self.max_steps:
                reason = f"continue limit reached ({self.max_steps} instructions)"
                break
            self.cpu.step(trace=self.trace)
            executed += 1

        print(status_line(self.cpu, reason))
        self.print_current()

    def do_break(self, rest: str) -> None:
        tokens = rest.split()
        if not tokens:
            if not self.breakpoints:
                print("no breakpoints")
            else:
                print("breakpoints: " + " ".join(f"0x{a:04X}" for a in sorted(self.breakpoints)))
            return

        for token in tokens:
            addr = parse_int(token)
            if not 0 <= addr < MEM_SIZE:
                raise ValueError(f"breakpoint address out of range: {token}")
            self.breakpoints.add(addr)
            print(f"breakpoint set at 0x{addr:04X}")

    def do_delete(self, rest: str) -> None:
        tokens = rest.split()
        if not tokens or tokens == ["*"]:
            self.breakpoints.clear()
            print("all breakpoints deleted")
            return

        for token in tokens:
            addr = parse_int(token)
            if addr in self.breakpoints:
                self.breakpoints.remove(addr)
                print(f"breakpoint deleted at 0x{addr:04X}")
            else:
                print(f"no breakpoint at 0x{addr:04X}")

    def do_x(self, rest: str) -> None:
        tokens = rest.split()
        count = 8
        if tokens and tokens[0].startswith("/"):
            count = parse_int(tokens.pop(0)[1:])
        if not tokens:
            addr = self.cpu.pc
        elif len(tokens) == 1:
            addr = parse_int(tokens[0])
        else:
            addr = parse_int(tokens[0])
            count = parse_int(tokens[1])

        if count <= 0:
            raise ValueError("memory dump count must be positive")
        if not 0 <= addr < MEM_SIZE:
            raise ValueError("memory address out of range")
        dump_memory(self.cpu.mem, addr, min(addr + count, MEM_SIZE))

    def do_disassemble(self, rest: str) -> None:
        tokens = rest.split()
        addr = self.cpu.pc
        count = 8
        if tokens and tokens[0].startswith("/"):
            count = parse_int(tokens.pop(0)[1:])
        if tokens:
            addr = parse_int(tokens[0])
        if len(tokens) > 1:
            count = parse_int(tokens[1])

        if count <= 0:
            raise ValueError("disassemble count must be positive")

        pc = addr
        for _ in range(count):
            if not 0 <= pc < MEM_SIZE:
                break
            print(format_instruction_line(self.cpu, pc))
            insn = self.cpu.decode(pc)
            pc += insn.size if insn is not None else 1

    def do_print(self, rest: str) -> None:
        token = rest.strip()
        if not token:
            raise ValueError("usage: print REG / print PC / print mem[ADDR]")

        upper = token.upper()
        if upper == "PC":
            print(f"PC=0x{self.cpu.pc:04X}")
            return
        if upper in {"C", "Z", "V", "S"}:
            print(f"{upper}={getattr(self.cpu, upper.lower())}")
            return

        m = re.fullmatch(r"mem\[([^\]]+)\]", token, re.IGNORECASE)
        if m:
            addr = parse_int(m.group(1))
            if not 0 <= addr < MEM_SIZE:
                raise ValueError("memory address out of range")
            print(f"mem[0x{addr:04X}]=0x{self.cpu.mem[addr]:04X}")
            return

        index = parse_reg_index(token)
        print(f"R{index}=0x{self.cpu.regs[index]:04X}")

    def do_set(self, rest: str) -> None:
        text = rest.strip()
        if not text:
            raise ValueError("usage: set REG=VALUE / set mem[ADDR]=VALUE / set PC=ADDR")

        if "=" in text:
            lhs, rhs = text.split("=", 1)
        else:
            parts = text.split(None, 1)
            if len(parts) != 2:
                raise ValueError("usage: set REG=VALUE")
            lhs, rhs = parts
        lhs, rhs = lhs.strip(), rhs.strip()
        lhs = re.sub(r"\s+", "", lhs)

        m = re.fullmatch(r"mem\[([^\]]+)\]", lhs, re.IGNORECASE)
        if m:
            addr = parse_int(m.group(1))
            value = parse_int(rhs) & 0xFFFF
            if not 0 <= addr < MEM_SIZE:
                raise ValueError("memory address out of range")
            self.cpu.mem[addr] = value
            print(f"mem[0x{addr:04X}] = 0x{value:04X}")
            return

        upper = lhs.upper()
        if upper == "PC":
            self.cpu.pc = parse_int(rhs) & 0xFFFF
            self.ignore_current_breakpoint = False
            print(f"PC = 0x{self.cpu.pc:04X}")
            return
        if upper in {"C", "Z", "V", "S"}:
            value = parse_int(rhs) & 1
            setattr(self.cpu, upper.lower(), value)
            print(f"{upper} = {value}")
            return

        index = parse_reg_index(lhs)
        value = parse_int(rhs) & 0xFFFF
        self.cpu.regs[index] = value
        print(f"R{index} = 0x{value:04X}")

    def loop(self) -> None:
        print("Simple debugger. Type 'help' for commands.")
        print(status_line(self.cpu))
        self.print_current()

        while True:
            try:
                line = input("(sim) ").strip()
            except EOFError:
                print()
                break
            except KeyboardInterrupt:
                print("\ninterrupted")
                continue

            if not line:
                continue
            parts = line.split(None, 1)
            cmd = parts[0].lower()
            rest = parts[1] if len(parts) > 1 else ""

            # 兼容 GDB 风格的 x/8、d/4 写法
            if "/" in cmd:
                base, suffix = cmd.split("/", 1)
                if base in {"x", "examine", "d", "dis", "disasm", "disassemble"}:
                    cmd = base
                    rest = f"/{suffix}" + (f" {rest}" if rest else "")

            try:
                if cmd in {"q", "quit", "exit"}:
                    break
                if cmd in {"h", "help", "?"}:
                    self.do_help()
                elif cmd in {"s", "si", "step", "n", "next"}:
                    self.do_step(rest)
                elif cmd in {"c", "cont", "continue"}:
                    self.do_continue()
                elif cmd in {"b", "break"}:
                    self.do_break(rest)
                elif cmd in {"delete", "del"}:
                    self.do_delete(rest)
                elif cmd in {"r", "regs"}:
                    print_registers(self.cpu)
                elif cmd == "info":
                    sub = rest.strip().lower()
                    if sub in {"r", "reg", "regs", "register", "registers"}:
                        print_registers(self.cpu)
                    elif sub in {"b", "break", "breakpoints"}:
                        self.do_break("")
                    else:
                        raise ValueError("usage: info registers / info breakpoints")
                elif cmd in {"x", "examine"}:
                    self.do_x(rest)
                elif cmd in {"d", "dis", "disasm", "disassemble"}:
                    self.do_disassemble(rest)
                elif cmd in {"p", "print"}:
                    self.do_print(rest)
                elif cmd == "set":
                    self.do_set(rest)
                elif cmd == "run":
                    self.restart()
                    print(f"restarted at PC=0x{self.cpu.pc:04X}")
                    self.do_continue()
                elif cmd in {"restart", "reset"}:
                    self.restart()
                    print(f"restarted at PC=0x{self.cpu.pc:04X}")
                    self.print_current()
                elif cmd == "trace":
                    self.trace = not self.trace
                    print(f"trace {'on' if self.trace else 'off'}")
                else:
                    print(f"unknown command '{cmd}'. Type 'help'.")
            except (ValueError, IndexError) as exc:
                print(f"error: {exc}")
            except KeyboardInterrupt:
                print("\ninterrupted")
                print(status_line(self.cpu))
                self.print_current()


def run_program(cpu: CPU, program_end: int, max_steps: int, trace: bool) -> str:
    reason = "pc left program"
    while cpu.steps < max_steps:
        if cpu.pc >= program_end:
            break
        cpu.step(trace=trace)
    else:
        reason = "step limit reached"
    return reason


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Simple simulator for the rule-driven 16-bit CPU",
        epilog=(
            "Input may be an .asm source (assembled with includes) or an existing "
            "hex/bin/dat/exdat file. Execution stops when PC leaves the program or "
            "--max-steps is reached. Use -d for an interactive debugger."
        ),
    )
    parser.add_argument("-r", "--rules", required=True, type=Path, help="Path to rules file")
    parser.add_argument("-i", "--input", required=True, type=Path, help=".asm source or hex/bin/dat file")
    parser.add_argument(
        "-f",
        "--format",
        choices=["auto", "hex", "dat", "exdat", "bin"],
        default="auto",
        help="Input format for non-.asm files (default: auto by extension)",
    )
    parser.add_argument(
        "-I", "--include-dir", action="append", default=[], type=Path, metavar="DIR",
        help="Add a directory to the INCLUDE search path (can be repeated)",
    )
    parser.add_argument(
        "-s", "--set", action="append", default=[], metavar="REG=VALUE",
        help="Initialize a register, e.g. -s R0=1 -s SP=0xF000 (can be repeated)",
    )
    parser.add_argument(
        "--mem", action="append", default=[], metavar="ADDR=VALUE",
        help="Initialize a memory word, e.g. --mem 0x100=0x1234 (can be repeated)",
    )
    parser.add_argument(
        "-n", "--max-steps", type=int, default=100000, metavar="N",
        help="Max instructions for a run, or for one 'continue' in debug mode (default: 100000)",
    )
    parser.add_argument("-t", "--trace", action="store_true", help="Print each executed instruction")
    parser.add_argument(
        "-d", "--debug", action="store_true",
        help="Start an interactive debugger (step, breakpoints, registers, memory, disassembly)",
    )
    parser.add_argument(
        "--dump", action="append", default=[], metavar="START:END",
        help="Dump memory at the end (END exclusive, can be repeated)",
    )
    args = parser.parse_args()

    if args.max_steps <= 0:
        parser.error("--max-steps must be positive")

    include_dirs = [p.resolve() for p in args.include_dir]
    try:
        mem, start_pc, program_end, specs = load_program(args, include_dirs)
        cpu = CPU(mem, start_pc, specs)

        for item in args.set:
            name, value = parse_assignment(item, "REG")
            cpu.regs[parse_reg_index(name)] = value & 0xFFFF

        for item in args.mem:
            addr_text, value = parse_assignment(item, "ADDR")
            addr = parse_int(addr_text)
            if not 0 <= addr < MEM_SIZE:
                raise ValueError(f"memory address out of range: {addr_text}")
            cpu.mem[addr] = value & 0xFFFF

        if args.debug:
            Debugger(cpu, program_end, args.max_steps, args.trace).loop()
        else:
            reason = run_program(cpu, program_end, args.max_steps, args.trace)
            print(status_line(cpu, reason))
            for base in range(0, 16, 4):
                print("  ".join(f"R{i}=0x{cpu.regs[i]:04X}" for i in range(base, base + 4)))

        for item in args.dump:
            start, end = parse_memory_range(item)
            dump_memory(cpu.mem, start, end)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
