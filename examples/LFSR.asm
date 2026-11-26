; 内联片段：8-bit Galois LFSR 自带循环推进 R1 步
; 输入: R0 = 初始种子 (只取低 8 位，且低 8 位不能为 0), R1 = 推进步数 (> 0)
; 输出: R0 = 跑完 R1 步后的伪随机数结果 (8-bit)
        PUSH     R2                ; 保存原 R2
        MVRD     R2, 0x00FF
        AND      R0, R2            ; 只保留种子低 8 位
        MVRD     R2, 0x00B8        ; R2 = 8-bit Galois LFSR 抽头掩码
1:                                 ; 循环起点
        SHR      R0                ; R0 右移 1 位，原 bit0 进 C
        JRNC     2F                ; C=0（原最低位为 0），跳过异或
        XOR      R0, R2            ; C=1（原最低位为 1），异或抽头掩码
2:                                 ; 跳过异或点
        DEC      R1                ; 步数减 1
        JRNZ     1B                ; 没跑完继续
        POP      R2                ; 恢复原 R2，结果稳稳留在 R0
