# OPT04：验签公开 Shamir 联合乘法与冗余域/掩码工作削减

本报告描述 OPT04 相对其直接基线的资源与性能变化。**最终结果只来自冻结的 release 数据**；
候选史另行标明较早实验，不能把那些数字混作最终结果。

## 冻结身份与数据来源

| 项 | 值 |
|---|---|
| 优化前基线 token | `05aaf97e6734f9c5638f16df1df019331373aabf`（任务开始时的 HEAD） |
| 优化前 core `uECC.c` | `bf78fed69aa9cc60c88a732912de687b7b9db8ad999181cff85260285d6c77b4` |
| 候选 core `uECC.c` | `605c99d2fc9f760449cb832afbd115c36997208a4afbe18583b9a1f19a70df82` |
| 候选 `test/edge_cases.cc` | `025b8c58188e7e55005cb7eee9a68ef64a20bc1da352d91cd18b16f1d3672fcf` |

清单：`build/opt04-release/frozen.sha256`（与工作树实测一致）。

数据文件：`build/opt04-release/perf/{summary.md,summary.json}`、
`build/opt04-release/perf/compare/non-vli/{paired.json,tables.md}`、
`build/opt04-release/perf/compare/vli/{paired.json,tables.md}`、
`build/opt04-release/perf/logs/`、`build/opt04-release/parent-audit.txt`。

## 结论与预算

**全部 270 个操作配对都减少 ticks，全部 54 个资源配置的 ELF 静态 RAM 都不变。
被测运行时栈均不增长，对象 text 与 ELF ROM 也均未超过初始 3% 参考预算。**

### 每操作 ticks 降幅（每操作 54 个配对）

| 操作 | 配对数 | ratio 范围（候选/基线） | ticks 降幅 |
|---|---:|---|---|
| `compute_public` | 54 | 0.958091–0.990588 | 0.941% – 4.191% |
| `shared_secret` | 54 | 0.958269–0.990586 | 0.941% – 4.173% |
| `sign` | 54 | 0.964140–0.990836 | 0.916% – 3.586% |
| `verify` | 54 | 0.827075–0.867037 | 13.296% – 17.292% |
| `make_key` | 54 | 0.958309–0.990613 | 0.939% – 4.169% |

`verify` 是主要收益项（公开 Shamir 去掉每位的第二次加法）；其余四个操作的小幅下降来自
冗余域/掩码工作削减。整体 ratio 0.827075–0.990836。

### 资源（候选 − 基线，跨全部 54 配置 / 270 配对）

| 指标 | n | 最小 | 最大 | 说明 |
|---|---:|---:|---:|---|
| `uECC.o` text (B) | 54 | −240 | **+360** | −2.421% … **+1.168%** |
| ELF ROM load (B) | 54 | −240 | **+504** | −1.012% … **+1.237%** |
| ELF 静态 RAM (B) | 54 | +0 | +0 | 全部不变 |
| 每构建最大单函数帧 `.su` (B) | 54 | −200 | −144 | 不代表每个函数帧或整条调用链 |
| 运行时 written-stack 高水位 (B) | 270 | −512 | **+0** | 262 格下降、**8 格完全不变、0 格增长** |

最坏项（`build/opt04-release/perf/summary.md`）：

- 资源最坏：`microbit / secp192r1 / O3 / lib2 / all`，ELF ROM `40760→41264`（**+504 B, +1.237%**）；
  text 最坏为 `microbit / secp160r1 / O3 / lib2 / all`，`30828→31188`（**+360 B, +1.168%**）。
- ticks 最差（即收益最小）：`microbit / secp256k1 / O2 / lib2 / all / sign`，`299215→296473`（−0.916%）。
- 运行时栈最差的一项：`mps2-an386 / secp256r1 / O2 / lib2 / all / VLI=1 / compute_public`，`924→924`（+0 B）。

**这不是零成本优化，也不是"所有资源都减少"。** 默认 VLI=0 的 O2/Os 与单曲线配置 text/ROM 均下降
（各组降幅最少 76 B、最多 240 B），但 O3 以及部分 VLI=1 配置有增长，最高 +1.237%（+504 B）。收益结构是
**以约 1% 量级的代码增长换取栈下降与 ticks 下降**；`verify` 的 ticks 收益远大于其余操作。

用户的取舍是**栈优先**（尤其 Cortex-M0/M4），对代码增长更宽容；设计阶段的 3% 代码增长
只是**初始参考预算**，不是硬性验收线，本次实测最坏 +1.237% 仍在其内。

### 分组资源范围（候选 − 基线）

| 组 | `uECC.o` text (B) | text (%) | ELF ROM (B) | ELF RAM (B) | 运行时栈 (B) | 静态帧 (B) |
|---|---|---|---|---|---|---|
| O2/lib2/all | −240…−136 | −1.776%…−1.045% | −240…−136 | +0…+0 | −504…−48 | −192…−192 |
| O3/lib2/all | +240…+360 | +0.772%…+1.168% | +240…+504 | +0…+0 | −512…−24 | −200…−184 |
| O3/lib4/all | +112…+360 | +0.402%…+1.168% | +104…+504 | +0…+0 | −488…−24 | −192…−184 |
| Os/lib2/all | −88…−76 | −0.947%…−0.836% | −88…−76 | +0…+0 | −488…−104 | −192…−184 |
| O2/lib2/single | −240…−96 | −2.421%…−1.007% | −240…−96 | +0…+0 | −504…−40 | −192…−144 |
| O2/lib2/all + VLI | −56…+100 | −0.394%…+0.726% | −56…+108 | +0…+0 | −464…+0 | −192…−192 |
| O3/lib4/all + VLI | +68…+144 | +0.202%…+0.486% | +196…+272 | +0…+0 | −480…+0 | −200…−192 |

## 测量方法、配置与边界

- **基线**：`05aaf97e6734f9c5638f16df1df019331373aabf`；其 `uECC.c` blob 为 `bf78fed6…`。
  候选为 `worktree`（`605c99d2…`）。基线经 `git show` 导出，候选从工作区复制并记录哈希，
  两者在隔离目录编译，工作树不切换。
- **runner 未改动**：`scripts/bench_qemu.py`（导出/交叉编译/运行/记录）与
  `scripts/compare_optimization.py`（配对、拒绝不一致、输出表格）。固件 `bench/qemu/`、
  链路脚本、固定向量均未修改。
- **工具链**：`arm-none-eabi-gcc 14.2.1 20241119`、GNU size `2.45.50.20251209`、
  QEMU `10.2.1`、宿主 `gcc 15.2.0` / `clang 21.1.8`、Python `3.14.4`
  （`build/opt04-final/toolchain.txt`）。
- **规模**：**7 组、108 次构建、324 个 QEMU 进程、270 个操作配对、54 个资源配置**。
  非 VLI 5 组为 250 配对 / 50 配置，VLI 2 组为 20 配对 / 4 配置。全部组 exit 0，
  `failures.csv` 为空。
  每组都测 2 块板（`microbit` = Cortex-M0，`mps2-an386` = Cortex-M4）。前五组各测五条曲线
  （secp160r1/192r1/224r1/256r1/256k1）；两组 VLI=1 补充只测 secp256r1。
  VLI=1 表示编译启用完整 VLI 接口，计时操作仍是表中五项，不是 `uECC_point_mult` 的专门计时。
  性能矩阵均使用 `uECC_WORD_SIZE=4`、`uECC_VLI_NATIVE_LITTLE_ENDIAN=0`、`uECC_SQUARE_FUNC=0`；
  all 编译启用五曲线，single 仅启用被测曲线。未单独计时 `uECC_sign_deterministic` 的 HMAC/RFC6979 部分。
- **固定向量**：固件使用固定高密度标量/点的确定性基准 RNG（与
  `docs/qemu-performance.md` 描述的同一套）。它是代表性固定输入，**不是全输入平均，
  也不是最坏情况**。
- **tick 语义**：`-icount shift=0,align=off,sleep=off` 下的 QEMU **虚拟 SysTick ticks**，
  是建模计时器读数，**不是**指令数、**不是**实机周期、**不是**延迟/吞吐，也不支持
  实机结论。
- **栈语义**：运行时栈是固件自证的 paint/scan **written-stack 高水位**
  （`bytes_below_baseline_sp`），是所测路径的观测值，**不是静态帧大小，也不是全路径最坏栈上界**；
  `.su` 的单函数帧不等于调用链峰值。二者分列，不混同。
- **统计与一致性**：每个中位数来自 **3 个独立 QEMU 进程 × 每进程 3 次迭代**。
  单元内的 9 个 tick 样本不要求逐一相等；最小值/中位数/最大值必须有序，
  配对工具另行核对各独立进程的重复一致性。本轮独立复核还确认：全部 270 配对中，
  候选的最大 tick 都低于对应基线的最小 tick（`parent-audit.txt`）。
- 未做：AVR、ARM64、MSVC、其他 ARM GCC 版本、全部宏组合的性能测量；物理 MCU 未测。

## 实现机制与兼容边界

### 完整的公开 Shamir 验签

验签已有公开标量 `u1=e/s mod n`、`u2=r/s mod n`。先用完整混合加法计算 `S=G+Q`，
再从高位到低位每轮倍点一次，按公开索引 `bit(u1)+2*bit(u2)` 加上无穷远、G、Q 或 S。
归纳不变量为 `R=[prefix(u1)]G+[prefix(u2)]Q`：原来两位都为 1 时要做两次加法，
现在只做一次。没有按秘密位索引的点表；原有公钥与 r/s 范围检查、最终无穷远拒绝和 x 模 n 比较均保留。

