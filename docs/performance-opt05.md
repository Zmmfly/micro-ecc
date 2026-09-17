# OPT05：栈优先的投影验签与按配置代码特化

本轮以 OPT04 提交 `bb4b3d858c52c45c3942fb06d26e94c8c0bb3e95` 为直接基线。
优先不增加被测栈，代码体积为次级约束；不以关闭校验、曲线或既有功能换取速度。
这不是全局性能最优或全输入资源上界的声明，也不能把本报告的区间端点与 OPT04 的区间直接相加。

## 冻结输入

| 项目 | SHA-256 |
|---|---|
| 基线 `uECC.c` | `605c99d2fc9f760449cb832afbd115c36997208a4afbe18583b9a1f19a70df82` |
| 候选 `uECC.c` | `f425a0ac72d275a4cf384d075338081525b80710633b4540cd54b01e0379129e` |
| 候选 `test/edge_cases.cc` | `71ae80ec718c70b648918f5291f3db5fe960d3333c7551ad8855a347b8fcf865` |

测量在提交前以 `worktree` 标签导出，前后哈希均核对一致。结果来自
`build/opt05-final/perf/compare/{non-vli,vli1}/paired.json`；独立复核为
`build/opt05-final/parent-audit.json`。旧候选数据没有覆盖或混入最终结果。

## 最终结果

共 108 次构建、324 个独立 QEMU 进程、270 个操作配对、54 个资源配置。
全部正确性与重复一致性检查通过，静态 RAM 不变。

| 操作 | 配对数 | ticks 减少范围 | 更快 / 相同 / 更慢 |
|---|---:|---:|---:|
| 公钥计算 | 54 | 0–0.136292% | 20 / 34 / 0 |
| ECDH | 54 | 0–0.133285% | 22 / 32 / 0 |
| 签名 | 54 | −0.000350%–0.113683% | 20 / 33 / 1 |
| 验签 | 54 | **0.770488%–3.699805%** | **54 / 0 / 0** |
| 密钥生成 | 54 | −0.000907%–0.136114% | 22 / 29 / 3 |

负的“减少”表示实测增加，不能把这一轮描述成所有操作都变快。合计 138 项更快、128 项相同、4 项更慢。

- **栈写入高水位：109 项下降、161 项相同、0 项增长，变化 −40…0 B。**
- 对象 `uECC.o` text 增长 106…1940 B；最大比例为 **6.190%**，
  M4/secp160r1/O3/lib2/all：31340→33280 B。
- 完整 ELF ROM load 增长 104…1944 B；最大比例为 **4.953%**，
  M4/secp256k1/O3/lib2/all：39168→41108 B（该格 +1940 B）。
  最大字节增长和最大百分比不必来自同一单元。
- ELF 静态 RAM 在全部 54 个配置中均不变。库中没有新增堆分配或大型点表。

这是有意接受代码增长的取舍：让部分被测路径栈更小，验签更快，而不是继续把原先约 3% 的代码参考预算作为硬门槛。
但特化带给其他操作的速度收益较小，不能把这次代码增长包装成大幅通用加速。

### 四个增加 1 tick 的单元

| 板 / 曲线 / 配置 | 操作 | 基线→候选 |
|---|---|---:|
| M0 / secp192r1 / O2/lib2/all | make_key | 110249→110250 |
| M0 / secp224r1 / O2/lib2/all | make_key | 167465→167466 |
| M0 / secp256r1 / Os/lib2/all | sign | 285753→285754 |
| M0 / secp224r1 / O2/lib2/single | make_key | 164332→164333 |

它们处于单 tick 的幅度，最大约 +0.000907%。本报告保留这些差异，不宣称它们被证实只是噪声或已经逐条完成机器指令归因。

## 实现与数学边界

### 省去验签最后一次仿射转换

原路径把最终 Jacobian 点转为仿射，再比较 `x mod n == r`。新路径在 Z≠0 时直接比较：

```text
X = r·Z² mod p
或（仅在可达时）X = (r+n)·Z² mod p
```

所有支持曲线均满足 `p < 2n`，且规范仿射 x∈[0,p)，因此这两个候选完备。
`r` 在进入辅助函数前已通过 `0<r<n` 校验，并按曲线公开字节格式解码。

保护条件不能被普通随机向量代替：

1. 无穷远 Z=0 必须拒绝。
2. `r>=p` 必须拒绝，否则 secp160r1 的 `p<=r<n` 可能被模 p 运算错误映射到小横坐标。
3. `nnw>nw` 时不能把 n 截断到域字宽形成伪候选；该情形出现在 secp160r1 的 1/4 字节字配置。
4. `r+n` 的存储进位与 `r+n>=p` 都必须拒绝。n>=p 的值检查另外提供无需计算第二候选的短路。

`jacobian_x_matches_r` 复用原有 `result` 缓冲的前、后各 nw 字保存 Z² 和乘积；G+Q 的最后一次使用已在循环内结束。
`r` 只在局部被更新，原签名字节不变。没有新增数组。

直接把这一逻辑放进 `uECC_verify` 的首版虽然更快，却让临时乘积扩张其持续存活的栈帧，P-256 筛选中栈增加 56–64 B，因此被拒。
最终采用不内联的辅助函数，让乘法临时区只在尾部调用期间存活，不与混合加法峰值叠加。
仍保留 Shamir 预计算 G+Q 所需的仿射转换，以及 s 的模逆；并非去掉验签中所有模逆。

### 只在适宜配置允许混合加法特化

`jacobian_add_mixed` 始终请求不内联。在支持 `noclone` 的编译器上：

- VLI=1 保留 `noclone`，避免完整 VLI 支持配置中已测得的栈回退。
- VLI=0 允许编译器特化有界路径，付出额外代码，换取部分路径少用栈及少量速度收益。

无条件去掉 `noclone` 的实验在 VLI=1/M0/P-256 验签产生 +8 B 栈和少量 tick 回退，因此没有直接采用。
新投影比较辅助函数独立保留不内联/不克隆提示。所有这些条件均由编译配置决定，不由秘密标量决定；不支持相应属性的编译器保留同一算术语义。
资源数字仅针对实测工具链，不能推广成所有编译器的保证。

### 未合入的模逆批处理

另外验证了三种批量归一化偶数操作数的模逆候选，其数学差分与独立参考检查通过，但最终均未合入：

| 候选 | M0/O2 独立调用栈变化 | M4/O2 独立调用栈变化 |
|---|---:|---:|
| v1：四处批移位 | 0 | +8 B |
| v2：共用归一化块 | +8 B | +16 B |
| v3：v1 强制内联更新器 | +8 B | 0 |

五项整操作的高水位会被其他调用的峰值遮住，最初看不出这些增长；因此补了直接调用模逆的 paint/scan 检查。
最终版本的模逆算法没有改动，也复跑了独立调用检查：两板、O2/O3、lib2/lib4、VLI 与内部两种模式，共 16 个基线/候选配对（32 个构建运行单元），栈深度全部相同。
M0 O2/O3 为 264/312 B，M4 为 236/236 B；这只涵盖该 probe 的 p/n/零输入，不是全输入最坏栈证明。

## 边界回归与验证

新增三个 TEST，保留原有 18 个 TEST。用 Crypto++ 解压指定横坐标得到合法点 R，再令
`s=1, e=0, Q=[r⁻¹ mod n]R`，使验签计算确实到达 R。这样无需随机碰撞即可在 API 层命中罕见分支。

| 场景 | 构造 / 预期 |
|---|---|
| 低、高合法候选 | x=t、r=t；或 x=n+t<p、r=t。都必须接受 |
| 第二候选越域 | x=t、r=p−n+t，r+n=p+t。必须拒绝 |
| 第二候选进位 | r=n−j，x=(r+n) mod 存储基数。必须拒绝 |
| secp160r1 r>=p | x=t、r=p+t。必须拒绝 |
| 截断阶伪候选 | nnw>nw 时 x=(n mod 存储基数)+t、r=t。必须拒绝 |

