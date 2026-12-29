# Linux 发布流程

本项目只发布源码和两个静态 Linux 包。Cargo 中设置了 `publish = false`。所有构建脚本只写本机文件。CI 使用只读权限，不写标签，不上传包，也不触发部署。

## 确定版本与工具链

在新提交中统一 Cargo.toml、Cargo.lock、CHANGELOG.md、使用示例和版本说明。首版为 `v0.1.0`。使用 Linux x86_64、Git、Python 3.11+、GNU binutils、rustup、系统链接器。以下命令准备发行版工具链和最低版本检查所需组件。

```sh
rustup toolchain install 1.101.0 --profile minimal --component rustfmt,clippy \
  --target x86_64-unknown-linux-musl,aarch64-unknown-linux-musl --no-self-update
rustup toolchain install 1.90.0 --profile minimal --no-self-update
export RUSTUP_TOOLCHAIN=1.101.0
cargo fetch --locked
cargo +1.90.0 test --locked
./scripts/build-linux.sh x86_64-unknown-linux-musl
./scripts/build-linux.sh aarch64-unknown-linux-musl
python3 scripts/notices.py
git diff --exit-code -- THIRD_PARTY.txt
```

脚本选用 Rust 自带的 rust-lld 和 musl，去除符号并重映射源码、Cargo、工具链目录。更换工具链时同步更新脚本和 CI 的版本。核实实际静态运行库及其许可。当前的 [musl 声明](../licenses/musl-COPYRIGHT) 来自 [musl 1.2.5 源码](https://musl.libc.org/releases/musl-1.2.5.tar.gz) 中的 COPYRIGHT。

## 验收

1. 按 [开发与回归](../CONTRIBUTING.md) 运行静态检查、Rust 测试和隔离测试。令 `TERMLOOP_BIN` 指向各自的静态成品，分别运行黑盒套件。脚本不应使用未核实的旧文件作为替代品。没有原生 ARM 设备时，明确标记 QEMU 所用架构、内核与仿真范围。
2. 在真实发布程序上验证浏览器输出、断开和流控。运行长连接测试，检查末尾字节、并发配额、进程回收、文件描述符和 RSS。再单独运行 [基准与互操作检查](../bench/README.md)。记录二进制摘要并更新报告，区分失败、未执行和通过。
3. 对 Git 历史、待提交文件和解包目录运行敏感信息扫描。只输出脱敏结果。可用 `gitleaks git --redact=100 --log-opts='--all' .`。压缩 JS 的匹配须与已核验源包逐字节比对，不能忽略整个目录。检查作者身份和联系信息均适合公开。
4. 使用 [RustSec](https://rustsec.org/) 的 cargo-audit 审查锁文件，使用 npm audit 审查固定的两个公开包。对照许可证、第三方声明和运行库清单。审阅 CI 触发条件、权限及所有第三方 action 的固定提交。

## 打包与验证

提交全部源文件和报告，确保工作区干净。生成命令拒绝覆盖已有输出目录。

```sh
CARGO_NET_OFFLINE=true python3 scripts/package.py
(cd dist/v0.1.0 && sha256sum -c SHA256SUMS)
```

- 源码包取自 Git HEAD，不包括工作目录中的缓存、凭据或历史。二进制包只包含运行所需文件、演示、许可和来源说明。检查 `SOURCE.txt` 的版本、提交与目标架构。
- 在独立检出目录再次执行，用 `cmp` 对比两次的 `SHA256SUMS` 和各个归档。SHA-256 用于校验完整性，不提供签名或发布人身份证明。
- 解压并核对程序摘要等于受测摘要，在临时目录实际启动只读演示。复核支持平台、未验证能力和已知限制。阻断项未关闭时暂停发布。

## 人工发布门槛

首次发布必须由有权限的账号创建全新的独立仓库。开源源码不改变终端服务的本地访问范围。确认仓库归属、可见性、远程地址和目标引用。发现同名仓库或既有标签时停止，不覆盖也不强推。确认已有授权具备仓库创建、源码和工作流写入、发行版管理能力。权限不足时保留本地候选，不修改授权或其他仓库。

推送明确核验过的主分支，等待该提交的 CI 成功，再创建与提交对应的版本标签和草稿 Release。上传源码、两个平台包与 SHA256SUMS，下载校验后才将草稿公开。最后以公开访问方式核实仓库、版本页、标签指向和各项下载。不可用预期 URL 代替已验证链接。
