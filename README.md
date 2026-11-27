# FuckCSR

从北邮提供的 CSR 编译/下载/调试一体软件里，把“编译”这件事拆出来的简易工具链。

CSR 软件把编辑、编译、下载、调试绑在一起：闭源、文档不全、只支持 Windows、没有命令行，规则替换也不够灵活。这个项目只做其中一小块：

```text
.asm 源码  ->  16-bit 机器码  ->  hex / bin / DAT
                              \->  直接模拟运行 / 调试
```

## 里面有什么

| 文件 | 作用 |
| --- | --- |
| `asm.py` | 规则驱动的 16-bit 汇编器 |
| `disasm.py` | 规则驱动的反汇编器 |
| `sim.py` | 通用模拟器核心 + 交互式调试器 |
| `example_sim.py` | 示例 ISA 的指令执行语义 |
| `csr/` | 给 CSR 软件用的规则适配文件 |
| `examples/` | 规则文件和示例程序 |

纯 Python，无第三方依赖，需要 Python 3.10+。Linux / macOS / Windows 都可以跑。

## 快速开始

写一个 `demo.asm`：

```asm
; demo.asm
CNT = 5

MAIN:
    MVRD R0, 0        ; sum
    MVRD R1, CNT      ; counter
loop:
    ADD  R0, R1
    DEC  R1
    JRNZ loop
    STC  .
halt:
    JR   halt
```

汇编成目标汇编器可以吃的 DAT：

```bash
python3 asm.py -r examples/rules/rules.txt -i demo.asm -o demo.dat -f dat
```

直接模拟运行：

```bash
python3 sim.py -r examples/rules/rules.txt -i demo.asm -n 100
```

结果里 `R0 = 0x000F`，也就是 `5 + 4 + 3 + 2 + 1`。

想边跑边看：

```bash
python3 sim.py -r examples/rules/rules.txt -i examples/guess_number/lfsr.asm -s R0=1 -s R1=10 -d
```

## 汇编器 `asm.py`

```bash
python3 asm.py -r examples/rules/rules.txt -i input.asm -o output.hex -f hex
```

`-f` 现在也可以省略：不写时会按输出文件后缀自动判断 `.hex` / `.bin` / `.dat` / `.exdat`，不认识的扩展名回退到 `hex`。

```bash
python3 asm.py -r examples/rules/rules.txt -i input.asm -o output.bin
```

支持的输出格式：

| 格式 | 内容 |
| --- | --- |
| `hex` | 每行一个 4 位十六进制字，方便 Verilog `$readmemh` |
| `bin` | 每字 2 字节，大端 |
| `dat` | 每行 `DAT 0xXXXX`，给另一个汇编器当前缀用 |
| `exdat` | 默认同 `dat`；规则标记 `native` 的指令输出原生指令，其余仍输出 `DAT`，并带地址和源码注释 |

`exdat` 大概长这样：

```asm
DAT 0x8100    ; 0x0000: MVRD R0, 0 [hi16]
DAT 0x0000    ; 0x0001: MVRD R0, 0 [lo16]
```

### 多文件：INCLUDE

支持三种写法，大小写不敏感：

```asm
INCLUDE "lib/io.asm"
.include "lib/math.asm"
%include "lib/string.asm"
```

它就是**文本级直接插入**：被包含文件的内容会原样放到 `INCLUDE` 所在位置，不产生机器码、不占地址。

- 相对路径先按“当前被包含文件所在目录”找；
- 找不到再用 `-I/--include-dir` 指定的目录；
- 支持嵌套包含和循环检测；
- 所有文件共用一个命名空间，重复普通标号会直接报错。

```bash
python3 asm.py -r examples/rules/rules.txt -i src/main.asm -o out.hex -I lib -I vendor
```

### 标号和表达式

- 普通标号：`loop:`
- 数字局部标号：`1:`，配合 `1F`（向前）和 `1B`（向后）使用
- 常量：`CNT = 5`
- 表达式里可以用常量、标号、`@`（当前 PC）和基本算术运算
- `[rel8]` 会自动计算 `目标地址 - (当前 PC + 1)`，不用手写偏移

## 规则文件

规则文件是整个工具的核心。格式：

```text
助记符 参数列表 | 位模板 | 表达式列表 [| native]
```

第 4 段是可选的：`native` / `true` 表示这条指令在 `exdat` 里输出原生助记符，`dat` / `false` 或不写表示仍然输出 `DAT`。例如：

