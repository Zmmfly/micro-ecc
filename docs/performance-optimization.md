# 完整 Jacobian 路径的资源感知优化

本报告比较的是**功能修复完成后的版本**与优化版本 OPT03，不是与存在边界功能缺陷的原版比较。OPT03 已被接受用于集成；报告中的全部实验都是在当时的**未提交工作区快照**上完成的（上述 runner 的 `worktree` 标签），该快照的库源码 SHA-256 如下所列；本报告只记录该次测量，不声称任何提交状态。既有 README 中 `4d2f412 / 541b3a7` 的历史表格没有修改。

## 结论与取舍

OPT03 已被接受用于集成。主矩阵 **160 个操作配对全部减少虚拟 ticks（26.389%–32.292%）**，动态 written-stack high-water 全部减少 **184–552B（11.56%–36.67%）**，静态 RAM 不变。常用 O2 和最高实测 O3 配置同时减少代码与栈；没有靠减少校验、关闭曲线或更换编译配置制造收益。

| 配置（所有曲线编译启用） | 板 | ticks 降幅范围 | uECC.o text 前→后 | 各操作栈减少范围 |
|---|---|---:|---:|---:|
| O2/lib2，测五曲线 | M0 | 27.807%–30.587% | 13604→13516（-88B，-0.65%） | 256–528B |
| O2/lib2，测五曲线 | M4 | 27.321%–30.898% | 13048→13012（-36B，-0.28%） | 248–504B |
| O3/lib2，测五曲线 | M0 | 27.628%–30.540% | 31340→30828（-512B，-1.63%） | 264–552B |
| O3/lib2，测五曲线 | M4 | 27.148%–30.970% | 31484→31100（-384B，-1.22%） | 248–520B |
| O3/lib4，测五曲线 | M0 | 27.628%–30.540% | 31340→30828（-512B，-1.63%） | 264–552B |
| O3/lib4，测五曲线 | M4 | 26.389%–32.292% | 28304→27856（-448B，-1.58%） | 256–512B |
| Os/lib2，仅测 P-256 | M0 | 29.496%–30.313% | 9282→9290（+8B，+0.0862%） | 192–384B |
| Os/lib2，仅测 P-256 | M4 | 29.528%–30.850% | 9084→9088（+4B，+0.0440%） | 184–360B |

**并非全配置严格 Pareto：** Os 下有实际代码增长，M0 完整 ELF ROM 为 16768→16776（+8B，+0.0477%），M4 为 16492→16496（+4B，+0.0243%）；对应约 29%–31% tick 降幅及明显栈减少。补充 VLI 开启的 M4 O2 对象 text 为 13772→13776（+4B，+0.0290%），但完整 ELF ROM 为 22944→22944；其余补充配置的代码下降。这些增长没有被隐藏或称为可忽略，取舍交由集成决策。

对基线未观察到被测操作的 tick 或栈回归。最小 tick 收益为 M4/secp256k1/O3/lib4 的 sign：112224→82609（-26.389%），栈 1652→1156（-496B）。这只是观测中最小收益，不是所有输入的性能下界。

相对已经可用的 OPT02，OPT03 主要再减少外层暂存及代码，不宣称每个 tick 都下降：160 配对中 84 项下降、49 项相等、27 项略增；最大相对增加是 M0/P-192/O3 的 compute_public，109963→109969（+6 ticks，+0.005456%）；最大额外降幅为 M4/P-192/O3/lib4 verify 的 0.671%。这些是独立进程可复现的数值，不能假称统计噪声；未逐条反汇编归因。但 OPT03 各配置的代码及栈相对 OPT02 都进一步减少。

最终主矩阵 192 个 QEMU 进程、VLI 补充 24 个进程均正常 exit 0，全部正确性、guard、样本数和重复一致性检查通过。没有隐藏异常退出。逐板/曲线/配置/操作的原始中位数与资源前后值在文末完整表格中。

## 基线、候选与适用范围

- 优化前基线：`8a385c57ae594bf3ccc0b3a61f78bd1baa4d269b`。
- 基线 `uECC.c` SHA-256：`b2674e160ca258daef4046ebace43a297b956d96af4924944867c05eb320cb86`。
- 已被接受用于集成的 OPT03 的 `uECC.c` SHA-256：`bf78fed69aa9cc60c88a732912de687b7b9db8ad999181cff85260285d6c77b4`。
- 回归测试 `test/edge_cases.cc` SHA-256：`ccc1f129edd7c65be2a67b95fc6a91f1bdacd4bc7169ae36018712b4dfc9513a`。
- 不修改公开 API/ABI、曲线、字节格式、编译宏定义、基准固件、独立向量、runner 或历史报告；下列测量是在提交前于未提交工作区快照上完成的。

主矩阵为两个 QEMU 板 × 五曲线 × `O2/lib2/all`、`O3/lib2/all`、`O3/lib4/all`；另测两个板的 P-256 `Os/lib2/all`。`all` 指五条曲线都编译启用，不是只启用被测曲线。主矩阵使用默认 `uECC_ENABLE_VLI_API=0`、`uECC_WORD_SIZE=4`、`uECC_VLI_NATIVE_LITTLE_ENDIAN=0`、`uECC_SQUARE_FUNC=0`。补充测量 P-256 双板 `O2/lib2/all`、`O3/lib4/all` 且 `uECC_ENABLE_VLI_API=1`，避免只观察编译器能删除 VLI 完整路径的配置。

`microbit` 是 Cortex-M0，`mps2-an386` 是 Cortex-M4。库优化等级 4 的额外 ARM 路径在此次多曲线 M4 配置生效；M0 没有该额外路径。不同编译等级之间的差异不被算作算法优化收益。

## 数学前提与实现边界

### 1. 有界秘密标量不需要混合加法的第二次倍点候选

仅对已经验证 `0 < k < n`、有效非零 n 阶点 P、奇数 n 的调用域使用 `mixed_bounded`。私有入口中的 P 是 G，或通过验证的余因子为 1 曲线上的公钥。策略由调用者明确传入，**不通过标量位长推测**。

从最高位向最低位处理 k。在某轮倍点前，累加器为 `[prefix]P`，其中 prefix 是 k 的真二进制前缀。因此：

```text
0 <= prefix <= floor(k/2)
0 <= 2*prefix <= 2*floor(k/2) < n
D = [2*prefix]P
```

若 D=P，则 `2*prefix = 1 (mod n)`。但该整数在 `[0,n)` 内且为偶数，不可能等于 1。因此不仅已选择的分支，**该调用域每一轮的加法输入都不可能出现 D=P**。可以不计算 mixed-add 内部的倍点候选；每位仍执行外层倍点、通用混合加法及掩码选择，没有根据秘密位、前导零或特殊标量跳过点级工作。

这不排除 D=∞ 或 D=-P。例如 `k=n-1` 的最后一轮可得到 D=-P，此时未选中的加法候选为 ∞；仍须完整处理。前导零轮次通过原有掩码选择带随机 `initial_Z` 的 base，不能改成跳过前导零。

调用域审计：