点与期望值来自 Crypto++，不是被测库。最多扫描 512 个候选只为找到二次剩余；找不到即断言失败。
不适用的字宽/曲线组合被显式计数。删除高候选或四类关键保护的五个变异版本均被相应用例捕获。

最终冻结源码上实际执行：

- `xmake build -a` 成功，`xmake test` 10/10 测试目标通过，默认 edge_cases 21/21 通过。
- `python3 scripts/test_matrix.py --sanitize --single-curves`：36 配置通过，600 用例通过、156 按曲线条件跳过，无 sanitizer 诊断；跳过不计为通过。
- Word4/native0/all 下四个补充 sanitizer 配置（opt0、square1、opt0+square1、禁压缩点），各 21/21 通过。
- Clang C 核心、G++ 参考测试：Word1/4/8、VLI=1/native0/all 各 21/21 通过。
- GCC/Clang × Word1/4/8，C99/O2/VLI=1，`-Wall -Wextra` 编译诊断与基线逐条相同。仍有既有未使用参数及 GCC 可能未初始化诊断，不宣称 `-Werror` 通过。
- 基准工具协议 50 项测试通过；独立审查未发现阻断性缺陷。

日志位于 `build/opt05-final/{validation/final-functional,clang,compile,inverse-standalone}`，以及 `protocol.log`。
完整性能数据见 `perf/`，被拒候选保存在 `build/opt05-inverse/`、`build/opt05-projective/`、`build/opt05-clone/`，未与最终结果混用。

## 方法、复现与限制

ARM GCC 14.2.1、GNU size 2.45.50、QEMU 10.2.1；M0=`microbit`，M4=`mps2-an386`。
性能矩阵为 Word4/native0/square0；all 编译启用五曲线，single 只启用被测曲线。
前五组各测双板五曲线：O2/lib2/all、O3/lib2/all、O3/lib4/all、Os/lib2/all、O2/lib2/single。
后两组只测双板 P-256，VLI=1 的 O2/lib2/all 与 O3/lib4/all。

每个中位数取自 3 个独立 QEMU 进程×每进程 3 次迭代。工具检查跨进程重复一致性；各次迭代的 tick 不必完全相等。
数值是 `-icount shift=0,align=off,sleep=off` 下的虚拟 SysTick ticks，不是直接指令计数、真实 MCU 周期或实机吞吐率。
栈为 paint/scan 测得的 written-stack 高水位，不是 `.su` 单函数帧，也不涵盖未写区域或所有输入的最坏栈。
对象 text、ELF ROM=text+data、静态 RAM=data+bss 分别统计；ELF 文件大小含调试信息，不是 Flash 占用。
VLI=1 性能补充的计时操作仍是表中五项，并非专门对 `uECC_point_mult` 计时。

确认当前源码哈希与本文一致后，可用以下命令在新目录重测，不覆盖冻结数据：

```sh
B=bb4b3d858c52c45c3942fb06d26e94c8c0bb3e95
OUT=build/opt05-reproduce
for spec in 'O2 2 all o2' 'O3 2 all o3' 'O3 4 all o3-lib4' 'Os 2 all os' 'O2 2 single single'; do
    set -- $spec
    python3 scripts/bench_qemu.py --revisions "$B,worktree" --boards all --curves all \
      --opt "$1" --uecc-opt "$2" --curve-config "$3" --repeat 3 --iterations 3 --out "$OUT/$4"
done
python3 scripts/bench_qemu.py --revisions "$B,worktree" --boards all --curves secp256r1 \
  --opt O2 --uecc-opt 2 --curve-config all --repeat 3 --iterations 3 \
  --extra-cflag=-DuECC_ENABLE_VLI_API=1 --out "$OUT/vli-o2"
python3 scripts/bench_qemu.py --revisions "$B,worktree" --boards all --curves secp256r1 \
  --opt O3 --uecc-opt 4 --curve-config all --repeat 3 --iterations 3 \
  --extra-cflag=-DuECC_ENABLE_VLI_API=1 --out "$OUT/vli-o3"
python3 scripts/compare_optimization.py --before "$B" --out "$OUT/paired" \
  "$OUT/o2" "$OUT/o3" "$OUT/o3-lib4" "$OUT/os" "$OUT/single"
python3 scripts/compare_optimization.py --before "$B" --out "$OUT/paired-vli" \
  "$OUT/vli-o2" "$OUT/vli-o3"
```

公开 API、ABI、曲线、序列化、RFC 6979 输出、签名守卫及 RNG 行为未改；私有标量仍保持既有固定点级调度。
这不是端到端恒定时间证明。未做实机、AVR/MSVC、LTO、侧信道或全宏组合性能验证；没有 RNG 时的盲化限制不变。
保留历史报告及其基线，不把不同阶段的范围端点拼成“累计加速”。

<!-- BEGIN PAIRED TABLES -->

## 完整配对表：VLI=0：250 操作配对 / 50 资源配置

## Object and complete ELF resources

All values are bytes. Parentheses give absolute and percentage changes.

