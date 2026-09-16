micro-ecc
=========

[English](README.md) | [简体中文](README.zh_CN.md)

一个面向 8 位、32 位和 64 位处理器的小巧而快速的 ECDH 与 ECDSA 实现。

micro-ecc 的静态版本（即在编译期选定曲线）位于 "static" 分支。

特性
----

 * 固定的椭圆曲线点运算调度，可选随机化（见下文安全说明）。
 * 使用 C 编写，可选提供 AVR、ARM 与 Thumb 平台的 GCC 内联汇编。
 * 支持 8、32 和 64 位架构。
 * 代码体积小。
 * 无动态内存分配。
 * 支持 5 条标准曲线：secp160r1、secp192r1、secp224r1、secp256r1 和 secp256k1。
 * BSD 2-clause 许可证。

使用说明
--------
### 点表示 ###
压缩点采用 http://www.secg.org/sec1-v2.pdf 中定义的标准格式；非压缩点也采用标准格式，但不带 `0x04` 前缀。除 `uECC_decompress()` 之外的所有函数都只接受非压缩点；请在压缩与非压缩点表示之间转换时使用 `uECC_compress()` 和 `uECC_decompress()`。

私钥采用标准格式。

### 使用代码 ###

推荐直接把 uECC 文件复制（或建立符号链接）到你的项目中，然后 `#include "uECC.h"` 即可使用 micro-ecc 的函数。

在 Arduino 中使用时，可以通过 Library Manager 下载 micro-ecc（**Sketch**=>**Include Library**=>**Manage Libraries**）。随后就可以像使用其他任何 Arduino 库一样使用 uECC（uECC 会出现在 **Sketch**=>**Import Library** 子菜单中）。

每个函数的文档见 uECC.h。

### 使用 Xmake 构建与测试 ###

构建 `microecc` 静态库：

```sh
xmake f -m release -y
xmake
```

构建并运行 C 测试与 C++ 兼容性测试：

```sh
xmake build -a
xmake test
```

Xmake 会递归发现 `test/` 下的 `.c` 和 `.cc` 测试文件，并把子目录名计入目标名。
测试始终可用，但从默认构建中排除。它们的依赖直接声明，并在配置阶段解析；
`microecc` 库本身没有任何第三方依赖。

C++ 测试共用 `test/main.hpp` 中的 GoogleTest 入口。Crypto++ 互操作目标链接
Crypto++ 和 fmt；边界回归目标链接 Crypto++，并使用启用可选 VLI API 的单独库构建。
OpenSSL 互操作目标链接 OpenSSL 3 和 fmt。原有的 C 测试不需要这些包中的任何一个。

这些测试套件覆盖密钥生成、公钥边界情况（`d=1,n-1,n-2`）、ECDH、
双向签名互操作、RFC 6979 签名向量，以及 5,000 轮签名/验签压力测试。
Crypto++ 外部签名套件由于签名分量宽度而跳过 secp160r1；OpenSSL 套件
覆盖 secp192r1、secp224r1、secp256r1 和 secp256k1。

在 1、4、8 字节字长以及两种 API 字节序下运行边界回归：

```sh
python3 scripts/test_matrix.py
# GCC/Clang：额外进行内存/未定义行为检查与单曲线构建
python3 scripts/test_matrix.py --sanitize --single-curves
```

矩阵变体使用相互隔离的配置目录，日志位于 `build/matrix/` 下，
不会改动常规的 Xmake 配置。字长变体在主机上运行；
它们并不验证真实硬件上的 ARM/AVR 汇编。较旧的互操作套件假定使用全部曲线
和默认的大端 API；定制曲线/字节序的构建请使用边界回归目标。

在 QEMU 下运行裸机交叉编译基准测试：

```sh
# 默认：secp256r1 × 两块板 × baseline/mid/current，-O2，重复 3 次
python3 scripts/bench_qemu.py
# 完整矩阵，-Os 体积对比
python3 scripts/bench_qemu.py --curves all --opt O2
python3 scripts/bench_qemu.py --curves secp256r1 --opt Os
# 激进优化：-O3，以及 -O3 配合 uECC_OPTIMIZATION_LEVEL=4
python3 scripts/bench_qemu.py --curves all --opt O3
python3 scripts/bench_qemu.py --curves all --opt O3 --uecc-opt 4
python3 scripts/test_bench_qemu.py   # 协议/聚合回归测试
```