| 调用者 | 标量/点前提 | 策略 |
|---|---|---|
| `EccPoint_compute_public_key` | `make_key` 的拒绝采样，或 `compute_public_key` 的私钥范围验证；P=G | `mixed_bounded` |
| `uECC_shared_secret` | `vli_valid_private` 和 `uECC_valid_point` 均先成功 | `mixed_bounded` |
| `uECC_sign_with_k_internal` | 私钥和 nonce 均通过范围验证；P=G | `mixed_bounded` |
| `uECC_point_mult` | 接受整个 order-sized 存储数组，包括 n 以上及 padding 高位；不能假设标量公开 | `mixed_full` |
| `uECC_verify` | 两个联合乘法标量和公钥均为验签公开数据 | `mixed_public` |

`mixed_full` 仍每次无条件计算通用加法和倍点候选，再用掩码选择。`n+2` 就能反驳将有界证明套用到 VLI 的错误实现。P-192/P-256 的 VLI 位长即使恰好与普通私钥位长一致，也不改变策略。

### 2. 仅验签允许公开异常分支

`mixed_public` 在 H=0 且 R=0（相等点）时才计算额外倍点，其余时候使用通用加法。验签可处理 Q=G、Q=-G 和中间 ∞；不恢复不完整的 G+Q 预计算。这个策略没有用于 VLI 或秘密点乘。

同一个 helper 共享通用域运算和 scratch，避免复制两套大型加法实现。代价/收益最终由编译器实际产物及动态栈测量确定，而不是由源代码临时数组数量推算。

### 3. 内部 ∞ 只要求 Z=0，外部表示不变

标准 mixed 公式给出 `Z3 = H*Z1`。当 H=0 时，自然已经有 Z3=0；因此不需要另外构造全零 JacobianPoint 或把输出 X/Y 清零。内部允许 `Z=0, X/Y!=0`。

消费者审计：

- `jacobian_double` 先缓存 `Z==0`，按此选择有效 G 后做倍点，最后掩掉虚拟结果；不把 ∞ 的原 X/Y 当有限点使用。
- `jacobian_add_mixed` 最后先按 p.z=0 选择 qj，再按仿射 q=∞ 选择 p；等点倍点替换在这两个选择之前，优先级未改变。
- `jacobian_select`、`jacobian_copy` 只选择/复制坐标，不从 X/Y 判断 Jacobian ∞。
- `uECC_verify` 检查 acc.z；`jacobian_to_affine` 根据 Z=0 使用非零虚拟逆元输入，并在输出端掩掉 X/Y。
- 公开 API 和 VLI 的仿射 ∞ 仍输出全零，不改变接口契约。

### 4. 原地倍点省一个外层 JacobianPoint

`jacobian_double(out,p)` 支持 `out==p`：在任何写入前缓存 infinity；三个坐标的选择分别只读同名坐标，互不依赖；曲线倍点原本就是原地运算；尾部只读缓存标志和输出 Z。因此 OPT03 让标量乘法的 r 和验签的 acc 原地倍点，删除外层 doubled 及验签中紧随倍点的复制。

mixed-add 的 `out!=p` 约束仍成立，added 与累加器保持分离。最终仿射导出仍在读取全部 scalar/point 之后，保留 `result==point` 和 `result==scalar`。

### 保留的安全语义

保留随机 initial_Z、签名逆元 blinding、私钥/公钥验证、r mod n、零 r/s 拒绝、RNG 失败的 fatal 行为、RFC6979 输出、native 紧凑表示及未对齐 buffer 的保障。没有变量时间秘密标量 fallback，也没有秘密索引点表。

**固定点级调度不等于整体恒定时间。** 底层域运算、求逆、编译器生成的机器码及真实硬件仍需独立侧信道审计；正确性测试、ASan/UBSan 或性能计数都不构成 CT 证明。

## 功能验证

实际执行：

```sh
xmake build -a && xmake test
python3 scripts/test_matrix.py --sanitize --single-curves
python3 scripts/test_bench_qemu.py
```

OPT03 主机全部 10 个测试目标通过，包括 Crypto++、OpenSSL 独立互操作；36 个隔离配置全部通过 ASan/UBSan：`word_size={1,4,8}` 字节 × `native={0,1}` × 全曲线或五种单曲线。基准协议 50 个测试全部通过。没有放宽或删除既有用例。

新增/扩展回归：

- VLI 标量 `0,1,2,n-2,n-1,n,n+1,n+2`、存储最高位、全存储位 1；能装入数组时 `2n-1,2n,2n+1,4n+2`。
- VLI `result==point`、`result==scalar`、P=∞；结果同 Crypto++ 参考比较。测试辅助编码改用整个 word-array 长度，避免测试自身截断 padding 高位。
- 五曲线各三个独立 SHA256 派生的有效点，结合 `1,2,n-2,n-1` 和稠密标量；测试 ECDH 与公钥计算，分别关闭 RNG 和使用非单位 Z=7 的测试 callback。
- 验签显式构造 `u1=u2=1,Q=G` 的 G+G，以及 Q=-G 的相反点；构造 `u1=3,u2=2,Q=-G`，强制先得到 ∞、下一位恢复到 G。
- 既有随机点、有效 x=0 点、RFC6979、失败 RNG/中途 RNG 失败、未对齐 canary、私钥/nonce/签名范围及零 s 测试仍全部保留。

原始日志在 `build/optimization/opt03/{host-build.log,host-test.log,matrix.log,protocol.log}`，各隔离配置的细节在 `build/matrix/*/run.log`。此前 OPT02 的最终测试版本也通过同一完整矩阵，其日志单独保留。

## 测量方法与复现

工具：ARM GCC 14.2.1 (`20241119`)、QEMU 10.2.1、GNU size 2.45.50。每个编译配置内部严格配对同板、曲线、固件、fixture、flags；两个版本分别进行 3 个独立 QEMU 进程，每进程每操作 3 次。普通五项操作以及额外正确性检查均须成功。计时外仍独立核对结果，不能把失败返回当成快速成功。

使用 `-icount shift=0,align=off,sleep=off` 下的虚拟 SysTick ticks，**不是实机周期、真实延迟或周期准确模拟**。tick 中位数比值 `r=OPT03/preopt`，tick 降幅为 `(1-r)*100%`；不把它直接宣称为实机吞吐收益。范围只代表这些固定稠密向量，不是所有输入平均值或最坏上界。

动态栈是 paint/scan 测得的 *written high-water*，单位为相对调用前 baseline SP 的字节数。它覆盖真实调用链写到的栈区域，不是 `.su` 单函数帧，也不是对未写入保留空间或所有输入最坏栈的证明。栈 guard、paint self-check、测量范围、样本数、重复一致性及异常退出由原 runner 检查。

`uECC.o` 的 GNU size text/data/bss 与完整 ELF 分开记录。ELF ROM load 为 text+data，静态 RAM 为 data+bss；完整 ELF 文件字节数含 debug、符号和其他不加载段，不能当 MCU Flash/RAM。O3 等级间的 bss 差异不是算法变化：只比较同配置前后。对齐引起的 ELF 与对象 text 增量差异如实保留，不把它描述成已证明的“可忽略”。

复现主矩阵：