公开混合加法先处理 q=∞（返回 p），再处理 p=∞（返回 q）；通用公式的 `H=0` 自然给出 Z=0，
相等有限点则替换为倍点。因此 Q=G 得到 2G，Q=-G 得到 S=∞，中间无穷远也能在后续位恢复。
这些早返回仅用于公开验签。循环直接调用已支持 Z=0 的曲线倍点，秘密路径仍使用 G 虚拟点包装，
不把公开路径的早返回挪到秘密标量路径。

S 复用原有 `result` 缓冲，在循环最后一次使用之后才被最终仿射结果覆盖；
删除 `generator`、`peer` 两个 Jacobian 临时点，`acc` 与 `added` 保持分离，满足混合加法不原地覆盖输入的约束。

### 秘密路径与算术冗余

- `mixed_bounded` 的前提仍是 `0<k<n`、非零 n 阶点、奇数 n 和余因子 1。
  每轮相加前 `D=[2*prefix]P`，且 `0<=2*prefix<n` 为偶数，不可能模 n 等于 1，故 D≠P。
  OPT03 已省略其倍点候选；本轮进一步省掉无用的 H/R 相等检查与 q=∞ 选择。
  p=∞ 的带随机 Z 的 base 选择、相反点处理、每位通用加法和最终秘密位掩码选择仍保留。
  全存储 VLI 的 `mixed_full` 不使用这个界限，每位仍无条件计算两种候选。
- 内部无穷远只由 Z=0 表示。倍点先缓存输入是否为∞、照旧替换 G 并运算，最后只屏蔽 Z，
  不再清理不被使用的 X/Y。所有消费者按 Z 判断，仿射导出仍把∞编码为全零 X/Y。
- 无穷远标志严格为 0/1，为 1 时原 Z 必然全零。因此复制 Z 后把最低字与该标志做 OR，
  就能把零替换为一、保持所有非零 Z 不变，省去两个 `one[]` 暂存和逐字选择。
  原地倍点仍安全；无穷远导出仍以一为虚拟逆元输入，不使用模逆的零输入捷径。
- 模逆的两个系数更新改用已有 `uECC_vli_modSub`：无符号减法借位等价于原来的 `u<v` 比较，
  在字宽模环内先加 mod 后减与先减后按借位加 mod 等价。系数保持 `[0,mod)`，
  所以结果、零输入处理、原地别名与调用方盲化不变，省去一次比较扫描。

### 初始坐标与编译器资源控制

1. **`apply_z` 的保留范围**。设计候选 B 提出：`initial_Z == NULL` 即 Z=1，
   规范仿射坐标已是其单位缩放值，故可跳过 `apply_z`。冻结实现中，
   `jacobian_from_affine()` 仅在 `initial_Z` 非空时调用 `apply_z`（`uECC.c:789-792`），
   但在 `EccPoint_mult()` 内对 **`policy == mixed_full && !initial_Z`** 重新补回一次
   `apply_z`（`uECC.c:948-951`），以**保留全存储 VLI 路径历史上的初始坐标规约**；
   其契约仍要求输入为有效点或无穷远。即：**单位 Z 跳过只作用于其余（秘密有界/公开验签）
   路径**，VLI 路径行为不变。
2. **混合加法 helper 的 `noinline`/`noclone`**。`jacobian_add_mixed()` 带
   `__attribute__((noinline, noclone))`（在 GCC 上同时可用时；否则退化为
   `__has_attribute(noinline)` → `__attribute__((noinline))` → GCC 取 `noinline` →
   MSVC 取 `__declspec(noinline)`；均不支持时保持纯函数语义，`uECC.c:829-845`）。
   目的是避免实测 GCC `-O3` 把该 scratch 密集 helper 内联进标量循环，从而消除
   caller 活栈增长与 `.constprop` 克隆。**这些只是优化提示**：在其他编译器上
   资源数字不保证与本报告一致（Clang 只有 `noinline`，无 `noclone`）。

**保持不变项**（冻结源码与测试共同约束）：私有路径仍为固定点级调度，无异常秘密标量
回退、无按标量索引的点表；`mixed_bounded`/`mixed_full`/`mixed_public` 仍由调用点固定、
绝不从标量位或位长推导；RNG 随机初始 Jacobian 坐标与签名求逆盲化保留；公钥/私钥/
点/标量校验与签名守卫（私钥范围、`r mod n` 非零、零 `s` 拒绝）保留；公开 API/ABI、
曲线集、字节格式（紧凑打包）、编译宏与默认配置不变；RFC 6979 的
`int2octets`/`bits2octets`/大端候选解码与输出不变。

**明确不构成端到端 constant-time 保证**：域运算、曲线归约、倍点内部、模逆仍具数据相关
行为，编译器产物未做恒定时间审计；验签的公开索引分支只作用于公开数据；无 RNG 时
无坐标/逆元盲化。功能测试、sanitizer 与 QEMU 数字都不证明抗时序/缓存/功耗/故障攻击。

## 候选史

| 候选 | 机制 | 结果 | 处置 |
|---|---|---|---|
| c59e8977（无属性合并） | 完整公开 Shamir + 冗余工作削减，helper 无属性 | 324 进程正确、270 配对全部改善；但 O3/lib2/all M4 text `31100→32980`（**+6.045%**），O3 私有操作 written-stack 高水位最多 **+168 B** | **被拒**（`build/opt04-final/rejected-c59e.md`） |
| noinline-only | 仅给 helper 加 `noinline` | **消除栈增长**（`EccPoint_mult` 帧 592→360，运行时栈不再增长），但未消除 `.constprop` 克隆，O3 代码仍 `+2.7%…+5.8%`（M4 text `31100→32908`，**+5.814%**） | 保留为失败数据集（`build/opt04-noinline/REPORT-noinline.md`） |
| `noinline,noclone`（加入 VLI 兼容保留前的筛选） | 再限制克隆 | P-256 筛选中克隆消失，O3 text 变化 `−0.3%…+1.2%`，栈无增长；O2 的 ticks/text/ROM 不变 | 保留此属性控制，并补回 VLI 旧约减后全量复测；最终值见上文 |

按用户强调的栈优先约束，本轮在两个都不增加基线栈的方案中采用**更紧凑的候选**（`noinline,noclone`）：在 P-256 的
四组测试中，`noinline-only` 相对最终候选另有少量栈下降，但额外 tick 收益仅约
**0.02%–0.07%**，且部分 VLI 项略慢。因此**不宣称最终候选在所有单项指标上全局最优**——
它是在“代码增长可控 + 无栈增长”这一取舍下的选择。该 P-256 子比较来自候选实验目录
（`build/opt04-noinline/` 与 `build/opt04-noclone/`），逐项复核存于
`build/opt04-release/tradeoff.json`；它比较的是补回 VLI 兼容约减前的属性筛选，
release 附件只承载最终候选数据。

## 验证结果

最终 core/test 哈希在验证前后均与本文清单一致。功能日志位于
`build/opt04-release/validation/final-functional/`，汇总为该目录的 `summary.md`。

- **宿主功能套件**：`xmake build -a` 成功；`xmake test` 10/10 测试目标通过，
  包括 Crypto++/OpenSSL 互操作和完整 edge_cases（`step1-build-test.log`）。
- **隔离 ASan/UBSan 矩阵**：`python3 scripts/test_matrix.py --sanitize --single-curves`，
  `word_size={1,4,8}` × `native={0,1}` × 全曲线/五种单曲线，36 配置全部通过。
  每配置仍注册 18 个用例；合计 528 通过、120 按既有曲线条件跳过，0 sanitizer 诊断。
  其中 all 组 6 个加 secp256r1 组 6 个均运行全部 18 用例；其他 24 个各跳过 5 个
  secp256r1 专属用例，没有放宽或删除原有测试（`step2-matrix.log`、`matrix-logs/`）。
- **四个补充 sanitizer 配置**：WORD_SIZE=4/native=0/全曲线下，分别设置
  `uECC_OPTIMIZATION_LEVEL=0`、`uECC_SQUARE_FUNC=1`、二者同时设置、
  `uECC_SUPPORT_COMPRESSED_POINT=0`，各 18/18 通过（`step3-supplementary.log`、`supplementary/`）。
- **独立参考新增覆盖**：三个新 TEST 覆盖公开 Shamir 的四种位组合、Q=±G、
  中间/最终无穷远，以及模逆的 p/n、边界/派生输入与原地别名。
  已有 VLI 边界 TEST 还新增 P-224/WORD_SIZE=8 的 G.x+p、G.x+2p，标量 2 的普通/原地回归，
  期望取自 Crypto++ 的 2G，保留历史初始约减；不扩展任意非法点的公共契约。
  对副本去掉该约减会使这个测试失败，证明覆盖非空转。测试 poison 的显式转换消除了
  WORD_SIZE=1 新增的截断告警，但各字宽的 poison 数值不变。
- **Clang 运行期复核**：Clang 编译 C 核心、G++ 编译/链接参考测试，VLI=1/native=0/全曲线，
  word 1/4/8 各 18/18 通过（`build/opt04-release/clang-runtime/`）。
  这些运行命令未开启全面 warning flags；其日志无警告，不能据此宣称源码在所有诊断级别下无警告。
