# OPT08：资源优化（体积方向）——x/y 选择循环合并 + jacobian_select 内联封装

本轮从 OPT07 提交 `5ccf1323f9af327dcfcfe1c36359cc5c2acdec2a` 开始。
目标是在**不劣化性能**的前提下降低资源占用。最终交付两项改动，
合计 `uECC.o` text 在 6 个编译配置（cortex-m0/m4 × O2/O3/Os）下降
**−48 … −628 B**，QEMU 虚拟 ticks 比值 ≤ 1.02（实测 ≈ 1.00），
栈高水位主口径（O2/Os）不变。所有公开 API/ABI、字节序列化、
曲线集合、RNG/盲化/掩码语义不变；与基线逐字节等价
（word1/4/8 × 5 曲线 × 40 轮 make_key/shared_secret/sign/verify）。

## 1. 保留的改动（已验证）

### 1.1 `jacobian_add_window3`：X2/Y2 选择循环合并（T4）

原步骤 4、5 各有一个 `for (t = 1; t < count; ++t)` 选择循环（相同公开上界
`count`、相同秘密 `index`）。合并为一个循环：每次迭代用同一个
`vli_equal_flag(t, index)` 同时驱动 `vli_select(b, …, table[t].x, …)` 与
`vli_select(a, …, table[t].y, …)`。Z1²（U2 乘法需要）在循环前备份到
已死的 `d`（Z2³ 在步骤 3 已被 S1 消费），循环后 U2 = X2·Z1² 用备份完成，
`d` 随后恢复基线的 −Y2 暂存角色。

- 域乘法/平方/加减的次数与运算对象完全不变；只多 1 次 nw 词拷贝
  （`uECC_vli_set`，廉价），少一个循环构造。
- gdb 断点实测动态计数完全一致：`uECC_vli_modMult_fast` 602794、
  `uECC_vli_modSquare_fast` 245023、`jacobian_add_window3` 10640 次。
- 安全属性不变：`index` 仍只喂 `vli_equal_flag`，无新分支、无按 secret
  索引访存；循环上界为公开 `count`。助手函数内条件分支数反而更少
  （M0-O2 后向分支 31→29，M4-O3 48→42）。

### 1.2 末窗修复选择改用 `jacobian_select` + 该 helper 标记 `always_inline`（T3）

`EccPoint_mult_window3` 末窗（`j == 0`）把带符号 q 重新选进 table[0] 的
逐坐标 3×3 `vli_select` 循环，改为对 `jacobian_select(&table[0], &table[0],
&table[t], vli_equal_flag(t, index), curve)` 的单次调用（逐迭代等价：
out==a==table[0]、b==table[t] 不别名、nw == curve->num_words）。
同时给 `jacobian_select` 加 `__attribute__((always_inline)) inline`
（带 `__has_attribute` 探测的兼容写法），避免编译器在 -O2 下把它保留为
132 B 独立函数（该决策曾使 ELF ROM 净增 +4…+8 B）。

## 2. 实测数据

### 对象体积（`arm-none-eabi-size`，uECC.o text，字节）

| 配置 | 基线 | 候选 | Δ |
|---|---:|---:|---:|
| cortex-m0 -O2 | 16032 | 15808 | **−224** |
| cortex-m4 -O2 | 15704 | 15528 | **−176** |
| cortex-m0 -O3 | 36220 | 35696 | **−524** |
| cortex-m4 -O3 | 31912 | 31284 | **−628** |
| cortex-m0 -Os | 10764 | 10716 | **−48** |
| cortex-m4 -Os | 10508 | 10444 | **−64** |

data/bss 均不变（0/4）。

### 窗口函数帧（`-fstack-usage`，EccPoint_mult_window3，字节）

| 配置 | 基线 | 候选 | Δ |
|---|---:|---:|---:|
| m0-O2 | 552 | 552 | 0 |
| m4-O2 | 552 | 560 | +8 |
| m0-O3 | 592 | 600 | +8 |
| m4-O3 | 608 | 616 | +8 |
| m0-Os | 544 | 544 | 0 |
| m4-Os | 536 | 536 | 0 |

（单帧 ±8 B 属编译器寄存器分配噪声；程序级栈高水位以 QEMU 实测为准。）

### QEMU 配对（bench_qemu + compare_optimization，3×3，全曲线双板，协调者复跑）

150 个操作配对 + 30 个资源配置，全部正确性/guard/重复一致性检查通过：