```sh
PRE=8a385c57ae594bf3ccc0b3a61f78bd1baa4d269b
python3 scripts/bench_qemu.py --revisions "$PRE,worktree" --curves all --boards all \
  --opt O2 --uecc-opt 2 --curve-config all --iterations 3 --repeat 3 \
  --out build/optimization/opt03/o2
python3 scripts/bench_qemu.py --revisions "$PRE,worktree" --curves all --boards all \
  --opt O3 --uecc-opt 2 --curve-config all --iterations 3 --repeat 3 \
  --out build/optimization/opt03/o3
python3 scripts/bench_qemu.py --revisions "$PRE,worktree" --curves all --boards all \
  --opt O3 --uecc-opt 4 --curve-config all --iterations 3 --repeat 3 \
  --out build/optimization/opt03/o3-lib4
python3 scripts/bench_qemu.py --revisions "$PRE,worktree" --curves secp256r1 --boards all \
  --opt Os --uecc-opt 2 --curve-config all --iterations 3 --repeat 3 \
  --out build/optimization/opt03/os
python3 scripts/compare_optimization.py --before "$PRE" \
  --out build/optimization/opt03/comparison \
  build/optimization/opt03/o2 build/optimization/opt03/o3 \
  build/optimization/opt03/o3-lib4 build/optimization/opt03/os
```

补充 VLI 开启配置分别使用 `--curves secp256r1 --opt O2 --uecc-opt 2` 和 `--curves secp256r1 --opt O3 --uecc-opt 4`，其余参数相同，增加 `--extra-cflag=-DuECC_ENABLE_VLI_API=1`；输出到 `vli-o2`、`vli-o3-lib4`，单独调用比较脚本输出 `vli-comparison`，不与关闭 VLI 的相同标签混配。该补充固件计时的仍是五个普通公开操作，**没有声称测得 VLI point_mult 的速度**。

原 runner 的 `ratio_vs_baseline` 只识别历史别名 baseline（`541b3a7`），本次该列为 null 是正常的，未使用它。新增离线脚本按 board/curve/compiler-opt/library-opt/curve-config/op 配对指定 SHA，验证双方成功及 3×3 样本，拒绝非空 `failures.csv`、结构/数字重复不一致、缺失请求的板/曲线/操作/资源组合，并重读 ELF GNU size 核对 CSV 的 ROM/RAM，另存 `paired.json` 和 `tables.md`；它不修改 runner、不运行/重建固件。正常数据 180 个配对重新通过；额外 7 个正负控（正常、runner 失败、结构不一致、数字不一致、缺操作、缺 consistency 组合、旧 size CSV）均得到预期接受/拒绝，测试与日志在 `build/optimization/opt03/test_comparison.py`、`comparison-tests.log`。

每个 profile 的 `results/` 保存 `summary.json/csv`、`sizes.csv`、`runs.json`、`consistency.json`、`sources.json`（导出核心文件 hash）、`firmware.json`（固件文件 hash）、`configs.json`、`commands.txt`、`toolchain.json`。`build/<board>/<curve>/<revision>/<variant>/` 保存 ELF、map、对象、`.su`、每次进程原始 stdout/stderr。比较结果还记录所有 ELF 的 SHA-256 及完整 GNU size；不要把含本地构建路径的原始产物提交到仓库。

## 未覆盖与限制

- 未在物理 M0/M4 上测量；未验证 AVR、ARM64、不同 ARM GCC 版本、所有编译宏组合的性能。
- 功能矩阵覆盖单曲线、word1/4/8、native0/1；主性能矩阵是 word4/native0/全部曲线，不能将其资源数字推广到其他组合。
- `Os` 仅测 P-256；VLI 开启仅补测 P-256 的两个配置。没有用较小测量集冒充全矩阵。
- 未测 `uECC_sign_deterministic` 的 HMAC/RFC6979 性能，只有输出正确性回归。实际熵源开销不在使用固定合法测试 RNG 的基准里。
- 动态栈和 tick 都是固定向量的观测；公开验签相等点的额外倍点成本依赖输入，未给所有合法/非法输入的最坏时间承诺。
- 源码证明只覆盖列出的内部调用前提，不是形式化验证或整体侧信道证明。新增曲线/调用者若不满足前提，必须使用完整策略或另行证明。

## 候选历史

- OPT01：显式三种 mixed 策略，删除 zero Jacobian，先用循环掩掉相反点 X/Y。P-256 O2 双板 ticks 约降 29–30%，栈下降，但 text 增加 M0 68B、M4 60B；原始数据保留于 `build/optimization/opt01/screen-o2`。
- OPT02：利用 Z=0 的内部 ∞ 表示删除上述零化循环。源码 hash `b6a4a9b6281be1f9682ffdb76743e4e5904abeeea6a0f0763d551c2fb582ead0`；完整主矩阵 192 进程和 VLI 补充 24 进程均正确。主矩阵 tick 下降 26.389–32.292%，栈下降 88–456B；O2/O3 text 均下降。Os text M0 +16B、M4 +14B，ELF ROM +16/+12B；VLI 开启 O2 text +20/+36B、ELF ROM +16/+32B。这些是实际取舍而非严格全配置 Pareto，未隐藏。完整证据在 `build/optimization/opt02/`。
- OPT03（已被接受用于集成）：在 OPT02 基础上原地倍点，删除外层 doubled 暂存及验签复制；最终结果见下表。不同候选采用独立目录和核心源码 hash，不混用测量数据。

## 完整资源与逐操作数据

以下表格由 `scripts/compare_optimization.py` 从最终原始结果重新生成，先列默认 VLI 关闭的主矩阵，再单独列 VLI 开启的补充矩阵。所有配置 `uECC.o data=0→0, bss=4→4`；完整 ELF `data=4→4`，因此 GNU size text 等于表内 ROM load 减 4。完整 ELF bss：M4 O3 为 `3576→3576`，其余为 `3572→3572`，无静态 RAM 增长。完整 ELF 文件大小含不加载的调试数据，单列而不算作 MCU 资源。

## 主矩阵：VLI API 关闭

### Object and complete ELF resources

All values are bytes. Parentheses give absolute and percentage changes.