```asm
ADD  dr,sr        | 00000000[u4][u4]       | dr,sr
MVRD dr,data      | 10000001[u4]xxxx[u16]  | dr,data | native
```

`exdat` 里的原生指令使用**解析后的数字操作数**，这样不依赖源码里的标号：

```asm
MVRD 2, 0x0010    ; 0x0000: MVRD R0, 0x0010
DAT 0x0202        ; 0x0002: AND R0, R2
```

注意：带原生指令的 `exdat` 是给目标汇编器用的；本项目的 `disasm.py` / `sim.py` 读取 `exdat` 时只支持纯 `DAT` 行，遇到原生指令行会报错。想模拟或反汇编，请直接用 `.asm` 或 `dat` / `hex` / `bin`。

位模板里的写法：

| 写法 | 含义 |
| --- | --- |
| `0101` | 固定二进制位 |
| `xxxx` | 不关心的 4 位，汇编时填 0 |
| `[uN]` | 无符号 N 位字段 |
| `[sN]` | 有符号 N 位字段 |
| `[relN]` | PC 相对的 N 位字段，自动算偏移 |
| `[N]` | 旧写法，按有符号处理 |

另外：

- 一条指令的总位数必须是 16 的倍数；
- 多字指令按高 16 位在前输出；
- 注释用 `;` 或 `#`；
- 文件里也可以写 `R0 = 0`、`SP = 15` 这种预置常量。

`examples/rules/rules.txt` 是当前使用的规则，`examples/rules/rules_help.txt` 是带指令语义注释的可读版本。

## 反汇编器 `disasm.py`

```bash
python3 disasm.py -r examples/rules/rules.txt -i output.hex
python3 disasm.py -r examples/rules/rules.txt -i output.dat -o listing.txt
```

输入支持 `hex`、`bin`、`dat`、`exdat`，默认按扩展名自动判断，也可以用 `-f` 指定。

输出类似：

```text
0x0006  [0B00     ]  SHR    dr=0x0(0)
0x0007  [4501     ]  JRNC   addr->0x0009  ; rel=+1
0x0008  [0402     ]  XOR    dr=0x0(0), sr=0x2(2)
```

## 模拟器和调试器

`sim.py` 是通用模拟器核心和调试器，负责内存/寄存器状态、规则解码和交互命令；`example_sim.py` 提供当前 ISA 的具体指令语义。两个都可以作为入口：

```bash
python3 sim.py -r examples/rules/rules.txt -i program.asm
python3 example_sim.py -r examples/rules/rules.txt -i program.asm
python3 sim.py -r examples/rules/rules.txt -i program.hex -s R0=1 -s SP=0xF000
python3 sim.py -r examples/rules/rules.txt -i program.asm --mem 0x100=0x1234
```

也可以直接读已经生成的 `hex` / `bin` / `dat` / `exdat`。`sim.py` 默认使用 `example_sim.ExampleCPU`，所以平时继续用 `python3 sim.py ...` 就可以。

常用参数：

| 参数 | 作用 |
| --- | --- |
| `-s REG=VALUE` | 设置寄存器，可重复 |
| `--mem ADDR=VALUE` | 设置内存字，可重复 |
| `-n N` | 最多执行 N 条，或调试模式下单次 `continue` 的上限 |
| `-t` | 逐条打印执行的指令 |
| `--dump START:END` | 结束后打印内存 |
| `-d` | 进入交互式调试器 |

### 调试器

```bash
python3 sim.py -r examples/rules/rules.txt -i examples/guess_number/lfsr.asm -s R0=1 -s R1=10 -d
```

进入后大概是这样：

```text
Simple debugger. Type 'help' for commands.
PC=0x0000  steps=0  C=0 Z=0 V=0 S=0
0x0000  [8702     ]  PUSH   rs=0x2(2)
(sim)
```

支持：

| 命令 | 作用 |
| --- | --- |
| `s`, `step [N]` | 单步执行 N 条 |
| `n`, `next [N]` | 同 `step`（本 ISA 没有函数调用） |
| `c`, `continue` | 继续运行到断点/程序结束/本次上限 |
| `b`, `break [ADDR]` | 设置断点 |
| `delete [ADDR]` / `delete *` | 删除断点 |
| `r`, `regs` | 查看寄存器和标志 |
| `x [/N] [ADDR]` | 查看内存，如 `x/8 0x100` |
| `d`, `disasm [ADDR] [N]` | 反汇编，如 `d 0 12` |
| `p`, `print REG` | 查看单个寄存器 |
| `set R0=1` | 修改寄存器 |
| `set mem[0x100]=0x1234` | 修改内存 |
| `set PC=0x0006` | 修改 PC |
| `run` | 重置并继续运行 |
| `restart` | 重置到初始状态 |
| `trace` | 开关逐条跟踪 |
| `q`, `quit` | 退出 |