| Configuration / board / curve | uECC.o text | ELF ROM load | ELF static RAM | ELF file (includes debug) |
|---|---:|---:|---:|---:|
| O2/lib2/all microbit secp160r1 | 13276→13472 (+196, +1.48%) | 23552→23748 (+196, +0.83%) | 3576→3576 (+0, +0.00%) | 323644→325476 (+1832, +0.57%) |
| O2/lib2/all microbit secp192r1 | 13276→13472 (+196, +1.48%) | 23468→23664 (+196, +0.84%) | 3576→3576 (+0, +0.00%) | 323648→325484 (+1836, +0.57%) |
| O2/lib2/all microbit secp224r1 | 13276→13472 (+196, +1.48%) | 24184→24380 (+196, +0.81%) | 3576→3576 (+0, +0.00%) | 323676→325512 (+1836, +0.57%) |
| O2/lib2/all microbit secp256r1 | 13276→13472 (+196, +1.48%) | 23748→23944 (+196, +0.83%) | 3576→3576 (+0, +0.00%) | 323604→325440 (+1836, +0.57%) |
| O2/lib2/all microbit secp256k1 | 13276→13472 (+196, +1.48%) | 23464→23660 (+196, +0.84%) | 3576→3576 (+0, +0.00%) | 323608→325444 (+1836, +0.57%) |
| O2/lib2/all mps2-an386 secp160r1 | 12876→13056 (+180, +1.40%) | 22580→22760 (+180, +0.80%) | 3576→3576 (+0, +0.00%) | 322852→324360 (+1508, +0.47%) |
| O2/lib2/all mps2-an386 secp192r1 | 12876→13056 (+180, +1.40%) | 22516→22696 (+180, +0.80%) | 3576→3576 (+0, +0.00%) | 322860→324372 (+1512, +0.47%) |
| O2/lib2/all mps2-an386 secp224r1 | 12876→13056 (+180, +1.40%) | 23260→23440 (+180, +0.77%) | 3576→3576 (+0, +0.00%) | 322884→324392 (+1508, +0.47%) |
| O2/lib2/all mps2-an386 secp256r1 | 12876→13056 (+180, +1.40%) | 22780→22960 (+180, +0.79%) | 3576→3576 (+0, +0.00%) | 322812→324320 (+1508, +0.47%) |
| O2/lib2/all mps2-an386 secp256k1 | 12876→13056 (+180, +1.40%) | 22380→22560 (+180, +0.80%) | 3576→3576 (+0, +0.00%) | 322816→324324 (+1508, +0.47%) |
| O3/lib2/all microbit secp160r1 | 31188→32328 (+1140, +3.66%) | 41412→42540 (+1128, +2.72%) | 3576→3576 (+0, +0.00%) | 427964→439712 (+11748, +2.75%) |
| O3/lib2/all microbit secp192r1 | 31188→32328 (+1140, +3.66%) | 41264→42392 (+1128, +2.73%) | 3576→3576 (+0, +0.00%) | 428020→439768 (+11748, +2.74%) |
| O3/lib2/all microbit secp224r1 | 31188→32328 (+1140, +3.66%) | 43536→44664 (+1128, +2.59%) | 3576→3576 (+0, +0.00%) | 428128→439876 (+11748, +2.74%) |
| O3/lib2/all microbit secp256r1 | 31188→32328 (+1140, +3.66%) | 41656→42784 (+1128, +2.71%) | 3576→3576 (+0, +0.00%) | 428044→439792 (+11748, +2.74%) |
| O3/lib2/all microbit secp256k1 | 31188→32328 (+1140, +3.66%) | 41480→42608 (+1128, +2.72%) | 3576→3576 (+0, +0.00%) | 428108→439856 (+11748, +2.74%) |
| O3/lib2/all mps2-an386 secp160r1 | 31340→33280 (+1940, +6.19%) | 39640→41580 (+1940, +4.89%) | 3580→3580 (+0, +0.00%) | 430792→444452 (+13660, +3.17%) |
| O3/lib2/all mps2-an386 secp192r1 | 31340→33280 (+1940, +6.19%) | 39544→41484 (+1940, +4.91%) | 3580→3580 (+0, +0.00%) | 430832→444484 (+13652, +3.17%) |
| O3/lib2/all mps2-an386 secp224r1 | 31340→33280 (+1940, +6.19%) | 42528→44472 (+1944, +4.57%) | 3580→3580 (+0, +0.00%) | 431036→444696 (+13660, +3.17%) |
| O3/lib2/all mps2-an386 secp256r1 | 31340→33280 (+1940, +6.19%) | 39872→41812 (+1940, +4.87%) | 3580→3580 (+0, +0.00%) | 430868→444528 (+13660, +3.17%) |
| O3/lib2/all mps2-an386 secp256k1 | 31340→33280 (+1940, +6.19%) | 39168→41108 (+1940, +4.95%) | 3580→3580 (+0, +0.00%) | 430936→444596 (+13660, +3.17%) |
| O3/lib4/all microbit secp160r1 | 31188→32328 (+1140, +3.66%) | 41412→42540 (+1128, +2.72%) | 3576→3576 (+0, +0.00%) | 427964→439712 (+11748, +2.75%) |
| O3/lib4/all microbit secp192r1 | 31188→32328 (+1140, +3.66%) | 41264→42392 (+1128, +2.73%) | 3576→3576 (+0, +0.00%) | 428020→439768 (+11748, +2.74%) |
| O3/lib4/all microbit secp224r1 | 31188→32328 (+1140, +3.66%) | 43536→44664 (+1128, +2.59%) | 3576→3576 (+0, +0.00%) | 428128→439876 (+11748, +2.74%) |
| O3/lib4/all microbit secp256r1 | 31188→32328 (+1140, +3.66%) | 41656→42784 (+1128, +2.71%) | 3576→3576 (+0, +0.00%) | 428044→439792 (+11748, +2.74%) |
| O3/lib4/all microbit secp256k1 | 31188→32328 (+1140, +3.66%) | 41480→42608 (+1128, +2.72%) | 3576→3576 (+0, +0.00%) | 428108→439856 (+11748, +2.74%) |
| O3/lib4/all mps2-an386 secp160r1 | 27968→28752 (+784, +2.80%) | 37936→38728 (+792, +2.09%) | 3580→3580 (+0, +0.00%) | 444488→454596 (+10108, +2.27%) |
| O3/lib4/all mps2-an386 secp192r1 | 27968→28752 (+784, +2.80%) | 37840→38632 (+792, +2.09%) | 3580→3580 (+0, +0.00%) | 444520→454628 (+10108, +2.27%) |
| O3/lib4/all mps2-an386 secp224r1 | 27968→28752 (+784, +2.80%) | 40160→40952 (+792, +1.97%) | 3580→3580 (+0, +0.00%) | 444704→454812 (+10108, +2.27%) |
| O3/lib4/all mps2-an386 secp256r1 | 27968→28752 (+784, +2.80%) | 38168→38960 (+792, +2.08%) | 3580→3580 (+0, +0.00%) | 444568→454676 (+10108, +2.27%) |
| O3/lib4/all mps2-an386 secp256k1 | 27968→28752 (+784, +2.80%) | 37664→38456 (+792, +2.10%) | 3580→3580 (+0, +0.00%) | 444636→454744 (+10108, +2.27%) |
| Os/lib2/all microbit secp160r1 | 9202→9322 (+120, +1.30%) | 16468→16592 (+124, +0.75%) | 3576→3576 (+0, +0.00%) | 254428→255056 (+628, +0.25%) |
| Os/lib2/all microbit secp192r1 | 9202→9322 (+120, +1.30%) | 16408→16532 (+124, +0.76%) | 3576→3576 (+0, +0.00%) | 254372→255004 (+632, +0.25%) |
| Os/lib2/all microbit secp224r1 | 9202→9322 (+120, +1.30%) | 16928→17052 (+124, +0.73%) | 3576→3576 (+0, +0.00%) | 254460→255092 (+632, +0.25%) |
| Os/lib2/all microbit secp256r1 | 9202→9322 (+120, +1.30%) | 16692→16816 (+124, +0.74%) | 3576→3576 (+0, +0.00%) | 254388→255020 (+632, +0.25%) |
| Os/lib2/all microbit secp256k1 | 9202→9322 (+120, +1.30%) | 16400→16524 (+124, +0.76%) | 3576→3576 (+0, +0.00%) | 258044→258676 (+632, +0.24%) |
| Os/lib2/all mps2-an386 secp160r1 | 9012→9118 (+106, +1.18%) | 16180→16284 (+104, +0.64%) | 3576→3576 (+0, +0.00%) | 251080→251832 (+752, +0.30%) |
| Os/lib2/all mps2-an386 secp192r1 | 9012→9118 (+106, +1.18%) | 16136→16240 (+104, +0.64%) | 3576→3576 (+0, +0.00%) | 251028→251780 (+752, +0.30%) |
| Os/lib2/all mps2-an386 secp224r1 | 9012→9118 (+106, +1.18%) | 16640→16748 (+108, +0.65%) | 3576→3576 (+0, +0.00%) | 251116→251868 (+752, +0.30%) |
| Os/lib2/all mps2-an386 secp256r1 | 9012→9118 (+106, +1.18%) | 16420→16524 (+104, +0.63%) | 3576→3576 (+0, +0.00%) | 251044→251796 (+752, +0.30%) |
| Os/lib2/all mps2-an386 secp256k1 | 9012→9118 (+106, +1.18%) | 16056→16160 (+104, +0.65%) | 3576→3576 (+0, +0.00%) | 251100→251852 (+752, +0.30%) |
| O2/lib2/single microbit secp160r1 | 9624→9832 (+208, +2.16%) | 23456→23664 (+208, +0.89%) | 3576→3576 (+0, +0.00%) | 297740→299576 (+1836, +0.62%) |
| O2/lib2/single microbit secp192r1 | 9400→9608 (+208, +2.21%) | 23236→23444 (+208, +0.90%) | 3576→3576 (+0, +0.00%) | 293272→295140 (+1868, +0.64%) |
| O2/lib2/single microbit secp224r1 | 10168→10376 (+208, +2.05%) | 23996→24204 (+208, +0.87%) | 3576→3576 (+0, +0.00%) | 302924→304796 (+1872, +0.62%) |
| O2/lib2/single microbit secp256r1 | 9772→9968 (+196, +2.01%) | 23600→23796 (+196, +0.83%) | 3576→3576 (+0, +0.00%) | 293888→295736 (+1848, +0.63%) |
| O2/lib2/single microbit secp256k1 | 9512→9744 (+232, +2.44%) | 23340→23572 (+232, +0.99%) | 3576→3576 (+0, +0.00%) | 293424→295772 (+2348, +0.80%) |
| O2/lib2/single mps2-an386 secp160r1 | 9440→9620 (+180, +1.91%) | 22484→22664 (+180, +0.80%) | 3576→3576 (+0, +0.00%) | 297376→298896 (+1520, +0.51%) |
| O2/lib2/single mps2-an386 secp192r1 | 9244→9428 (+184, +1.99%) | 22288→22472 (+184, +0.83%) | 3576→3576 (+0, +0.00%) | 292776→294260 (+1484, +0.51%) |
| O2/lib2/single mps2-an386 secp224r1 | 10036→10220 (+184, +1.83%) | 23072→23256 (+184, +0.80%) | 3576→3576 (+0, +0.00%) | 303012→304504 (+1492, +0.49%) |
| O2/lib2/single mps2-an386 secp256r1 | 9588→9772 (+184, +1.92%) | 22624→22808 (+184, +0.81%) | 3576→3576 (+0, +0.00%) | 293416→294920 (+1504, +0.51%) |
| O2/lib2/single mps2-an386 secp256k1 | 9192→9416 (+224, +2.44%) | 22228→22452 (+224, +1.01%) | 3576→3576 (+0, +0.00%) | 293104→295312 (+2208, +0.75%) |