| Configuration / board / curve | uECC.o text | ELF ROM load | ELF static RAM | ELF file (includes debug) |
|---|---:|---:|---:|---:|
| O2/lib2/all microbit secp160r1 | 13604→13516 (-88, -0.65%) | 23880→23792 (-88, -0.37%) | 3576→3576 (+0, +0.00%) | 323976→323896 (-80, -0.02%) |
| O2/lib2/all microbit secp192r1 | 13604→13516 (-88, -0.65%) | 23796→23708 (-88, -0.37%) | 3576→3576 (+0, +0.00%) | 323988→323908 (-80, -0.02%) |
| O2/lib2/all microbit secp224r1 | 13604→13516 (-88, -0.65%) | 24512→24424 (-88, -0.36%) | 3576→3576 (+0, +0.00%) | 324008→323924 (-84, -0.03%) |
| O2/lib2/all microbit secp256r1 | 13604→13516 (-88, -0.65%) | 24076→23988 (-88, -0.37%) | 3576→3576 (+0, +0.00%) | 323936→323852 (-84, -0.03%) |
| O2/lib2/all microbit secp256k1 | 13604→13516 (-88, -0.65%) | 23792→23704 (-88, -0.37%) | 3576→3576 (+0, +0.00%) | 323940→323856 (-84, -0.03%) |
| O2/lib2/all mps2-an386 secp160r1 | 13048→13012 (-36, -0.28%) | 22752→22716 (-36, -0.16%) | 3576→3576 (+0, +0.00%) | 322700→322700 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp192r1 | 13048→13012 (-36, -0.28%) | 22688→22652 (-36, -0.16%) | 3576→3576 (+0, +0.00%) | 322700→322700 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp224r1 | 13048→13012 (-36, -0.28%) | 23432→23396 (-36, -0.15%) | 3576→3576 (+0, +0.00%) | 322732→322728 (-4, -0.00%) |
| O2/lib2/all mps2-an386 secp256r1 | 13048→13012 (-36, -0.28%) | 22952→22916 (-36, -0.16%) | 3576→3576 (+0, +0.00%) | 322660→322660 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp256k1 | 13048→13012 (-36, -0.28%) | 22552→22516 (-36, -0.16%) | 3576→3576 (+0, +0.00%) | 322664→322660 (-4, -0.00%) |
| O3/lib2/all microbit secp160r1 | 31340→30828 (-512, -1.63%) | 41420→40908 (-512, -1.24%) | 3576→3576 (+0, +0.00%) | 424628→422796 (-1832, -0.43%) |
| O3/lib2/all microbit secp192r1 | 31340→30828 (-512, -1.63%) | 41272→40760 (-512, -1.24%) | 3576→3576 (+0, +0.00%) | 424680→422848 (-1832, -0.43%) |
| O3/lib2/all microbit secp224r1 | 31340→30828 (-512, -1.63%) | 43688→43176 (-512, -1.17%) | 3576→3576 (+0, +0.00%) | 424792→422956 (-1836, -0.43%) |
| O3/lib2/all microbit secp256r1 | 31340→30828 (-512, -1.63%) | 41664→41152 (-512, -1.23%) | 3576→3576 (+0, +0.00%) | 424704→422868 (-1836, -0.43%) |
| O3/lib2/all microbit secp256k1 | 31340→30828 (-512, -1.63%) | 41488→40976 (-512, -1.23%) | 3576→3576 (+0, +0.00%) | 424772→422936 (-1836, -0.43%) |
| O3/lib2/all mps2-an386 secp160r1 | 31484→31100 (-384, -1.22%) | 39644→39260 (-384, -0.97%) | 3580→3580 (+0, +0.00%) | 429556→428812 (-744, -0.17%) |
| O3/lib2/all mps2-an386 secp192r1 | 31484→31100 (-384, -1.22%) | 39548→39164 (-384, -0.97%) | 3580→3580 (+0, +0.00%) | 429596→428844 (-752, -0.18%) |
| O3/lib2/all mps2-an386 secp224r1 | 31484→31100 (-384, -1.22%) | 42672→42288 (-384, -0.90%) | 3580→3580 (+0, +0.00%) | 429800→429056 (-744, -0.17%) |
| O3/lib2/all mps2-an386 secp256r1 | 31484→31100 (-384, -1.22%) | 39876→39492 (-384, -0.96%) | 3580→3580 (+0, +0.00%) | 429632→428888 (-744, -0.17%) |
| O3/lib2/all mps2-an386 secp256k1 | 31484→31100 (-384, -1.22%) | 39172→38788 (-384, -0.98%) | 3580→3580 (+0, +0.00%) | 429704→428960 (-744, -0.17%) |
| O3/lib4/all microbit secp160r1 | 31340→30828 (-512, -1.63%) | 41420→40908 (-512, -1.24%) | 3576→3576 (+0, +0.00%) | 424644→422808 (-1836, -0.43%) |
| O3/lib4/all microbit secp192r1 | 31340→30828 (-512, -1.63%) | 41272→40760 (-512, -1.24%) | 3576→3576 (+0, +0.00%) | 424696→422860 (-1836, -0.43%) |
| O3/lib4/all microbit secp224r1 | 31340→30828 (-512, -1.63%) | 43688→43176 (-512, -1.17%) | 3576→3576 (+0, +0.00%) | 424808→422972 (-1836, -0.43%) |
| O3/lib4/all microbit secp256r1 | 31340→30828 (-512, -1.63%) | 41664→41152 (-512, -1.23%) | 3576→3576 (+0, +0.00%) | 424720→422884 (-1836, -0.43%) |
| O3/lib4/all microbit secp256k1 | 31340→30828 (-512, -1.63%) | 41488→40976 (-512, -1.23%) | 3576→3576 (+0, +0.00%) | 424788→422952 (-1836, -0.43%) |
| O3/lib4/all mps2-an386 secp160r1 | 28304→27856 (-448, -1.58%) | 38148→37700 (-448, -1.17%) | 3580→3580 (+0, +0.00%) | 442568→441528 (-1040, -0.23%) |
| O3/lib4/all mps2-an386 secp192r1 | 28304→27856 (-448, -1.58%) | 38052→37604 (-448, -1.18%) | 3580→3580 (+0, +0.00%) | 442600→441556 (-1044, -0.24%) |
| O3/lib4/all mps2-an386 secp224r1 | 28304→27856 (-448, -1.58%) | 40504→40056 (-448, -1.11%) | 3580→3580 (+0, +0.00%) | 442776→441740 (-1036, -0.23%) |
| O3/lib4/all mps2-an386 secp256r1 | 28304→27856 (-448, -1.58%) | 38380→37932 (-448, -1.17%) | 3580→3580 (+0, +0.00%) | 442644→441604 (-1040, -0.23%) |
| O3/lib4/all mps2-an386 secp256k1 | 28304→27856 (-448, -1.58%) | 37876→37428 (-448, -1.18%) | 3580→3580 (+0, +0.00%) | 442708→441672 (-1036, -0.23%) |
| Os/lib2/all microbit secp256r1 | 9282→9290 (+8, +0.09%) | 16768→16776 (+8, +0.05%) | 3576→3576 (+0, +0.00%) | 254384→254556 (+172, +0.07%) |
| Os/lib2/all mps2-an386 secp256r1 | 9084→9088 (+4, +0.04%) | 16492→16496 (+4, +0.02%) | 3576→3576 (+0, +0.00%) | 250652→250780 (+128, +0.05%) |

### Per-operation virtual ticks and written stack high-water

Each median uses 3 independent QEMU processes × 3 iterations. Ratio = candidate / pre-optimization.

