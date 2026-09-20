# OPT10 基线差异记录（相对上游 541b3a7 与相对 OPT07/OPT08 口径）

## 分支起点

- 分支：`dev/resource-opt10`，起点 `8ad3953`（dev/resource-opt09 HEAD）。
- 本文件记录 OPT10 起步时的资源/性能水位，作为本轮优化的对照。

## 相对上游原作者基线（541b3a7，kmackay/master）

### uECC.o text（arm-none-eabi-size，六配置）

| 配置 | 上游 | opt09（OPT10 起点） | Δ |
|---|---:|---:|---|
| M0-O2 | 13352 | 14924 | +1572（+11.8%） |
| M4-O2 | 12768 | 14464 | +1696（+13.3%） |
| M0-O3 | 26632 | 28892 | +2260（+8.5%） |
| M4-O3 | 29212 | 25380 | −3832（−13.1%） |
| M0-Os | 9232 | 10688 | +1456（+15.8%） |
| M4-Os | 9072 | 10404 | +1332（+14.7%） |

### QEMU ticks（opt09 / 上游，双板五曲线，3×3）

| 操作 | O2 | O3 | Os |
|---|---|---|---|
| compute_public | 0.993…1.023 | 0.906…1.075 | 0.904…0.995 |
| shared_secret | 0.995…1.023 | 0.905…1.075 | 0.904…0.996 |
| sign | 0.998…1.019 | 0.915…1.062 | 0.910…0.996 |
| verify | **0.845…0.949** | **0.847…0.979** | **0.843…0.922** |
| make_key | 0.993…1.023 | 0.906…1.075 | 0.904…0.996 |

### 栈（O2，opt09 − 上游）

compute_public +208…+232；shared_secret +240…+248；sign +240…+256；
verify +32…+64；make_key +216…+232（字节）。

### 一句话

OPT04–09 累积效果：**verify 快 5–16%、secp256k1 快 ~9%、P-256 持平、
小曲线（160r1/192r1）私有操作慢 0.4–7.5%；代价是 text +8.5…+15.8%
（仅 M4-O3 −13.1%）、栈 +32…+256 B**。OPT09 相对 OPT07 已回收
1.3…7.3 KB text，但未回到上游水位。

## OPT09 遗留的性能债（本轮门禁背景）

OPT09 相对 OPT08（3753768）：O2 有 10/50 格 ticks >1.02（最坏 1.026，
secp160r1/192r1 私有操作）、O3 有 39/50 格（最坏 1.073）、verify 最坏
1.059、Os ≈1.00。来源：vli_select / uECC_vli_set / 3 个冷函数出线化的
调用开销在小曲线（迭代少、调用占比高）上被放大。

## OPT10 门禁（比 OPT09 严）

- **性能：ticks ≤ 1.00（零劣化容忍）**；
- 栈：verify ≤ 0，其它 ≤ +16 B；
- 体积：不增加，目标继续下降；
- 不裁功能、不加开关、掩码语义不变。

## 已证伪清单（禁止重复尝试）

1. 条件编译守卫死代码（GCC IPA-CP 默认已回收，T1/T2/T3 三轮证伪）；
2. window3 删累加器 r（四表项窗口期全活跃，功能错）；
3. VLI 阶梯删 added（丢逐位条件选择，功能错）；
4. jacobian_add_window3 scratch 4→3（步骤 5 四容器全活，需 +1 域乘）；
5. 建表 count=1 专用加法（净 +392…+952 B）；
6. normalize_pair 去 noinline（verify +280 B/+8 B 栈）；
7. d1/d2 四分支改查表（Os +48 B）；
8. rodata 曲线结构体精简（padding 吸收 / 改计算增 text）；
9. T4 全量 7 叶子外提（ticks 1.031 @O3，超门禁）；
10. radix-8 表缩 3 项 / 降 radix-4（数字集合断裂或窗口翻倍）。

## 候选方向池（OPT10 待评估）

A. **性能债回收**：vli_select 调用开销——合并 jacobian_select 三次
   vli_select 调用为单次 3nw 循环（vli_select 加 nw 参数重载或新 helper），
   调用次数 ÷3；uECC_vli_set 同样思路（jacobian_copy 三次 set 合一）。
B. **栈回收**：`jacobian_add_window3` 的 Z1³ 容器 c 在合并循环后的
   生命周期重审（OPT08 合并后 a/b/c/d 的交叠是否改变）；末窗 table[1].x
   暂存是否可省。
C. **verify 路径**：`uECC_verify` 现状 876 B @M0-O2——`vli_naf_digit` 的
   two-word 读取、`jacobian_add_mixed_core` constprop 克隆体的尺寸、
   `jacobian_x_matches_r` 的两次 modMult 是否能共享 Z²（r 与 r+n 两次
   探测都用同一个 z_squared——已是共享，确认无冗余）。