### 作为库使用

`Debugger` 也可以直接 import：

```python
from sim import Debugger

# cpu 是 sim.CPU 或 example_sim.ExampleCPU 的实例
dbg = Debugger(cpu, program_end=0x1000)
dbg.set_reg("R0", 1)
dbg.set_mem(0x100, 0x1234)
dbg.execute("s")
print(dbg.get_pc(), dbg.get_reg("R0"))
```

寄存器和内存通过 `get_reg` / `set_reg` / `get_mem` / `set_mem` / `read_mem` / `write_mem` 操作，断点用 `add_breakpoint` / `remove_breakpoint`。

## 扩展指令集

`sim.py` 不包含具体指令语义，只保留通用 CPU 状态、解码和调试器。`example_sim.py` 里的 `ExampleCPU` 按助记符注册处理函数：

```python
class MyCPU(sim.CPU):
    def __init__(self, mem, pc, specs):
        super().__init__(mem, pc, specs)
        self.register_handlers({
            "ADD": self._op_add,
            "JR": self._op_jr,
            ...
        })
```

新增一条指令时：

1. 在规则文件里增加编码规则；
2. 在 CPU 子类的 `_build_handlers()` 里注册处理函数；
3. 需要更新标志位时，复用 `_add` / `_sub` / `_set_zns`；
4. 用模拟器跑一个最小 `.asm` 验证。

规则解析和指令解码暂时不做成单独插件接口，直接复用 `disasm.load_specs()` 和 `CPU.decode()`。

## 回到 CSR 软件

如果最终还是要用 CSR 软件编译/下载，可以把 `csr/csr_rules.txt` 导入它的规则列表。这个文件是 CSR 规则格式的适配版本，主要补充了：

```asm
DAT  data  "[u16]",data
DATA data  "[u16][u16]",data
```

这样 CSR 就能接受 `asm.py -f dat` / `-f exdat` 生成的 `DAT 0xXXXX` 行。CSR 对规则格式的限制比较多，所以这份规则单独维护，不和 `examples/rules/rules.txt` 混用。

典型流程：

1. 用 `asm.py` 把 `.asm` 汇编成 `.dat` / `.exdat`；
2. 在 CSR 中导入 `csr/csr_rules.txt`；
3. 把生成的 `.dat` / `.exdat` 交给 CSR 编译、下载。

## 项目结构

```text
.
├── asm.py
├── disasm.py
├── sim.py
├── example_sim.py
├── README.md
├── csr/
│   └── csr_rules.txt
└── examples/
    ├── cz_code/
    │   ├── czCode1.asm
    │   ├── czCode2.asm
    │   └── czCode3.asm
    ├── guess_number/
    │   ├── main.asm
    │   └── lfsr.asm
    ├── rules/
    │   ├── rules.txt
    │   └── rules_help.txt
    └── test/
        └── test.asm
```

## 已知限制

这个项目本质上还是个玩具，够用，但不打算假装自己是完整工具链：

- 没有真正的目标文件和链接器；`INCLUDE` 只是文本合并，所有文件共用一个命名空间；
- 模拟器的通用部分在 `sim.py`，具体指令语义在 `example_sim.py`；新增指令除了改规则文件，还要补对应的 handler；
- 不模拟周期数、中断、外设和真实硬件时序；
- `dat` / `exdat` 只认本项目自己生成的格式，不是通用 DAT 语法解析器；
- 带原生指令的 `exdat` 只适合交给目标汇编器，`disasm.py` / `sim.py` 读取时仍要求纯 `DAT` 行；
- 调试器断点目前只支持地址，不支持 `b label` 这种标号断点；
- 它是“编译层”的替代品，不负责下载和烧录。

## 贡献

欢迎 issue 和 PR。

如果只是新增指令，最好一起带上：

1. 规则文件里新增的规则行；
2. `example_sim.py` 里对应的执行语义（尤其标志位）；
3. 一个最小的 `.asm` 测试用例。

这样最方便核对编码、反汇编和模拟结果是否一致。

---

如果这个项目帮你摆脱了 CSR 的一点折磨，点个 star 就当是替它出气了。