## Per-operation virtual ticks and written stack high-water

Each median uses 3 independent QEMU processes × 3 iterations. Ratio = candidate / pre-optimization.

| Configuration / board / curve | Operation | Median ticks before→after | Ratio | Stack bytes before→after (delta, %) |
|---|---|---:|---:|---:|
| O2/lib2/all microbit secp160r1 | compute_public | 78763→78763 | 1.000000 | 920→920 (+0, +0.00%) |
| O2/lib2/all microbit secp160r1 | shared_secret | 78831→78831 | 1.000000 | 912→912 (+0, +0.00%) |
| O2/lib2/all microbit secp160r1 | sign | 85133→85133 | 1.000000 | 1088→1088 (+0, +0.00%) |
| O2/lib2/all microbit secp160r1 | verify | 71779→70911 | 0.987907 | 968→952 (-16, -1.65%) |
| O2/lib2/all microbit secp160r1 | make_key | 78730→78729 | 0.999987 | 944→944 (+0, +0.00%) |
| O2/lib2/all microbit secp192r1 | compute_public | 110207→110207 | 1.000000 | 872→872 (+0, +0.00%) |
| O2/lib2/all microbit secp192r1 | shared_secret | 110381→110381 | 1.000000 | 864→864 (+0, +0.00%) |
| O2/lib2/all microbit secp192r1 | sign | 116107→116107 | 1.000000 | 1040→1040 (+0, +0.00%) |
| O2/lib2/all microbit secp192r1 | verify | 98154→96940 | 0.987632 | 920→904 (-16, -1.74%) |
| O2/lib2/all microbit secp192r1 | make_key | 110249→110250 | 1.000009 | 896→896 (+0, +0.00%) |
| O2/lib2/all microbit secp224r1 | compute_public | 167434→167434 | 1.000000 | 888→888 (+0, +0.00%) |
| O2/lib2/all microbit secp224r1 | shared_secret | 167596→167596 | 1.000000 | 880→880 (+0, +0.00%) |
| O2/lib2/all microbit secp224r1 | sign | 175184→175184 | 1.000000 | 1056→1056 (+0, +0.00%) |
| O2/lib2/all microbit secp224r1 | verify | 151663→150050 | 0.989365 | 936→920 (-16, -1.71%) |
| O2/lib2/all microbit secp224r1 | make_key | 167465→167466 | 1.000006 | 912→912 (+0, +0.00%) |
| O2/lib2/all microbit secp256r1 | compute_public | 269722→269722 | 1.000000 | 880→880 (+0, +0.00%) |
| O2/lib2/all microbit secp256r1 | shared_secret | 269847→269847 | 1.000000 | 872→872 (+0, +0.00%) |
| O2/lib2/all microbit secp256r1 | sign | 279567→279567 | 1.000000 | 1048→1048 (+0, +0.00%) |
| O2/lib2/all microbit secp256r1 | verify | 231102→229119 | 0.991419 | 928→912 (-16, -1.72%) |
| O2/lib2/all microbit secp256r1 | make_key | 269782→269782 | 1.000000 | 904→904 (+0, +0.00%) |
| O2/lib2/all microbit secp256k1 | compute_public | 286705→286705 | 1.000000 | 1016→1016 (+0, +0.00%) |
| O2/lib2/all microbit secp256k1 | shared_secret | 286849→286849 | 1.000000 | 1008→1008 (+0, +0.00%) |
| O2/lib2/all microbit secp256k1 | sign | 296473→296473 | 1.000000 | 1184→1184 (+0, +0.00%) |
| O2/lib2/all microbit secp256k1 | verify | 252606→250611 | 0.992102 | 1064→1048 (-16, -1.50%) |
| O2/lib2/all microbit secp256k1 | make_key | 286606→286606 | 1.000000 | 1040→1040 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp160r1 | compute_public | 65234→65234 | 1.000000 | 892→892 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp160r1 | shared_secret | 65276→65276 | 1.000000 | 884→884 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp160r1 | sign | 73873→73873 | 1.000000 | 1068→1068 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp160r1 | verify | 61451→60359 | 0.982230 | 948→932 (-16, -1.69%) |
| O2/lib2/all mps2-an386 secp160r1 | make_key | 65187→65187 | 1.000000 | 908→908 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp192r1 | compute_public | 82666→82666 | 1.000000 | 860→860 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp192r1 | shared_secret | 82840→82840 | 1.000000 | 852→852 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp192r1 | sign | 90597→90597 | 1.000000 | 1036→1036 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp192r1 | verify | 75864→74346 | 0.979991 | 916→900 (-16, -1.75%) |
| O2/lib2/all mps2-an386 secp192r1 | make_key | 82724→82724 | 1.000000 | 876→876 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp224r1 | compute_public | 121947→121947 | 1.000000 | 868→868 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp224r1 | shared_secret | 122106→122106 | 1.000000 | 860→860 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp224r1 | sign | 132465→132465 | 1.000000 | 1044→1044 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp224r1 | verify | 113494→111489 | 0.982334 | 924→908 (-16, -1.73%) |
| O2/lib2/all mps2-an386 secp224r1 | make_key | 122004→122004 | 1.000000 | 884→884 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp256r1 | compute_public | 215765→215765 | 1.000000 | 868→868 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp256r1 | shared_secret | 215796→215796 | 1.000000 | 860→860 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp256r1 | sign | 229229→229229 | 1.000000 | 1044→1044 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp256r1 | verify | 188347→185890 | 0.986955 | 924→908 (-16, -1.73%) |
| O2/lib2/all mps2-an386 secp256r1 | make_key | 215850→215850 | 1.000000 | 884→884 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp256k1 | compute_public | 172786→172786 | 1.000000 | 908→908 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp256k1 | shared_secret | 172860→172860 | 1.000000 | 900→900 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp256k1 | sign | 186088→186088 | 1.000000 | 1084→1084 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp256k1 | verify | 156670→154238 | 0.984477 | 964→948 (-16, -1.66%) |
| O2/lib2/all mps2-an386 secp256k1 | make_key | 172638→172638 | 1.000000 | 924→924 (+0, +0.00%) |
| O3/lib2/all microbit secp160r1 | compute_public | 75109→75049 | 0.999201 | 1016→976 (-40, -3.94%) |
| O3/lib2/all microbit secp160r1 | shared_secret | 75168→75109 | 0.999215 | 1024→984 (-40, -3.91%) |
| O3/lib2/all microbit secp160r1 | sign | 81403→81344 | 0.999275 | 1224→1184 (-40, -3.27%) |
| O3/lib2/all microbit secp160r1 | verify | 68578→67740 | 0.987780 | 1056→1032 (-24, -2.27%) |
| O3/lib2/all microbit secp160r1 | make_key | 75073→75013 | 0.999201 | 1016→976 (-40, -3.94%) |
| O3/lib2/all microbit secp192r1 | compute_public | 108169→108095 | 0.999316 | 952→912 (-40, -4.20%) |
| O3/lib2/all microbit secp192r1 | shared_secret | 108333→108259 | 0.999317 | 960→920 (-40, -4.17%) |
| O3/lib2/all microbit secp192r1 | sign | 113991→113917 | 0.999351 | 1160→1120 (-40, -3.45%) |
| O3/lib2/all microbit secp192r1 | verify | 96255→95076 | 0.987751 | 992→968 (-24, -2.42%) |
| O3/lib2/all microbit secp192r1 | make_key | 108207→108133 | 0.999316 | 952→912 (-40, -4.20%) |
| O3/lib2/all microbit secp224r1 | compute_public | 165298→165208 | 0.999456 | 960→920 (-40, -4.17%) |
| O3/lib2/all microbit secp224r1 | shared_secret | 165456→165367 | 0.999462 | 968→928 (-40, -4.13%) |
| O3/lib2/all microbit secp224r1 | sign | 172955→172865 | 0.999480 | 1168→1128 (-40, -3.42%) |
| O3/lib2/all microbit secp224r1 | verify | 149670→148099 | 0.989504 | 1000→976 (-24, -2.40%) |
| O3/lib2/all microbit secp224r1 | make_key | 165319→165229 | 0.999456 | 960→920 (-40, -4.17%) |
| O3/lib2/all microbit secp256r1 | compute_public | 267424→267355 | 0.999742 | 952→912 (-40, -4.20%) |
| O3/lib2/all microbit secp256r1 | shared_secret | 267529→267460 | 0.999742 | 960→920 (-40, -4.17%) |
| O3/lib2/all microbit secp256r1 | sign | 277170→277101 | 0.999751 | 1160→1120 (-40, -3.45%) |
| O3/lib2/all microbit secp256r1 | verify | 228919→226984 | 0.991547 | 992→968 (-24, -2.42%) |
| O3/lib2/all microbit secp256r1 | make_key | 267480→267411 | 0.999742 | 952→912 (-40, -4.20%) |
| O3/lib2/all microbit secp256k1 | compute_public | 250132→250063 | 0.999724 | 1008→968 (-40, -3.97%) |
| O3/lib2/all microbit secp256k1 | shared_secret | 250247→250178 | 0.999724 | 1016→976 (-40, -3.94%) |
| O3/lib2/all microbit secp256k1 | sign | 259802→259732 | 0.999731 | 1216→1176 (-40, -3.29%) |
| O3/lib2/all microbit secp256k1 | verify | 220852→218921 | 0.991257 | 1048→1024 (-24, -2.29%) |
| O3/lib2/all microbit secp256k1 | make_key | 250035→249965 | 0.999720 | 1008→968 (-40, -3.97%) |
| O3/lib2/all mps2-an386 secp160r1 | compute_public | 58165→58120 | 0.999226 | 940→940 (+0, +0.00%) |
| O3/lib2/all mps2-an386 secp160r1 | shared_secret | 58194→58150 | 0.999244 | 948→948 (+0, +0.00%) |
| O3/lib2/all mps2-an386 secp160r1 | sign | 66666→66622 | 0.999340 | 1124→1124 (+0, +0.00%) |
| O3/lib2/all mps2-an386 secp160r1 | verify | 55057→54039 | 0.981510 | 980→972 (-8, -0.82%) |
| O3/lib2/all mps2-an386 secp160r1 | make_key | 58113→58069 | 0.999243 | 924→924 (+0, +0.00%) |
| O3/lib2/all mps2-an386 secp192r1 | compute_public | 79548→79490 | 0.999271 | 900→900 (+0, +0.00%) |
| O3/lib2/all mps2-an386 secp192r1 | shared_secret | 79708→79650 | 0.999272 | 908→908 (+0, +0.00%) |
| O3/lib2/all mps2-an386 secp192r1 | sign | 87328→87271 | 0.999347 | 1084→1084 (+0, +0.00%) |
| O3/lib2/all mps2-an386 secp192r1 | verify | 72780→71351 | 0.980365 | 940→932 (-8, -0.85%) |
| O3/lib2/all mps2-an386 secp192r1 | make_key | 79601→79543 | 0.999271 | 884→884 (+0, +0.00%) |
| O3/lib2/all mps2-an386 secp224r1 | compute_public | 119001→118940 | 0.999487 | 908→908 (+0, +0.00%) |
| O3/lib2/all mps2-an386 secp224r1 | shared_secret | 119155→119094 | 0.999488 | 916→916 (+0, +0.00%) |
| O3/lib2/all mps2-an386 secp224r1 | sign | 129330→129269 | 0.999528 | 1092→1092 (+0, +0.00%) |
| O3/lib2/all mps2-an386 secp224r1 | verify | 110425→108526 | 0.982803 | 948→940 (-8, -0.84%) |
| O3/lib2/all mps2-an386 secp224r1 | make_key | 119052→118990 | 0.999479 | 892→892 (+0, +0.00%) |
| O3/lib2/all mps2-an386 secp256r1 | compute_public | 210474→210398 | 0.999639 | 908→908 (+0, +0.00%) |
| O3/lib2/all mps2-an386 secp256r1 | shared_secret | 210488→210411 | 0.999634 | 916→916 (+0, +0.00%) |
| O3/lib2/all mps2-an386 secp256r1 | sign | 223660→223584 | 0.999660 | 1092→1092 (+0, +0.00%) |
| O3/lib2/all mps2-an386 secp256r1 | verify | 183285→180945 | 0.987233 | 948→940 (-8, -0.84%) |
| O3/lib2/all mps2-an386 secp256r1 | make_key | 210551→210474 | 0.999634 | 892→892 (+0, +0.00%) |
| O3/lib2/all mps2-an386 secp256k1 | compute_public | 155805→155729 | 0.999512 | 948→948 (+0, +0.00%) |
| O3/lib2/all mps2-an386 secp256k1 | shared_secret | 155868→155792 | 0.999512 | 956→956 (+0, +0.00%) |
| O3/lib2/all mps2-an386 secp256k1 | sign | 168879→168802 | 0.999544 | 1132→1132 (+0, +0.00%) |
| O3/lib2/all mps2-an386 secp256k1 | verify | 141390→139083 | 0.983683 | 988→980 (-8, -0.81%) |
| O3/lib2/all mps2-an386 secp256k1 | make_key | 155661→155584 | 0.999505 | 932→932 (+0, +0.00%) |
| O3/lib4/all microbit secp160r1 | compute_public | 75109→75049 | 0.999201 | 1016→976 (-40, -3.94%) |
| O3/lib4/all microbit secp160r1 | shared_secret | 75168→75109 | 0.999215 | 1024→984 (-40, -3.91%) |
| O3/lib4/all microbit secp160r1 | sign | 81403→81344 | 0.999275 | 1224→1184 (-40, -3.27%) |
| O3/lib4/all microbit secp160r1 | verify | 68578→67740 | 0.987780 | 1056→1032 (-24, -2.27%) |
| O3/lib4/all microbit secp160r1 | make_key | 75073→75013 | 0.999201 | 1016→976 (-40, -3.94%) |
| O3/lib4/all microbit secp192r1 | compute_public | 108169→108095 | 0.999316 | 952→912 (-40, -4.20%) |
| O3/lib4/all microbit secp192r1 | shared_secret | 108333→108259 | 0.999317 | 960→920 (-40, -4.17%) |
| O3/lib4/all microbit secp192r1 | sign | 113991→113917 | 0.999351 | 1160→1120 (-40, -3.45%) |
| O3/lib4/all microbit secp192r1 | verify | 96255→95076 | 0.987751 | 992→968 (-24, -2.42%) |
| O3/lib4/all microbit secp192r1 | make_key | 108207→108133 | 0.999316 | 952→912 (-40, -4.20%) |
| O3/lib4/all microbit secp224r1 | compute_public | 165298→165208 | 0.999456 | 960→920 (-40, -4.17%) |
| O3/lib4/all microbit secp224r1 | shared_secret | 165456→165367 | 0.999462 | 968→928 (-40, -4.13%) |
| O3/lib4/all microbit secp224r1 | sign | 172955→172865 | 0.999480 | 1168→1128 (-40, -3.42%) |
| O3/lib4/all microbit secp224r1 | verify | 149670→148099 | 0.989504 | 1000→976 (-24, -2.40%) |
| O3/lib4/all microbit secp224r1 | make_key | 165319→165229 | 0.999456 | 960→920 (-40, -4.17%) |
| O3/lib4/all microbit secp256r1 | compute_public | 267424→267355 | 0.999742 | 952→912 (-40, -4.20%) |
| O3/lib4/all microbit secp256r1 | shared_secret | 267529→267460 | 0.999742 | 960→920 (-40, -4.17%) |
| O3/lib4/all microbit secp256r1 | sign | 277170→277101 | 0.999751 | 1160→1120 (-40, -3.45%) |
| O3/lib4/all microbit secp256r1 | verify | 228919→226984 | 0.991547 | 992→968 (-24, -2.42%) |
| O3/lib4/all microbit secp256r1 | make_key | 267480→267411 | 0.999742 | 952→912 (-40, -4.20%) |
| O3/lib4/all microbit secp256k1 | compute_public | 250132→250063 | 0.999724 | 1008→968 (-40, -3.97%) |
| O3/lib4/all microbit secp256k1 | shared_secret | 250247→250178 | 0.999724 | 1016→976 (-40, -3.94%) |
| O3/lib4/all microbit secp256k1 | sign | 259802→259732 | 0.999731 | 1216→1176 (-40, -3.29%) |
| O3/lib4/all microbit secp256k1 | verify | 220852→218921 | 0.991257 | 1048→1024 (-24, -2.29%) |
| O3/lib4/all microbit secp256k1 | make_key | 250035→249965 | 0.999720 | 1008→968 (-40, -3.97%) |
| O3/lib4/all mps2-an386 secp160r1 | compute_public | 32940→32900 | 0.998786 | 924→916 (-8, -0.87%) |
| O3/lib4/all mps2-an386 secp160r1 | shared_secret | 32948→32908 | 0.998786 | 932→924 (-8, -0.86%) |
| O3/lib4/all mps2-an386 secp160r1 | sign | 41396→41356 | 0.999034 | 1108→1100 (-8, -0.72%) |
| O3/lib4/all mps2-an386 secp160r1 | verify | 33311→32310 | 0.969950 | 972→956 (-16, -1.65%) |
| O3/lib4/all mps2-an386 secp160r1 | make_key | 32888→32847 | 0.998753 | 908→900 (-8, -0.88%) |
| O3/lib4/all mps2-an386 secp192r1 | compute_public | 38887→38834 | 0.998637 | 884→876 (-8, -0.90%) |
| O3/lib4/all mps2-an386 secp192r1 | shared_secret | 39014→38962 | 0.998667 | 892→884 (-8, -0.90%) |
| O3/lib4/all mps2-an386 secp192r1 | sign | 46621→46568 | 0.998863 | 1068→1060 (-8, -0.75%) |
| O3/lib4/all mps2-an386 secp192r1 | verify | 38002→36596 | 0.963002 | 932→916 (-16, -1.72%) |
| O3/lib4/all mps2-an386 secp192r1 | make_key | 38938→38885 | 0.998639 | 868→860 (-8, -0.92%) |
| O3/lib4/all mps2-an386 secp224r1 | compute_public | 55255→55199 | 0.998987 | 892→884 (-8, -0.90%) |
| O3/lib4/all mps2-an386 secp224r1 | shared_secret | 55363→55307 | 0.998988 | 900→892 (-8, -0.89%) |
| O3/lib4/all mps2-an386 secp224r1 | sign | 65529→65473 | 0.999145 | 1076→1068 (-8, -0.74%) |
| O3/lib4/all mps2-an386 secp224r1 | verify | 54593→52725 | 0.965783 | 940→924 (-16, -1.70%) |
| O3/lib4/all mps2-an386 secp224r1 | make_key | 55310→55254 | 0.998988 | 876→868 (-8, -0.91%) |
| O3/lib4/all mps2-an386 secp256r1 | compute_public | 116334→116264 | 0.999398 | 892→884 (-8, -0.90%) |
| O3/lib4/all mps2-an386 secp256r1 | shared_secret | 116292→116221 | 0.999389 | 900→892 (-8, -0.89%) |
| O3/lib4/all mps2-an386 secp256r1 | sign | 129439→129369 | 0.999459 | 1076→1068 (-8, -0.74%) |
| O3/lib4/all mps2-an386 secp256r1 | verify | 104900→102600 | 0.978074 | 940→924 (-16, -1.70%) |
| O3/lib4/all mps2-an386 secp256r1 | make_key | 116407→116337 | 0.999399 | 876→868 (-8, -0.91%) |
| O3/lib4/all mps2-an386 secp256k1 | compute_public | 66720→66649 | 0.998936 | 932→924 (-8, -0.86%) |
| O3/lib4/all mps2-an386 secp256k1 | shared_secret | 66725→66654 | 0.998936 | 940→932 (-8, -0.85%) |
| O3/lib4/all mps2-an386 secp256k1 | sign | 79717→79646 | 0.999109 | 1116→1108 (-8, -0.72%) |
| O3/lib4/all mps2-an386 secp256k1 | verify | 64777→62510 | 0.965003 | 980→964 (-16, -1.63%) |
| O3/lib4/all mps2-an386 secp256k1 | make_key | 66575→66504 | 0.998934 | 916→908 (-8, -0.87%) |
| Os/lib2/all microbit secp160r1 | compute_public | 88781→88781 | 1.000000 | 936→936 (+0, +0.00%) |
| Os/lib2/all microbit secp160r1 | shared_secret | 88860→88860 | 1.000000 | 928→928 (+0, +0.00%) |
| Os/lib2/all microbit secp160r1 | sign | 95858→95858 | 1.000000 | 1024→1024 (+0, +0.00%) |
| Os/lib2/all microbit secp160r1 | verify | 80813→79816 | 0.987663 | 976→976 (+0, +0.00%) |
| Os/lib2/all microbit secp160r1 | make_key | 88750→88750 | 1.000000 | 944→944 (+0, +0.00%) |
| Os/lib2/all microbit secp192r1 | compute_public | 115898→115898 | 1.000000 | 904→904 (+0, +0.00%) |
| Os/lib2/all microbit secp192r1 | shared_secret | 116084→116084 | 1.000000 | 896→896 (+0, +0.00%) |
| Os/lib2/all microbit secp192r1 | sign | 122463→122463 | 1.000000 | 992→992 (+0, +0.00%) |
| Os/lib2/all microbit secp192r1 | verify | 103444→102061 | 0.986630 | 944→944 (+0, +0.00%) |
| Os/lib2/all microbit secp192r1 | make_key | 115940→115940 | 1.000000 | 912→912 (+0, +0.00%) |
| Os/lib2/all microbit secp224r1 | compute_public | 171865→171865 | 1.000000 | 912→912 (+0, +0.00%) |
| Os/lib2/all microbit secp224r1 | shared_secret | 172031→172031 | 1.000000 | 904→904 (+0, +0.00%) |
| Os/lib2/all microbit secp224r1 | sign | 180512→180512 | 1.000000 | 1000→1000 (+0, +0.00%) |
| Os/lib2/all microbit secp224r1 | verify | 156102→154274 | 0.988290 | 952→952 (+0, +0.00%) |
| Os/lib2/all microbit secp224r1 | make_key | 171885→171885 | 1.000000 | 920→920 (+0, +0.00%) |
| Os/lib2/all microbit secp256r1 | compute_public | 274752→274752 | 1.000000 | 904→904 (+0, +0.00%) |
| Os/lib2/all microbit secp256r1 | shared_secret | 274902→274902 | 1.000000 | 896→896 (+0, +0.00%) |
| Os/lib2/all microbit secp256r1 | sign | 285753→285754 | 1.000003 | 992→992 (+0, +0.00%) |
| Os/lib2/all microbit secp256r1 | verify | 236049→233813 | 0.990527 | 944→944 (+0, +0.00%) |
| Os/lib2/all microbit secp256r1 | make_key | 274809→274809 | 1.000000 | 912→912 (+0, +0.00%) |
| Os/lib2/all microbit secp256k1 | compute_public | 306784→306784 | 1.000000 | 964→964 (+0, +0.00%) |
| Os/lib2/all microbit secp256k1 | shared_secret | 306935→306935 | 1.000000 | 956→956 (+0, +0.00%) |
| Os/lib2/all microbit secp256k1 | sign | 317727→317727 | 1.000000 | 1052→1052 (+0, +0.00%) |
| Os/lib2/all microbit secp256k1 | verify | 270594→268339 | 0.991666 | 1004→1004 (+0, +0.00%) |
| Os/lib2/all microbit secp256k1 | make_key | 306676→306676 | 1.000000 | 972→972 (+0, +0.00%) |
| Os/lib2/all mps2-an386 secp160r1 | compute_public | 80531→80531 | 1.000000 | 896→896 (+0, +0.00%) |
| Os/lib2/all mps2-an386 secp160r1 | shared_secret | 80595→80595 | 1.000000 | 880→880 (+0, +0.00%) |
| Os/lib2/all mps2-an386 secp160r1 | sign | 90005→90005 | 1.000000 | 992→992 (+0, +0.00%) |
| Os/lib2/all mps2-an386 secp160r1 | verify | 74899→73682 | 0.983751 | 952→944 (-8, -0.84%) |
| Os/lib2/all mps2-an386 secp160r1 | make_key | 80493→80493 | 1.000000 | 904→904 (+0, +0.00%) |
| Os/lib2/all mps2-an386 secp192r1 | compute_public | 91736→91736 | 1.000000 | 872→872 (+0, +0.00%) |
| Os/lib2/all mps2-an386 secp192r1 | shared_secret | 91928→91928 | 1.000000 | 856→856 (+0, +0.00%) |
| Os/lib2/all mps2-an386 secp192r1 | sign | 100440→100440 | 1.000000 | 968→968 (+0, +0.00%) |
| Os/lib2/all mps2-an386 secp192r1 | verify | 83823→82140 | 0.979922 | 928→920 (-8, -0.86%) |
| Os/lib2/all mps2-an386 secp192r1 | make_key | 91794→91794 | 1.000000 | 880→880 (+0, +0.00%) |
| Os/lib2/all mps2-an386 secp224r1 | compute_public | 129552→129552 | 1.000000 | 880→880 (+0, +0.00%) |
| Os/lib2/all mps2-an386 secp224r1 | shared_secret | 129716→129715 | 0.999992 | 864→864 (+0, +0.00%) |
| Os/lib2/all mps2-an386 secp224r1 | sign | 141076→141076 | 1.000000 | 976→976 (+0, +0.00%) |
| Os/lib2/all mps2-an386 secp224r1 | verify | 120389→118171 | 0.981576 | 936→928 (-8, -0.85%) |
| Os/lib2/all mps2-an386 secp224r1 | make_key | 129605→129605 | 1.000000 | 888→888 (+0, +0.00%) |
| Os/lib2/all mps2-an386 secp256r1 | compute_public | 223112→223112 | 1.000000 | 880→880 (+0, +0.00%) |
| Os/lib2/all mps2-an386 secp256r1 | shared_secret | 223197→223197 | 1.000000 | 864→864 (+0, +0.00%) |
| Os/lib2/all mps2-an386 secp256r1 | sign | 237827→237827 | 1.000000 | 976→976 (+0, +0.00%) |
| Os/lib2/all mps2-an386 secp256r1 | verify | 194821→192110 | 0.986085 | 936→928 (-8, -0.85%) |
| Os/lib2/all mps2-an386 secp256r1 | make_key | 223198→223198 | 1.000000 | 888→888 (+0, +0.00%) |
| Os/lib2/all mps2-an386 secp256k1 | compute_public | 190195→190195 | 1.000000 | 928→928 (+0, +0.00%) |
| Os/lib2/all mps2-an386 secp256k1 | shared_secret | 190276→190276 | 1.000000 | 912→912 (+0, +0.00%) |
| Os/lib2/all mps2-an386 secp256k1 | sign | 204772→204772 | 1.000000 | 1024→1024 (+0, +0.00%) |
| Os/lib2/all mps2-an386 secp256k1 | verify | 171896→169204 | 0.984339 | 984→976 (-8, -0.81%) |
| Os/lib2/all mps2-an386 secp256k1 | make_key | 190047→190047 | 1.000000 | 936→936 (+0, +0.00%) |
| O2/lib2/single microbit secp160r1 | compute_public | 78748→78748 | 1.000000 | 760→760 (+0, +0.00%) |
| O2/lib2/single microbit secp160r1 | shared_secret | 78814→78814 | 1.000000 | 752→752 (+0, +0.00%) |
| O2/lib2/single microbit secp160r1 | sign | 85108→85108 | 1.000000 | 904→904 (+0, +0.00%) |
| O2/lib2/single microbit secp160r1 | verify | 71748→70888 | 0.988014 | 792→776 (-16, -2.02%) |
| O2/lib2/single microbit secp160r1 | make_key | 78713→78713 | 1.000000 | 784→784 (+0, +0.00%) |
| O2/lib2/single microbit secp192r1 | compute_public | 107789→107789 | 1.000000 | 708→708 (+0, +0.00%) |
| O2/lib2/single microbit secp192r1 | shared_secret | 107954→107954 | 1.000000 | 700→700 (+0, +0.00%) |
| O2/lib2/single microbit secp192r1 | sign | 113638→113638 | 1.000000 | 852→852 (+0, +0.00%) |
| O2/lib2/single microbit secp192r1 | verify | 95947→94792 | 0.987962 | 740→724 (-16, -2.16%) |
| O2/lib2/single microbit secp192r1 | make_key | 107826→107826 | 1.000000 | 732→732 (+0, +0.00%) |
| O2/lib2/single microbit secp224r1 | compute_public | 164313→164313 | 1.000000 | 820→820 (+0, +0.00%) |
| O2/lib2/single microbit secp224r1 | shared_secret | 164463→164463 | 1.000000 | 804→804 (+0, +0.00%) |
| O2/lib2/single microbit secp224r1 | sign | 172008→172008 | 1.000000 | 980→980 (+0, +0.00%) |
| O2/lib2/single microbit secp224r1 | verify | 148786→147228 | 0.989529 | 852→836 (-16, -1.88%) |
| O2/lib2/single microbit secp224r1 | make_key | 164332→164333 | 1.000006 | 844→844 (+0, +0.00%) |
| O2/lib2/single microbit secp256r1 | compute_public | 261999→261999 | 1.000000 | 876→876 (+0, +0.00%) |
| O2/lib2/single microbit secp256r1 | shared_secret | 262138→262138 | 1.000000 | 868→868 (+0, +0.00%) |
| O2/lib2/single microbit secp256r1 | sign | 271781→271781 | 1.000000 | 1044→1044 (+0, +0.00%) |
| O2/lib2/single microbit secp256r1 | verify | 224480→222576 | 0.991518 | 924→908 (-16, -1.73%) |
| O2/lib2/single microbit secp256r1 | make_key | 262054→262054 | 1.000000 | 900→900 (+0, +0.00%) |
| O2/lib2/single microbit secp256k1 | compute_public | 283385→283385 | 1.000000 | 1012→1012 (+0, +0.00%) |
| O2/lib2/single microbit secp256k1 | shared_secret | 283523→283523 | 1.000000 | 1004→1004 (+0, +0.00%) |
| O2/lib2/single microbit secp256k1 | sign | 293099→293099 | 1.000000 | 1180→1180 (+0, +0.00%) |
| O2/lib2/single microbit secp256k1 | verify | 249582→247659 | 0.992295 | 1060→1044 (-16, -1.51%) |
| O2/lib2/single microbit secp256k1 | make_key | 283299→283299 | 1.000000 | 1036→1036 (+0, +0.00%) |
| O2/lib2/single mps2-an386 secp160r1 | compute_public | 65217→65217 | 1.000000 | 732→732 (+0, +0.00%) |
| O2/lib2/single mps2-an386 secp160r1 | shared_secret | 65259→65259 | 1.000000 | 724→724 (+0, +0.00%) |
| O2/lib2/single mps2-an386 secp160r1 | sign | 73838→73838 | 1.000000 | 884→884 (+0, +0.00%) |
| O2/lib2/single mps2-an386 secp160r1 | verify | 61392→60318 | 0.982506 | 772→756 (-16, -2.07%) |
| O2/lib2/single mps2-an386 secp160r1 | make_key | 65169→65169 | 1.000000 | 748→748 (+0, +0.00%) |
| O2/lib2/single mps2-an386 secp192r1 | compute_public | 79169→79169 | 1.000000 | 696→696 (+0, +0.00%) |
| O2/lib2/single mps2-an386 secp192r1 | shared_secret | 79331→79331 | 1.000000 | 688→688 (+0, +0.00%) |
| O2/lib2/single mps2-an386 secp192r1 | sign | 86999→86999 | 1.000000 | 848→848 (+0, +0.00%) |
| O2/lib2/single mps2-an386 secp192r1 | verify | 72594→71191 | 0.980673 | 736→720 (-16, -2.17%) |
| O2/lib2/single mps2-an386 secp192r1 | make_key | 79221→79221 | 1.000000 | 712→712 (+0, +0.00%) |
| O2/lib2/single mps2-an386 secp224r1 | compute_public | 117295→117295 | 1.000000 | 800→800 (+0, +0.00%) |
| O2/lib2/single mps2-an386 secp224r1 | shared_secret | 117438→117438 | 1.000000 | 784→784 (+0, +0.00%) |
| O2/lib2/single mps2-an386 secp224r1 | sign | 127703→127703 | 1.000000 | 968→968 (+0, +0.00%) |
| O2/lib2/single mps2-an386 secp224r1 | verify | 109134→107238 | 0.982627 | 840→824 (-16, -1.90%) |
| O2/lib2/single mps2-an386 secp224r1 | make_key | 117333→117332 | 0.999991 | 816→816 (+0, +0.00%) |
| O2/lib2/single mps2-an386 secp256r1 | compute_public | 204511→204511 | 1.000000 | 864→864 (+0, +0.00%) |
| O2/lib2/single mps2-an386 secp256r1 | shared_secret | 204558→204558 | 1.000000 | 856→856 (+0, +0.00%) |
| O2/lib2/single mps2-an386 secp256r1 | sign | 217846→217846 | 1.000000 | 1040→1040 (+0, +0.00%) |
| O2/lib2/single mps2-an386 secp256r1 | verify | 178603→176300 | 0.987105 | 920→904 (-16, -1.74%) |
| O2/lib2/single mps2-an386 secp256r1 | make_key | 204588→204588 | 1.000000 | 880→880 (+0, +0.00%) |
| O2/lib2/single mps2-an386 secp256k1 | compute_public | 167958→167958 | 1.000000 | 904→904 (+0, +0.00%) |
| O2/lib2/single mps2-an386 secp256k1 | shared_secret | 168026→168025 | 0.999994 | 896→896 (+0, +0.00%) |
| O2/lib2/single mps2-an386 secp256k1 | sign | 181145→181145 | 1.000000 | 1080→1080 (+0, +0.00%) |
| O2/lib2/single mps2-an386 secp256k1 | verify | 152189→149903 | 0.984979 | 960→944 (-16, -1.67%) |
| O2/lib2/single mps2-an386 secp256k1 | make_key | 167829→167829 | 1.000000 | 920→920 (+0, +0.00%) |