- **编译诊断差分**：GCC/Clang × word 1/4/8，C99/O2/VLI=1，开启 `-Wall -Wextra` 后，
  最终 C 源与 HEAD 基线各配置的警告文本逐条一致（`build/opt04-release/compile/summary.json`）。
  仍有既有的 `curve` 未使用，以及 GCC 的 `inverse`/word1 `k` 可能未初始化诊断；
  初期严格 `-Werror` 检查因此失败，本报告**不声称 `-Werror` 通过**，也没有通过关闭单项警告来伪造干净结果。
- **基准工具协议**：`python3 scripts/test_bench_qemu.py` 的 50 项测试通过。
  runner、固件和向量均未修改，日志为 `build/opt04-final/protocol.log`。
- **审查**：独立审查覆盖公开索引/别名生命周期、私有固定调度、随机 Z、无穷远消费者、
  模逆等价和 secp160r1 的 nnw>nw；其最后发现的 VLI 历史约减兼容点已恢复并加回归。

AVR 工具链缺失；未做 AVR、MSVC、物理 MCU、LTO 或侧信道验证。WORD_SIZE=1 的主机运行
不是 AVR 验证。**本报告中的栈与 ticks 都不是硬件测量**，部署前仍须在实际 MCU/工具链上重测。

## 复现

全部使用仓库既有脚本，无需新脚本（`scripts/bench_qemu.py`、`scripts/compare_optimization.py`）。
7 组完整 flags 如下。先确认当前 `uECC.c` 的 SHA-256 与本文候选一致；这些命令的输出路径
与原测量相同，应在副本中执行或改用新的输出前缀，避免覆盖本地冻结数据。

```sh
B=05aaf97e6734f9c5638f16df1df019331373aabf
R=$B,worktree

python3 scripts/bench_qemu.py --out build/opt04-release/perf/g1-o2-lib2-all \
  --curves all --boards all --revisions $R --opt O2 --uecc-opt 2 --curve-config all --iterations 3 --repeat 3
python3 scripts/bench_qemu.py --out build/opt04-release/perf/g2-o3-lib2-all \
  --curves all --boards all --revisions $R --opt O3 --uecc-opt 2 --curve-config all --iterations 3 --repeat 3
python3 scripts/bench_qemu.py --out build/opt04-release/perf/g3-o3-lib4-all \
  --curves all --boards all --revisions $R --opt O3 --uecc-opt 4 --curve-config all --iterations 3 --repeat 3
python3 scripts/bench_qemu.py --out build/opt04-release/perf/g4-os-lib2-all \
  --curves all --boards all --revisions $R --opt Os --uecc-opt 2 --curve-config all --iterations 3 --repeat 3
python3 scripts/bench_qemu.py --out build/opt04-release/perf/g5-o2-lib2-single \
  --curves all --boards all --revisions $R --opt O2 --uecc-opt 2 --curve-config single --iterations 3 --repeat 3
python3 scripts/bench_qemu.py --out build/opt04-release/perf/g6-vli-o2-lib2-all \
  --curves secp256r1 --boards all --revisions $R --opt O2 --uecc-opt 2 --curve-config all --iterations 3 --repeat 3 \
  --extra-cflag=-DuECC_ENABLE_VLI_API=1
python3 scripts/bench_qemu.py --out build/opt04-release/perf/g7-vli-o3-lib4-all \
  --curves secp256r1 --boards all --revisions $R --opt O3 --uecc-opt 4 --curve-config all --iterations 3 --repeat 3 \
  --extra-cflag=-DuECC_ENABLE_VLI_API=1

python3 scripts/compare_optimization.py \
  build/opt04-release/perf/g1-o2-lib2-all build/opt04-release/perf/g2-o3-lib2-all \
  build/opt04-release/perf/g3-o3-lib4-all build/opt04-release/perf/g4-os-lib2-all \
  build/opt04-release/perf/g5-o2-lib2-single \
  --before $B --after worktree --out build/opt04-release/perf/compare/non-vli
python3 scripts/compare_optimization.py \
  build/opt04-release/perf/g6-vli-o2-lib2-all build/opt04-release/perf/g7-vli-o3-lib4-all \
  --before $B --after worktree --out build/opt04-release/perf/compare/vli
```

附件表由 `build/opt04-release/doc-work/assemble_appendix.py` 从上述 `tables.md` 生成。

<!-- BEGIN GENERATED APPENDIX -->

## 附录：完整资源表与逐操作表（由冻结数据生成）

以下内容直接读取 `build/opt04-release/perf/compare/{non-vli,vli}/tables.md` 拼接，
未手工转录任何数字。`ratio = 候选 / 优化前基线`，数值为 QEMU 虚拟 SysTick ticks。

### 范围 1：`uECC_ENABLE_VLI_API=0`（g1–g5；250 配对 / 50 配置）

#### Object and complete ELF resources

All values are bytes. Parentheses give absolute and percentage changes.