D. **curve-specific.inc**：`vli_mmod_fast_secp256r1`（484 B）与
   `secp256k1`（456 B）的 omega 约减结构相似，评估公共化（改文件边界
   本轮放开到 curve-specific.inc，但功能不变）。
E. **double_jacobian_default**（466 B）：四曲线共享；评估其对
   `mmod_fast` 函数指针的间接调用在 M0 上的开销与尺寸。

## OPT10 实施记录（2026-09-20，协调者汇总）

### 已合并（T1+T2，主分支工作区）

1. **`jacobian_select` 三坐标单次选择**（T1，dsv4f opt10-t1）：
   always_inline 封装（3 次出线 vli_select）→ 单个 noinline 函数，
   一次 `vli_value_barrier` + 一个 nw 循环同时选 x/y/z。签名不变，
   6 个调用点零改动。`optimize("O2")` 钉形防 O3 展开（guard 三段式
   `__GNUC__ && !__clang__ && !_MSC_VER`）。
2. **`jacobian_copy` 手写 3nw 单循环拷贝**（T2，dsv4f opt10-t2）：
   3 次出线 uECC_vli_set → 单循环纯拷贝（无掩码），noinline +
   `optimize("O2")` 钉形（合并时发现 O3 在 -ffreestanding 下也把
   3nw 拷贝循环展开为 338 B，与 T1 同型，补钉后函数体 54 B）。

### 合并态正式验证（150 操作配对 + 30 资源配置，双板五曲线 3×3）

- ticks：O2 0.999919…**1.000446**、O3 0.999844…1.000135、
  Os 0.999985…1.000227——**全部 ≤1.0005（零超门禁格）**；
- 栈：O2 −8…+8（verify 全部 ≤0：−8/0），O3/Os 全 0；
- text（固件配对口径）：−104…+24 B；对象级六配置
  （M0/M4 × O2/O3/Os）：−104/−48/−76/−44/−4/+24；
- static RAM 0；host 全绿、edge_cases 22/22、word1/4/8 逐字节等价、
  sanitize 36/36、无新增警告（基线的 inverse 误报消失，属减少）。

### 归因结论（T1/T2/T3 三方交叉验证，OPT09 性能债定位）

- **OPT09 小曲线 O2 +2.6% 的性能债几乎全部来自 `uECC_vli_set` 出线化**
  （还原内联 ticks −2.3%，代价 +340~472 B）；`vli_select` 出线化仅
  −0.22%，三合一并（jacobian_select/copy）收益为噪声级（~0.01%）。
- 债务不可按调用点局部回收：T1 的 jaw3 内手写（0.037%）、T2 的
  w3only（0，对象逐字节相同）/hot（14 处，0.9995）/cold（13 处，
  **反而 +0.16%**）均证伪"热路径绕开"——收益来自 GCC 对每次调用的
  nw=常量展开（jacobian_add_window3 0x2ae→0x32c、jacobian_double
  0xc0→0x108），只能整体还原或接受噪声。
- 冷函数 noinline（from_affine/HMAC_init/update_V/hmac_seed_V）
  与 core 去 noclone 均为纯体积项、性能零代价（ticks 1.000000）。

### 已否决/关闭（本轮新增证据）

- **B（栈回收）**：jacobian_add_window3/EccPoint_mult_window3 帧已到
  硬下限（4×MAX_WORDS + GCC spill 决定帧），scratch 4→3 两个正确
  原型（P2/P4）帧不降反涨 text +16…+80；末窗修复外提 text +84…+356。
- **C（verify 路径）**：constprop 克隆已把 policy/qj 形参整体消掉
  （824 B，无掩码尾段），无剩余体积可收。
- **E（vli_set 绕开）**：局部绕开全部证伪（见归因结论）；
  整体还原（+340~472 B 换 −2.3%）在 OPT10 ticks 已 ≤1.0005 的
  现状下不必要，决策为**不还原**（用户已接受 OPT09 权衡，且本轮
  性能债已消至噪声级）。

### 方法论沉淀

- **O3 展开钉形**：`uECC_NOINLINE` + `__attribute__((optimize("O2")))`
  （三段 guard）是把"手写 nw 循环 noinline 函数"钉在紧凑形态的标准
  做法；GCC O3 会把 3nw 三元循环展开为"2 words/迭代 + 残差副本"
  （68→266 B）或在 -ffreestanding 下把拷贝循环完全展开（54→338 B）。
- **体积矩阵必须用 bench 完整编译行（含 -ffreestanding）**：否则
  O3 展开问题会被 memmove 降级（3 次 bl memmove = 54 B）掩盖
  （T2 的口径教训，已勘误）。