| Configuration / board / curve | Operation | Median ticks before→after | Ratio | Stack bytes before→after (delta, %) |
|---|---|---:|---:|---:|
| O2/lib2/all microbit secp160r1 | compute_public | 115236→79998 | 0.694210 | 1496→968 (-528, -35.29%) |
| O2/lib2/all microbit secp160r1 | shared_secret | 115276→80065 | 0.694550 | 1488→960 (-528, -35.48%) |
| O2/lib2/all microbit secp160r1 | sign | 121633→86399 | 0.710325 | 1664→1136 (-528, -31.73%) |
| O2/lib2/all microbit secp160r1 | verify | 118642→83719 | 0.705644 | 1728→1472 (-256, -14.81%) |
| O2/lib2/all microbit secp160r1 | make_key | 115192→79958 | 0.694128 | 1520→992 (-528, -34.74%) |
| O2/lib2/all microbit secp192r1 | compute_public | 161090→111877 | 0.694500 | 1448→920 (-528, -36.46%) |
| O2/lib2/all microbit secp192r1 | shared_secret | 161262→112049 | 0.694826 | 1440→912 (-528, -36.67%) |
| O2/lib2/all microbit secp192r1 | sign | 167030→117807 | 0.705304 | 1616→1088 (-528, -32.67%) |
| O2/lib2/all microbit secp192r1 | verify | 160937→113528 | 0.705419 | 1680→1424 (-256, -15.24%) |
| O2/lib2/all microbit secp192r1 | make_key | 161138→111915 | 0.694529 | 1472→944 (-528, -35.87%) |
| O2/lib2/all microbit secp224r1 | compute_public | 243690→169595 | 0.695946 | 1464→936 (-528, -36.07%) |
| O2/lib2/all microbit secp224r1 | shared_secret | 243894→169757 | 0.696028 | 1456→928 (-528, -36.26%) |
| O2/lib2/all microbit secp224r1 | sign | 251504→177382 | 0.705285 | 1632→1104 (-528, -32.35%) |
| O2/lib2/all microbit secp224r1 | verify | 254923→178231 | 0.699156 | 1696→1440 (-256, -15.09%) |
| O2/lib2/all microbit secp224r1 | make_key | 243742→169620 | 0.695900 | 1488→960 (-528, -35.48%) |
| O2/lib2/all microbit secp256r1 | compute_public | 390587→272439 | 0.697512 | 1456→928 (-528, -36.26%) |
| O2/lib2/all microbit secp256r1 | shared_secret | 390679→272563 | 0.697665 | 1448→920 (-528, -36.46%) |
| O2/lib2/all microbit secp256r1 | sign | 400470→282335 | 0.705009 | 1624→1096 (-528, -32.51%) |
| O2/lib2/all microbit secp256r1 | verify | 392892→276687 | 0.704232 | 1688→1432 (-256, -15.17%) |
| O2/lib2/all microbit secp256r1 | make_key | 390618→272483 | 0.697569 | 1480→952 (-528, -35.68%) |
| O2/lib2/all microbit secp256k1 | compute_public | 404688→289429 | 0.715190 | 1576→1064 (-512, -32.49%) |
| O2/lib2/all microbit secp256k1 | shared_secret | 404831→289575 | 0.715298 | 1568→1056 (-512, -32.65%) |
| O2/lib2/all microbit secp256k1 | sign | 414466→299215 | 0.721929 | 1744→1232 (-512, -29.36%) |
| O2/lib2/all microbit secp256k1 | verify | 420131→301357 | 0.717293 | 1808→1552 (-256, -14.16%) |
| O2/lib2/all microbit secp256k1 | make_key | 404574→289322 | 0.715128 | 1600→1088 (-512, -32.00%) |
| O2/lib2/all mps2-an386 secp160r1 | compute_public | 96104→66503 | 0.691990 | 1444→940 (-504, -34.90%) |
| O2/lib2/all mps2-an386 secp160r1 | shared_secret | 96113→66543 | 0.692341 | 1436→932 (-504, -35.10%) |
| O2/lib2/all mps2-an386 secp160r1 | sign | 104764→75160 | 0.717422 | 1620→1116 (-504, -31.11%) |
| O2/lib2/all mps2-an386 secp160r1 | verify | 100763→71284 | 0.707442 | 1692→1444 (-248, -14.66%) |
| O2/lib2/all mps2-an386 secp160r1 | make_key | 96048→66445 | 0.691790 | 1460→956 (-504, -34.52%) |
| O2/lib2/all mps2-an386 secp192r1 | compute_public | 122199→84442 | 0.691020 | 1412→908 (-504, -35.69%) |
| O2/lib2/all mps2-an386 secp192r1 | shared_secret | 122370→84614 | 0.691460 | 1404→900 (-504, -35.90%) |
| O2/lib2/all mps2-an386 secp192r1 | sign | 130163→92391 | 0.709810 | 1588→1084 (-504, -31.74%) |
| O2/lib2/all mps2-an386 secp192r1 | verify | 124120→87498 | 0.704947 | 1660→1412 (-248, -14.94%) |
| O2/lib2/all mps2-an386 secp192r1 | make_key | 122266→84494 | 0.691067 | 1428→924 (-504, -35.29%) |
| O2/lib2/all mps2-an386 secp224r1 | compute_public | 179448→124302 | 0.692691 | 1420→916 (-504, -35.49%) |
| O2/lib2/all mps2-an386 secp224r1 | shared_secret | 179671→124460 | 0.692711 | 1412→908 (-504, -35.69%) |
| O2/lib2/all mps2-an386 secp224r1 | sign | 190029→134844 | 0.709597 | 1596→1092 (-504, -31.58%) |
| O2/lib2/all mps2-an386 secp224r1 | verify | 190534→133122 | 0.698678 | 1668→1420 (-248, -14.87%) |
| O2/lib2/all mps2-an386 secp224r1 | make_key | 179536→124350 | 0.692619 | 1436→932 (-504, -35.10%) |
| O2/lib2/all mps2-an386 secp256r1 | compute_public | 314525→218782 | 0.695595 | 1420→916 (-504, -35.49%) |
| O2/lib2/all mps2-an386 secp256r1 | shared_secret | 314500→218811 | 0.695742 | 1412→908 (-504, -35.69%) |
| O2/lib2/all mps2-an386 secp256r1 | sign | 327994→232281 | 0.708187 | 1596→1092 (-504, -31.58%) |
| O2/lib2/all mps2-an386 secp256r1 | verify | 319567→225024 | 0.704153 | 1668→1420 (-248, -14.87%) |
| O2/lib2/all mps2-an386 secp256r1 | make_key | 314559→218846 | 0.695723 | 1436→932 (-504, -35.10%) |
| O2/lib2/all mps2-an386 secp256k1 | compute_public | 246927→175816 | 0.712016 | 1444→956 (-488, -33.80%) |
| O2/lib2/all mps2-an386 secp256k1 | shared_secret | 247000→175895 | 0.712126 | 1436→948 (-488, -33.98%) |
| O2/lib2/all mps2-an386 secp256k1 | sign | 260213→189119 | 0.726785 | 1620→1132 (-488, -30.12%) |
| O2/lib2/all mps2-an386 secp256k1 | verify | 260571→186818 | 0.716956 | 1692→1444 (-248, -14.66%) |
| O2/lib2/all mps2-an386 secp256k1 | make_key | 246754→175659 | 0.711879 | 1460→972 (-488, -33.42%) |
| O3/lib2/all microbit secp160r1 | compute_public | 110119→76496 | 0.694667 | 1592→1040 (-552, -34.67%) |
| O3/lib2/all microbit secp160r1 | shared_secret | 110148→76555 | 0.695019 | 1600→1048 (-552, -34.50%) |
| O3/lib2/all microbit secp160r1 | sign | 116442→82827 | 0.711316 | 1800→1248 (-552, -30.67%) |
| O3/lib2/all microbit secp160r1 | verify | 113597→80144 | 0.705512 | 1808→1544 (-264, -14.60%) |
| O3/lib2/all microbit secp160r1 | make_key | 110070→76455 | 0.694603 | 1592→1040 (-552, -34.67%) |
| O3/lib2/all microbit secp192r1 | compute_public | 158101→109969 | 0.695562 | 1528→976 (-552, -36.13%) |
| O3/lib2/all microbit secp192r1 | shared_secret | 158259→110124 | 0.695847 | 1536→984 (-552, -35.94%) |
| O3/lib2/all microbit secp192r1 | sign | 163968→115827 | 0.706400 | 1736→1184 (-552, -31.80%) |
| O3/lib2/all microbit secp192r1 | verify | 157858→111443 | 0.705970 | 1744→1480 (-264, -15.14%) |
| O3/lib2/all microbit secp192r1 | make_key | 158144→110002 | 0.695581 | 1528→976 (-552, -36.13%) |
| O3/lib2/all microbit secp224r1 | compute_public | 240647→167686 | 0.696813 | 1536→984 (-552, -35.94%) |
| O3/lib2/all microbit secp224r1 | shared_secret | 240845→167837 | 0.696867 | 1544→992 (-552, -35.75%) |
| O3/lib2/all microbit secp224r1 | sign | 248371→175386 | 0.706145 | 1744→1192 (-552, -31.65%) |
| O3/lib2/all microbit secp224r1 | verify | 251796→176093 | 0.699348 | 1752→1488 (-264, -15.07%) |
| O3/lib2/all microbit secp224r1 | make_key | 240687→167702 | 0.696764 | 1536→984 (-552, -35.94%) |
| O3/lib2/all microbit secp256r1 | compute_public | 386951→270285 | 0.698499 | 1528→976 (-552, -36.13%) |
| O3/lib2/all microbit secp256r1 | shared_secret | 387013→270380 | 0.698633 | 1536→984 (-552, -35.94%) |
| O3/lib2/all microbit secp256r1 | sign | 396731→280087 | 0.705987 | 1736→1184 (-552, -31.80%) |
| O3/lib2/all microbit secp256r1 | verify | 388963→274164 | 0.704859 | 1744→1480 (-264, -15.14%) |
| O3/lib2/all microbit secp256r1 | make_key | 386970→270326 | 0.698571 | 1528→976 (-552, -36.13%) |
| O3/lib2/all microbit secp256k1 | compute_public | 353295→253001 | 0.716118 | 1560→1032 (-528, -33.85%) |
| O3/lib2/all microbit secp256k1 | shared_secret | 353406→253111 | 0.716205 | 1568→1040 (-528, -33.67%) |
| O3/lib2/all microbit secp256k1 | sign | 362983→262697 | 0.723717 | 1768→1240 (-528, -29.86%) |
| O3/lib2/all microbit secp256k1 | verify | 367227→263755 | 0.718234 | 1776→1512 (-264, -14.86%) |
| O3/lib2/all microbit secp256k1 | make_key | 353183→252897 | 0.716051 | 1560→1032 (-528, -33.85%) |
| O3/lib2/all mps2-an386 secp160r1 | compute_public | 86146→59482 | 0.690479 | 1508→988 (-520, -34.48%) |
| O3/lib2/all mps2-an386 secp160r1 | shared_secret | 86139→59510 | 0.690860 | 1516→996 (-520, -34.30%) |
| O3/lib2/all mps2-an386 secp160r1 | sign | 94676→68016 | 0.718408 | 1692→1172 (-520, -30.73%) |
| O3/lib2/all mps2-an386 secp160r1 | verify | 90592→64063 | 0.707160 | 1740→1492 (-248, -14.25%) |
| O3/lib2/all mps2-an386 secp160r1 | make_key | 86082→59422 | 0.690295 | 1492→972 (-520, -34.85%) |
| O3/lib2/all mps2-an386 secp192r1 | compute_public | 117635→81278 | 0.690934 | 1468→948 (-520, -35.42%) |
| O3/lib2/all mps2-an386 secp192r1 | shared_secret | 117793→81435 | 0.691340 | 1476→956 (-520, -35.23%) |
| O3/lib2/all mps2-an386 secp192r1 | sign | 125462→89091 | 0.710103 | 1652→1132 (-520, -31.48%) |
| O3/lib2/all mps2-an386 secp192r1 | verify | 119298→84125 | 0.705167 | 1700→1452 (-248, -14.59%) |
| O3/lib2/all mps2-an386 secp192r1 | make_key | 117695→81323 | 0.690964 | 1452→932 (-520, -35.81%) |
| O3/lib2/all mps2-an386 secp224r1 | compute_public | 175244→121374 | 0.692600 | 1476→956 (-520, -35.23%) |
| O3/lib2/all mps2-an386 secp224r1 | shared_secret | 175461→121527 | 0.692615 | 1484→964 (-520, -35.04%) |
| O3/lib2/all mps2-an386 secp224r1 | sign | 185649→131743 | 0.709635 | 1660→1140 (-520, -31.33%) |
| O3/lib2/all mps2-an386 secp224r1 | verify | 185747→129783 | 0.698708 | 1708→1460 (-248, -14.52%) |
| O3/lib2/all mps2-an386 secp224r1 | make_key | 175322→121416 | 0.692531 | 1460→940 (-520, -35.62%) |
| O3/lib2/all mps2-an386 secp256r1 | compute_public | 306640→213371 | 0.695836 | 1476→956 (-520, -35.23%) |
| O3/lib2/all mps2-an386 secp256r1 | shared_secret | 306596→213384 | 0.695978 | 1484→964 (-520, -35.04%) |
| O3/lib2/all mps2-an386 secp256r1 | sign | 319846→226610 | 0.708497 | 1660→1140 (-520, -31.33%) |
| O3/lib2/all mps2-an386 secp256r1 | verify | 311069→219172 | 0.704577 | 1708→1460 (-248, -14.52%) |
| O3/lib2/all mps2-an386 secp256r1 | make_key | 306663→213427 | 0.695966 | 1460→940 (-520, -35.62%) |
| O3/lib2/all mps2-an386 secp256k1 | compute_public | 222755→158717 | 0.712518 | 1500→996 (-504, -33.60%) |
| O3/lib2/all mps2-an386 secp256k1 | shared_secret | 222814→158782 | 0.712621 | 1508→1004 (-504, -33.42%) |
| O3/lib2/all mps2-an386 secp256k1 | sign | 235834→171810 | 0.728521 | 1684→1180 (-504, -29.93%) |
| O3/lib2/all mps2-an386 secp256k1 | verify | 235180→168909 | 0.718212 | 1732→1484 (-248, -14.32%) |
| O3/lib2/all mps2-an386 secp256k1 | make_key | 222587→158562 | 0.712360 | 1484→980 (-504, -33.96%) |
| O3/lib4/all microbit secp160r1 | compute_public | 110119→76496 | 0.694667 | 1592→1040 (-552, -34.67%) |
| O3/lib4/all microbit secp160r1 | shared_secret | 110148→76555 | 0.695019 | 1600→1048 (-552, -34.50%) |
| O3/lib4/all microbit secp160r1 | sign | 116442→82827 | 0.711316 | 1800→1248 (-552, -30.67%) |
| O3/lib4/all microbit secp160r1 | verify | 113597→80144 | 0.705512 | 1808→1544 (-264, -14.60%) |
| O3/lib4/all microbit secp160r1 | make_key | 110070→76455 | 0.694603 | 1592→1040 (-552, -34.67%) |
| O3/lib4/all microbit secp192r1 | compute_public | 158101→109969 | 0.695562 | 1528→976 (-552, -36.13%) |
| O3/lib4/all microbit secp192r1 | shared_secret | 158259→110124 | 0.695847 | 1536→984 (-552, -35.94%) |
| O3/lib4/all microbit secp192r1 | sign | 163968→115827 | 0.706400 | 1736→1184 (-552, -31.80%) |
| O3/lib4/all microbit secp192r1 | verify | 157858→111443 | 0.705970 | 1744→1480 (-264, -15.14%) |
| O3/lib4/all microbit secp192r1 | make_key | 158144→110002 | 0.695581 | 1528→976 (-552, -36.13%) |
| O3/lib4/all microbit secp224r1 | compute_public | 240647→167686 | 0.696813 | 1536→984 (-552, -35.94%) |
| O3/lib4/all microbit secp224r1 | shared_secret | 240845→167837 | 0.696867 | 1544→992 (-552, -35.75%) |
| O3/lib4/all microbit secp224r1 | sign | 248371→175386 | 0.706145 | 1744→1192 (-552, -31.65%) |
| O3/lib4/all microbit secp224r1 | verify | 251796→176093 | 0.699348 | 1752→1488 (-264, -15.07%) |
| O3/lib4/all microbit secp224r1 | make_key | 240687→167702 | 0.696764 | 1536→984 (-552, -35.94%) |
| O3/lib4/all microbit secp256r1 | compute_public | 386951→270285 | 0.698499 | 1528→976 (-552, -36.13%) |
| O3/lib4/all microbit secp256r1 | shared_secret | 387013→270380 | 0.698633 | 1536→984 (-552, -35.94%) |
| O3/lib4/all microbit secp256r1 | sign | 396731→280087 | 0.705987 | 1736→1184 (-552, -31.80%) |
| O3/lib4/all microbit secp256r1 | verify | 388963→274164 | 0.704859 | 1744→1480 (-264, -15.14%) |
| O3/lib4/all microbit secp256r1 | make_key | 386970→270326 | 0.698571 | 1528→976 (-552, -36.13%) |
| O3/lib4/all microbit secp256k1 | compute_public | 353295→253001 | 0.716118 | 1560→1032 (-528, -33.85%) |
| O3/lib4/all microbit secp256k1 | shared_secret | 353406→253111 | 0.716205 | 1568→1040 (-528, -33.67%) |
| O3/lib4/all microbit secp256k1 | sign | 362983→262697 | 0.723717 | 1768→1240 (-528, -29.86%) |
| O3/lib4/all microbit secp256k1 | verify | 367227→263755 | 0.718234 | 1776→1512 (-264, -14.86%) |
| O3/lib4/all microbit secp256k1 | make_key | 353183→252897 | 0.716051 | 1560→1032 (-528, -33.85%) |
| O3/lib4/all mps2-an386 secp160r1 | compute_public | 50377→34229 | 0.679457 | 1476→964 (-512, -34.69%) |
| O3/lib4/all mps2-an386 secp160r1 | shared_secret | 50345→34236 | 0.680028 | 1484→972 (-512, -34.50%) |
| O3/lib4/all mps2-an386 secp160r1 | sign | 58857→42717 | 0.725776 | 1660→1148 (-512, -30.84%) |
| O3/lib4/all mps2-an386 secp160r1 | verify | 54899→38758 | 0.705987 | 1708→1452 (-256, -14.99%) |
| O3/lib4/all mps2-an386 secp160r1 | make_key | 50307→34168 | 0.679190 | 1460→948 (-512, -35.07%) |
| O3/lib4/all mps2-an386 secp192r1 | compute_public | 59946→40588 | 0.677076 | 1436→924 (-512, -35.65%) |
| O3/lib4/all mps2-an386 secp192r1 | shared_secret | 60071→40713 | 0.677748 | 1444→932 (-512, -35.46%) |
| O3/lib4/all mps2-an386 secp192r1 | sign | 67727→48355 | 0.713969 | 1620→1108 (-512, -31.60%) |
| O3/lib4/all mps2-an386 secp192r1 | verify | 62990→44108 | 0.700238 | 1668→1412 (-256, -15.35%) |
| O3/lib4/all mps2-an386 secp192r1 | make_key | 60004→40632 | 0.677155 | 1420→908 (-512, -36.06%) |
| O3/lib4/all mps2-an386 secp224r1 | compute_public | 84769→57589 | 0.679364 | 1444→932 (-512, -35.46%) |
| O3/lib4/all mps2-an386 secp224r1 | shared_secret | 84943→57696 | 0.679232 | 1452→940 (-512, -35.26%) |
| O3/lib4/all mps2-an386 secp224r1 | sign | 95119→67903 | 0.713874 | 1628→1116 (-512, -31.45%) |
| O3/lib4/all mps2-an386 secp224r1 | verify | 92876→64438 | 0.693807 | 1676→1420 (-256, -15.27%) |
| O3/lib4/all mps2-an386 secp224r1 | make_key | 84852→57635 | 0.679242 | 1428→916 (-512, -35.85%) |
| O3/lib4/all mps2-an386 secp256r1 | compute_public | 172997→119192 | 0.688983 | 1444→932 (-512, -35.46%) |
| O3/lib4/all mps2-an386 secp256r1 | shared_secret | 172896→119149 | 0.689137 | 1452→940 (-512, -35.26%) |
| O3/lib4/all mps2-an386 secp256r1 | sign | 186120→132351 | 0.711106 | 1628→1116 (-512, -31.45%) |
| O3/lib4/all mps2-an386 secp256r1 | verify | 178721→125519 | 0.702318 | 1676→1420 (-256, -15.27%) |
| O3/lib4/all mps2-an386 secp256r1 | make_key | 173014→119245 | 0.689222 | 1428→916 (-512, -35.85%) |
| O3/lib4/all mps2-an386 secp256k1 | compute_public | 99222→69593 | 0.701387 | 1468→972 (-496, -33.79%) |
| O3/lib4/all mps2-an386 secp256k1 | shared_secret | 99223→69600 | 0.701450 | 1476→980 (-496, -33.60%) |
| O3/lib4/all mps2-an386 secp256k1 | sign | 112224→82609 | 0.736108 | 1652→1156 (-496, -30.02%) |
| O3/lib4/all mps2-an386 secp256k1 | verify | 108700→77782 | 0.715566 | 1700→1444 (-256, -15.06%) |
| O3/lib4/all mps2-an386 secp256k1 | make_key | 99053→69438 | 0.701019 | 1452→956 (-496, -34.16%) |
| Os/lib2/all microbit secp256r1 | compute_public | 399846→278641 | 0.696871 | 1392→1008 (-384, -27.59%) |
| Os/lib2/all microbit secp256r1 | shared_secret | 399968→278790 | 0.697031 | 1384→1000 (-384, -27.75%) |
| Os/lib2/all microbit secp256r1 | sign | 410886→289690 | 0.705037 | 1480→1096 (-384, -25.95%) |
| Os/lib2/all microbit secp256r1 | verify | 403197→283408 | 0.702902 | 1624→1432 (-192, -11.82%) |
| Os/lib2/all microbit secp256r1 | make_key | 399882→278686 | 0.696921 | 1400→1016 (-384, -27.43%) |
| Os/lib2/all mps2-an386 secp256r1 | compute_public | 330614→228618 | 0.691495 | 1344→984 (-360, -26.79%) |
| Os/lib2/all mps2-an386 secp256r1 | shared_secret | 330656→228701 | 0.691658 | 1328→968 (-360, -27.11%) |
| Os/lib2/all mps2-an386 secp256r1 | sign | 345384→243400 | 0.704723 | 1440→1080 (-360, -25.00%) |
| Os/lib2/all mps2-an386 secp256r1 | verify | 336839→235552 | 0.699301 | 1592→1408 (-184, -11.56%) |
| Os/lib2/all mps2-an386 secp256r1 | make_key | 330669→228684 | 0.691580 | 1352→992 (-360, -26.63%) |