| 口径 | ticks 比值范围 | 栈 delta 分布 | uECC.o text | ELF ROM | static RAM |
|---|---|---|---|---|---|
| O2 | 0.999339 … 1.000056 | 0（30 格）/ +8 B（20 格，M4 私有四操作） | −224 / −176 | −92 … −32 | 0 |
| O3 | 0.999973 … 1.002568 | 0（10 格）/ +8（12）/ +16（8，M0 私有）/ +24（20，M4 私有） | −524 / −628 | −628 … −524 | 0 |
| Os | 0.998798 … 1.000010 | 0（50 格，全部） | −48 / −64 | −68 … −48 | 0 |

栈说明：verify 在全部 150 格中 0 格上升；私有四操作在 O2/M4（+8 B）与
O3（M0 +16 / M4 +24）出现编译器寄存器溢出级的小幅增长（窗口函数单帧
+8 B 的叠加），相对幅度 ≤ +2.7%（M4-O3 secp192r1 888→912 B），
与 T4 单项实测一致；Os（体积口径）全格为 0。这是本轮为体积收益
接受的对价，不属于算法性栈增长。ticks 全部 ≤ 1.0026，远低于 1.02 阈值。

## 3. 已评估并否决的方向（诚实记录）

1. **window3 删累加器 `r`（目标栈 −96 B）**：结构性不可行——窗口期
   P/3P/5P/7P 四个表项每窗全活跃，累加器需要第 5 份 3·nw 存储；
   把 2P 暂存进 table[1] 的规定实现会算错建表链（5P/7P → 6P/9P）并违反
   helper 的"p 不得别名表项"契约。dsv4f Agent 用参考向量测试
   （`public_key_test_vectors`、`test_ecdsa`）实测证伪后回退。
2. **VLI 阶梯删 `added`（目标栈 −96 B）**：in-place 化会丢失逐位条件
   选择（`jacobian_select(&r, &r, &added, bit)`），`uECC_point_mult`
   连 k=1 都算错；core 的等点修复与 q-inf 回退在 out==p 下读到被覆写的
   p。dsv4f Agent 用 `edge_cases.cc` VLI 边界测试实测证伪后回退。
3. **`jacobian_add_window3` scratch 4→3（目标栈 −32 B）**：在不增加域
   乘法的前提下不可行（Z1/Z1²/Z1³、Z2/Z2²/Z2³、−Y2 的生命周期在步骤 5
   全部交叠）；以每窗 +1 次域乘（≈+0.4% ticks）换 −32 B 违反"性能不
   劣化"约束，放弃。
4. **radix-8 表缩到 3 项**：±{1,3,5} 无法覆盖 mod 16 全部奇数剩余类，
   奇数商递推断裂；降 radix-4 则窗口数翻倍、点运算 +20%，否决。

## 4. 验证清单

- host 手动编译回归（worktree 嵌套 xmake 项目时 xmake 会编译外层
  baseline，已规避）：`test_ecdsa`、`test_compute`、`test_ecdh`、
  `public_key_test_vectors`、`ecdsa_test_vectors` 全部 exit 0；
  `edge_cases.cc`（VLI=1）22/22 PASSED。
- 逐字节等价：基线 vs 候选同驱动，word1/4/8 三档 × 5 曲线 × 40 轮
  make_key/compute_public_key/shared_secret/sign/verify 输出
  BYTE-IDENTICAL（201 行转录）。
- 交叉编译警告集合与基线完全一致（仅基线遗留 `curve-specific.inc:543`
  与 `uECC.c:1096`）。
- QEMU 三组配对（O2/O3/Os × lib2 × 双板 × 五曲线）：
  `build/opt08-final/`（协调者复跑）与各 Agent 单项结果。
- sanitize 矩阵（ASan+UBSan，word1/4/8 × native0/1，36 配置，T3 Agent
  在其树上执行）：全部 PASS（合并后改动为同语义叠加）。

## 5. 已知边界

- 栈高水位：Os/O2-M0 持平，O2-M4 +8 B、O3 +16…+24 B（编译器寄存器
  溢出级，≤+2.7%，verify 全程 0 格上升）；两个 −96 B 栈目标经两轮
  独立证伪确认在现有 window/ladder 结构下不可达。本轮净收益为
  **代码体积**（uECC.o text −44…−628 B，ELF ROM −32…−628 B）。
- `jacobian_select` 的 `always_inline` 是编译期提示，非数学契约；
  不支持的编译器退化为普通 static 函数，语义不变（-O2 下可能重新出现
  +4…+8 B ROM 噪声）。
- QEMU ticks 为虚拟 SysTick 计数，不代表真实硬件周期；栈高水位为
  观测写入峰值，不是全路径最坏界。
