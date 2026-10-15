# OPT11：保留 P-256 签验收益，继续回收 Flash

## 结论与基线

本轮从 OPT10 `93ff395` 新建 `dev/resource-opt11`，重点评估 **仅启用 secp256r1、
`-Os`、`uECC_OPTIMIZATION_LEVEL=2`、Word4、VLI API 关闭** 的 Cortex-M0/M4。
兼容性及正确性修复完成、尚未进行性能优化的版本是 `4d2f412`，不是原始上游 `541b3a7`。

主配置下，库保留 ROM 比 OPT10 减少 **128 B / 146 B**（M0/M4），完整基准镜像
减少 **636 B / 196 B**；签名栈不增长，验签栈再减少 **32 B**，签验 ticks 和直接
指令计数均下降。**只是收回一部分 Flash，仍未降至仅兼容修复版的占用。**
更宽矩阵不是所有配置零回退，例外见下文。

测量时采用固定提交与冻结工作区源码，不依赖尚未生成的 OPT11 提交号：

| 文件 | SHA-256 |
|---|---|
| `uECC.c` | `8710c089e3737d4fced2a38439682795e15dbed8f0dedd679e3e3c0d6cc39cdf` |
| `curve-specific.inc`（未改） | `45db8f6ccd33eb3d47a6458612e67569dd110221049cd2a0f35a621bb1a8e4ed` |
| `test/edge_cases.cc` | `b1991081031d7ebc7664977636d4ae9181e2d4ac8a1dabe5663fae9c54c36f98` |

## P-256 单曲线主结果

ARM GCC 14.2.1、QEMU 10.2.1，microbit/M0 与 mps2-an386/M4；无 LTO。
每格 3 个独立进程、每进程 3 次操作，计时取中位数，栈取最大写入高水位。
下表大小单位为 **字节**；1 KiB = 1024 B。

| 内核 | 指标 | 仅修复 `4d2f412` | OPT10 `93ff395` | OPT11 |
|---|---|---:|---:|---:|
| M0 | 库保留 ROM | 5808 | 7224 | **7096** |
| M0 | 完整基准 ELF ROM | 16644 | 18568 | **17932** |
| M0 | 签名栈高水位 | 1468 | 1164 | **1164** |
| M0 | 验签栈高水位 | 1612 | 892 | **860** |
| M0 | 签名虚拟 ticks | 399457 | 203707 | **202502** |
| M0 | 验签虚拟 ticks | 391857 | 206330 | **205610** |
| M0 | 签名直接指令计数 | 24966043 | 12731703 | **12656403** |
| M0 | 验签直接指令计数 | 24491049 | 12895594 | **12850595** |
| M4 | 库保留 ROM | 5678 | 7040 | **6894** |
| M4 | 完整基准 ELF ROM | 16364 | 17776 | **17580** |
| M4 | 签名栈高水位 | 1436 | 1148 | **1148** |
| M4 | 验签栈高水位 | 1588 | 884 | **852** |
| M4 | 签名虚拟 ticks | 329039 | 166973 | **166147** |
| M4 | 验签虚拟 ticks | 320621 | 166106 | **165736** |
| M4 | 签名直接指令计数 | 13161553 | 6678914 | **6645878** |
| M4 | 验签直接指令计数 | 12824812 | 6644264 | **6629442** |

相对仅修复版：库保留 ROM 仍增加 **22.18% / 21.42%**；签名栈减少
**20.71% / 20.06%**，验签栈减少 **46.65% / 46.35%**；签名指令计数减少
**49.31% / 49.51%**，验签减少 **47.53% / 48.31%**。

这里的库保留 ROM 是 linker map 中属于库对象的保留 text/rodata/data 节之和，
不含独立编译器运行库和节对齐填充；基准链接了五项常用 API，并非只保留签验的
最小应用。ELF ROM 是整个基准固件的 text+data，包含启动、夹具、输出和运行库。
M0 的较大镜像下降包含移除独有的有符号除法例程；不能把 636 B 全记作库本体减少。
库没有新增堆或静态 RAM；所测 ARM 配置下库自身静态 RAM 为 4 B。

### 同一单曲线的其他编译配置

| 内核 | 配置 | OPT10→OPT11 库保留 ROM | OPT10→OPT11 ELF ROM | OPT11 签名/验签栈 | OPT11 签名/验签 ticks |
|---|---|---:|---:|---:|---:|
| M0 | Os | 7224→7096 | 18568→17932 | 1164 / 860 | 202502 / 205610 |
| M0 | O2 | 10468→10064 | 25992→25120 | 1188 / 884 | 200386 / 203880 |
| M0 | O3 | 20452→19944 | 41148→40172 | 1304 / 928 | 201433 / 204421 |
| M4 | Os | 7040→6894 | 17776→17580 | 1148 / 852 | 166147 / 165736 |
| M4 | O2 | 10308→10020 | 24588→24300 | 1168 / 872 | 162108 / 161997 |
| M4 | O3 | 17628→17192 | 37048→36612 | 1272 / 912 | 162527 / 161952 |