## 补充矩阵：VLI API 开启，仅 P-256

### Object and complete ELF resources

All values are bytes. Parentheses give absolute and percentage changes.

| Configuration / board / curve | uECC.o text | ELF ROM load | ELF static RAM | ELF file (includes debug) |
|---|---:|---:|---:|---:|
| O2/lib2/all microbit secp256r1 | 14240→14196 (-44, -0.31%) | 24068→24020 (-48, -0.20%) | 3576→3576 (+0, +0.00%) | 332120→332016 (-104, -0.03%) |
| O2/lib2/all mps2-an386 secp256r1 | 13772→13776 (+4, +0.03%) | 22944→22944 (+0, +0.00%) | 3576→3576 (+0, +0.00%) | 331356→331332 (-24, -0.01%) |
| O3/lib4/all microbit secp256r1 | 34164→33680 (-484, -1.42%) | 41652→41160 (-492, -1.18%) | 3576→3576 (+0, +0.00%) | 440588→438788 (-1800, -0.41%) |
| O3/lib4/all mps2-an386 secp256r1 | 30068→29644 (-424, -1.41%) | 38376→37948 (-428, -1.12%) | 3580→3580 (+0, +0.00%) | 456516→455332 (-1184, -0.26%) |

### Per-operation virtual ticks and written stack high-water

