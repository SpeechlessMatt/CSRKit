"""示例 ISA 的模拟执行语义。

`sim.py` 提供通用的 CPU 状态、规则解码和调试器；这里把“每条指令具体做什么”
放在一个 CPU 子类里。换一套指令集时，照着这个文件再写一个子类即可。
"""

import sim
from sim import CPU, DecodedInsn, InstructionHandler


class ExampleCPU(CPU):
    """当前 examples/rules 这套 16-bit 指令集的执行语义。"""

    def __init__(self, mem: list[int], pc: int, specs):
        super().__init__(mem, pc, specs)
        self.register_handlers(self._build_handlers())

    def _build_handlers(self) -> dict[str, InstructionHandler]:
        return {
            "ADD": self._op_add,
            "ADC": self._op_adc,
            "SUB": self._op_sub,
            "SBB": self._op_sbb,
            "CMP": self._op_cmp,
            "AND": self._op_and,
            "TEST": self._op_test,
            "OR": self._op_or,
            "XOR": self._op_xor,
            "NOT": self._op_not,
            "MVRR": self._op_mvrr,
            "MVRD": self._op_mvrd,
            "INC": self._op_inc,
            "DEC": self._op_dec,
            "SHL": self._op_shl,
            "SAL": self._op_shl,
            "SHR": self._op_shr,
            "SAR": self._op_sar,
            "ROL": self._op_rol,
            "ROR": self._op_ror,
            "JR": self._op_jr,
            "JRC": self._op_jrc,
            "JRNC": self._op_jrnc,
            "JRZ": self._op_jrz,
            "JRNZ": self._op_jrnz,
            "JRS": self._op_jrs,
            "JRNS": self._op_jrns,
            "JMPA": self._op_jmpa,
            "CLC": self._op_clc,
            "STC": self._op_stc,
            "LDRR": self._op_ldrr,
            "STRR": self._op_strr,
            "LDRD": self._op_ldrd,
            "STRD": self._op_strd,
            "LDRX": self._op_ldrx,
            "PUSH": self._op_push,
            "POP": self._op_pop,
        }

    # ------------------------------------------------------------------
    # ALU
    # ------------------------------------------------------------------
    def _op_add(self, insn: DecodedInsn) -> None:
        op = insn.operands
        self.regs[op[0]] = self._add(self.regs[op[0]], self.regs[op[1]])

    def _op_adc(self, insn: DecodedInsn) -> None:
        op = insn.operands
        self.regs[op[0]] = self._add(self.regs[op[0]], self.regs[op[1]], self.c)

    def _op_sub(self, insn: DecodedInsn) -> None:
        op = insn.operands
        self.regs[op[0]] = self._sub(self.regs[op[0]], self.regs[op[1]])

    def _op_sbb(self, insn: DecodedInsn) -> None:
        op = insn.operands
        self.regs[op[0]] = self._sub(self.regs[op[0]], self.regs[op[1]], self.c)

    def _op_cmp(self, insn: DecodedInsn) -> None:
        op = insn.operands
        self._sub(self.regs[op[0]], self.regs[op[1]])

    def _op_and(self, insn: DecodedInsn) -> None:
        op = insn.operands
        self.regs[op[0]] = self._set_zns(self.regs[op[0]] & self.regs[op[1]], 0, 0)

    def _op_test(self, insn: DecodedInsn) -> None:
        op = insn.operands
        self._set_zns(self.regs[op[0]] & self.regs[op[1]], 0, 0)

    def _op_or(self, insn: DecodedInsn) -> None:
        op = insn.operands
        self.regs[op[0]] = self._set_zns(self.regs[op[0]] | self.regs[op[1]], 0, 0)

    def _op_xor(self, insn: DecodedInsn) -> None:
        op = insn.operands
        self.regs[op[0]] = self._set_zns(self.regs[op[0]] ^ self.regs[op[1]], 0, 0)

    def _op_not(self, insn: DecodedInsn) -> None:
        op = insn.operands
        self.regs[op[0]] = self._set_zns((~self.regs[op[0]]) & 0xFFFF, 0, 0)

    def _op_mvrr(self, insn: DecodedInsn) -> None:
        op = insn.operands
        self.regs[op[0]] = self.regs[op[1]]

    def _op_mvrd(self, insn: DecodedInsn) -> None:
        op = insn.operands
        self.regs[op[0]] = op[1] & 0xFFFF

    def _op_inc(self, insn: DecodedInsn) -> None:
        op = insn.operands
        self.regs[op[0]] = self._add(self.regs[op[0]], 1)

    def _op_dec(self, insn: DecodedInsn) -> None:
        op = insn.operands
        self.regs[op[0]] = self._sub(self.regs[op[0]], 1)

    def _op_shl(self, insn: DecodedInsn) -> None:
        op = insn.operands
        old = self.regs[op[0]]
        self.regs[op[0]] = self._set_zns((old << 1) & 0xFFFF, (old >> 15) & 1, 0)

    def _op_shr(self, insn: DecodedInsn) -> None:
        op = insn.operands
        old = self.regs[op[0]]
        self.regs[op[0]] = self._set_zns(old >> 1, old & 1, 0)

    def _op_sar(self, insn: DecodedInsn) -> None:
        op = insn.operands
        old = self.regs[op[0]]
        self.regs[op[0]] = self._set_zns((old >> 1) | (old & 0x8000), old & 1, 0)

    def _op_rol(self, insn: DecodedInsn) -> None:
        op = insn.operands
        old = self.regs[op[0]]
        result = ((old << 1) | (old >> 15)) & 0xFFFF
        self.regs[op[0]] = self._set_zns(result, (old >> 15) & 1, 0)

    def _op_ror(self, insn: DecodedInsn) -> None:
        op = insn.operands
        old = self.regs[op[0]]
        result = ((old >> 1) | ((old & 1) << 15)) & 0xFFFF
        self.regs[op[0]] = self._set_zns(result, old & 1, 0)

    # ------------------------------------------------------------------
    # Branches
    # ------------------------------------------------------------------
    def _relative_target(self, insn: DecodedInsn) -> int:
        return (self.pc + 1 + insn.operands[0]) & 0xFFFF

    def _conditional_jump(self, insn: DecodedInsn, taken: bool) -> int | None:
        return self._relative_target(insn) if taken else None

    def _op_jr(self, insn: DecodedInsn) -> int:
        return self._relative_target(insn)

    def _op_jrc(self, insn: DecodedInsn) -> int | None:
        return self._conditional_jump(insn, self.c == 1)

    def _op_jrnc(self, insn: DecodedInsn) -> int | None:
        return self._conditional_jump(insn, self.c == 0)

    def _op_jrz(self, insn: DecodedInsn) -> int | None:
        return self._conditional_jump(insn, self.z == 1)

    def _op_jrnz(self, insn: DecodedInsn) -> int | None:
        return self._conditional_jump(insn, self.z == 0)

    def _op_jrs(self, insn: DecodedInsn) -> int | None:
        return self._conditional_jump(insn, self.s == 1)

    def _op_jrns(self, insn: DecodedInsn) -> int | None:
        return self._conditional_jump(insn, self.s == 0)

    def _op_jmpa(self, insn: DecodedInsn) -> int:
        return insn.operands[0] & 0xFFFF

    def _op_clc(self, insn: DecodedInsn) -> None:
        self.c = 0

    def _op_stc(self, insn: DecodedInsn) -> None:
        self.c = 1

    # ------------------------------------------------------------------
    # Memory and stack
    # ------------------------------------------------------------------
    def _op_ldrr(self, insn: DecodedInsn) -> None:
        op = insn.operands
        self.regs[op[0]] = self.mem[self.regs[op[1]] & 0xFFFF]

    def _op_strr(self, insn: DecodedInsn) -> None:
        op = insn.operands
        self.mem[self.regs[op[0]] & 0xFFFF] = self.regs[op[1]] & 0xFFFF

    def _op_ldrd(self, insn: DecodedInsn) -> None:
        op = insn.operands
        self.regs[op[0]] = self.mem[op[1] & 0xFFFF]

    def _op_strd(self, insn: DecodedInsn) -> None:
        op = insn.operands
        self.mem[op[1] & 0xFFFF] = self.regs[op[0]] & 0xFFFF

    def _op_ldrx(self, insn: DecodedInsn) -> None:
        op = insn.operands
        addr = (self.regs[op[1]] + op[2]) & 0xFFFF
        self.regs[op[0]] = self.mem[addr]

    def _op_push(self, insn: DecodedInsn) -> None:
        op = insn.operands
        sp = (self.regs[15] - 1) & 0xFFFF
        self.regs[15] = sp
        self.mem[sp] = self.regs[op[0]] & 0xFFFF

    def _op_pop(self, insn: DecodedInsn) -> None:
        op = insn.operands
        sp = self.regs[15] & 0xFFFF
        self.regs[op[0]] = self.mem[sp]
        self.regs[15] = (sp + 1) & 0xFFFF


def main() -> None:
    sim.main(ExampleCPU)


if __name__ == "__main__":
    main()