## 完整配对表：VLI=1：20 操作配对 / 4 资源配置（仅 P-256）

## Object and complete ELF resources

All values are bytes. Parentheses give absolute and percentage changes.

| Configuration / board / curve | uECC.o text | ELF ROM load | ELF static RAM | ELF file (includes debug) |
|---|---:|---:|---:|---:|
| O2/lib2/all microbit secp256r1 | 14140→14336 (+196, +1.39%) | 23964→24160 (+196, +0.82%) | 3576→3576 (+0, +0.00%) | 332444→334280 (+1836, +0.55%) |
| O2/lib2/all mps2-an386 secp256r1 | 13876→14056 (+180, +1.30%) | 23052→23232 (+180, +0.78%) | 3576→3576 (+0, +0.00%) | 332508→334024 (+1516, +0.46%) |
| O3/lib4/all microbit secp256r1 | 33748→34124 (+376, +1.11%) | 41356→41732 (+376, +0.91%) | 3576→3576 (+0, +0.00%) | 442872→445312 (+2440, +0.55%) |
| O3/lib4/all mps2-an386 secp256r1 | 29788→29972 (+184, +0.62%) | 38220→38404 (+184, +0.48%) | 3580→3580 (+0, +0.00%) | 458136→459972 (+1836, +0.40%) |