运行器会把每个修订版的源码从 git 导出到 `build/qemu-bench/`，
用相同标志为每个修订版编译 `bench/qemu/`，把每个组合作为多个相互独立的
QEMU 进程运行，并在该目录下写出 JSON/CSV/Markdown 结果。
`--uecc-opt N` 设置库的 `uECC_OPTIMIZATION_LEVEL`，
`--curve-config single` 把构建限制为被测曲线；编译器优化、库优化和曲线配置
都会记录在每个构建路径和报告行中。这些数值来自 QEMU 模拟，并非硅片实测；
方法学、局限与结果见 [`docs/qemu-performance.md`](docs/qemu-performance.md)。

### 性能开销 ###

下表量化当前修订版（`worktree`，HEAD `4d2f412db6ae`）相对历史上游
`baseline`（`541b3a7`）的模拟 tick 开销。`r` 为同一 board、curve、编译器优化、
库优化、曲线配置和操作下 `worktree` ticks 除以原版 ticks 的比值，
额外开销为 `(r - 1) * 100%`，因此 `+100%` 表示 ticks 翻倍。

| 操作 | `-O2` / lib2 / all | `-O3` / lib2 / all | `-O3` / lib4 / all |
| --- | --- | --- | --- |
| `compute_public` | 1.810–2.004×（+81.0%–+100.4%） | 1.811–2.015×（+81.1%–+101.5%） | 1.811–2.114×（+81.1%–+111.4%） |
| `shared_secret` | 1.811–2.007×（+81.1%–+100.7%） | 1.812–2.016×（+81.2%–+101.6%） | 1.812–2.115×（+81.2%–+111.5%） |
| `sign` | 1.751–1.922×（+75.1%–+92.2%） | 1.745–1.925×（+74.5%–+92.5%） | 1.711–1.925×（+71.1%–+92.5%） |
| `verify` | 1.644–1.707×（+64.4%–+70.7%） | 1.646–1.707×（+64.6%–+70.7%） | 1.649–1.716×（+64.9%–+71.6%） |
| `make_key` | 1.809–2.003×（+80.9%–+100.3%） | 1.811–2.014×（+81.1%–+101.4%） | 1.811–2.114×（+81.1%–+111.4%） |

三列对应三套完整五曲线配置（编译器 `-O2` 且 `uECC_OPTIMIZATION_LEVEL=2`；
编译器 `-O3` 且库为默认级别；编译器 `-O3` 且 `uECC_OPTIMIZATION_LEVEL=4`）。
每格为该配置下、该操作 **10** 个配对（2 块板 × 5 条曲线）的观测范围，
不是单条曲线，也不是人为挑出的极值。每列都以该列同配置的原版为分母，
因此不能据列间倍数直接比较各优化配置的绝对速度：更高的优化级别可能让
两版都更快，而 `worktree`/`baseline` 比值仍会上升。绝对 ticks 与速度取舍
见 `docs/qemu-performance.md`。

数值是固定 `-icount shift=0,align=off,sleep=off` 下 QEMU 模拟的 SysTick ticks，
**不是**实机周期，**不是**时延或吞吐，`+X%` **不是**吞吐性能下降百分比。
每格覆盖该配置的固定稠密向量（3 个独立 QEMU 进程 × 每进程 3 次迭代），
是观测范围，不是全输入平均，也不是最坏上限。只比较双方都校验成功的普通操作；
原版 `d=1` 的已知失败（`compute_public_d1`）不计入任何比值。全五曲线均编译启用，
M4 的 `uECC_OPTIMIZATION_LEVEL=4` 路径因此生效；M0 上该级别不额外生效。
倍数四舍五入保留 3 位，百分比保留 1 位。完整逐格数据、代码体积、栈数据
以及 secp256r1 的 `-Os` 结果见 [`docs/qemu-performance.md`](docs/qemu-performance.md)。