| Configuration / board / curve | uECC.o text | ELF ROM load | ELF static RAM | ELF file (includes debug) |
|---|---:|---:|---:|---:|
| O2/lib2/all microbit secp160r1 | 13516→13276 (-240, -1.78%) | 23792→23552 (-240, -1.01%) | 3576→3576 (+0, +0.00%) | 324028→323536 (-492, -0.15%) |
| O2/lib2/all microbit secp192r1 | 13516→13276 (-240, -1.78%) | 23708→23468 (-240, -1.01%) | 3576→3576 (+0, +0.00%) | 324040→323540 (-500, -0.15%) |
| O2/lib2/all microbit secp224r1 | 13516→13276 (-240, -1.78%) | 24424→24184 (-240, -0.98%) | 3576→3576 (+0, +0.00%) | 324056→323568 (-488, -0.15%) |
| O2/lib2/all microbit secp256r1 | 13516→13276 (-240, -1.78%) | 23988→23748 (-240, -1.00%) | 3576→3576 (+0, +0.00%) | 323984→323496 (-488, -0.15%) |
| O2/lib2/all microbit secp256k1 | 13516→13276 (-240, -1.78%) | 23704→23464 (-240, -1.01%) | 3576→3576 (+0, +0.00%) | 323988→323500 (-488, -0.15%) |
| O2/lib2/all mps2-an386 secp160r1 | 13012→12876 (-136, -1.05%) | 22716→22580 (-136, -0.60%) | 3576→3576 (+0, +0.00%) | 322832→322744 (-88, -0.03%) |
| O2/lib2/all mps2-an386 secp192r1 | 13012→12876 (-136, -1.05%) | 22652→22516 (-136, -0.60%) | 3576→3576 (+0, +0.00%) | 322832→322752 (-80, -0.02%) |
| O2/lib2/all mps2-an386 secp224r1 | 13012→12876 (-136, -1.05%) | 23396→23260 (-136, -0.58%) | 3576→3576 (+0, +0.00%) | 322860→322776 (-84, -0.03%) |
| O2/lib2/all mps2-an386 secp256r1 | 13012→12876 (-136, -1.05%) | 22916→22780 (-136, -0.59%) | 3576→3576 (+0, +0.00%) | 322792→322704 (-88, -0.03%) |
| O2/lib2/all mps2-an386 secp256k1 | 13012→12876 (-136, -1.05%) | 22516→22380 (-136, -0.60%) | 3576→3576 (+0, +0.00%) | 322792→322708 (-84, -0.03%) |
| O3/lib2/all microbit secp160r1 | 30828→31188 (+360, +1.17%) | 40908→41412 (+504, +1.23%) | 3576→3576 (+0, +0.00%) | 422928→427856 (+4928, +1.17%) |
| O3/lib2/all microbit secp192r1 | 30828→31188 (+360, +1.17%) | 40760→41264 (+504, +1.24%) | 3576→3576 (+0, +0.00%) | 422980→427912 (+4932, +1.17%) |
| O3/lib2/all microbit secp224r1 | 30828→31188 (+360, +1.17%) | 43176→43536 (+360, +0.83%) | 3576→3576 (+0, +0.00%) | 423088→428020 (+4932, +1.17%) |
| O3/lib2/all microbit secp256r1 | 30828→31188 (+360, +1.17%) | 41152→41656 (+504, +1.22%) | 3576→3576 (+0, +0.00%) | 423000→427936 (+4936, +1.17%) |
| O3/lib2/all microbit secp256k1 | 30828→31188 (+360, +1.17%) | 40976→41480 (+504, +1.23%) | 3576→3576 (+0, +0.00%) | 423068→428000 (+4932, +1.17%) |
| O3/lib2/all mps2-an386 secp160r1 | 31100→31340 (+240, +0.77%) | 39260→39640 (+380, +0.97%) | 3580→3580 (+0, +0.00%) | 428944→430684 (+1740, +0.41%) |
| O3/lib2/all mps2-an386 secp192r1 | 31100→31340 (+240, +0.77%) | 39164→39544 (+380, +0.97%) | 3580→3580 (+0, +0.00%) | 428976→430724 (+1748, +0.41%) |
| O3/lib2/all mps2-an386 secp224r1 | 31100→31340 (+240, +0.77%) | 42288→42528 (+240, +0.57%) | 3580→3580 (+0, +0.00%) | 429188→430928 (+1740, +0.41%) |
| O3/lib2/all mps2-an386 secp256r1 | 31100→31340 (+240, +0.77%) | 39492→39872 (+380, +0.96%) | 3580→3580 (+0, +0.00%) | 429020→430760 (+1740, +0.41%) |
| O3/lib2/all mps2-an386 secp256k1 | 31100→31340 (+240, +0.77%) | 38788→39168 (+380, +0.98%) | 3580→3580 (+0, +0.00%) | 429092→430828 (+1736, +0.40%) |
| O3/lib4/all microbit secp160r1 | 30828→31188 (+360, +1.17%) | 40908→41412 (+504, +1.23%) | 3576→3576 (+0, +0.00%) | 422928→427856 (+4928, +1.17%) |
| O3/lib4/all microbit secp192r1 | 30828→31188 (+360, +1.17%) | 40760→41264 (+504, +1.24%) | 3576→3576 (+0, +0.00%) | 422980→427912 (+4932, +1.17%) |
| O3/lib4/all microbit secp224r1 | 30828→31188 (+360, +1.17%) | 43176→43536 (+360, +0.83%) | 3576→3576 (+0, +0.00%) | 423088→428020 (+4932, +1.17%) |
| O3/lib4/all microbit secp256r1 | 30828→31188 (+360, +1.17%) | 41152→41656 (+504, +1.22%) | 3576→3576 (+0, +0.00%) | 423000→427936 (+4936, +1.17%) |
| O3/lib4/all microbit secp256k1 | 30828→31188 (+360, +1.17%) | 40976→41480 (+504, +1.23%) | 3576→3576 (+0, +0.00%) | 423068→428000 (+4932, +1.17%) |
| O3/lib4/all mps2-an386 secp160r1 | 27856→27968 (+112, +0.40%) | 37700→37936 (+236, +0.63%) | 3580→3580 (+0, +0.00%) | 441648→444380 (+2732, +0.62%) |
| O3/lib4/all mps2-an386 secp192r1 | 27856→27968 (+112, +0.40%) | 37604→37840 (+236, +0.63%) | 3580→3580 (+0, +0.00%) | 441672→444412 (+2740, +0.62%) |
| O3/lib4/all mps2-an386 secp224r1 | 27856→27968 (+112, +0.40%) | 40056→40160 (+104, +0.26%) | 3580→3580 (+0, +0.00%) | 441856→444596 (+2740, +0.62%) |
| O3/lib4/all mps2-an386 secp256r1 | 27856→27968 (+112, +0.40%) | 37932→38168 (+236, +0.62%) | 3580→3580 (+0, +0.00%) | 441720→444460 (+2740, +0.62%) |
| O3/lib4/all mps2-an386 secp256k1 | 27856→27968 (+112, +0.40%) | 37428→37664 (+236, +0.63%) | 3580→3580 (+0, +0.00%) | 441788→444528 (+2740, +0.62%) |
| Os/lib2/all microbit secp160r1 | 9290→9202 (-88, -0.95%) | 16552→16468 (-84, -0.51%) | 3576→3576 (+0, +0.00%) | 254724→254320 (-404, -0.16%) |
| Os/lib2/all microbit secp192r1 | 9290→9202 (-88, -0.95%) | 16492→16408 (-84, -0.51%) | 3576→3576 (+0, +0.00%) | 254672→254264 (-408, -0.16%) |
| Os/lib2/all microbit secp224r1 | 9290→9202 (-88, -0.95%) | 17012→16928 (-84, -0.49%) | 3576→3576 (+0, +0.00%) | 254760→254352 (-408, -0.16%) |
| Os/lib2/all microbit secp256r1 | 9290→9202 (-88, -0.95%) | 16776→16692 (-84, -0.50%) | 3576→3576 (+0, +0.00%) | 254688→254280 (-408, -0.16%) |
| Os/lib2/all microbit secp256k1 | 9290→9202 (-88, -0.95%) | 16488→16400 (-88, -0.53%) | 3576→3576 (+0, +0.00%) | 258336→257936 (-400, -0.15%) |
| Os/lib2/all mps2-an386 secp160r1 | 9088→9012 (-76, -0.84%) | 16256→16180 (-76, -0.47%) | 3576→3576 (+0, +0.00%) | 250948→250972 (+24, +0.01%) |
| Os/lib2/all mps2-an386 secp192r1 | 9088→9012 (-76, -0.84%) | 16212→16136 (-76, -0.47%) | 3576→3576 (+0, +0.00%) | 250896→250920 (+24, +0.01%) |
| Os/lib2/all mps2-an386 secp224r1 | 9088→9012 (-76, -0.84%) | 16720→16640 (-80, -0.48%) | 3576→3576 (+0, +0.00%) | 250984→251008 (+24, +0.01%) |
| Os/lib2/all mps2-an386 secp256r1 | 9088→9012 (-76, -0.84%) | 16496→16420 (-76, -0.46%) | 3576→3576 (+0, +0.00%) | 250912→250936 (+24, +0.01%) |
| Os/lib2/all mps2-an386 secp256k1 | 9088→9012 (-76, -0.84%) | 16132→16056 (-76, -0.47%) | 3576→3576 (+0, +0.00%) | 250968→250992 (+24, +0.01%) |
| O2/lib2/single microbit secp160r1 | 9836→9624 (-212, -2.16%) | 23668→23456 (-212, -0.90%) | 3576→3576 (+0, +0.00%) | 297832→297632 (-200, -0.07%) |
| O2/lib2/single microbit secp192r1 | 9604→9400 (-204, -2.12%) | 23440→23236 (-204, -0.87%) | 3576→3576 (+0, +0.00%) | 293768→293164 (-604, -0.21%) |
| O2/lib2/single microbit secp224r1 | 10408→10168 (-240, -2.31%) | 24236→23996 (-240, -0.99%) | 3576→3576 (+0, +0.00%) | 303528→302816 (-712, -0.23%) |
| O2/lib2/single microbit secp256r1 | 9972→9772 (-200, -2.01%) | 23800→23600 (-200, -0.84%) | 3576→3576 (+0, +0.00%) | 294444→293780 (-664, -0.23%) |
| O2/lib2/single microbit secp256k1 | 9748→9512 (-236, -2.42%) | 23576→23340 (-236, -1.00%) | 3576→3576 (+0, +0.00%) | 294464→293316 (-1148, -0.39%) |
| O2/lib2/single mps2-an386 secp160r1 | 9536→9440 (-96, -1.01%) | 22580→22484 (-96, -0.43%) | 3576→3576 (+0, +0.00%) | 297236→297268 (+32, +0.01%) |
| O2/lib2/single mps2-an386 secp192r1 | 9356→9244 (-112, -1.20%) | 22400→22288 (-112, -0.50%) | 3576→3576 (+0, +0.00%) | 293056→292668 (-388, -0.13%) |
| O2/lib2/single mps2-an386 secp224r1 | 10184→10036 (-148, -1.45%) | 23220→23072 (-148, -0.64%) | 3576→3576 (+0, +0.00%) | 303236→302904 (-332, -0.11%) |
| O2/lib2/single mps2-an386 secp256r1 | 9704→9588 (-116, -1.20%) | 22740→22624 (-116, -0.51%) | 3576→3576 (+0, +0.00%) | 293760→293308 (-452, -0.15%) |
| O2/lib2/single mps2-an386 secp256k1 | 9348→9192 (-156, -1.67%) | 22384→22228 (-156, -0.70%) | 3576→3576 (+0, +0.00%) | 294152→292996 (-1156, -0.39%) |

#### Per-operation virtual ticks and written stack high-water

Each median uses 3 independent QEMU processes × 3 iterations. Ratio = candidate / pre-optimization.