## Per-operation virtual ticks and written stack high-water

Each median uses 3 independent QEMU processes × 3 iterations. Ratio = candidate / pre-optimization.

| Configuration / board / curve | Operation | Median ticks before→after | Ratio | Stack bytes before→after (delta, %) |
|---|---|---:|---:|---:|
| O2/lib2/all microbit secp256r1 | compute_public | 269726→269726 | 1.000000 | 936→936 (+0, +0.00%) |
| O2/lib2/all microbit secp256r1 | shared_secret | 269852→269852 | 1.000000 | 928→928 (+0, +0.00%) |
| O2/lib2/all microbit secp256r1 | sign | 279572→279572 | 1.000000 | 1104→1104 (+0, +0.00%) |
| O2/lib2/all microbit secp256r1 | verify | 231119→229136 | 0.991420 | 968→952 (-16, -1.65%) |
| O2/lib2/all microbit secp256r1 | make_key | 269786→269786 | 1.000000 | 960→960 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp256r1 | compute_public | 215918→215918 | 1.000000 | 924→924 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp256r1 | shared_secret | 215950→215950 | 1.000000 | 916→916 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp256r1 | sign | 229382→229382 | 1.000000 | 1100→1100 (+0, +0.00%) |
| O2/lib2/all mps2-an386 secp256r1 | verify | 188407→185949 | 0.986954 | 964→948 (-16, -1.66%) |
| O2/lib2/all mps2-an386 secp256r1 | make_key | 216003→216003 | 1.000000 | 940→940 (+0, +0.00%) |
| O3/lib4/all microbit secp256r1 | compute_public | 267430→267430 | 1.000000 | 976→976 (+0, +0.00%) |
| O3/lib4/all microbit secp256r1 | shared_secret | 267536→267536 | 1.000000 | 984→984 (+0, +0.00%) |
| O3/lib4/all microbit secp256r1 | sign | 277175→277175 | 1.000000 | 1184→1184 (+0, +0.00%) |
| O3/lib4/all microbit secp256r1 | verify | 228930→226989 | 0.991521 | 992→976 (-16, -1.61%) |
| O3/lib4/all microbit secp256r1 | make_key | 267486→267486 | 1.000000 | 976→976 (+0, +0.00%) |
| O3/lib4/all mps2-an386 secp256r1 | compute_public | 116386→116386 | 1.000000 | 940→940 (+0, +0.00%) |
| O3/lib4/all mps2-an386 secp256r1 | shared_secret | 116343→116343 | 1.000000 | 948→948 (+0, +0.00%) |
| O3/lib4/all mps2-an386 secp256r1 | sign | 129491→129491 | 1.000000 | 1124→1124 (+0, +0.00%) |
| O3/lib4/all mps2-an386 secp256r1 | verify | 104956→102657 | 0.978096 | 964→956 (-8, -0.83%) |
| O3/lib4/all mps2-an386 secp256r1 | make_key | 116459→116459 | 1.000000 | 924→924 (+0, +0.00%) |