#### 性能开销的主要来源 ####

本段是对上表倍数的源码层解释，不是逐指令 profile。`baseline` 使用 co-Z Montgomery
阶梯，每个标量位的循环体是 `XYcZ_addC()` 加 `XYcZ_add()`；当前修订版改用以 Jacobian
坐标统一处理、按位用掩码选择的完整点运算，并新增显式输入校验。计时区域就是库函数
调用本身（`bench/qemu/bench.c` 中的 `op->fn()`），因此库内的新校验计入开销，
而测试框架的输出比对与报告不计入。

| 入口 | 源码层的增量来源 |
| --- | --- |
| `compute_public`、`shared_secret`、`make_key`、`sign` | 每个标量位先做一次外层 `jacobian_double()`，再做一次 `jacobian_add_mixed()`；后者内部还会无条件计算一次 `jacobian_double()` 候选，并算出通用加法以及 P+P、P+(-P)、O+Q、P+O 各分支后用掩码选择。因此并不是简单的“每位一次倍点加一次加法”。 |
| `verify` | 由 Shamir 技巧（预计算 `G+Q`，每位至多一次查表加法、循环长度随标量变化）改为固定全宽度的联合循环，可能分别对 `G` 和 `Q` 各做一次 mixed 加法，即每位最多两次加法、且每次加法内部还带一个倍点候选；`Q=±G` 与中间无穷远点被显式处理。 |
| `shared_secret`、`verify` | `shared_secret` 新增私钥范围检查以及对对方点的 `uECC_valid_point()` 检查；`verify` 新增对公钥的 `uECC_valid_point()` 检查。 |
| `sign` | 新增私钥范围校验，补齐 `r` 对 `n` 取模约减及约减后的非零检查，并新增零 `s` 拒绝；原版已有 nonce 范围校验与零 `X` 检查。 |

原版阶梯每位为 5 次 `modSquare_fast` 和 9 次 `modMult_fast` 调用
（`XYcZ_addC()` 为 5M+3S，`XYcZ_add()` 为 4M+2S）；当前
`jacobian_add_mixed()` 本身就已包含 3 次 `modSquare_fast` 和 8 次 `modMult_fast`
及一次倍点，尚不计外层倍点与掩码选择。这些额外域运算与完整的异常处理，
是源码上可以确认的结构性增量。

若按每个主循环位统计这些高层域乘/平方调用：原版为 14（9M+5S）；当前 a=-3 曲线为
16M+11S = 27（两次各 4M+4S 的 `jacobian_double()`，加通用 `jacobian_add_mixed()` 的
8M+3S），secp256k1 为 14M+11S = 25（`double_jacobian_secp256k1` 为 3M+4S）；
由于 `uECC_SQUARE_FUNC=0` 使每次平方就是一次 `uECC_vli_modMult_fast` 调用，
S 记为一次 M。每位 14 → 27（secp256k1 为 14 → 25）说明主循环域运算近乎翻倍；
但不能据调用数推算计时比例或贡献率。它只是主循环的源码调用数：
不含初始化、`jacobian_from_affine()`、`jacobian_to_affine()` 与模逆，也未计入
模加/模减与掩码选择，既不是硬件周期数，也不是上表耗时的分项占比。

- 额外校验确实是被计时的库内工作，但没有逐项消融把它与点运算改写分开，因此不给出占比，也不声称单一原因主导。五条操作里 `verify` 的倍数最小（1.64–1.72×），所以不能把 1.6–2.x 的全部成本都归因于输入校验。
- 更多的 `JacobianPoint` 局部变量、临时数组、掩码选择与拷贝会增加栈占用与数据搬运；记录的 `O2`/`lib2` 构建里 `uECC` 代码体积与最大单帧也大于 `baseline`（见 [`docs/qemu-performance.md`](docs/qemu-performance.md)）。寄存器 spill 与访存的具体贡献只是**可能**原因，**没有单独 profile**，不能当作已测归因。
- 边界修复把“仅异常路径才触发”的回退（`mid` 修订版针对问题标量的 `binary_double_and_add()`）改成统一路径，正常的有效输入也要承担完整候选成本，这正是普通输入基准出现回归的原因。把完整处理称为“主要来源”是源码结构的判断，不是逐项硬件 cycle profile。
- 本表不覆盖 `uECC_sign_deterministic`：RFC 6979 的 HMAC/nonce 规范化不是这张普通 `sign` 表开销的解释。原生小端打包修复同样不是这些数值的来源，因为基准构建用的是默认大端（`uECC_VLI_NATIVE_LITTLE_ENDIAN=0`）。计时区域之外的校验与输出属于测试框架，不是库开销。
- 保留结论：固定的点运算调度不等于整体恒定时间；也不得为提速恢复不完整点运算
  （co-Z 阶梯在退化点上的失败）或变量时间的秘密标量回退。要得到准确占比，需要在保持正确性等价的前提下做更细的 profiling 或消融；本段不新增上表以外的绝对性能数字。

