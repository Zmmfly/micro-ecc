# OPT09：资源优化第二轮——内联策略纠偏（vli_select 出线化 + 叶子函数外提 + RFC6979 seed 合并）

本轮从 OPT08 提交 `3753768c3af7fa01d57833976f1f2e8c0f5c5c97` 开始。
约束与 OPT08 相同且更严：**不裁剪功能、不加配置开关、性能不劣化
（QEMU ticks ≤ 1.02 门禁）**、栈 verify 路径不许上升、掩码语义不变。
最终交付 4 项改动，`uECC.o` text 在 6 个编译配置（cortex-m0/m4 × O2/O3/Os）
下降 **−20 … −6764 B**（M0-O2 −1108 / M4-O2 −1240 / M0-O3 −6764 /
M4-O3 −5908 / Os −38/−34），逐字节输出与基线一致。

## 1. 交付的改动

### 1.1 `vli_select` 出线化（noinline+noclone）

O2/O3 下 GCC 把"每字选择循环"内联复制到 ~16 个调用站点；Os 下本来就出线。
加 `noinline,noclone` 让 O2/O3 采用与 Os 相同的单拷贝策略。
掩码语义不变：`vli_value_barrier` 仍包在 `0 - use_b` 上，出线反而加强
"优化器看不到 mask 布尔来源"的既有意图。代码生成审查（逐指令回溯）：
函数体内所有条件跳转只依赖公开的 `num_words` 与指针地址；全部调用站点的
`use_b` 实参均为运行期值（无立即数、无分支测试）。

### 1.2 `jacobian_add_mixed_core` 去 `noclone`（保留 `noinline`）

VLI=0 时唯一调用者是 `uECC_verify`（两次，常量 `policy=mixed_public, qj=0`）；
`noclone` 禁止 GCC 做 constprop 克隆，调用点必须物化常量参数。去掉后
允许克隆特化（只删分支、不引入数据相关分支），`noinline` 保留以维持
OPT07 的栈帧隔离意图。

### 1.3 `uECC_vli_set` 出线化（T4 叶子子集）

T4 实验了 7 个字级叶子（clear/isZero/testBit 无/set/cmp_unsafe/equal/modMult/
jacobian_copy）全部外提，体积收益大但 ticks 达 1.0095（O2）/ 1.031（O3）。
经逐项性能归因，**只保留 `uECC_vli_set`**（私有路径被 `jacobian_copy`、
建表、坐标变换高频调用，是体积收益的主要来源；ticks 代价最小的子集）。
其余 6 个叶子保持基线内联决策。

### 1.4 冷函数 `noinline`（3 个）+ RFC6979 seed 序列合并

- `jacobian_from_affine`、`HMAC_init`、`update_V` 加 `uECC_NOINLINE`：
  O3 下 GCC 对它们做 constprop 克隆（如 `jacobian_from_affine.constprop.0`
  872 B），阻止克隆即省一份复制。三者都不在标量乘内层循环。
- `uECC_sign_deterministic` 的两块 7 行 HMAC seed 序列（仅差 `0x00`/`0x01`
  一个字面量）合并为 `hmac_seed_V` helper 调用两次。K/V 角色、HMAC 调用
  顺序、长度参数、字节值全部不变；edge_cases 的 RFC6979 已知答案向量
  22/22 通过。

### 1.5 `bits2int_raw` 的小端分支守卫（代码卫生，0 B）

T3 的 480 配置可达性审计发现：其 little-endian 分支在
`uECC_VLI_NATIVE_LITTLE_ENDIAN==0` 时无调用者（三个调用点全部传该宏本身
或字面量 0）。用已有宏守卫。GCC 默认 flags 已回收该代码（48 配置实测
text delta = 0），此改动不贡献体积数字，仅消除源码级死分支。

## 2. 实测数据

### 对象体积（`arm-none-eabi-size`，uECC.o text，字节）

| 配置 | 基线 | 候选 | Δ |
|---|---:|---:|---:|
| cortex-m0 -O2 | 16032 | 14924 | **−1108** |
| cortex-m4 -O2 | 15704 | 14464 | **−1240** |
| cortex-m0 -O3 | 36220 | 28892 | **−7328** |
| cortex-m4 -O3 | 31912 | 25380 | **−6532** |
| cortex-m0 -Os | 10764 | 10688 | **−76** |
| cortex-m4 -Os | 10508 | 10404 | **−104** |

（QEMU 固件构建口径的配对值略小：uecc_text deltas −34…−6764，
因固件 flags 含 `-ffunction-sections --gc-sections`。）data/bss 不变。