上述六配置的签名/验签栈、ticks、直接指令计数均未回退。
`-Os` 仍是资源优先的建议起点；这些模拟数据不代替目标 MCU 实测。

## 实现与正确性边界

1. **有限点取负**：五处 `clear(zero); modSub(0,Y)` 改为 `p-Y`。
   支持曲线均为奇素数阶、cofactor=1，有限点不可能有 Y=0；非零 Jacobian Z
   保证其 Y 与 public S2 也非零。public mixed 先处理两个 infinity 情况，
   private table 和最终修复后的累加器均有限，因此被否定的量满足 `0<Y<p`。
   不把该证明推广到任意畸形点、自定义曲线或故障注入。
2. **公开窗口计数**：`ceil(bits/3)` 改为 `(uint16_t)((bits+2)*171u)>>9`。
   支持阶位数至多 256；令 `x=bits+2=3q+r<=258`，则
   `171x=512q+q+171r` 且 `0<=q+171r<512`。最大乘积 44118，16 位 unsigned
   也能表示。显式窄中间量避免实测的额外寄存器/栈开销，M0 不再为此引入 signed-div。
3. **点加法尾段原地重排**：mixed core 用死 H 数组保存 `S1*H^3`，删除 t5；
   window3 将 `U1*H^2` 留在 d，直接在 p.x 形成 X3，去掉末尾整坐标复制。
   H/R 的原减法和 public 判等保留，full-mode 的 same 在覆盖 H 前捕获。
   `out==p` 时每个原坐标先消费后覆盖；full-mode 的 `out!=p` 保持原 p，
   后续 unconditional double 与 infinity selects 不变。没有新增共享尾段函数帧。
4. **通用模约减右移**：仅 `!asm_rshift1` 时将连续 2N-word 缓冲整体右移，
   自动传递中点进位。固定展开汇编（尤其 AVR）仍使用原来的两次 N-word shift
   加中点 carry splice，绝不向它传递超过单 VLI 上限的 2N。
5. **修复既有指针 UB**：generic C rshift 的 `while(vli-- > end)` 在失败条件中
   也会形成数组首元素之前的指针；改为先比较，再在循环体递减。逐字访问与进位
   顺序不变，长度零为空操作，但不扩展负长度/超容量契约。
6. **代码生成形态**：`-Os` 不再对 point select/copy 强制 O2；其他性能配置
   继续防 O3 展开。window3 的公开 curve 参数移至第三位置，三次固定倍点复用
   同一不可变回调指针；完整公钥的两坐标输出由 cold `point_to_api` 共享。
   它只接收按 active num_words 连续排列的 affine XY，不接收 JacobianPoint。

公开 API/ABI、默认宏、全部可选曲线、紧凑字节格式、RFC 6979、输入检查、RNG
失败处理和 full-storage VLI 路径均保留；没有通过关闭功能换体积。
点级固定调度不是端到端恒定时间保证。既有域算术和模逆仍有数据相关行为，重排也
会改变机器码；功能验证不能证明侧信道泄漏不变。

## 扩展矩阵与明确披露的回退

最终资源/ticks 矩阵为 84 个库版本构建、252 个 QEMU 进程、42 组资源配对、
210 个常用操作配对：Os/O2/O3 × P256 single、五曲线 all、P256 VLI1 补充。
全部正确性、样本数、栈自检与重复一致性检查通过，静态 RAM 不变。

- 所有 42 组 object text 与完整 ELF ROM 都下降。
- 209 个操作配对 ticks 下降，1 个上升：**M4/O3/lib2/all/secp160r1 验签
  50373→50405，+0.06353%**。不能将它抹成已证明的噪声。
- 栈：102 个下降、62 个相同、46 个增加 **8 B**。增长集中在 M4 O2 的公钥计算/
  ECDH/keygen，M4 O3 all-curves 私有操作，以及部分 VLI1 签名配置。
  **主目标 P256-only/Os 的签验无回退，但不是全配置严格零回退。**
- 直接指令矩阵另用三个修订、三优化配置、双板 P256-only：18 cells、54 进程，
  3×3 样本。对 OPT10 的 30 个常用操作指令配对全部下降，比例
  **0.9940856…0.9997961**，自检、负控制、配置身份和重复一致性门禁均通过。

## 验证

- 独立配置下 `xmake build -a` 与 `xmake test -v`：10/10 目标通过，
  edge_cases **25/25**。原默认 `.xmake` 引用了已失效的临时依赖路径；使用
  `XMAKE_CONFIGDIR=build/opt11-parent/host-config` 与独立 builddir，未修改原配置。
