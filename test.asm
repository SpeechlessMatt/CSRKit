; 测试汇编源码：覆盖算术、访存、栈与分支跳转
CNT = 3

main:
    MVRD R0, 0x0010      ; R0 = 16
    MVRD R1, 0x0005      ; R1 = 5
    ADD  R0, R1          ; R0 = 21 (0x0015)
    SUB  R0, R1          ; R0 = 16 (0x0010)
    INC  R0              ; R0 = 17 (0x0011)
    DEC  R0              ; R0 = 16 (0x0010)

    ; 栈操作测试（R15 / SP）
    PUSH R0              ; 压入 0x0010
    PUSH R1              ; 压入 0x0005
    POP  R2              ; R2 应为 0x0005
    POP  R3              ; R3 应为 0x0010

    ; 寄存器间接与基址+偏移访存
    MVRD R4, 0x0020      ; 假设地址 0x0020 处放着数据
    STRD R2, mem_slot    ; 存到 mem_slot
    LDRD R5, mem_slot    ; 读回 R5
    LDRX R6, R4, 4       ; 读 [R4 + 4]

    ; 分支与跳转测试（包含前向 label 和后向 label）
    MVRD R7, CNT
loop_check:
    DEC  R7
    JRZ  all_done        ; 前向跳到 all_done
    JR   loop_check      ; 后向跳回 loop_check

all_done:
    STC  .
    JMPA halt_here

halt_here:
    CLC  .
    JR   halt_here

mem_slot:
    MVRD R0, 0x0000