- **沟通协议**（方向确认 → 中期实测 → 阻塞/红旗 → 裁决）本轮全程
  运转：T1 的 O3 展开红旗在落盘前被拦截、T2 的口径错误在合并时
  被协调者复核捕获、三方归因在 3 轮消息内收敛。
- **"热叶子共享换体积"反例簇（本轮新增 4 个独立实例）**：基线把
  热叶子（vli_set、vli_select、mmod 尾段、jacobian_to_affine 拷贝）
  内联/按常数特化，凡共享成 noinline 函数都会在动态热路径上换成
  运行期 nw + 每次调用开销，ticks 立刻越门禁。D1 的实测：尾段共享后
  `uECC_vli_cmp_unsafe` 从"常数 nw 完全展开（0 次 cmp 调用）"退化为
  循环 + 每次域乘 +1 bl，ticks 1.0056…1.0138。

## T3 调研结论（dsv4f opt10-t3，四项全否决）

### D（mmod 尾段公共化）——ticks 超门禁，否决

192r1/224r1/256r1 三条 mmod 的 carry 修正尾部抽公共
`vli_mmod_fast_fixup`：text 六配置全负（−176/−132 @O2 等），但
QEMU ticks M0 1.0056…1.0084、M4 1.0060…1.0138（verify/sign 同幅，
栈 +24/+32）——超 ≤1.00 门禁。D2（160r1/k1 无符号借位尾段共享）的
−28…−72 B 为布局噪声（helper 被内联回、三条 mmod 段逐字节不变，
减少落在无关的 mod_sqrt_secp224r1）。k1/160r1 不卷入 D1 的判断
正确（无符号借位计数 vs 有符号 carry 结构不同）。

### E（vli_set 绕开）——局部绕开死亡，整体还原不采纳

66 处静态调用点、17 个函数、仅 5 个在动态热路径。V1/V2/V6 局部
变体 O2 净涨 text（+116…+140）仅回收 0.25…0.4%；V4（全 66 处还原）
+340/+472 换 −0.25…−2.5%，O3 通胀 3.2…3.7 KB。OPT10 已把 ticks
压回 ≤1.0005，不还原（V4 数据留档）。

### B（栈回收）——帧硬下限，否决

P2/P4 两个"3 数组 + 零域运算变化"的正确原型（逐字节等价已验证）
帧不降（192/184 不变或反涨 8…16）、text +16…+80；末窗修复外提
text +84…+356。帧 = 4×MAX_WORDS + GCC 保守 spill，少 32 B 数组
不减帧。末窗 table[1].x 角色复核：累加器是独立 r、table[1]=3P，
末窗选择循环读遍 table[1..3]（全活跃），table[1].x 只在循环结束
表已死后当 −Y2 暂存——OPT08-T1 的"table[1] 当累加器"错误再次确认。

### C（verify 路径）——无剩余空间，关闭

jacobian_add_mixed_core.constprop.0 克隆 824 B：policy/qj 形参整体
消失（8 参降 6 参）、无掩码尾段、34 个内部调用 = 15 modMult +
11 sub + 7 vli_set + 1 jacobian_double。vli_naf_digit 的 2-bit 打包
原型：错误版（符号扩展污染）−72 B 但 9 组合错 2；正确版 +16…+100
全正——否决（教训：d1/d2 ∈ {−1,0,1} 域易踩符号扩展坑，改动必须
组合级单测）。jacobian_x_matches_r 已最优（z_squared 单次 modSquare，
两次探测共享）。

### V5a（jacobian_to_affine 输出拷贝合并）——裁决不收录

O2 −60/−48 但 O3 +256…+428、Os +12…+22；要满足"六配置不增"需
`__OPTIMIZE_SIZE__` 双形态等价体，48 B 换维护成本不值。
（ticks 0.99998…1.00000、栈 +0、逐字节等价全绿，数据留档。）

## OPT10 净账（本轮收口）

- **text**：M0-O2 −104 / M4-O2 −48 / M0-O3 −76 / M4-O3 −44 /
  M0-Os −4 / M4-Os +24（对象级六配置）；固件配对口径 −104…+24。
- **性能**：ticks O2 0.9999…1.0004 / O3 0.9998…1.0001 /
  Os 1.0000…1.0002，**零格超 1.0005**——OPT09 的小曲线性能债
  （1.02+）清零。
- **栈**：O2 −8…+8（verify ≤0），O3/Os 全 0；150 格 0 格 >+8。
- **方向证伪记录**：B/C/D/E/V5a 五项 + "热叶子共享"反例簇 4 实例，
  防止下一轮重复试错。