Each median uses 3 independent QEMU processes × 3 iterations. Ratio = candidate / pre-optimization.

| Configuration / board / curve | Operation | Median ticks before→after | Ratio | Stack bytes before→after (delta, %) |
|---|---|---:|---:|---:|
| O2/lib2/all microbit secp256r1 | compute_public | 390587→272455 | 0.697553 | 1456→944 (-512, -35.16%) |
| O2/lib2/all microbit secp256r1 | shared_secret | 390679→272579 | 0.697706 | 1448→936 (-512, -35.36%) |
| O2/lib2/all microbit secp256r1 | sign | 400470→282352 | 0.705052 | 1624→1112 (-512, -31.53%) |
| O2/lib2/all microbit secp256r1 | verify | 392892→276699 | 0.704262 | 1688→1432 (-256, -15.17%) |
| O2/lib2/all microbit secp256r1 | make_key | 390618→272500 | 0.697613 | 1480→968 (-512, -34.59%) |
| O2/lib2/all mps2-an386 secp256r1 | compute_public | 314525→218801 | 0.695655 | 1420→924 (-496, -34.93%) |
| O2/lib2/all mps2-an386 secp256r1 | shared_secret | 314500→218831 | 0.695806 | 1412→916 (-496, -35.13%) |
| O2/lib2/all mps2-an386 secp256r1 | sign | 327994→232300 | 0.708245 | 1596→1100 (-496, -31.08%) |
| O2/lib2/all mps2-an386 secp256r1 | verify | 319567→225042 | 0.704209 | 1668→1420 (-248, -14.87%) |
| O2/lib2/all mps2-an386 secp256r1 | make_key | 314559→218865 | 0.695784 | 1436→940 (-496, -34.54%) |
| O3/lib4/all microbit secp256r1 | compute_public | 386945→270289 | 0.698520 | 1528→976 (-552, -36.13%) |
| O3/lib4/all microbit secp256r1 | shared_secret | 387013→270384 | 0.698643 | 1536→984 (-552, -35.94%) |
| O3/lib4/all microbit secp256r1 | sign | 396726→280092 | 0.706009 | 1736→1184 (-552, -31.80%) |
| O3/lib4/all microbit secp256r1 | verify | 388960→274167 | 0.704872 | 1744→1472 (-272, -15.60%) |
| O3/lib4/all microbit secp256r1 | make_key | 386964→270330 | 0.698592 | 1528→976 (-552, -36.13%) |
| O3/lib4/all mps2-an386 secp256r1 | compute_public | 172997→119212 | 0.689099 | 1444→948 (-496, -34.35%) |
| O3/lib4/all mps2-an386 secp256r1 | shared_secret | 172896→119168 | 0.689247 | 1452→956 (-496, -34.16%) |
| O3/lib4/all mps2-an386 secp256r1 | sign | 186120→132370 | 0.711208 | 1628→1132 (-496, -30.47%) |
| O3/lib4/all mps2-an386 secp256r1 | verify | 178721→125532 | 0.702391 | 1676→1420 (-256, -15.27%) |
| O3/lib4/all mps2-an386 secp256r1 | make_key | 173014→119264 | 0.689331 | 1428→932 (-496, -34.73%) |