### 兼容性与安全说明 ###

所有标量乘法入口都使用相同的固定的椭圆曲线点运算调度。每一位都会计算倍点和加法两个
候选值，并用掩码进行选择。相等点、相反点和无穷远点都会被显式处理；
不存在针对异常私钥标量的回退路径，也不存在按标量索引的点表。
配置了 RNG 时会保留随机的初始 Jacobian 坐标。
验签无需依赖存在边界缺陷的 co-Z 预计算，即可处理 `Q=G`、`Q=-G` 以及中间结果为无穷远点的情况。
ECDH 和验签会拒绝无效公钥点。

**这并不构成整体恒定时间保证。** 域运算、曲线约减、倍点内部逻辑和模逆
仍然具有数据相关行为，编译器生成的代码也没有经过恒定时间审计。
密钥/nonce 校验和签名重试同样会使 API 的总工作量发生变化。在没有 RNG 时，
坐标盲化和逆元盲化都不可用。通过功能测试、ASan 或 UBSan
并不能证明具备抵抗时序、缓存、功耗或故障攻击的能力。当需要这些性质时，
请使用经过独立审计的实现；签名 nonce 一旦泄露就可能危及长期私钥。
更完整的点运算也会增加栈占用和执行时间；部署前请在真实 MCU/工具链上实测这两项。

确定性签名现在使用 RFC 6979 的 `int2octets`、`bits2octets` 以及大端候选值解码。
**其输出与先前的 RFC-6979-like 算法不同。** 原生小端模式只改变公开 API 的
字节序；HMAC 输入和哈希回调输出仍使用规范的 RFC/摘要八位字节编码。
RNG 失败会中止签名，而不会静默地改用另一个确定性 nonce。
secp160r1 签名格式仍然是两个 20 字节分量；`s` 需要 21 字节的候选值会被重试，
因此该格式无法表示所有标准 secp160r1 签名。

字节 API 缓冲区仍然紧凑排列，无需按字填充，包括 21 字节的 secp160r1 私钥
和 20/28 字节坐标。解压缩保留其遗留的 void API：它不做校验。
在会校验的 ECDH/验签 API 之外使用不可信的解压缩点时，
请先调用 `uECC_valid_public_key()`。

### 编译说明 ###

 * 只要支持 stdint.h 的 C/C++ 编译器都应能编译（包括 Visual Studio 2013）。
 * 若要修改任何 uECC 编译期选项的默认值（例如 `uECC_OPTIMIZATION_LEVEL`），必须在你的 Makefile 或类似位置修改，以便 uECC.c 以所需取值编译（即用 `-DuECC_OPTIMIZATION_LEVEL=3` 或类似方式编译 uECC.c）。
 * 为 Thumb-1 平台编译时，必须使用 GCC 选项 `-fomit-frame-pointer`（使用 `-O1` 或更高级别编译时默认启用）。
 * 为 ARM/Thumb-2 平台编译且 `uECC_OPTIMIZATION_LEVEL` >= 3 时，必须使用 GCC 选项 `-fomit-frame-pointer`（使用 `-O1` 或更高级别编译时默认启用）。
 * 为 AVR 编译时，必须启用优化（使用 `-O1` 或更高级别编译）。
 * 为 Windows 构建时，需要链接 `advapi32.lib` 系统库。