| Configuration / board / curve | Operation | Median ticks before→after | Ratio | Stack bytes before→after (delta, %) |
|---|---|---:|---:|---:|
| O2/lib2/all microbit secp160r1 | compute_public | 79998→78763 | 0.984562 | 968→920 (-48, -4.96%) |
| O2/lib2/all microbit secp160r1 | shared_secret | 80065→78831 | 0.984588 | 960→912 (-48, -5.00%) |
| O2/lib2/all microbit secp160r1 | sign | 86399→85133 | 0.985347 | 1136→1088 (-48, -4.23%) |
| O2/lib2/all microbit secp160r1 | verify | 83719→71779 | 0.857380 | 1472→968 (-504, -34.24%) |
| O2/lib2/all microbit secp160r1 | make_key | 79958→78730 | 0.984642 | 992→944 (-48, -4.84%) |
| O2/lib2/all microbit secp192r1 | compute_public | 111877→110207 | 0.985073 | 920→872 (-48, -5.22%) |
| O2/lib2/all microbit secp192r1 | shared_secret | 112049→110381 | 0.985114 | 912→864 (-48, -5.26%) |
| O2/lib2/all microbit secp192r1 | sign | 117807→116107 | 0.985570 | 1088→1040 (-48, -4.41%) |
| O2/lib2/all microbit secp192r1 | verify | 113528→98154 | 0.864580 | 1424→920 (-504, -35.39%) |
| O2/lib2/all microbit secp192r1 | make_key | 111915→110249 | 0.985114 | 944→896 (-48, -5.08%) |
| O2/lib2/all microbit secp224r1 | compute_public | 169595→167434 | 0.987258 | 936→888 (-48, -5.13%) |
| O2/lib2/all microbit secp224r1 | shared_secret | 169757→167596 | 0.987270 | 928→880 (-48, -5.17%) |
| O2/lib2/all microbit secp224r1 | sign | 177382→175184 | 0.987609 | 1104→1056 (-48, -4.35%) |
| O2/lib2/all microbit secp224r1 | verify | 178231→151663 | 0.850935 | 1440→936 (-504, -35.00%) |
| O2/lib2/all microbit secp224r1 | make_key | 169620→167465 | 0.987295 | 960→912 (-48, -5.00%) |
| O2/lib2/all microbit secp256r1 | compute_public | 272439→269722 | 0.990027 | 928→880 (-48, -5.17%) |
| O2/lib2/all microbit secp256r1 | shared_secret | 272563→269847 | 0.990035 | 920→872 (-48, -5.22%) |
| O2/lib2/all microbit secp256r1 | sign | 282335→279567 | 0.990196 | 1096→1048 (-48, -4.38%) |
| O2/lib2/all microbit secp256r1 | verify | 276687→231102 | 0.835247 | 1432→928 (-504, -35.20%) |
| O2/lib2/all microbit secp256r1 | make_key | 272483→269782 | 0.990087 | 952→904 (-48, -5.04%) |
| O2/lib2/all microbit secp256k1 | compute_public | 289429→286705 | 0.990588 | 1064→1016 (-48, -4.51%) |
| O2/lib2/all microbit secp256k1 | shared_secret | 289575→286849 | 0.990586 | 1056→1008 (-48, -4.55%) |
| O2/lib2/all microbit secp256k1 | sign | 299215→296473 | 0.990836 | 1232→1184 (-48, -3.90%) |
| O2/lib2/all microbit secp256k1 | verify | 301357→252606 | 0.838228 | 1552→1064 (-488, -31.44%) |
| O2/lib2/all microbit secp256k1 | make_key | 289322→286606 | 0.990613 | 1088→1040 (-48, -4.41%) |
| O2/lib2/all mps2-an386 secp160r1 | compute_public | 66503→65234 | 0.980918 | 940→892 (-48, -5.11%) |
| O2/lib2/all mps2-an386 secp160r1 | shared_secret | 66543→65276 | 0.980960 | 932→884 (-48, -5.15%) |
| O2/lib2/all mps2-an386 secp160r1 | sign | 75160→73873 | 0.982877 | 1116→1068 (-48, -4.30%) |
| O2/lib2/all mps2-an386 secp160r1 | verify | 71284→61451 | 0.862059 | 1444→948 (-496, -34.35%) |
| O2/lib2/all mps2-an386 secp160r1 | make_key | 66445→65187 | 0.981067 | 956→908 (-48, -5.02%) |
| O2/lib2/all mps2-an386 secp192r1 | compute_public | 84442→82666 | 0.978968 | 908→860 (-48, -5.29%) |
| O2/lib2/all mps2-an386 secp192r1 | shared_secret | 84614→82840 | 0.979034 | 900→852 (-48, -5.33%) |
| O2/lib2/all mps2-an386 secp192r1 | sign | 92391→90597 | 0.980583 | 1084→1036 (-48, -4.43%) |
| O2/lib2/all mps2-an386 secp192r1 | verify | 87498→75864 | 0.867037 | 1412→916 (-496, -35.13%) |
| O2/lib2/all mps2-an386 secp192r1 | make_key | 84494→82724 | 0.979052 | 924→876 (-48, -5.19%) |
| O2/lib2/all mps2-an386 secp224r1 | compute_public | 124302→121947 | 0.981054 | 916→868 (-48, -5.24%) |
| O2/lib2/all mps2-an386 secp224r1 | shared_secret | 124460→122106 | 0.981086 | 908→860 (-48, -5.29%) |
| O2/lib2/all mps2-an386 secp224r1 | sign | 134844→132465 | 0.982357 | 1092→1044 (-48, -4.40%) |
| O2/lib2/all mps2-an386 secp224r1 | verify | 133122→113494 | 0.852556 | 1420→924 (-496, -34.93%) |
| O2/lib2/all mps2-an386 secp224r1 | make_key | 124350→122004 | 0.981134 | 932→884 (-48, -5.15%) |
| O2/lib2/all mps2-an386 secp256r1 | compute_public | 218782→215765 | 0.986210 | 916→868 (-48, -5.24%) |
| O2/lib2/all mps2-an386 secp256r1 | shared_secret | 218811→215796 | 0.986221 | 908→860 (-48, -5.29%) |
| O2/lib2/all mps2-an386 secp256r1 | sign | 232281→229229 | 0.986861 | 1092→1044 (-48, -4.40%) |
| O2/lib2/all mps2-an386 secp256r1 | verify | 225024→188347 | 0.837008 | 1420→924 (-496, -34.93%) |
| O2/lib2/all mps2-an386 secp256r1 | make_key | 218846→215850 | 0.986310 | 932→884 (-48, -5.15%) |
| O2/lib2/all mps2-an386 secp256k1 | compute_public | 175816→172786 | 0.982766 | 956→908 (-48, -5.02%) |
| O2/lib2/all mps2-an386 secp256k1 | shared_secret | 175895→172860 | 0.982745 | 948→900 (-48, -5.06%) |
| O2/lib2/all mps2-an386 secp256k1 | sign | 189119→186088 | 0.983973 | 1132→1084 (-48, -4.24%) |
| O2/lib2/all mps2-an386 secp256k1 | verify | 186818→156670 | 0.838624 | 1444→964 (-480, -33.24%) |
| O2/lib2/all mps2-an386 secp256k1 | make_key | 175659→172638 | 0.982802 | 972→924 (-48, -4.94%) |
| O3/lib2/all microbit secp160r1 | compute_public | 76496→75109 | 0.981868 | 1040→1016 (-24, -2.31%) |
| O3/lib2/all microbit secp160r1 | shared_secret | 76555→75168 | 0.981882 | 1048→1024 (-24, -2.29%) |
| O3/lib2/all microbit secp160r1 | sign | 82827→81403 | 0.982808 | 1248→1224 (-24, -1.92%) |
| O3/lib2/all microbit secp160r1 | verify | 80144→68578 | 0.855685 | 1544→1056 (-488, -31.61%) |
| O3/lib2/all microbit secp160r1 | make_key | 76455→75073 | 0.981924 | 1040→1016 (-24, -2.31%) |
| O3/lib2/all microbit secp192r1 | compute_public | 109969→108169 | 0.983632 | 976→952 (-24, -2.46%) |
| O3/lib2/all microbit secp192r1 | shared_secret | 110124→108333 | 0.983737 | 984→960 (-24, -2.44%) |
| O3/lib2/all microbit secp192r1 | sign | 115827→113991 | 0.984149 | 1184→1160 (-24, -2.03%) |
| O3/lib2/all microbit secp192r1 | verify | 111443→96255 | 0.863715 | 1480→992 (-488, -32.97%) |
| O3/lib2/all microbit secp192r1 | make_key | 110002→108207 | 0.983682 | 976→952 (-24, -2.46%) |
| O3/lib2/all microbit secp224r1 | compute_public | 167686→165298 | 0.985759 | 984→960 (-24, -2.44%) |
| O3/lib2/all microbit secp224r1 | shared_secret | 167837→165456 | 0.985814 | 992→968 (-24, -2.42%) |
| O3/lib2/all microbit secp224r1 | sign | 175386→172955 | 0.986139 | 1192→1168 (-24, -2.01%) |
| O3/lib2/all microbit secp224r1 | verify | 176093→149670 | 0.849949 | 1488→1000 (-488, -32.80%) |
| O3/lib2/all microbit secp224r1 | make_key | 167702→165319 | 0.985790 | 984→960 (-24, -2.44%) |
| O3/lib2/all microbit secp256r1 | compute_public | 270285→267424 | 0.989415 | 976→952 (-24, -2.46%) |
| O3/lib2/all microbit secp256r1 | shared_secret | 270380→267529 | 0.989456 | 984→960 (-24, -2.44%) |
| O3/lib2/all microbit secp256r1 | sign | 280087→277170 | 0.989585 | 1184→1160 (-24, -2.03%) |
| O3/lib2/all microbit secp256r1 | verify | 274164→228919 | 0.834971 | 1480→992 (-488, -32.97%) |
| O3/lib2/all microbit secp256r1 | make_key | 270326→267480 | 0.989472 | 976→952 (-24, -2.46%) |
| O3/lib2/all microbit secp256k1 | compute_public | 253001→250132 | 0.988660 | 1032→1008 (-24, -2.33%) |
| O3/lib2/all microbit secp256k1 | shared_secret | 253111→250247 | 0.988685 | 1040→1016 (-24, -2.31%) |
| O3/lib2/all microbit secp256k1 | sign | 262697→259802 | 0.988980 | 1240→1216 (-24, -1.94%) |
| O3/lib2/all microbit secp256k1 | verify | 263755→220852 | 0.837338 | 1512→1048 (-464, -30.69%) |
| O3/lib2/all microbit secp256k1 | make_key | 252897→250035 | 0.988683 | 1032→1008 (-24, -2.33%) |
| O3/lib2/all mps2-an386 secp160r1 | compute_public | 59482→58165 | 0.977859 | 988→940 (-48, -4.86%) |
| O3/lib2/all mps2-an386 secp160r1 | shared_secret | 59510→58194 | 0.977886 | 996→948 (-48, -4.82%) |
| O3/lib2/all mps2-an386 secp160r1 | sign | 68016→66666 | 0.980152 | 1172→1124 (-48, -4.10%) |
| O3/lib2/all mps2-an386 secp160r1 | verify | 64063→55057 | 0.859420 | 1492→980 (-512, -34.32%) |
| O3/lib2/all mps2-an386 secp160r1 | make_key | 59422→58113 | 0.977971 | 972→924 (-48, -4.94%) |
| O3/lib2/all mps2-an386 secp192r1 | compute_public | 81278→79548 | 0.978715 | 948→900 (-48, -5.06%) |
| O3/lib2/all mps2-an386 secp192r1 | shared_secret | 81435→79708 | 0.978793 | 956→908 (-48, -5.02%) |
| O3/lib2/all mps2-an386 secp192r1 | sign | 89091→87328 | 0.980211 | 1132→1084 (-48, -4.24%) |
| O3/lib2/all mps2-an386 secp192r1 | verify | 84125→72780 | 0.865141 | 1452→940 (-512, -35.26%) |
| O3/lib2/all mps2-an386 secp192r1 | make_key | 81323→79601 | 0.978825 | 932→884 (-48, -5.15%) |
| O3/lib2/all mps2-an386 secp224r1 | compute_public | 121374→119001 | 0.980449 | 956→908 (-48, -5.02%) |
| O3/lib2/all mps2-an386 secp224r1 | shared_secret | 121527→119155 | 0.980482 | 964→916 (-48, -4.98%) |
| O3/lib2/all mps2-an386 secp224r1 | sign | 131743→129330 | 0.981684 | 1140→1092 (-48, -4.21%) |
| O3/lib2/all mps2-an386 secp224r1 | verify | 129783→110425 | 0.850843 | 1460→948 (-512, -35.07%) |
| O3/lib2/all mps2-an386 secp224r1 | make_key | 121416→119052 | 0.980530 | 940→892 (-48, -5.11%) |
| O3/lib2/all mps2-an386 secp256r1 | compute_public | 213371→210474 | 0.986423 | 956→908 (-48, -5.02%) |
| O3/lib2/all mps2-an386 secp256r1 | shared_secret | 213384→210488 | 0.986428 | 964→916 (-48, -4.98%) |
| O3/lib2/all mps2-an386 secp256r1 | sign | 226610→223660 | 0.986982 | 1140→1092 (-48, -4.21%) |
| O3/lib2/all mps2-an386 secp256r1 | verify | 219172→183285 | 0.836261 | 1460→948 (-512, -35.07%) |
| O3/lib2/all mps2-an386 secp256r1 | make_key | 213427→210551 | 0.986525 | 940→892 (-48, -5.11%) |
| O3/lib2/all mps2-an386 secp256k1 | compute_public | 158717→155805 | 0.981653 | 996→948 (-48, -4.82%) |
| O3/lib2/all mps2-an386 secp256k1 | shared_secret | 158782→155868 | 0.981648 | 1004→956 (-48, -4.78%) |
| O3/lib2/all mps2-an386 secp256k1 | sign | 171810→168879 | 0.982940 | 1180→1132 (-48, -4.07%) |
| O3/lib2/all mps2-an386 secp256k1 | verify | 168909→141390 | 0.837078 | 1484→988 (-496, -33.42%) |
| O3/lib2/all mps2-an386 secp256k1 | make_key | 158562→155661 | 0.981704 | 980→932 (-48, -4.90%) |
| O3/lib4/all microbit secp160r1 | compute_public | 76496→75109 | 0.981868 | 1040→1016 (-24, -2.31%) |
| O3/lib4/all microbit secp160r1 | shared_secret | 76555→75168 | 0.981882 | 1048→1024 (-24, -2.29%) |
| O3/lib4/all microbit secp160r1 | sign | 82827→81403 | 0.982808 | 1248→1224 (-24, -1.92%) |
| O3/lib4/all microbit secp160r1 | verify | 80144→68578 | 0.855685 | 1544→1056 (-488, -31.61%) |
| O3/lib4/all microbit secp160r1 | make_key | 76455→75073 | 0.981924 | 1040→1016 (-24, -2.31%) |
| O3/lib4/all microbit secp192r1 | compute_public | 109969→108169 | 0.983632 | 976→952 (-24, -2.46%) |
| O3/lib4/all microbit secp192r1 | shared_secret | 110124→108333 | 0.983737 | 984→960 (-24, -2.44%) |
| O3/lib4/all microbit secp192r1 | sign | 115827→113991 | 0.984149 | 1184→1160 (-24, -2.03%) |
| O3/lib4/all microbit secp192r1 | verify | 111443→96255 | 0.863715 | 1480→992 (-488, -32.97%) |
| O3/lib4/all microbit secp192r1 | make_key | 110002→108207 | 0.983682 | 976→952 (-24, -2.46%) |
| O3/lib4/all microbit secp224r1 | compute_public | 167686→165298 | 0.985759 | 984→960 (-24, -2.44%) |
| O3/lib4/all microbit secp224r1 | shared_secret | 167837→165456 | 0.985814 | 992→968 (-24, -2.42%) |
| O3/lib4/all microbit secp224r1 | sign | 175386→172955 | 0.986139 | 1192→1168 (-24, -2.01%) |
| O3/lib4/all microbit secp224r1 | verify | 176093→149670 | 0.849949 | 1488→1000 (-488, -32.80%) |
| O3/lib4/all microbit secp224r1 | make_key | 167702→165319 | 0.985790 | 984→960 (-24, -2.44%) |
| O3/lib4/all microbit secp256r1 | compute_public | 270285→267424 | 0.989415 | 976→952 (-24, -2.46%) |
| O3/lib4/all microbit secp256r1 | shared_secret | 270380→267529 | 0.989456 | 984→960 (-24, -2.44%) |
| O3/lib4/all microbit secp256r1 | sign | 280087→277170 | 0.989585 | 1184→1160 (-24, -2.03%) |
| O3/lib4/all microbit secp256r1 | verify | 274164→228919 | 0.834971 | 1480→992 (-488, -32.97%) |
| O3/lib4/all microbit secp256r1 | make_key | 270326→267480 | 0.989472 | 976→952 (-24, -2.46%) |
| O3/lib4/all microbit secp256k1 | compute_public | 253001→250132 | 0.988660 | 1032→1008 (-24, -2.33%) |
| O3/lib4/all microbit secp256k1 | shared_secret | 253111→250247 | 0.988685 | 1040→1016 (-24, -2.31%) |
| O3/lib4/all microbit secp256k1 | sign | 262697→259802 | 0.988980 | 1240→1216 (-24, -1.94%) |
| O3/lib4/all microbit secp256k1 | verify | 263755→220852 | 0.837338 | 1512→1048 (-464, -30.69%) |
| O3/lib4/all microbit secp256k1 | make_key | 252897→250035 | 0.988683 | 1032→1008 (-24, -2.33%) |
| O3/lib4/all mps2-an386 secp160r1 | compute_public | 34229→32940 | 0.962342 | 964→924 (-40, -4.15%) |
| O3/lib4/all mps2-an386 secp160r1 | shared_secret | 34236→32948 | 0.962379 | 972→932 (-40, -4.12%) |
| O3/lib4/all mps2-an386 secp160r1 | sign | 42717→41396 | 0.969076 | 1148→1108 (-40, -3.48%) |
| O3/lib4/all mps2-an386 secp160r1 | verify | 38758→33311 | 0.859461 | 1452→972 (-480, -33.06%) |
| O3/lib4/all mps2-an386 secp160r1 | make_key | 34168→32888 | 0.962538 | 948→908 (-40, -4.22%) |
| O3/lib4/all mps2-an386 secp192r1 | compute_public | 40588→38887 | 0.958091 | 924→884 (-40, -4.33%) |
| O3/lib4/all mps2-an386 secp192r1 | shared_secret | 40713→39014 | 0.958269 | 932→892 (-40, -4.29%) |
| O3/lib4/all mps2-an386 secp192r1 | sign | 48355→46621 | 0.964140 | 1108→1068 (-40, -3.61%) |
| O3/lib4/all mps2-an386 secp192r1 | verify | 44108→38002 | 0.861567 | 1412→932 (-480, -33.99%) |
| O3/lib4/all mps2-an386 secp192r1 | make_key | 40632→38938 | 0.958309 | 908→868 (-40, -4.41%) |
| O3/lib4/all mps2-an386 secp224r1 | compute_public | 57589→55255 | 0.959471 | 932→892 (-40, -4.29%) |
| O3/lib4/all mps2-an386 secp224r1 | shared_secret | 57696→55363 | 0.959564 | 940→900 (-40, -4.26%) |
| O3/lib4/all mps2-an386 secp224r1 | sign | 67903→65529 | 0.965038 | 1116→1076 (-40, -3.58%) |
| O3/lib4/all mps2-an386 secp224r1 | verify | 64438→54593 | 0.847217 | 1420→940 (-480, -33.80%) |
| O3/lib4/all mps2-an386 secp224r1 | make_key | 57635→55310 | 0.959660 | 916→876 (-40, -4.37%) |
| O3/lib4/all mps2-an386 secp256r1 | compute_public | 119192→116334 | 0.976022 | 932→892 (-40, -4.29%) |
| O3/lib4/all mps2-an386 secp256r1 | shared_secret | 119149→116292 | 0.976022 | 940→900 (-40, -4.26%) |
| O3/lib4/all mps2-an386 secp256r1 | sign | 132351→129439 | 0.977998 | 1116→1076 (-40, -3.58%) |
| O3/lib4/all mps2-an386 secp256r1 | verify | 125519→104900 | 0.835730 | 1420→940 (-480, -33.80%) |
| O3/lib4/all mps2-an386 secp256r1 | make_key | 119245→116407 | 0.976200 | 916→876 (-40, -4.37%) |
| O3/lib4/all mps2-an386 secp256k1 | compute_public | 69593→66720 | 0.958717 | 972→932 (-40, -4.12%) |
| O3/lib4/all mps2-an386 secp256k1 | shared_secret | 69600→66725 | 0.958693 | 980→940 (-40, -4.08%) |
| O3/lib4/all mps2-an386 secp256k1 | sign | 82609→79717 | 0.964992 | 1156→1116 (-40, -3.46%) |
| O3/lib4/all mps2-an386 secp256k1 | verify | 77782→64777 | 0.832802 | 1444→980 (-464, -32.13%) |
| O3/lib4/all mps2-an386 secp256k1 | make_key | 69438→66575 | 0.958769 | 956→916 (-40, -4.18%) |
| Os/lib2/all microbit secp160r1 | compute_public | 90584→88781 | 0.980096 | 1040→936 (-104, -10.00%) |
| Os/lib2/all microbit secp160r1 | shared_secret | 90661→88860 | 0.980135 | 1032→928 (-104, -10.08%) |
| Os/lib2/all microbit secp160r1 | sign | 97688→95858 | 0.981267 | 1128→1024 (-104, -9.22%) |
| Os/lib2/all microbit secp160r1 | verify | 94651→80813 | 0.853800 | 1464→976 (-488, -33.33%) |
| Os/lib2/all microbit secp160r1 | make_key | 90546→88750 | 0.980165 | 1048→944 (-104, -9.92%) |
| Os/lib2/all microbit secp192r1 | compute_public | 118312→115898 | 0.979596 | 1008→904 (-104, -10.32%) |
| Os/lib2/all microbit secp192r1 | shared_secret | 118496→116084 | 0.979645 | 1000→896 (-104, -10.40%) |
| Os/lib2/all microbit secp192r1 | sign | 124906→122463 | 0.980441 | 1096→992 (-104, -9.49%) |
| Os/lib2/all microbit secp192r1 | verify | 120168→103444 | 0.860828 | 1432→944 (-488, -34.08%) |
| Os/lib2/all microbit secp192r1 | make_key | 118349→115940 | 0.979645 | 1016→912 (-104, -10.24%) |
| Os/lib2/all microbit secp224r1 | compute_public | 174973→171865 | 0.982237 | 1016→912 (-104, -10.24%) |
| Os/lib2/all microbit secp224r1 | shared_secret | 175139→172031 | 0.982254 | 1008→904 (-104, -10.32%) |
| Os/lib2/all microbit secp224r1 | sign | 183653→180512 | 0.982897 | 1104→1000 (-104, -9.42%) |
| Os/lib2/all microbit secp224r1 | verify | 184153→156102 | 0.847676 | 1440→952 (-488, -33.89%) |
| Os/lib2/all microbit secp224r1 | make_key | 174988→171885 | 0.982267 | 1024→920 (-104, -10.16%) |
| Os/lib2/all microbit secp256r1 | compute_public | 278641→274752 | 0.986043 | 1008→904 (-104, -10.32%) |
| Os/lib2/all microbit secp256r1 | shared_secret | 278790→274902 | 0.986054 | 1000→896 (-104, -10.40%) |
| Os/lib2/all microbit secp256r1 | sign | 289690→285753 | 0.986410 | 1096→992 (-104, -9.49%) |
| Os/lib2/all microbit secp256r1 | verify | 283408→236049 | 0.832895 | 1432→944 (-488, -34.08%) |
| Os/lib2/all microbit secp256r1 | make_key | 278686→274809 | 0.986088 | 1016→912 (-104, -10.24%) |
| Os/lib2/all microbit secp256k1 | compute_public | 310680→306784 | 0.987460 | 1068→964 (-104, -9.74%) |
| Os/lib2/all microbit secp256k1 | shared_secret | 310834→306935 | 0.987456 | 1060→956 (-104, -9.81%) |
| Os/lib2/all microbit secp256k1 | sign | 321641→317727 | 0.987831 | 1156→1052 (-104, -9.00%) |
| Os/lib2/all microbit secp256k1 | verify | 323610→270594 | 0.836173 | 1484→1004 (-480, -32.35%) |
| Os/lib2/all microbit secp256k1 | make_key | 310565→306676 | 0.987478 | 1076→972 (-104, -9.67%) |
| Os/lib2/all mps2-an386 secp160r1 | compute_public | 83050→80531 | 0.969669 | 1000→896 (-104, -10.40%) |
| Os/lib2/all mps2-an386 secp160r1 | shared_secret | 83111→80595 | 0.969727 | 984→880 (-104, -10.57%) |
| Os/lib2/all mps2-an386 secp160r1 | sign | 92563→90005 | 0.972365 | 1096→992 (-104, -9.49%) |
| Os/lib2/all mps2-an386 secp160r1 | verify | 88317→74899 | 0.848070 | 1424→952 (-472, -33.15%) |
| Os/lib2/all mps2-an386 secp160r1 | make_key | 83002→80493 | 0.969772 | 1008→904 (-104, -10.32%) |
| Os/lib2/all mps2-an386 secp192r1 | compute_public | 95129→91736 | 0.964333 | 976→872 (-104, -10.66%) |
| Os/lib2/all mps2-an386 secp192r1 | shared_secret | 95315→91928 | 0.964465 | 960→856 (-104, -10.83%) |
| Os/lib2/all mps2-an386 secp192r1 | sign | 103875→100440 | 0.966931 | 1072→968 (-104, -9.70%) |
| Os/lib2/all mps2-an386 secp192r1 | verify | 98468→83823 | 0.851271 | 1400→928 (-472, -33.71%) |
| Os/lib2/all mps2-an386 secp192r1 | make_key | 95180→91794 | 0.964425 | 984→880 (-104, -10.57%) |
| Os/lib2/all mps2-an386 secp224r1 | compute_public | 133936→129552 | 0.967268 | 984→880 (-104, -10.57%) |
| Os/lib2/all mps2-an386 secp224r1 | shared_secret | 134100→129716 | 0.967308 | 968→864 (-104, -10.74%) |
| Os/lib2/all mps2-an386 secp224r1 | sign | 145512→141076 | 0.969515 | 1080→976 (-104, -9.63%) |
| Os/lib2/all mps2-an386 secp224r1 | verify | 143549→120389 | 0.838661 | 1408→936 (-472, -33.52%) |
| Os/lib2/all mps2-an386 secp224r1 | make_key | 133982→129605 | 0.967331 | 992→888 (-104, -10.48%) |
| Os/lib2/all mps2-an386 secp256r1 | compute_public | 228618→223112 | 0.975916 | 984→880 (-104, -10.57%) |
| Os/lib2/all mps2-an386 secp256r1 | shared_secret | 228701→223197 | 0.975934 | 968→864 (-104, -10.74%) |
| Os/lib2/all mps2-an386 secp256r1 | sign | 243400→237827 | 0.977104 | 1080→976 (-104, -9.63%) |
| Os/lib2/all mps2-an386 secp256r1 | verify | 235552→194821 | 0.827083 | 1408→936 (-472, -33.52%) |
| Os/lib2/all mps2-an386 secp256r1 | make_key | 228684→223198 | 0.976011 | 992→888 (-104, -10.48%) |
| Os/lib2/all mps2-an386 secp256k1 | compute_public | 195712→190195 | 0.971811 | 1032→928 (-104, -10.08%) |
| Os/lib2/all mps2-an386 secp256k1 | shared_secret | 195796→190276 | 0.971807 | 1016→912 (-104, -10.24%) |
| Os/lib2/all mps2-an386 secp256k1 | sign | 210321→204772 | 0.973617 | 1128→1024 (-104, -9.22%) |
| Os/lib2/all mps2-an386 secp256k1 | verify | 207836→171896 | 0.827075 | 1456→984 (-472, -32.42%) |
| Os/lib2/all mps2-an386 secp256k1 | make_key | 195554→190047 | 0.971839 | 1040→936 (-104, -10.00%) |
| O2/lib2/single microbit secp160r1 | compute_public | 79902→78748 | 0.985557 | 800→760 (-40, -5.00%) |
| O2/lib2/single microbit secp160r1 | shared_secret | 79967→78814 | 0.985582 | 792→752 (-40, -5.05%) |
| O2/lib2/single microbit secp160r1 | sign | 86302→85108 | 0.986165 | 944→904 (-40, -4.24%) |
| O2/lib2/single microbit secp160r1 | verify | 83618→71748 | 0.858045 | 1184→792 (-392, -33.11%) |
| O2/lib2/single microbit secp160r1 | make_key | 79861→78713 | 0.985625 | 824→784 (-40, -4.85%) |
| O2/lib2/single microbit secp192r1 | compute_public | 109364→107789 | 0.985599 | 748→708 (-40, -5.35%) |
| O2/lib2/single microbit secp192r1 | shared_secret | 109529→107954 | 0.985620 | 740→700 (-40, -5.41%) |
| O2/lib2/single microbit secp192r1 | sign | 115258→113638 | 0.985945 | 892→852 (-40, -4.48%) |
| O2/lib2/single microbit secp192r1 | verify | 111008→95947 | 0.864325 | 1132→740 (-392, -34.63%) |
| O2/lib2/single microbit secp192r1 | make_key | 109397→107826 | 0.985639 | 772→732 (-40, -5.18%) |
| O2/lib2/single microbit secp224r1 | compute_public | 166412→164313 | 0.987387 | 868→820 (-48, -5.53%) |
| O2/lib2/single microbit secp224r1 | shared_secret | 166562→164463 | 0.987398 | 852→804 (-48, -5.63%) |
| O2/lib2/single microbit secp224r1 | sign | 174145→172008 | 0.987729 | 1028→980 (-48, -4.67%) |
| O2/lib2/single microbit secp224r1 | verify | 174911→148786 | 0.850638 | 1300→852 (-448, -34.46%) |
| O2/lib2/single microbit secp224r1 | make_key | 166425→164332 | 0.987424 | 892→844 (-48, -5.38%) |
| O2/lib2/single microbit secp256r1 | compute_public | 264731→261999 | 0.989680 | 924→876 (-48, -5.19%) |
| O2/lib2/single microbit secp256r1 | shared_secret | 264869→262138 | 0.989689 | 916→868 (-48, -5.24%) |
| O2/lib2/single microbit secp256r1 | sign | 274582→271781 | 0.989799 | 1092→1044 (-48, -4.40%) |
| O2/lib2/single microbit secp256r1 | verify | 268959→224480 | 0.834625 | 1428→924 (-504, -35.29%) |
| O2/lib2/single microbit secp256r1 | make_key | 264774→262054 | 0.989727 | 948→900 (-48, -5.06%) |
| O2/lib2/single microbit secp256k1 | compute_public | 286125→283385 | 0.990424 | 1060→1012 (-48, -4.53%) |
| O2/lib2/single microbit secp256k1 | shared_secret | 286263→283523 | 0.990428 | 1052→1004 (-48, -4.56%) |
| O2/lib2/single microbit secp256k1 | sign | 295875→293099 | 0.990618 | 1228→1180 (-48, -3.91%) |
| O2/lib2/single microbit secp256k1 | verify | 297923→249582 | 0.837740 | 1548→1060 (-488, -31.52%) |
| O2/lib2/single microbit secp256k1 | make_key | 286031→283299 | 0.990449 | 1084→1036 (-48, -4.43%) |
| O2/lib2/single mps2-an386 secp160r1 | compute_public | 66492→65217 | 0.980825 | 772→732 (-40, -5.18%) |
| O2/lib2/single mps2-an386 secp160r1 | shared_secret | 66532→65259 | 0.980866 | 764→724 (-40, -5.24%) |
| O2/lib2/single mps2-an386 secp160r1 | sign | 75152→73838 | 0.982515 | 924→884 (-40, -4.33%) |
| O2/lib2/single mps2-an386 secp160r1 | verify | 71269→61392 | 0.861412 | 1164→772 (-392, -33.68%) |
| O2/lib2/single mps2-an386 secp160r1 | make_key | 66434→65169 | 0.980959 | 788→748 (-40, -5.08%) |
| O2/lib2/single mps2-an386 secp192r1 | compute_public | 80966→79169 | 0.977805 | 736→696 (-40, -5.43%) |
| O2/lib2/single mps2-an386 secp192r1 | shared_secret | 81125→79331 | 0.977886 | 728→688 (-40, -5.49%) |
| O2/lib2/single mps2-an386 secp192r1 | sign | 88837→86999 | 0.979310 | 888→848 (-40, -4.50%) |
| O2/lib2/single mps2-an386 secp192r1 | verify | 83977→72594 | 0.864451 | 1128→736 (-392, -34.75%) |
| O2/lib2/single mps2-an386 secp192r1 | make_key | 81011→79221 | 0.977904 | 752→712 (-40, -5.32%) |
| O2/lib2/single mps2-an386 secp224r1 | compute_public | 119659→117295 | 0.980244 | 848→800 (-48, -5.66%) |
| O2/lib2/single mps2-an386 secp224r1 | shared_secret | 119800→117438 | 0.980284 | 832→784 (-48, -5.77%) |
| O2/lib2/single mps2-an386 secp224r1 | sign | 130092→127703 | 0.981636 | 1016→968 (-48, -4.72%) |
| O2/lib2/single mps2-an386 secp224r1 | verify | 128245→109134 | 0.850981 | 1296→840 (-456, -35.19%) |
| O2/lib2/single mps2-an386 secp224r1 | make_key | 119689→117333 | 0.980316 | 864→816 (-48, -5.56%) |
| O2/lib2/single mps2-an386 secp256r1 | compute_public | 207571→204511 | 0.985258 | 912→864 (-48, -5.26%) |
| O2/lib2/single mps2-an386 secp256r1 | shared_secret | 207617→204558 | 0.985266 | 904→856 (-48, -5.31%) |
| O2/lib2/single mps2-an386 secp256r1 | sign | 220977→217846 | 0.985831 | 1088→1040 (-48, -4.41%) |
| O2/lib2/single mps2-an386 secp256r1 | verify | 213744→178603 | 0.835593 | 1416→920 (-496, -35.03%) |
| O2/lib2/single mps2-an386 secp256r1 | make_key | 207629→204588 | 0.985354 | 928→880 (-48, -5.17%) |
| O2/lib2/single mps2-an386 secp256k1 | compute_public | 171029→167958 | 0.982044 | 952→904 (-48, -5.04%) |
| O2/lib2/single mps2-an386 secp256k1 | shared_secret | 171099→168026 | 0.982040 | 944→896 (-48, -5.08%) |
| O2/lib2/single mps2-an386 secp256k1 | sign | 184241→181145 | 0.983196 | 1128→1080 (-48, -4.26%) |
| O2/lib2/single mps2-an386 secp256k1 | verify | 181812→152189 | 0.837068 | 1440→960 (-480, -33.33%) |
| O2/lib2/single mps2-an386 secp256k1 | make_key | 170891→167829 | 0.982082 | 968→920 (-48, -4.96%) |