## 附录：与历史原版 541b3a7 的累计对比来源与复现

README 中“表 2”的累计对比**不是一次新的 QEMU 运行**，而是把本次 OPT03 结果与既有的历史上游结果做离线逐项配对，**没有**把两边的 min/max 区间相乘或相除：

- 分子：本次 OPT03 结果，`build/optimization/opt03/{o2,o3,o3-lib4}/results/summary.json` 中 `worktree` 记录的 `ticks_median`（对应 `uECC.c` SHA-256 `bf78fed6…`）。
- 分母：历史上游 `541b3a78026420a3e369c4c9281c396b5e531113` 结果，`build/qemu-bench{,-o3,-o3-lib4}/results/summary.json` 中 `baseline` 记录的 `ticks_median`。
- 配对键为 board、curve、compiler optimization、library optimization、curve configuration 和 op；`-O2`/`-O3` 列的 `library_opt` 在两组中都是本仓库头文件默认值 2（`baseline`/`4d`/`8a` 的 `uECC.h` 第 29–31 行），`-O3`/lib4 列为 4；`compute_public_d1` 与 `verify_negative` 从不进入比值（`541b3a7` 的 `d=1` 已知失败保留在各自的 `failures.csv` 中）。

可比性依据（每一条都可在上述 JSON 中复核）：

- `firmware.json`（`bench.c`、`startup.c`、`stack_probe.S`、链接脚本、`build.json` 的 SHA-256）与 `toolchain.json` 在全部八次运行中完全相同；除 `-DuECC_OPTIMIZATION_LEVEL` 被显式写出（取值等于所测源码自身的头文件默认值）外，`commands.txt` 的编译/链接参数逐项相同。
- 本次运行的“优化前”修订 `8a385c57ae594bf3ccc0b3a61f78bd1baa4d269b` 与历史运行的 `worktree` 修订 `4d2f412db6aecf1dd23adfa45458e5f0b4432a56` 的 `uECC.c` SHA-256 相同（`b2674e16…`），且对全部 160 个可比键（含 `-Os` 的十个键），两者的 `ticks_median`/`ticks_min`/`ticks_max` 与 `stack_peak_max` 逐项完全相等。这说明两次测量会话在同一固定 `-icount shift=0` 模型下给出同一结果，历史 `baseline` 记录可作为同一计量下的分母。
- 因此表 2 的 `r = OPT03 / 541b3a7` 与表 1 的 `r = OPT03 / 8a385c57` 只在分母上不同，两者不能合并，也不能由表 1、表 2 相除反推“8a 相对 541”的比值并当作新测量。

复现方式：上述配对、8a/4d 等价性检查、以及 README 两张表每一格的 min/max 精确值，都是用离线脚本读取这些已记录的 JSON 重新计算的，脚本与输出保存在 `build/optimization/readme-final/`（`analyze.py`、`field-op-counts.txt`、`verify_readme_tables.py`、`verify-tables.txt`）；未重新编译固件，也未重跑 QEMU。`scripts/compare_optimization.py` 保持原样，它要求 `failures.csv` 为空且只接受一对修订版，因此只用于 OPT03 与 8a 的比较，未被用于历史 `541b3a7` 数据（历史运行的 `failures.csv` 含 `541b3a7` 的 `compute_public_d1` 已知失败行）。