- `python3 scripts/test_matrix.py --sanitize --single-curves`：36/36 配置通过，
  覆盖 Word1/4/8、API byte order 0/1、全部/各单曲线。
- Clang C 核心 + G++ 独立参考测试：Word1/4/8 各通过；GCC ASan/UBSan 的 opt0、
  square1、二者组合、禁用压缩点四个补充配置通过（每个 25 项）。
- 新回归覆盖 `(G.x,0/p/p+1)` 公钥拒绝、非单位 projective `Z=p-1` 的公钥/ECDH
  独立参考，以及 p/n 模数下 2N-word 产品跨半部边界、全存储高位和缓冲 canary。
- 独立只读审查及隔离断言检查有限点负元前提、五处真实命中、full-mode 原 p 不变；
  候选2的 7 配置均通过。最终候选3另审源码与六份 P256 ARM ELF 的选择区域：
  掩码选择仍在，private index 没有成为 table 地址索引。不是全目标恒定时间审计。
- `python3 -m unittest scripts.test_bench_qemu_instructions scripts.test_bench_qemu`：
  **94 项通过**。工具新增 Os/single/任意修订比较，拒绝配置缺失/错标、空矩阵、
  缺失/重复 cells，多候选报告分别标识；保留历史报告重渲染兼容。
- AVR 守卫经源码审查与预处理检查；**无 avr-gcc 和实机，未做 AVR 实编译/运行**。
  未做物理 MCU、IAR/Keil/MSVC、LTO、侧信道或全输入最坏栈验证。

本轮主签名计时是 `uECC_sign`：摘要预先生成，RNG 为基准专用确定性回调。
不包含消息哈希、真实熵采集或 RFC 6979 HMAC 的成本。栈为观测写入高水位，不是
RTOS 任务栈预算或最坏上界。应用缓冲、调用链、IRQ 和实际 RNG 需要额外空间。

指令数来自 TCG 调用窗，包含 wrapper/API/callees；**不是 CPU cycles**。M4 的
false IT-condition 槽也可能计入（已有校准说明），不等同流水线退休计数。
虚拟 ticks 同样不是物理 MCU 周期，两个板型的原始 ticks 不能当跨内核速度比。

## 保留但未合入的候选

- noinline 共享点加法尾段：虽然可省约 0.1 KiB，但签名栈 +24/+48 B、M4 验签
  栈 +32 B；改采原地调度，保留其 scratch/copy 收益而不新增调用帧。
- 共享尾段初版曾误用被覆盖的 H³ 缓冲，QEMU 正确性门当场拦截；未进入主源码。
- 普通 unsigned /3、未窄化的 reciprocal、公开计数循环：寄存器分配导致部分
  M4 栈 +8 B；采用当前窄中间形式。
- 三次倍点改公开循环：部分 M4 栈增长；保留三次固定调用，只缓存回调。
- 无保护的 2N right-shift 试验版 C22 不兼容 AVR 固定展开汇编，**不可合入**；
  独立审查发现后，在正式主源码使用前已加 asm 守卫保留旧路径。

## 产物与复现

最终库数据位于 `build/opt11-parent/candidate3/`，指令计数位于
`build/opt11-instructions/candidate3/`，补充验证位于
`build/opt11-parent/supplementary3/`。中间候选和审查记录分开保存在
`build/opt11-algebra/`、`build/opt11-codegen/`、`build/opt11-review/`，不混入最终表。
这些 build 产物不进入版本控制；上面的核心数字、源码身份和限制保留在本文。

复测先核对源码哈希，使用新的输出目录，勿覆盖冻结结果：

```sh
# 主配置，双方都必须正确；不使用原始上游作为“仅修复”分母。
python3 scripts/bench_qemu.py --revisions 4d2f412,93ff395,worktree \
  --boards all --curves secp256r1 --curve-config single \
  --opt Os --uecc-opt 2 --repeat 3 --iterations 3 --out "$NEW_OUT/ticks"

# 指令窗：外部 QEMU plugin headers 路径按本机安装调整。
python3 scripts/bench_qemu_instructions.py --qemu-header-dir build/qemu-methodology \
  --boards microbit,mps2-an386 --curves secp256r1 --curve-config single \
  --profiles Os-lib2,O2-lib2,O3-lib2 --revisions 4d2f412,93ff395,worktree \
  --repeat 3 --iterations 3 --out "$NEW_OUT/instructions"

# 主机与工具回归；采用前述独立配置以避开陈旧缓存。
env XMAKE_CONFIGDIR=build/opt11-parent/host-config xmake f -y -m release -o build/opt11-parent/host
env XMAKE_CONFIGDIR=build/opt11-parent/host-config xmake build -a
env XMAKE_CONFIGDIR=build/opt11-parent/host-config xmake test -v
python3 scripts/test_matrix.py --sanitize --single-curves
python3 -m unittest scripts.test_bench_qemu_instructions scripts.test_bench_qemu
```