### 范围 2：`uECC_ENABLE_VLI_API=1`（g6–g7；20 配对 / 4 配置）

#### Object and complete ELF resources

All values are bytes. Parentheses give absolute and percentage changes.

| Configuration / board / curve | uECC.o text | ELF ROM load | ELF static RAM | ELF file (includes debug) |
|---|---:|---:|---:|---:|
| O2/lib2/all microbit secp256r1 | 14196→14140 (-56, -0.39%) | 24020→23964 (-56, -0.23%) | 3576→3576 (+0, +0.00%) | 332148→332332 (+184, +0.06%) |
| O2/lib2/all mps2-an386 secp256r1 | 13776→13876 (+100, +0.73%) | 22944→23052 (+108, +0.47%) | 3576→3576 (+0, +0.00%) | 331464→332400 (+936, +0.28%) |
| O3/lib4/all microbit secp256r1 | 33680→33748 (+68, +0.20%) | 41160→41356 (+196, +0.48%) | 3576→3576 (+0, +0.00%) | 438904→442764 (+3860, +0.88%) |
| O3/lib4/all mps2-an386 secp256r1 | 29644→29788 (+144, +0.49%) | 37948→38220 (+272, +0.72%) | 3580→3580 (+0, +0.00%) | 455448→458028 (+2580, +0.57%) |

