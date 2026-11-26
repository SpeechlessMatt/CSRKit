import re
import subprocess
import sys
from pathlib import Path


def main() -> None:
    root = Path(__file__).parent
    asm_script = root / "asm.py"
    rules_file = root / "rules.txt"
    src_file = root / "test.asm"
    out_hex = root / "test.hex"
    out_bin = root / "test.bin"
    out_dat = root / "test.dat"

    # 1. 导出 hex
    subprocess.run(
        [sys.executable, str(asm_script), "-r", str(rules_file), "-i", str(src_file), "-o", str(out_hex), "-f", "hex"],
        check=True,
    )

    # 2. 导出 bin
    subprocess.run(
        [sys.executable, str(asm_script), "-r", str(rules_file), "-i", str(src_file), "-o", str(out_bin), "-f", "bin"],
        check=True,
    )

    # 3. 导出 dat
    subprocess.run(
        [sys.executable, str(asm_script), "-r", str(rules_file), "-i", str(src_file), "-o", str(out_dat), "-f", "dat"],
        check=True,
    )

    hex_lines = [line.strip() for line in out_hex.read_text(encoding="utf-8").splitlines() if line.strip()]
    bin_bytes = out_bin.read_bytes()
    dat_lines = [line.strip() for line in out_dat.read_text(encoding="utf-8").splitlines() if line.strip()]

    assert len(hex_lines) > 0, "输出 hex 为空"
    assert all(len(h) == 4 for h in hex_lines), "每行应为 4 位十六进制（16-bit 字）"
    assert len(bin_bytes) == len(hex_lines) * 2, (
        f"bin 字节数 ({len(bin_bytes)}) 与 hex 字数*2 ({len(hex_lines) * 2}) 不一致"
    )
    assert len(dat_lines) == len(hex_lines), "dat 行数与 hex 字数不一致"
    assert all(re.fullmatch(r"DAT 0x[0-9A-F]{4}", line) for line in dat_lines), (
        "dat 每行应为 'DAT 0xXXXX'（4 位十六进制）"
    )
    assert [line[-4:] for line in dat_lines] == hex_lines, "dat 的数值与 hex 输出不一致"

    print(f"通过：共生成 {len(hex_lines)} 个 16-bit 字（{len(bin_bytes)} 字节）")
    for addr, word in enumerate(hex_lines):
        print(f"  0x{addr:04X}: {word}")


if __name__ == "__main__":
    main()