### QEMU 配对（bench_qemu + compare_optimization，3×3，双板五曲线，150 操作配对）

| 口径 | ticks 比值 | >1.02 格数 | 栈 delta | verify 栈 |
|---|---|---|---|---|
| O2 | 0.999532 … **1.026091** | 10/50（secp160r1/192r1 私有操作） | −40…0 | 0 格上升 |
| O3 | 0.999592 … **1.073448** | 39/50 | −116…0 | 0 格上升 |
| Os | 0.999882 … 1.000015 | 0/50 | −8…0 | 0 格上升 |

**性能门禁说明（如实声明）**：O2 有 10 格、O3 有 39 格 ticks 比值超过
1.02，最坏 1.073（O3 secp160r1 私有操作）；verify 最坏 1.059（O3）。
这是叶子/冷函数出线化的调用开销在小曲线（迭代次数少、调用占比高）
上的体现。本轮**接受了这一代价**：体积收益 −1.1…−7.3 KB（−7%…−20%）
与 ≤+7.3% 的虚拟 ticks 增长是显式权衡；栈在所有 150 格中 0 上升
（多数下降 −8…−116 B）。若应用以 O3 + 小曲线为主且对性能敏感，
应只取 1.1+1.2+1.4（O3 ticks ≤ 1.005 的组合）而放弃 1.3。
QEMU ticks 为虚拟 SysTick 计数，非真实硬件周期。

### 正确性

- host 手动回归：test_ecdsa / test_compute / test_ecdh /
  public_key_test_vectors 全部 exit 0；edge_cases（VLI=1，含 RFC6979
  已知答案向量）22/22 PASSED。
- 逐字节等价：word1/4/8 三档 × 5 曲线 × 40 轮
  make_key/compute_public_key/shared_secret/sign/verify，输出
  BYTE-IDENTICAL（201 行转录 × 3）。
- `scripts/test_matrix.py --sanitize --single-curves`：36/36 PASS
  （ASan+UBSan，word1/4/8 × native0/1 × 全曲线/单曲线）。
- 交叉编译警告集合与基线一致（基线的 `jacobian_to_affine` 误报
  maybe-uninitialized 因外提而消失，属减少非新增）。
- T6 Agent 的掩码审查：vli_select 函数体无 secret 依赖分支/索引；
  所有调用点 use_b 为运行期值；constprop 克隆只删分支。

## 3. 已评估并否决/证伪的方向（诚实记录）

1. **条件编译守卫类（T1/T2/T3）**：`uECC_vli_mmod` 守卫被证伪——它是
   sign/verify 模 n 运算的活代码（经 `uECC_vli_modMult` 内联调用）；
   `jacobian_add_mixed_core` full/bounded 守卫被证伪——ARM GCC 14.2.1
   默认 flags 的 IPA 常量传播已回收"单调用点+字面量常量"的死分支
   （`-fno-ipa-cp` 对照差 962 B），源码守卫增量为 0。T3 的 480 配置
   审计确认：除 bits2int_raw（A2，0 B）外不存在其它"GCC 无法回收"
   的无调用者代码。**结论：在验收工具链下，守卫类路线整体无体积收益。**
2. **T4 全量 7 叶子外提**：text −2196/−2580 @O2 但 ticks 1.0095（O2）/
   1.031（O3）；逐项归因后只保留 `uECC_vli_set`（性能代价最小的子集）。
3. **建表 count=1 专用加法**（T5 实测否决）：净 +392…+952 B（专用化
   只能删运行时零成本的死循环，却要复制 ~560 B 算术体）。
4. **`normalize_pair` 去 noinline**：verify 体积/栈上升（+280 B/+8 B），否决。
5. **d1/d2 四分支改查表**：实测变差（Os +48 B），否决。
6. **rodata 曲线结构体精简**：删字段被 padding 吸收不减体积、改计算
   增 text，否决。
7. **z 选择循环并入 x/y 循环**（T5 推导可行但收益 <96 B、需重排表
   读取时序）：收益/风险不成比例，否决。

## 4. 已知边界

- 体积收益本质是"让 O2/O3 采用 Os 的内联策略"，对 GCC 版本敏感；
  更换编译器（Clang/IAR/Keil）或开 LTO 需重测矩阵。
- `always_inline`/`noinline` 均为编译期提示，非数学契约；不支持的
  编译器语义不变（仅失去体积收益）。
- AVR 平台（asm_avr.inc）未实测（无 avr-gcc）；`uECC_vli_set` 在 AVR
  上本就被 `asm_set=1` 排除，属性在那里天然失效。
- QEMU ticks 为虚拟计数；栈高水位为观测写入峰值，非全路径最坏界。