#### Per-operation virtual ticks and written stack high-water

Each median uses 3 independent QEMU processes × 3 iterations. Ratio = candidate / pre-optimization.

| Configuration / board / curve | Operation | Median ticks before→after | Ratio | Stack bytes before→after (delta, %) |
|---|---|---:|---:|---:|
| O2/lib2/all microbit secp256r1 | compute_public | 272455→269726 | 0.989984 | 944→936 (-8, -0.85%) |
| O2/lib2/all microbit secp256r1 | shared_secret | 272579→269852 | 0.989996 | 936→928 (-8, -0.85%) |
| O2/lib2/all microbit secp256r1 | sign | 282352→279572 | 0.990154 | 1112→1104 (-8, -0.72%) |
| O2/lib2/all microbit secp256r1 | verify | 276699→231119 | 0.835272 | 1432→968 (-464, -32.40%) |
| O2/lib2/all microbit secp256r1 | make_key | 272500→269786 | 0.990040 | 968→960 (-8, -0.83%) |
| O2/lib2/all mps2-an386 secp256r1 | compute_public | 218801→215918 | 0.986824 | 924→924 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp256r1 | shared_secret | 218831→215950 | 0.986835 | 916→916 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp256r1 | sign | 232300→229382 | 0.987439 | 1100→1100 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp256r1 | verify | 225042→188407 | 0.837208 | 1420→964 (-456, -32.11%) |
| O2/lib2/all mps2-an386 secp256r1 | make_key | 218865→216003 | 0.986923 | 940→940 (+0, +0.00%) |
| O3/lib4/all microbit secp256r1 | compute_public | 270289→267430 | 0.989422 | 976→976 (+0, +0.00%) |
| O3/lib4/all microbit secp256r1 | shared_secret | 270384→267536 | 0.989467 | 984→984 (+0, +0.00%) |
| O3/lib4/all microbit secp256r1 | sign | 280092→277175 | 0.989586 | 1184→1184 (+0, +0.00%) |
| O3/lib4/all microbit secp256r1 | verify | 274167→228930 | 0.835002 | 1472→992 (-480, -32.61%) |
| O3/lib4/all microbit secp256r1 | make_key | 270330→267486 | 0.989480 | 976→976 (+0, +0.00%) |
| O3/lib4/all mps2-an386 secp256r1 | compute_public | 119212→116386 | 0.976294 | 948→940 (-8, -0.84%) |
| O3/lib4/all mps2-an386 secp256r1 | shared_secret | 119168→116343 | 0.976294 | 956→948 (-8, -0.84%) |
| O3/lib4/all mps2-an386 secp256r1 | sign | 132370→129491 | 0.978250 | 1132→1124 (-8, -0.71%) |
| O3/lib4/all mps2-an386 secp256r1 | verify | 125532→104956 | 0.836090 | 1420→964 (-456, -32.11%) |
| O3/lib4/all mps2-an386 secp256r1 | make_key | 119264→116459 | 0.976481 | 932→924 (-8, -0.86%) |
